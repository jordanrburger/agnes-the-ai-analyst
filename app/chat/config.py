"""Chat feature config (loaded from instance.yaml `chat:` block)."""

from __future__ import annotations

import ipaddress
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from app.auth.system_users import is_check_runner
from app.instance_config import coerce_flag_value, get_memory_config, get_value

logger = logging.getLogger(__name__)

#: The built-in per-user session cap — the value :func:`load_chat_config`
#: applies to an unset key, and the floor :func:`concurrency_cap` falls back to
#: when every other source says something it must not honour.
DEFAULT_CONCURRENCY_PER_USER = 3

#: ``chat.max_session_tokens`` at or below this is one model context window —
#: the pre-0.96 example value that tripped mid-conversation (TCRD-291); the
#: loader warns so an explicit legacy setting is not mistaken for the default.
LOW_SESSION_TOKEN_BUDGET = 200_000


@dataclass(frozen=True)
class SlackConfig:
    # "http" (default, Events API webhook) | "socket" (Socket Mode WS).
    # Unknown values are normalized to "http" at parse time with a warning.
    transport: str = "http"


@dataclass(frozen=True)
class ChatConfig:
    enabled: bool = False
    # Sandbox provider id. ``kai-agent`` (the embedded kai-agent turn engine
    # — sessions run on the engine's own agent loop + sandbox, see
    # app/chat/kai_engine_provider.py; requires the KAI_HOST_JWT_SECRET host
    # wiring from app/api/kai.py) and ``docker`` (self-hosted containers,
    # driven through the apps-runner sidecar) are the production-supported
    # values; a further variant would extend the gate in ``app/main.py``.
    # The ``e2b`` provider was removed in 0.89.0 — a stale ``provider: e2b``
    # boots with chat disabled and an actionable error log.
    provider: str = "kai-agent"
    # Where the embedded engine listens, for ``provider: kai-agent`` only.
    # The default is the compose service name the customer-instance module
    # materializes; the engine is loopback/compose-network-only by design,
    # so this is never a public URL.
    kai_agent_url: str = "http://kai-agent:3000"
    harness: str = "claude-code"
    concurrency_per_user: int = 3
    idle_ttl_seconds: int = 30 * 60
    per_tool_call_seconds: int = 90
    per_session_bq_scan_bytes: int = 20 * 1024**3
    # Two spend guardrails, both summed from ``chat_messages`` tokens (input +
    # output + cache writes; cache reads excluded — the
    # ``src.llm_pricing.budget_tokens`` definition): the daily cap is CHECKED
    # per sender (SR-10; the day's accrual is recorded against the session
    # owner, see ``ChatManager._record_daily_tokens``), the token budget below
    # is per CONVERSATION. ``0`` disables either one.
    daily_anthropic_spend_usd: float = 20.0
    max_session_seconds: int = 4 * 3600
    # CUMULATIVE tokens billed over a conversation's whole life, NOT the size of
    # its context window. Every LLM call of an agentic turn re-sends the
    # context, so one turn with a dozen tool calls bills several hundred
    # thousand tokens while the context the engine compacts stays far below
    # its limit — a value near a context window trips mid-conversation and
    # reads as "compaction does not work" (TCRD-291; the old 200k default did
    # exactly that once 0.95.0 started metering engine sessions). Sized as a
    # runaway-conversation guard: ten context windows' worth of re-sent
    # input. The cost control is ``daily_anthropic_spend_usd``.
    max_session_tokens: int = 2_000_000
    rate_messages_per_hour: int = 100
    tool_calls_per_turn_budget: int = 50
    # How long the runner's ApprovalGate waits for the user to answer an
    # approval_request before denying the suspended tool call.
    approval_timeout_seconds: int = 300
    # How long a question card (AskUserQuestion) waits for an answer. Its own
    # knob, six times the approval one, because the two waits are opposites:
    # an approval holds a tool call trying to CHANGE something, so a short
    # bound and a deny is the safe end of it, while a question holds a call
    # whose whole purpose is to wait for the person — and five minutes is how
    # long it takes to fetch a coffee. When it does fire the turn is STOPPED
    # (``runner.TurnStopSignal.request_stop``) — the model is never told to
    # guess the answer it just said it could not proceed without.
    question_timeout_seconds: int = 1800
    # Operator kill-switch. The gate is armed on every surface and whether a
    # request CAN be answered is decided per request from the attached sinks,
    # so this is not a routing knob — it is the escape hatch for a deployment
    # that would rather run unasked than have tool calls wait. False makes the
    # gate deny instantly with an actionable message.
    approvals_enabled: bool = True
    marketplace_sha_debounce_seconds: int = 5 * 60
    # --- Docker sandbox provider (``provider: docker``) ---------------------
    # Operator-built sandbox image (see
    # app/initial_workspace_default/docker-sandbox/). The apps-runner sidecar
    # additionally enforces CHAT_SANDBOX_IMAGE_PREFIX, so a tag outside the
    # allowlisted prefix is refused at create time.
    docker_image: str = "agnes-chat-sandbox:latest"
    # Per-template images for agent execution profiles (``sandbox_template``,
    # ``agents.execution.allowed_templates``): template name -> image. A
    # spawn naming a mapped template runs that image; anything else runs
    # ``docker_image``. Same CHAT_SANDBOX_IMAGE_PREFIX enforcement applies.
    docker_images: dict[str, str] = field(default_factory=dict)
    # Docker network the sandbox joins. Must be one the Agnes app is also
    # attached to, or AGNES_SERVER won't resolve from inside the container.
    docker_network: str = "agnes-apps"
    # Always-set resource bounds (a local sandbox contends with the gateway
    # host, unlike an offloaded remote sandbox).
    docker_mem_limit: str = "2g"
    docker_cpus: float = 1.0
    docker_pids_limit: int = 512
    # ``none`` (SECURE DEFAULT) — an ``internal`` bridge where the only
    # reachable origin is whatever else is attached to it, so the agent (which
    # runs with bypassPermissions over a read-write workspace) has no route to
    # exfiltrate data to an arbitrary external host (llm-agency-open-egress-5).
    # In-sandbox package installs stop working in this mode.
    # ``open`` — normal bridge, internet reachable (parity with in-sandbox
    # tools that fetch packages). This is unrestricted egress and must be an
    # explicit operator opt-in (``chat.docker_egress_mode: open``).
    # ``allowlist`` — the internal bridge of ``none`` PLUS an egress-proxy
    # sidecar (services/egress_proxy) dual-homed onto it: sandboxes get
    # HTTP(S)_PROXY pointed at the proxy, which enforces
    # ``docker_egress_allow_hosts`` with a post-resolution IP re-check
    # (DNS-rebinding/metadata protection). Ignoring the proxy is not a
    # bypass — the internal network has no other route out.
    docker_egress_mode: str = "none"
    # Hostnames sandboxes may reach in ``allowlist`` mode (exact or
    # ``*.suffix`` wildcards). Cloud metadata endpoints stay blocked even
    # if listed. Empty = deny everything except the direct internal-network
    # peers (Agnes server / broker relay via NO_PROXY).
    docker_egress_allow_hosts: list[str] = field(default_factory=list)
    # Where sandboxes find the egress proxy in ``allowlist`` mode — must be
    # resolvable on the internal network (the compose service name).
    docker_egress_proxy_url: str = "http://agnes-egress-proxy:3128"
    # Host-wide ceiling on live sandboxes, checked at spawn on top of
    # ``concurrency_per_user``.
    docker_max_total_sandboxes: int = 10
    kai_max_total_sandboxes: int = 20
    kai_stop_paused_after_s: int = 3600
    sidecar_max_parts: int = 40
    sidecar_continuation_streak_cap: int = 40
    sidecar_progress_ttl_hours: int = 24
    replay_stream_ttl_hours: int = 24
    # Lifecycle when the last sink detaches: "pause" (snapshot, resumable)
    # or "kill" (legacy cost-minimizing behavior).
    on_detach: str = "pause"
    detach_linger_seconds: int = 60
    # Grace window (Tier 1, restart-invariant reuse — see
    # docs/brainstorms/2026-07-23-chat-e2b-architecture-comparison.md §5) a
    # detached-but-still-live sandbox is kept warm before ``_linger_then_pause``
    # actually pauses it: a follow-up message inside this window reuses the
    # already-live sandbox instead of paying a fresh cold spawn. This is the
    # canonical knob ``ChatManager`` reads for that sleep; ``detach_linger_seconds``
    # is kept as a back-compat alias — ``load_chat_config`` defaults
    # ``idle_grace_seconds`` to whatever ``detach_linger_seconds`` resolves to
    # when the operator's instance.yaml doesn't set ``idle_grace_seconds``
    # explicitly, so existing configs need no changes.
    idle_grace_seconds: int = 60
    paused_ttl_seconds: int = 7 * 24 * 3600
    # When true, the caller's RBAC-filtered marketplace skills are delivered
    # into the agent's project scope, so a stack skill is actually invokable
    # (`/<skill-name>`) in chat. One mechanism — the server materializes the
    # skill directories; two placements, since the providers differ in what
    # Agnes owns (`app.chat.skills_catalog.marketplace_delivery` is the gate):
    #   - docker: written into the per-user chat workspace the sandbox
    #     bind-mounts (`app/chat/workdir.py`).
    #   - kai-agent: overlaid into the workspace tarball the engine
    #     materializes into its own project scope (`app/api/kai.py`).
    # ON by default since 0.87.1: with it off the composer's slash menu
    # advertised marketplace skills the agent had never been given, so
    # `/<skill>` came back "Unknown command" (#1552). Turning it off (the
    # `chat_bootstrap_marketplace` switch) makes the menu stop offering
    # marketplace skills rather than lie about them. Independent of the
    # always-on plugin.json sanitization in the marketplace packager.
    bootstrap_marketplace: bool = True
    # How the chat broker authenticates to Anthropic. ``api_key`` (default) uses
    # the static ``ANTHROPIC_API_KEY``. ``workload_identity`` mints a short-lived
    # token from the workload's own OIDC identity via Anthropic Workload Identity
    # Federation (``app/auth/wif.py``) — no long-lived key anywhere. Opt-in; the
    # federation env (ANTHROPIC_FEDERATION_RULE_ID / ORGANIZATION_ID /
    # SERVICE_ACCOUNT_ID / IDENTITY_TOKEN[_FILE]) must be configured for it. Any
    # value other than ``workload_identity`` falls back to ``api_key``.
    llm_auth: str = "api_key"
    # Which LLM platform the chat broker forwards to. ``anthropic`` (default)
    # is the first-party API; ``vertex`` runs Claude through Google Vertex AI —
    # the sandbox CLI switches to its native Vertex mode (gateway pattern:
    # CLAUDE_CODE_USE_VERTEX=1 + skip-auth, still egressing through the relay
    # → broker), and the broker signs upstream requests with Google ADC.
    # An unknown value is deliberately NOT mapped back to ``anthropic`` here —
    # the boot gate in app/main.py refuses it (a silent fallback would switch
    # which credential spends money).
    llm_provider: str = "anthropic"
    # Vertex-only settings (required when llm_provider == "vertex"): the GCP
    # project that hosts the Claude models, and the Vertex region ("global",
    # "us-east5", "europe-west1", ...). The broker pins these server-side —
    # a sandbox can never point spend at another project/region.
    vertex_project_id: str = ""
    vertex_region: str = ""
    follows_main: bool = False
    main_kind: str = ""
    # Agent-as-API broker policy (Task 8, agent-profiles V1a): models a
    # brokered chat-completion request may use besides the calling agent's
    # own pinned model — e.g. a cheap utility model every agent is allowed
    # to fall back to regardless of its persona's primary model. An agent
    # with no pinned model has NO model policy at all (every model is
    # allowed; utility_models is irrelevant for it). Empty by default (no
    # extra models allowed). Enforced in
    # ``app/api/broker_agent_policy.py::check_model``.
    agent_api_utility_models: list[str] = field(default_factory=list)
    # TTL (seconds) for the cached agent-monthly-token-total the broker
    # checks on every brokered call before enforcing ``token_budget_monthly``
    # (``app/api/broker_agent_policy.py::cached_month_total``). Trades
    # budget-enforcement freshness for avoiding a ledger table read on every
    # LLM call.
    agent_api_budget_cache_ttl_s: int = 60
    # Per-session artifact harvest caps (V1b Task 5,
    # ``app.chat.artifact_harvest``): ``agent_api_artifact_max_bytes`` is a
    # CUMULATIVE cap on the total bytes harvested for a session across all
    # its files (not a per-file limit) — a file is skipped (logged, scan
    # continues) once harvesting it would push the running total over the
    # cap. The scan stops entirely after ``agent_api_artifact_max_files``
    # files harvested. Both are best-effort guardrails against a run that
    # fills the outputs dir with an unbounded number/size of files, not a
    # retention policy — retention (GC of already-harvested rows/blobs) is
    # a later task.
    agent_api_artifact_max_bytes: int = 25 * 1024 * 1024
    agent_api_artifact_max_files: int = 20
    # Outbound webhook delivery (V1b Task 6, `app.chat.webhook_delivery`):
    # consecutive delivery failures after which a webhook is auto-disabled
    # (`agent_webhooks_repo().disable`) rather than retried forever against
    # a permanently-broken (or no-longer-owned) endpoint.
    agent_api_webhook_max_failures: int = 5
    # Agent memory notebook write endpoint (V1c Task 4, `app.api.agent_memory`):
    # per-write content size cap, rolling hourly write-rate cap (both
    # regardless of `memory_write_mode`), and a total-pending backlog cap
    # (C3) — independent of the hourly rate — that a `propose`-mode agent
    # writing steadily just under the rate limit would otherwise blow past
    # forever, since nothing else shrinks the pending set except the
    # owner's own review/approve action.
    agent_memory_max_chars: int = 2000
    agent_memory_writes_per_hour: int = 20
    agent_memory_max_pending: int = 100
    # Age threshold (days) past which a `pending` memory row is considered
    # stale for a future reaper job. INERT — nothing reads this field today
    # (NOT YET enforced anywhere); see `app.api.agent_memory.remember`'s
    # docstring for why reaping is deferred rather than wired into
    # `count_pending` today. Landed now so that reaper has a config knob to
    # read once it exists — an operator setting this expecting it to bound
    # the pending cap will be silently misled until the reaper lands.
    agent_memory_pending_ttl_days: int = 30
    slack: SlackConfig = field(default_factory=SlackConfig)


def _parse_slack_config(raw_chat: dict) -> SlackConfig:
    _s = raw_chat.get("slack")
    raw_slack = _s if isinstance(_s, dict) else {}
    raw_value = raw_slack.get("transport", "http")
    transport = str(raw_value).strip().lower() if raw_value is not None else ""
    if transport not in ("http", "socket"):
        logger.warning(
            "unknown slack transport %r in chat.slack.transport — falling back to 'http'",
            transport,
        )
        transport = "http"
    return SlackConfig(transport=transport)


def _raw_str(raw: dict, key: str, default: str) -> str:
    """``raw[key]`` as a string, treating an absent, blank, or null value as
    ``default``.

    A key written with nothing after it (``docker_egress_mode:``) parses to
    YAML null; the naive ``str(raw.get(key, default))`` then yields ``"None"``
    — or, lowercased, the *valid-looking* mode ``"none"``, silently cutting
    the sandbox off from the internet (the same trap #1148 fixed for the
    egress proxy's mode; it also bit ``provider``/``harness`` here, where a
    blank key turned into the literal provider ``"None"`` and failed the boot
    gate instead of meaning "use the default").
    """
    value = raw.get(key, default)
    text = str(value).strip() if value is not None else ""
    return text or default


def _raw_number(raw: dict, key: str, default, cast):
    """Numeric sibling of :func:`_raw_str`: absent, blank, or null →
    ``default``; a value that doesn't parse warns and falls back instead of
    aborting the whole chat config load (``int(None)``/``float(None)`` used
    to raise out of ``load_chat_config``, turning one blank key into chat
    being disabled at boot)."""
    value = raw.get(key, default)
    if value is None or (isinstance(value, str) and not value.strip()):
        return cast(default)
    try:
        return cast(value)
    except (TypeError, ValueError):
        logger.warning("invalid chat.%s %r — falling back to %r", key, value, default)
        return cast(default)


def _raw_int(raw: dict, key: str, default: int) -> int:
    return _raw_number(raw, key, default, int)


def _raw_float(raw: dict, key: str, default: float) -> float:
    return _raw_number(raw, key, default, float)


def _parse_docker_images(raw: dict) -> dict[str, str]:
    """``chat.docker_images`` as ``{template: image}``. A non-mapping is
    ignored with a warning; empty values are dropped (an empty image would
    only fail later, at spawn, inside somebody's chat)."""
    value = raw.get("docker_images")
    if value is None:
        return {}
    if not isinstance(value, dict):
        logger.warning("chat.docker_images must be a mapping of template name -> image; ignoring it")
        return {}
    out: dict[str, str] = {}
    for key, image in value.items():
        image_s = str(image or "").strip()
        if image_s:
            out[str(key)] = image_s
    return out


def _parse_docker_egress_mode(raw: dict) -> str:
    """``none`` (secure default) | ``open`` | ``allowlist``; anything else warns
    and falls back to the SECURE ``none`` — a misconfigured value must fail
    closed, never grant a sandbox unrestricted internet egress
    (llm-agency-open-egress-5). ``open`` is unrestricted egress and is only ever
    reached by an explicit, correctly-spelled operator opt-in."""
    mode = _raw_str(raw, "docker_egress_mode", "none").lower()
    if mode not in ("open", "none", "allowlist"):
        logger.warning("unknown chat.docker_egress_mode %r — falling back to secure 'none'", mode)
        mode = "none"
    return mode


def _parse_on_detach(raw: dict) -> str:
    on_detach = _raw_str(raw, "on_detach", "").lower()
    if on_detach not in ("pause", "kill"):
        if on_detach:
            logger.warning("unknown chat.on_detach %r — falling back to 'pause'", on_detach)
        if raw.get("e2b_kill_on_ws_disconnect") is not None:
            # Removed alias (0.89.0, with the e2b provider): it used to imply
            # ``on_detach: kill``. Warn-and-ignore — the stale key now gets
            # the ``pause`` default.
            logger.warning("chat.e2b_kill_on_ws_disconnect is removed; use chat.on_detach: kill")
        on_detach = "pause"
    return on_detach


def _resolve_chat_approvals(raw: dict) -> bool:
    """``chat.approvals_enabled`` resolution, mirroring
    :func:`_resolve_chat_enabled`: ``AGNES_CHAT_APPROVALS_ENABLED`` env > the
    ``approvals_enabled`` key in the parsed ``chat:`` block > ``True``.

    Reading only the YAML would have made the env var the registry and
    ``docs/feature-flags.md`` advertise do nothing, and — worse — left
    ``/admin/server-config`` reporting a value the running system does not
    honour, because the admin panel resolves flags through ``feature_enabled``
    (env first) while the gate reads this config (Devin Review on #1157).
    """
    env = os.environ.get("AGNES_CHAT_APPROVALS_ENABLED")
    if env is not None:
        return coerce_flag_value(env, default=True)
    return coerce_flag_value(raw.get("approvals_enabled"), default=True)


def concurrency_cap(config: ChatConfig) -> int:
    """How many live chat sessions ONE user may hold — resolved NOW, not at boot.

    ``ChatConfig`` is built once per process (``app/main.py`` calls
    :func:`load_chat_config` on the writable server-config overlay), which is
    why every other ``chat.*`` limit needs a restart before a save applies.
    This one is the limit an operator reaches for reactively — somebody is
    being refused a conversation right this minute — and restarting the app to
    raise it kills every conversation currently running. So the enforcement
    sites resolve it per session-create instead:

    1. ``chat.concurrency_per_user`` in the MERGED instance config
       (``config/instance.yaml`` base + the ``/admin/server-config`` overlay).
       ``load_instance_config`` re-checks the overlay's fingerprint on every
       call, so an admin save applies on the next create in every process —
       the gateway included, without bouncing it.
    2. ``config.concurrency_per_user`` — what THIS process booted with.

    The boot value stays the fallback rather than being replaced by the
    dataclass default: an instance (or a test) that hands a ChatConfig in
    directly keeps exactly the cap it asked for, and step 1 can only ever
    override it with a value an operator actually wrote.

    A boolean is refused outright (``chat.concurrency_per_user: true`` is a
    typo, not a cap of 1) and so is a value that is absent, blank, unparseable
    or below 1; each falls through to the next source instead of being
    honoured — a cap of 0 would refuse every conversation on the instance with
    a 429 that reads like a quota bug, and turning chat off is what
    ``chat.enabled`` is for.

    That verdict applies to the boot fallback too. An instance whose overlay
    already held ``concurrency_per_user: 0`` booted a ``ChatConfig`` carrying
    that zero, so rejecting the merged value and then returning the boot one
    handed back the same zero and refused every conversation anyway — with a
    log line claiming it had been ignored (Devin review on this PR). A cap
    below 1 is therefore never in force from ANY source: the last resort is
    :data:`DEFAULT_CONCURRENCY_PER_USER`.

    This is deliberately more forgiving than ``POST /api/admin/server-config``,
    which refuses anything that is not an ``int`` (Devin review on this PR
    asked for one contract): the panel validates a typed field a person just
    filled in, where refusing is the helpful answer, while this reads a
    hand-written YAML file where ``"5"`` means five and the alternative to
    coercing is an instance quietly enforcing a number nobody wrote. The two
    agree on every value either one accepts.
    """
    # What we fall back to — never a cap that refuses everyone, whatever this
    # process booted with (see the docstring).
    fallback = config.concurrency_per_user if config.concurrency_per_user >= 1 else DEFAULT_CONCURRENCY_PER_USER
    if fallback != config.concurrency_per_user:
        logger.warning(
            "this process booted with chat.concurrency_per_user=%d, which refuses every conversation — "
            "using %d instead (set chat.enabled: false to turn chat off)",
            config.concurrency_per_user,
            fallback,
        )
    try:
        raw = get_value("chat", "concurrency_per_user", default=None)
    except Exception:
        # This runs on the session-create path: a config read that fails must
        # cost the operator's newest setting, never the conversation.
        logger.warning(
            "could not read chat.concurrency_per_user — keeping the cap this process booted with (%d)",
            fallback,
            exc_info=True,
        )
        return fallback
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return fallback
    if isinstance(raw, bool):
        # int(True) is 1 — a cap that refuses everyone a second conversation,
        # from what is plainly a typo.
        logger.warning(
            "chat.concurrency_per_user is a boolean (%r), not a count — keeping %d",
            raw,
            fallback,
        )
        return fallback
    try:
        cap = int(raw)
    except (TypeError, ValueError):
        logger.warning(
            "invalid chat.concurrency_per_user %r — keeping the cap this process booted with (%d)",
            raw,
            fallback,
        )
        return fallback
    if cap < 1:
        logger.warning(
            "chat.concurrency_per_user=%d would refuse every conversation — keeping %d "
            "(set chat.enabled: false to turn chat off)",
            cap,
            fallback,
        )
        return fallback
    return cap


def concurrency_cap_for(config: ChatConfig, user_email: str) -> int:
    cap = concurrency_cap(config)
    if not is_check_runner(user_email):
        return cap
    memory = get_memory_config() or {}
    return max(cap, int(memory.get("check_parallel_attempts") or 0))


def daily_spend_cap_for(config: ChatConfig, user_email: str) -> float:
    return 0.0 if is_check_runner(user_email) else float(config.daily_anthropic_spend_usd)


def _effective_chat_int(config_value: int, key: str, floor: int = 1) -> int:
    fallback = max(config_value, floor)
    try:
        raw = get_value("chat", key, default=None)
    except Exception:
        logger.warning(
            "could not read chat.%s — keeping the value this process booted with (%d)", key, fallback, exc_info=True
        )
        return fallback
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return fallback
    if isinstance(raw, bool):
        logger.warning("chat.%s is a boolean (%r), not a count — keeping %d", key, raw, fallback)
        return fallback
    try:
        value = int(raw)
    except (TypeError, ValueError):
        logger.warning("invalid chat.%s %r — keeping %d", key, raw, fallback)
        return fallback
    if value < floor:
        logger.warning("chat.%s=%d is below the minimum of %d — keeping %d", key, value, floor, fallback)
        return fallback
    return value


def sidecar_max_parts(config: ChatConfig) -> int:
    return _effective_chat_int(config.sidecar_max_parts, "sidecar_max_parts")


def sidecar_continuation_streak_cap(config: ChatConfig) -> int:
    return _effective_chat_int(config.sidecar_continuation_streak_cap, "sidecar_continuation_streak_cap")


def sidecar_progress_ttl_hours(config: ChatConfig) -> int:
    return _effective_chat_int(config.sidecar_progress_ttl_hours, "sidecar_progress_ttl_hours")


def replay_stream_ttl_seconds() -> int:
    return 3600 * _effective_chat_int(ChatConfig.replay_stream_ttl_hours, "replay_stream_ttl_hours")


def _resolve_chat_enabled(raw: dict) -> bool:
    """``chat.enabled`` resolution: ``AGNES_CHAT_ENABLED`` env (new, additive
    — #1022 feature-flag canonicalization) > the ``enabled`` key in the
    parsed ``chat:`` block > ``False``.

    Kept local rather than calling ``app.instance_config.feature_enabled``
    directly: this function's yaml source is whichever ``instance_yaml``
    path the caller passed to :func:`load_chat_config` (e.g. an isolated
    ``tmp_path`` fixture in tests), not the process-global
    ``load_instance_config()`` merge ``feature_enabled`` reads from — so
    only the truthy-parsing convention
    (:func:`app.instance_config.coerce_flag_value`) is shared here, not the
    value source. See ``docs/feature-flags.md``.
    """
    env = os.environ.get("AGNES_CHAT_ENABLED")
    if env is not None:
        return coerce_flag_value(env, default=False)
    return coerce_flag_value(raw.get("enabled"), default=False)


def _resolve_chat_bootstrap_marketplace(raw: dict) -> bool:
    """``chat.bootstrap_marketplace`` resolution:
    ``AGNES_CHAT_BOOTSTRAP_MARKETPLACE`` env > the ``bootstrap_marketplace``
    key in the parsed ``chat:`` block > ``True``.

    Same precedence convention as :func:`_resolve_chat_enabled` — and the same
    reason for the env layer: infrastructure pins the flag durably (a fresh
    data disk boots with no ``instance.yaml``), and ``/admin/server-config``
    must report the value the running system actually honours rather than the
    YAML's.
    """
    env = os.environ.get("AGNES_CHAT_BOOTSTRAP_MARKETPLACE")
    if env is not None:
        return coerce_flag_value(env, default=True)
    return coerce_flag_value(raw.get("bootstrap_marketplace"), default=True)


def _resolve_chat_provider(raw: dict) -> str:
    """``chat.provider`` resolution: ``AGNES_CHAT_PROVIDER`` env > the
    ``provider`` key in the parsed ``chat:`` block > ``"kai-agent"``.

    The env override exists so INFRASTRUCTURE can pin the provider durably:
    the deployment env rides code-reviewed Terraform (the ``customer-instance``
    module's per-VM ``chat_provider`` field writes it into the app env), while
    ``instance.yaml`` is a hand-edited overlay on the data disk that a fresh
    machine starts without. Same precedence convention as
    ``_resolve_chat_enabled`` above; a blank env value means unset (a key
    written with nothing after it must not override the yaml, mirroring
    ``_raw_str``'s treatment of blank yaml values).
    """
    env = (os.environ.get("AGNES_CHAT_PROVIDER") or "").strip()
    if env:
        return env
    return _raw_str(raw, "provider", "kai-agent")


def _resolve_kai_agent_url(raw: dict) -> str:
    """``chat.kai_agent_url`` resolution: ``AGNES_CHAT_KAI_AGENT_URL`` env >
    the ``kai_agent_url`` key > ``"http://kai-agent:3000"``.

    Same precedence convention and same motivation as
    :func:`_resolve_chat_provider` — the provider it configures is pinned from
    the deployment env, so its endpoint has to be pinnable the same way or the
    pair can only ever be half-configured from infrastructure. It also makes
    the provider reachable from a laptop: the default names a compose service,
    which does not resolve outside the compose network, and the local-dev flow
    deliberately runs without an ``instance.yaml`` (see
    ``docs/kai-agent-local-dev.md``).
    """
    env = (os.environ.get("AGNES_CHAT_KAI_AGENT_URL") or "").strip()
    if env:
        return env
    return _raw_str(raw, "kai_agent_url", "http://kai-agent:3000")


def _main_ai_section(data: dict) -> dict:
    from app.instance_config import _deep_merge, load_instance_config

    try:
        merged = load_instance_config().get("ai")
    except Exception:
        logger.warning("could not read the ai section that chat.llm.provider: main follows", exc_info=True)
        merged = None
    base = merged if isinstance(merged, dict) else {}
    own = data.get("ai")
    return _deep_merge(base, own) if isinstance(own, dict) else base


def _llm_route(data: dict, raw: dict):
    from app.chat.llm_main import PROVIDER, chat_llm_route

    value = raw.get("llm")
    llm: dict = value if isinstance(value, dict) else {}
    following = _raw_str(llm, "provider", "anthropic").lower() == PROVIDER
    return chat_llm_route(llm, _main_ai_section(data) if following else {})


def load_chat_config(instance_yaml: Path) -> ChatConfig:
    if not instance_yaml.exists():
        return ChatConfig(
            enabled=_resolve_chat_enabled({}),
            # A fresh machine (no instance.yaml yet) must still honour an
            # infra-pinned provider — without this the first boot ran the
            # default provider regardless of the deployment env.
            provider=_resolve_chat_provider({}),
            kai_agent_url=_resolve_kai_agent_url({}),
            approvals_enabled=_resolve_chat_approvals({}),
            # Same reason as ``provider``: an infra-pinned flag must survive a
            # machine that has not written its ``instance.yaml`` overlay yet.
            bootstrap_marketplace=_resolve_chat_bootstrap_marketplace({}),
        )
    data = yaml.safe_load(instance_yaml.read_text()) or {}
    raw = data.get("chat", {}) or {}
    route = _llm_route(data, raw)
    detach_linger_seconds = _raw_int(raw, "detach_linger_seconds", 60)
    max_session_tokens = _raw_int(raw, "max_session_tokens", 2_000_000)
    if 0 < max_session_tokens <= LOW_SESSION_TOKEN_BUDGET:
        # An explicit value copied from the pre-0.96 example (200000). The knob
        # counts tokens billed across a conversation's whole life, so a value
        # the size of one context window refuses a busy conversation a few
        # turns in — and the default change cannot reach a key that is set.
        logger.warning(
            "chat.max_session_tokens=%d is at or below one model context window; it is a budget of tokens "
            "billed across a conversation's whole life (every tool call re-bills the context), so long "
            "conversations will be refused after a few turns. Raise it (default %d) or set 0 to disable.",
            max_session_tokens,
            2_000_000,
        )
    return ChatConfig(
        enabled=_resolve_chat_enabled(raw),
        provider=_resolve_chat_provider(raw),
        kai_agent_url=_resolve_kai_agent_url(raw),
        harness=_raw_str(raw, "harness", "claude-code"),
        concurrency_per_user=_raw_int(raw, "concurrency_per_user", DEFAULT_CONCURRENCY_PER_USER),
        idle_ttl_seconds=_raw_int(raw, "idle_ttl_seconds", 30 * 60),
        per_tool_call_seconds=_raw_int(raw, "per_tool_call_seconds", 90),
        per_session_bq_scan_bytes=_raw_int(raw, "per_session_bq_scan_bytes", 20 * 1024**3),
        daily_anthropic_spend_usd=_raw_float(raw, "daily_anthropic_spend_usd", 20.0),
        max_session_seconds=_raw_int(raw, "max_session_seconds", 4 * 3600),
        max_session_tokens=max_session_tokens,
        rate_messages_per_hour=_raw_int(raw, "rate_messages_per_hour", 100),
        tool_calls_per_turn_budget=_raw_int(raw, "tool_calls_per_turn_budget", 50),
        approval_timeout_seconds=_raw_int(raw, "approval_timeout_seconds", 300),
        question_timeout_seconds=_raw_int(raw, "question_timeout_seconds", 1800),
        approvals_enabled=_resolve_chat_approvals(raw),
        marketplace_sha_debounce_seconds=_raw_int(raw, "marketplace_sha_debounce_seconds", 5 * 60),
        docker_image=str(raw.get("docker_image") or "agnes-chat-sandbox:latest"),
        docker_images=_parse_docker_images(raw),
        docker_network=str(raw.get("docker_network") or "agnes-apps"),
        docker_mem_limit=str(raw.get("docker_mem_limit") or "2g"),
        docker_cpus=_raw_float(raw, "docker_cpus", 1.0),
        docker_pids_limit=_raw_int(raw, "docker_pids_limit", 512),
        docker_egress_mode=_parse_docker_egress_mode(raw),
        docker_egress_allow_hosts=[str(h) for h in (raw.get("docker_egress_allow_hosts") or [])],
        docker_egress_proxy_url=_raw_str(raw, "docker_egress_proxy_url", "http://agnes-egress-proxy:3128"),
        docker_max_total_sandboxes=_raw_int(raw, "docker_max_total_sandboxes", 10),
        kai_max_total_sandboxes=_raw_int(raw, "kai_max_total_sandboxes", 20),
        kai_stop_paused_after_s=_raw_int(raw, "kai_stop_paused_after_s", 3600),
        sidecar_max_parts=_raw_int(raw, "sidecar_max_parts", 40),
        sidecar_continuation_streak_cap=_raw_int(raw, "sidecar_continuation_streak_cap", 40),
        sidecar_progress_ttl_hours=_raw_int(raw, "sidecar_progress_ttl_hours", 24),
        replay_stream_ttl_hours=_raw_int(raw, "replay_stream_ttl_hours", 24),
        on_detach=_parse_on_detach(raw),
        detach_linger_seconds=detach_linger_seconds,
        # Falls back to detach_linger_seconds's own resolved value when the
        # operator's instance.yaml doesn't set idle_grace_seconds explicitly
        # — see ChatConfig.idle_grace_seconds's docstring.
        idle_grace_seconds=_raw_int(raw, "idle_grace_seconds", detach_linger_seconds),
        paused_ttl_seconds=_raw_int(raw, "paused_ttl_seconds", 7 * 24 * 3600),
        bootstrap_marketplace=_resolve_chat_bootstrap_marketplace(raw),
        llm_auth=_raw_str(raw.get("llm") or {}, "auth", "api_key").lower(),
        llm_provider=route.provider,
        vertex_project_id=route.vertex_project_id,
        vertex_region=route.vertex_region,
        follows_main=route.follows_main,
        main_kind=route.main_kind,
        agent_api_utility_models=list(raw.get("agent_api_utility_models") or []),
        agent_api_budget_cache_ttl_s=_raw_int(raw, "agent_api_budget_cache_ttl_s", 60),
        agent_api_artifact_max_bytes=_raw_int(raw, "agent_api_artifact_max_bytes", 25 * 1024 * 1024),
        agent_api_artifact_max_files=_raw_int(raw, "agent_api_artifact_max_files", 20),
        agent_api_webhook_max_failures=_raw_int(raw, "agent_api_webhook_max_failures", 5),
        agent_memory_max_chars=_raw_int(raw, "agent_memory_max_chars", 2000),
        agent_memory_writes_per_hour=_raw_int(raw, "agent_memory_writes_per_hour", 20),
        agent_memory_max_pending=_raw_int(raw, "agent_memory_max_pending", 100),
        # Inert (see the field's own comment above) — parsed and stored for
        # forward-compat with the not-yet-built reaper, not read anywhere yet.
        agent_memory_pending_ttl_days=_raw_int(raw, "agent_memory_pending_ttl_days", 30),
        slack=_parse_slack_config(raw),
    )


#: What `docker-compose.yml` pins for the egress-proxy sidecar. Allowlist
#: mode only works when the app's config agrees with these.
_COMPOSE_EGRESS_NETWORK = "agnes-apps"
_COMPOSE_EGRESS_PROXY_URL = "http://agnes-egress-proxy:3128"


def _chat_section(path: Path) -> dict | None:
    try:
        data = yaml.safe_load(path.read_text()) if path.is_file() else None
    except (OSError, ValueError, yaml.YAMLError):
        return None
    chat = data.get("chat") if isinstance(data, dict) else None
    return chat if isinstance(chat, dict) else None


def docker_chat_config_warning(cfg: ChatConfig, instance_yaml: Path) -> str | None:
    if not cfg.enabled or cfg.provider != "docker" or _chat_section(instance_yaml) is not None:
        return None
    from config.loader import CONFIG_DIR

    message = (
        f"chat.provider=docker but {instance_yaml} has no chat section: the chat runtime reads chat.* "
        f"only from that file, so every chat.docker_* setting is its built-in default "
        f"(docker_network={cfg.docker_network!r}, docker_image={cfg.docker_image!r})."
    )
    static_yaml = next(
        (path for path in (CONFIG_DIR / "instance.yaml", Path("./config/instance.yaml")) if path.is_file()), None
    )
    if static_yaml is not None and _chat_section(static_yaml) is not None:
        message += f" The chat section in {static_yaml} is not read by the chat runtime; move it to {instance_yaml}."
    return message


def sandbox_can_reach_directly(host: str) -> bool:
    """Is ``host`` reachable from a sandbox WITHOUT going through the proxy?

    The single definition behind two decisions that must agree: which host
    `_egress_env` puts in NO_PROXY, and which rails URL the boot check warns
    about. They were written separately and immediately drifted — a "dotless
    name" shortcut silently excluded `host.docker.internal`, the very address
    `app/main.py` recommends for bare-host deployments (Devin Review on #1148).

    Directly reachable means: a compose service / container name (dotless),
    the Docker host alias, or a private/loopback IP literal. Everything else
    is a public address the internal no-route-out bridge cannot reach at all,
    so it must go through the proxy — where an operator can allowlist it.
    """
    h = (host or "").strip().lower().strip("[]")
    if not h:
        return False
    if h in ("localhost", "host.docker.internal") or h.endswith(".docker.internal"):
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return "." not in h  # bare service/container name
    return ip.is_private or ip.is_loopback or ip.is_link_local


def resolved_host_scope(host: str, *, timeout: float = 2.0) -> str:
    """``"private"`` / ``"public"`` / ``"unknown"`` — what DNS says about ``host``.

    The companion to :func:`sandbox_can_reach_directly`, for the one caller
    that needs POSITIVE evidence rather than a conservative guess. That
    function is deliberately lexical (a dotless name, the Docker host alias,
    a private IP literal) and deliberately errs toward "not reachable" —
    correct where being wrong is fail-safe, i.e. deciding what goes in a
    sandbox's ``NO_PROXY``. It is the wrong basis for a boot REFUSAL: Docker's
    embedded DNS resolves network aliases, and an alias may contain dots, so
    an operator who attaches Agnes to the sandbox network as ``agnes.internal``
    has a working topology that the lexical rule reads as public (Devin Review
    on #2418).

    Resolution is the real answer, and the private/public split is a good
    proxy for the question: Docker's embedded DNS answers a container name or
    alias with that container's address on the bridge, always private, while
    a deployment's public hostname answers with a public address.

    Never raises and never blocks the boot for long: a lookup that fails, is
    hijacked into something unparseable, or outruns ``timeout`` is
    ``"unknown"`` — which callers must treat as "cannot tell", never as
    grounds to refuse.
    """
    import socket
    import threading

    host = (host or "").strip().strip("[]")
    if not host:
        return "unknown"

    # getaddrinfo takes no timeout of its own and a black-holing resolver can
    # sit for tens of seconds, so it runs off-thread behind a deadline rather
    # than stalling the lifespan (the sibling sidecar probe caps itself the
    # same way, for the same reason).
    #
    # A bare DAEMON thread, not a ThreadPoolExecutor: neither can interrupt a
    # running getaddrinfo, but an executor's workers are joined by
    # `concurrent.futures.thread._python_exit` at interpreter shutdown — so a
    # query that is accepted and never answered would let the boot continue
    # and then hold the process open past its stop grace period on the next
    # rolling deploy, turning a bounded boot check into an unbounded shutdown
    # one. A daemon thread is abandoned at exit, which is what "we stopped
    # waiting" has to mean here (Devin Review on #2548).
    box: list = []

    def _lookup() -> None:
        try:
            box.append(socket.getaddrinfo(host, None, 0, socket.SOCK_STREAM))
        except Exception:  # noqa: BLE001 — any failure means "cannot tell"
            box.append(None)

    worker = threading.Thread(target=_lookup, name="agnes-rails-dns", daemon=True)
    try:
        # `start()` raises RuntimeError when the process cannot make another
        # thread. The lookup body catches its own failures, but this one is
        # outside it — and an exception here would leave the boot gate to
        # propagate it and abort startup over a DNS convenience, which is the
        # opposite of what a probe documented as "never raises" is for
        # (Devin Review on #2548).
        worker.start()
        worker.join(timeout)
    except Exception:  # noqa: BLE001 — any failure means "cannot tell"
        return "unknown"
    infos = box[0] if box else None
    if not infos:
        return "unknown"
    scopes = set()
    for info in infos:
        try:
            ip = ipaddress.ip_address(str(info[4][0]).split("%")[0])
        except (ValueError, IndexError):
            continue
        scopes.add("private" if (ip.is_private or ip.is_loopback or ip.is_link_local) else "public")
    if not scopes:
        return "unknown"
    # Mixed answers resolve toward "private": this feeds a refusal, so the
    # tie-break belongs on the side that keeps a working instance running.
    return "private" if "private" in scopes else "public"


def foundation_mcp_enabled() -> bool:
    from app.instance_config import feature_enabled

    return feature_enabled("chat", "foundation_mcp_enabled", default=True)


def sandbox_rails_url(provider: str = "") -> str:
    """URL a chat sandbox uses to reach Agnes, resolved for ``provider``.

    Two sandbox topologies want opposite answers, and resolving them with one
    order is what made ``chat.provider: docker`` unusable on any instance that
    has a domain (#2418):

    * ``docker`` — the sandbox is a container on this host, and under the
      ``none``/``allowlist`` egress modes its only network is an
      ``internal: true`` bridge with no route off the host and no external
      DNS. It can reach the app over compose DNS (``http://app:8000``) and
      nothing else, so a **container-reachable** address wins:
      ``AGNES_INTERNAL_URL`` → ``SERVER_URL`` → loopback.
    * everything else (the embedded ``kai-agent`` engine's sandbox) — a remote
      microVM that egresses from the public internet and cannot resolve a
      compose service name at all, so the **public** origin wins:
      ``SERVER_URL`` → ``AGNES_INTERNAL_URL`` → loopback.

    ``AGNES_INTERNAL_URL`` is read by nothing outside this chain (the
    identically named constant in ``src/data_apps/spec.py`` is a module
    constant, not this variable), which is what makes it safe to let it win
    here: it exists for no purpose other than naming the sandbox rails, so an
    operator who sets it has already said which address the sandbox should
    use. The public origin keeps coming from ``SERVER_URL`` /
    ``server.public_url`` through ``public_base_url()``, untouched.

    Empty string is "unset", not a value: a ``.env`` carrying ``SERVER_URL=``
    must fall through rather than produce an empty rails URL.
    """
    return _resolve_rails(provider)[0]


def rails_source_env_var(provider: str = "") -> str:
    """Which environment variable :func:`sandbox_rails_url` actually read.

    Empty when neither is set (the loopback fallback), which is what the boot
    gate keys its "set one of these" refusal on.

    Diagnostics must name the variable that WON, not the one the operator
    happens to have set — telling someone to fix a value that is being ignored
    is how the previous version of this warning confirmed a fix that had no
    effect (Devin Review on #1148). Resolved from the same fork as the URL
    itself so the two cannot disagree about which one won.
    """
    return _resolve_rails(provider)[1]


def _resolve_rails(provider: str) -> tuple[str, str]:
    """``(url, source env var)`` — the single fork both public helpers read."""
    candidates = ("AGNES_INTERNAL_URL", "SERVER_URL") if provider == "docker" else ("SERVER_URL", "AGNES_INTERNAL_URL")
    for name in candidates:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value.rstrip("/"), name
    return "http://127.0.0.1:8000", ""


def egress_compose_mismatches(cfg: ChatConfig) -> list[str]:
    """Ways an allowlist-mode instance's config can disagree with compose.

    Allowlist mode is split across two owners: the app decides which
    sandboxes exist, while `docker-compose.yml` owns the proxy sidecar —
    its hostname, its network, and the allowlist it actually enforces. The
    `chat.*` keys for all three read like ordinary knobs, so turning any of
    them produces a *silent* failure: the sandbox network has no route out
    by design, so a proxy that is not on it, or is not told the same hosts,
    denies everything with nothing in the logs pointing at the cause.

    Collected in one place, and checked together, because these are three
    faces of one assumption — that `chat.*` is authoritative for the
    sidecar, when compose holds the enforcing copy (Devin Review on #1148).
    """
    if cfg.docker_egress_mode != "allowlist":
        # The allow-hosts knob reads like it turns the allowlist on, but only
        # the mode does — set alone (mode defaults to "open") the hosts are
        # silently ignored, and in "open" that misconfiguration fails open.
        if cfg.docker_egress_allow_hosts:
            consequence = (
                "sandbox egress stays unrestricted"
                if cfg.docker_egress_mode == "open"
                else "sandboxes have no egress at all"
            )
            return [
                (
                    f"chat.docker_egress_allow_hosts is set, but chat.docker_egress_mode is "
                    f"{cfg.docker_egress_mode!r}, so the allowlist is not enforced and "
                    f"{consequence} — set chat.docker_egress_mode: allowlist to enforce it"
                )
            ]
        return []
    out = []
    if cfg.docker_egress_allow_hosts:
        out.append(
            "chat.docker_egress_allow_hosts is set, but the enforcing copy is the egress-proxy "
            "sidecar's EGRESS_ALLOW_HOSTS environment variable — if the two disagree, sandboxes "
            "are denied hosts you believe you allowed"
        )
    if cfg.docker_network != _COMPOSE_EGRESS_NETWORK:
        out.append(
            f"chat.docker_network is {cfg.docker_network!r}, so sandboxes join "
            f"{cfg.docker_network}-internal, but docker-compose.yml puts the egress proxy on "
            f"{_COMPOSE_EGRESS_NETWORK}-internal — the proxy will not be reachable and ALL egress "
            f"will fail. Allowlist mode requires chat.docker_network: {_COMPOSE_EGRESS_NETWORK}"
        )
    if cfg.docker_egress_proxy_url != _COMPOSE_EGRESS_PROXY_URL:
        out.append(
            f"chat.docker_egress_proxy_url is {cfg.docker_egress_proxy_url!r}, but compose names "
            f"the sidecar container agnes-egress-proxy ({_COMPOSE_EGRESS_PROXY_URL})"
        )
    # The rails URL is the fourth face of the same assumption. Judge the URL
    # that actually WINS — resolved through the one function that decides it —
    # not merely whether an override happens to be set. Gating on "is
    # AGNES_INTERNAL_URL present" made this go quiet for an operator who
    # followed its own advice while the public URL still won, so the check
    # confirmed a fix that had no effect (Devin Review on #1148).
    #
    # Only a WARNING here, and only in allowlist mode: the proxy is dual-homed
    # and can reach a public host, so this deployment works once the operator
    # adds that host to the sidecar's EGRESS_ALLOW_HOSTS. Under ``none`` there
    # is no proxy and no route at all, which is a boot REFUSAL instead — see
    # app/main.py::_chat_docker_rails_url_ok (#2418).
    # Hardcoded "docker": app/main.py calls this only for that provider (it is
    # the only one with a compose-owned egress sidecar at all).
    rails = sandbox_rails_url("docker")
    src = rails_source_env_var("docker")
    if src:
        from urllib.parse import urlparse

        host = urlparse(rails).hostname or ""
        if host and not sandbox_can_reach_directly(host):
            out.append(
                f"the sandbox rails URL resolves from {src} to {host!r}, which the internal "
                "no-route-out network cannot reach directly — sandbox traffic to Agnes will be "
                f"forced through the egress proxy, so {host!r} must also be in the sidecar's "
                "EGRESS_ALLOW_HOSTS. Set AGNES_INTERNAL_URL to a container-reachable address "
                "(e.g. http://app:8000) to keep it off the proxy entirely; it takes precedence "
                "over SERVER_URL for the chat rails"
            )
    return out
