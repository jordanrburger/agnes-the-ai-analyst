"""The ``support`` config block — mirroring issue reports to an external tracker.

Vendor-neutral by requirement (``CONTRIBUTING.md`` -> "Vendor-agnostic public
repo"): this names a *configured endpoint*, never a product. An instance that
configures none of it never registers the outbound job and never accepts an
inbound change, and the feature is simply absent.

Non-secret values live in ``instance.yaml`` under ``support:`` with the usual
``AGNES_SUPPORT_*`` env override, exactly like ``issues.webhook_url``, and are
editable from ``/admin/server-config``. They are read on every call, so a save
there takes effect without a restart.

**The two secrets resolve environment, then vault, and never
``instance.yaml``.** The environment stays authoritative, so a deployment that
sets a variable keeps control of it. The fallback is the Fernet-encrypted
``system_secrets`` vault, set through ``/api/admin/support-secrets`` (and
``agnes admin support-secret``), the same env > vault shape the Slack bot
tokens (``services/slack_bot/secrets.py``) and the datasource credentials
(``app/datasource_secrets.py``) already use. The vault exists here because an
environment is not always somewhere a value can live: on a host that rewrites
its env file on every boot, a hand-set secret silently disappeared at the next
boot and switched the mirror off with it.

``instance.yaml`` stays excluded because it is readable back out of the same
form that writes it; a secret key there is still ignored outright. The vault
has no such hole: it is write-only, and no endpoint ever returns a value, only
whether one is present and where it came from. That an instance admin can set
the credential is acceptable: the admin already controls the instance, and
each credential authenticates only this one instance, in one direction.

The two secrets are different credentials in opposite directions:

* ``intake_secret`` authenticates THIS instance TO the tracker, outbound.
* ``push_secret`` authenticates the TRACKER to this instance, inbound, and is
  the one ``POST /api/support/changes`` checks.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

#: How often the retry worker re-attempts whatever the immediate send did not
#: complete. Fifteen minutes: the immediate background task is the delivery
#: path, so this only ever catches a failure, and a tighter loop would add
#: load for no reduction in the time a reporter actually waits.
DEFAULT_RETRY_INTERVAL_SECONDS = 900

DEFAULT_PULL_INTERVAL_SECONDS = 300

#: The scheduler's resolution: ``services/scheduler/__main__.py::
#: _seconds_to_schedule`` rounds a retry interval UP to whole minutes, so only
#: a multiple of this is honored as set. Also the editor's floor and step.
RETRY_INTERVAL_STEP_SECONDS = 60

#: Shortest secret this module will accept; anything shorter is treated as
#: unset. Matches the floor ``APPS_RUNNER_TOKEN`` applies to the other
#: machine-to-machine shared secret in this codebase. 32 characters is
#: roughly what ``secrets.token_urlsafe(24)`` produces, so it refuses
#: hand-typed values without refusing anything a generator emits.
MIN_SECRET_LENGTH = 32

_ENV_INTAKE_URL = "AGNES_SUPPORT_INTAKE_URL"
_ENV_INTAKE_SECRET = "AGNES_SUPPORT_INTAKE_SECRET"
_ENV_PUSH_SECRET = "AGNES_SUPPORT_PUSH_SECRET"
_ENV_CUTOVER_AT = "AGNES_SUPPORT_CUTOVER_AT"
_ENV_RETRY_INTERVAL = "AGNES_SUPPORT_RETRY_INTERVAL"

#: Secret name -> the ``system_secrets`` row that holds it. A secret keeps its
#: variable name as its identity on every surface (API path, CLI argument,
#: bundle key), but the vault row follows the ``<feature>/<name>`` naming
#: CLAUDE.md prescribes for new vault secrets.
VAULT_KEYS = {
    _ENV_INTAKE_SECRET: "support/intake_secret",
    _ENV_PUSH_SECRET: "support/push_secret",
}

#: The only names the vault fallback will resolve. The allow-list keeps the
#: ``system_secrets`` namespace from becoming a way to read arbitrary names,
#: the same guard ``services/slack_bot/secrets.py`` applies to its three.
SECRET_NAMES = tuple(VAULT_KEYS)

#: ``support.<key>`` -> the variable that overrides it, for the non-secret
#: settings. Public so ``/admin/server-config`` locks exactly the leaves
#: :func:`_setting` lets the environment win on.
SETTING_ENV_NAMES = {
    "intake_url": _ENV_INTAKE_URL,
    "cutover_at": _ENV_CUTOVER_AT,
    "retry_interval": _ENV_RETRY_INTERVAL,
}

#: Logged at most once per process per key — a misconfigured value should say
#: so at boot, not on every inbound request.
_warned: set[str] = set()


def _get_value(*path: str, default: Any = None) -> Any:
    """Read ``instance.yaml``; never raise.

    Seam for the tests, and a guard: config that cannot be loaded means the
    feature is unconfigured, never a crash on a request path.
    """
    try:
        from app.instance_config import get_value

        return get_value(*path, default=default)
    except Exception:  # noqa: BLE001 - unloadable config == unconfigured
        return default


def _warn_once(key: str, message: str, *args: Any) -> None:
    if key in _warned:
        return
    _warned.add(key)
    logger.warning(message, *args)


def env_override(env_name: str) -> str | None:
    """The stripped value of ``env_name`` when it overrides the file, else ``None``.

    Blank counts as unset, so an exported-but-empty variable does not win.
    """
    value = (os.environ.get(env_name) or "").strip()
    return value or None


def _setting(env_name: str, key: str) -> str:
    """Env override, else ``support.<key>`` in ``instance.yaml``, stripped."""
    env = env_override(env_name)
    if env is not None:
        return env
    return _file_setting(key)


def _file_setting(key: str) -> str:
    return str(_get_value("support", key, default="") or "").strip()


def _vault_secret(name: str) -> str:
    """The vault value for ``name``, stripped, or ``""``.

    Seam for the tests, and a guard: a lookup that fails (no vault key, the
    database unreachable) is logged and treated as unset, so the receiver
    answers 503 and the sender stays off rather than a request path raising.
    Read on every call, with no cache, so a vault write takes effect at once.
    """
    if name not in SECRET_NAMES:
        raise ValueError(f"{name!r} is not a support secret name")
    try:
        from src.repositories import system_secrets_repo

        return (system_secrets_repo().get(VAULT_KEYS[name]) or "").strip()
    except Exception:  # noqa: BLE001 - an unreadable vault == unset, fail closed
        # Once per process: the inbound receiver resolves this before it
        # authenticates anything, so a per-call line would let any caller
        # decide how much this instance logs while its vault is unreadable.
        _warn_once(f"vault_lookup_failed:{name}", "vault lookup for %s failed; treating it as unset", name)
        return ""


def _resolve_secret(env_name: str) -> tuple[str, str]:
    """``(value, source)`` for a secret, BEFORE the length floor.

    ``source`` is ``"env"``, ``"vault"`` or ``"unset"``. A non-blank
    environment value wins even when the floor will then refuse it: a
    deployment that sets the variable owns it, and quietly falling back to a
    vault value would make the environment look authoritative while it is
    not. A blank or whitespace-only environment value is no value at all, so
    it falls through to the vault.
    """
    env = env_override(env_name)
    if env is not None:
        return env, "env"
    vault = _vault_secret(env_name)
    if vault:
        return vault, "vault"
    return "", "unset"


def vault_has_row(name: str) -> bool:
    """Whether the vault holds a row for ``name``, readable or not. Never raises."""
    key = VAULT_KEYS.get(name)
    if key is None:
        return False
    try:
        from src.repositories import system_secrets_repo

        return bool(system_secrets_repo().has(key))
    except Exception:  # noqa: BLE001 - an unreadable vault reports no row
        return False


def secret_status(env_name: str) -> tuple[str, bool]:
    """``(source, usable)`` for a support secret, from one resolution.

    ``source`` is ``env``, ``vault`` or ``unset``; ``usable`` is whether the
    value clears :data:`MIN_SECRET_LENGTH`. Never the value. For the admin
    status endpoint and the support bundle, which report where a credential
    comes from without handling it.

    A vault row that exists but will not decrypt (a rotated or mistyped
    ``AGNES_VAULT_KEY``) resolves as unset; it reports ``("vault", False)``,
    the unusable row it is, so no surface calls a broken credential missing.
    """
    if env_name not in SECRET_NAMES:
        raise ValueError(f"{env_name!r} is not a support secret name")
    value, source = _resolve_secret(env_name)
    if source == "unset" and vault_has_row(env_name):
        return "vault", False
    return source, len(value) >= MIN_SECRET_LENGTH


def _secret(env_name: str) -> str:
    """A secret, from the environment, else the vault (:func:`_resolve_secret`).

    No ``instance.yaml`` fallback: see the module docstring. A blank or
    whitespace-only value is treated as absent, so an operator who exported
    the variable empty has configured nothing rather than configured the
    empty string: a receiver that accepted ``""`` would authenticate any
    caller sending an empty bearer token.

    **A value shorter than :data:`MIN_SECRET_LENGTH` is treated as absent
    too**, whichever source it came from, the same rule ``APPS_RUNNER_TOKEN``
    already applies to the other machine-to-machine shared secret here
    (``app/api/data_apps.py::record_runner_event``). The inbound receiver can
    rewrite the status and the entire comment thread of every report on the
    instance, it is not rate-limited, and the secret is the only thing in
    front of that, so a secret short enough for an operator to have typed by
    hand is a brute-forceable path into every reporter's conversation.
    Refusing fails CLOSED: the feature reads as unconfigured, the endpoint
    answers 503, and a warning names the variable. Loud, and impossible to
    mistake for working. The admin write path refuses a short value up front
    (``app/api/admin_support_secrets.py``), so in practice only an
    environment value can reach this branch.
    """
    value, source = _resolve_secret(env_name)
    if value and len(value) < MIN_SECRET_LENGTH:
        _warn_once(
            f"short_secret:{env_name}:{source}",
            "%s is set (in the %s) but is shorter than %d characters, so it is treated as UNSET "
            "and the feature stays off. Generate one with: "
            "python -c 'import secrets; print(secrets.token_urlsafe(32))'",
            env_name,
            "environment" if source == "env" else "vault",
            MIN_SECRET_LENGTH,
        )
        return ""
    return value


def pinned_intake_url() -> str:
    """The deployment's ``AGNES_CONFIG_ENDPOINT_LOCKS`` pin for ``support.intake_url``, or ``""``."""
    try:
        from src.orchestrator_security import get_config_endpoint_locks

        return get_config_endpoint_locks().get(("support", "intake_url"), "")
    except Exception:  # noqa: BLE001 - an unreadable policy is "nothing pinned", as in instance_config
        _warn_once("pin_unreadable", "could not resolve the support.intake_url endpoint pin; treating it as unpinned")
        return ""


def intake_url() -> str:
    """Where this instance sends its reports and replies. Empty = outbound off.

    A deployment pin wins over ``AGNES_SUPPORT_INTAKE_URL`` too: the intake
    secret is sent here, and the pin is what bounds where it may go.
    """
    return pinned_intake_url() or _setting(_ENV_INTAKE_URL, "intake_url")


def intake_url_is_usable(url: str) -> bool:
    """Whether a configured intake URL is STRUCTURALLY sendable.

    HTTPS **and** a hostname. No exception for a private host on the scheme:
    the value on the wire is a >=:data:`MIN_SECRET_LENGTH`-character shared
    secret, and the sender's client is built ``https_only=True`` for exactly
    that reason.

    Lives HERE rather than in the sender because several callers need the
    same answer — ``support_sender._refuse_cleartext``, which declines to
    send; the guarded transport underneath it
    (``src/net/ssrf_safe_client.resolve_safe``), which refuses a hostless URL
    with ``missing_host``; and :func:`outbound_gap`, which reports why
    nothing is being sent. Split across the modules they drifted, twice:

    * ``outbound_gap`` first accepted any non-empty string, so an ``http://``
      URL read as fully configured while every send was refused locally
      (#2670).
    * Then it accepted any ``https://`` PREFIX, so ``https://`` with no host
      did the same (Devin review on #2672) — the transport parses the URL
      and rejects it, but a prefix test cannot see that.

    Both are the #2655 failure class arriving by a typo, in the very function
    written to end it. Hence a parse, not a prefix.

    **Structural only — deliberately no DNS.** ``resolve_safe`` also resolves
    the host and refuses what does not resolve, but this predicate decides a
    deploy verdict and a scheduler row, and neither may swing on whether name
    resolution happens to work in the process asking. An unreachable host is
    an outage; a hostless URL is a misconfiguration, and only the second one
    belongs here.
    """
    try:
        parts = urlsplit(url)
        # `urlsplit` parses the authority lazily, so the port is only
        # validated when it is read. `hostname` alone is happy with
        # ``https://tracker.example.com:bad/x``, which `httpx.URL` refuses
        # outright (``InvalidURL: Invalid port``) — the same shape a third
        # time (Devin review on #2672), so it is read here rather than
        # enumerated as another special case.
        _ = parts.port
        return parts.scheme == "https" and bool(parts.hostname)
    except ValueError:
        # A malformed authority (an unbracketed IPv6 literal, a non-numeric
        # or out-of-range port) raises rather than returning empty.
        # Unparseable is not usable.
        return False


def intake_secret() -> str:
    """Authenticates this instance TO the tracker (outbound)."""
    return _secret(_ENV_INTAKE_SECRET)


def push_secret() -> str:
    """Authenticates the tracker TO this instance (inbound)."""
    return _secret(_ENV_PUSH_SECRET)


def configured() -> bool:
    """Whether the INBOUND path can work at all.

    The push secret alone, deliberately not ``and intake_url()``: an instance
    may be configured only to receive, and requiring both would turn the
    receiver off on one that is mirroring inbound but sending nothing.
    """
    return bool(push_secret())


def pull_can_run() -> bool:
    return inbound_pulls() and outbound_can_reach_tracker()


def cutover_at() -> datetime | None:
    """The instant before which reports are never mirrored. ``None`` = never mirror.

    Always timezone-aware. A naive value is read as UTC rather than as the
    server's local time: it is compared against ``issue_reports.created_at``,
    which Postgres stores with a timezone, and reading it locally would move
    the cutover by hours depending on where the container happens to run.

    An unparseable value returns ``None``, which means "mirror nothing". That
    is the safe direction for a typo: an operator loses a silent no-op they
    can find in the log, rather than getting a backfill that mails every
    historical reporter.
    """
    raw = _setting(_ENV_CUTOVER_AT, "cutover_at")
    if not raw:
        return None
    try:
        return parse_cutover(raw)
    except ValueError:
        _warn_once(
            "cutover_at",
            "support.cutover_at is not an ISO-8601 date/timestamp (%r); nothing will be mirrored",
            raw,
        )
        return None


def parse_cutover(raw: str) -> datetime:
    """An ISO-8601 date or timestamp, timezone-aware (naive = UTC). Raises ``ValueError``.

    The one parser :func:`cutover_at` reads with and ``/admin/server-config``
    validates with, so a save cannot accept what the resolver would drop.
    """
    parsed = datetime.fromisoformat(raw.strip())
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def cutover_excludes(created_at: datetime, cutover: datetime | None) -> bool:
    """Whether a CONFIGURED cutover puts this report permanently out of reach.

    The one statement of a rule two surfaces need and had each written for
    themselves — which is exactly how they came to disagree (Devin review on
    #2670): the ``/admin/issues`` notice applied the cutover and the log line
    did not, so a report older than a configured cutover was named as a
    backlog the missing variables would drain. It would not; nothing drains
    it.

    ``cutover is None`` excludes NOTHING here, and that is the opposite of
    what an absent cutover means to delivery (``_deliver_report``,
    ``list_pending_reports``), where it means "send nothing" and must fail
    toward silence. Deliberate: those decide whether to SEND, and an absent
    cutover is an answer there. This decides whether to explain why nothing
    is being sent, and there an absent cutover is one of the things being
    reported as missing — the operator has not yet chosen the instant that
    decides which reports it covers, so none of them is out of reach yet.
    Reading it as an exclusion would silence both surfaces on the instance
    with nothing configured at all, which is the instance they exist for.

    ``issue_reports_pg.has_unmirrored`` is the set-shaped form of this, in
    SQL because it asks the question of a whole table. The two are pinned
    against each other by
    ``tests/db_pg/test_issues_api_pg.py::test_the_two_surfaces_agree_on_which_reports_are_waiting``.

    **Not the same question as :func:`outbound_gap`'s cutover clause, and
    neither should call the other.** This one takes a REPORT and asks
    whether a cutover that IS configured puts that report out of reach.
    That one takes no report and asks whether a cutover is configured at
    all. They are complementary rather than overlapping: this function is
    only meaningful once a cutover exists, which is exactly when
    ``outbound_gap`` has nothing to say about one. They also answer
    ``cutover is None`` oppositely on purpose — see the paragraph above —
    so collapsing them would silently break one caller or the other.
    """
    return cutover is not None and created_at < cutover


def retry_interval_seconds() -> int:
    """How often the retry worker runs. Falls back on anything unusable.

    Zero and negatives are refused rather than clamped: they are not a
    configuration anyone means, and honoring one would busy-loop the worker.
    """
    return _interval_seconds(
        "retry_interval", _setting(_ENV_RETRY_INTERVAL, "retry_interval"), DEFAULT_RETRY_INTERVAL_SECONDS
    )


def _interval_seconds(key: str, raw: str, default: int) -> int:
    if not raw:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    if value <= 0:
        _warn_once(
            key,
            "support.%s is not a positive number of seconds (%r); using %d",
            key,
            raw,
            default,
        )
        return default
    if value % RETRY_INTERVAL_STEP_SECONDS:
        # The editor refuses one, but an env value or a hand edit can still
        # carry it. The scheduler runs on whole minutes, so return the
        # cadence that actually runs rather than one nothing honors.
        rounded = -(-value // RETRY_INTERVAL_STEP_SECONDS) * RETRY_INTERVAL_STEP_SECONDS
        _warn_once(
            f"{key}_minutes",
            "support.%s %d is not a whole number of minutes; using %d",
            key,
            value,
            rounded,
        )
        return rounded
    return value


def pull_interval_seconds() -> int:
    return _interval_seconds(
        "pull_interval",
        _file_setting("pull_interval"),
        DEFAULT_PULL_INTERVAL_SECONDS,
    )


def inbound_status() -> dict[str, Any]:
    mode = "pull" if inbound_pulls() else "push"
    state: dict[str, Any] = {}
    if mode == "pull":
        try:
            from src.repositories import support_pull_state_repo

            state = support_pull_state_repo().get()
        except Exception:
            state = {}
    return {"mode": mode, **{key: state.get(key) for key in ("last_success_at", "last_error", "last_error_at")}}


def inbound_pulls() -> bool:
    try:
        from app.switches import switch_value

        return bool(switch_value("support_pull_inbound")) and switch_value("support_inbound") == "pull"
    except Exception:
        return False


#: The three settings the OUTBOUND mirror needs, in the order an operator
#: would set them. Public so a caller can ask "has any of this been touched"
#: without reaching for the private names.
OUTBOUND_ENV_NAMES = (_ENV_INTAKE_URL, _ENV_INTAKE_SECRET, _ENV_CUTOVER_AT)


def outbound_gap() -> list[tuple[str, str]]:
    """What stops this instance mirroring a report outbound: ``(name, why)`` each.

    Empty means the mirror can run. Otherwise the ``AGNES_SUPPORT_*``
    variables an operator has to set, in the order they would set them, each
    with the line that says what it is for and where else it can be set. The
    names alone are the useful part: "no tracker configured" sends somebody
    to a shell on the box, and a variable name sends them to the setting.

    All three, not just the pair ``_post`` gates on. ``cutover_at`` is the
    third thing that makes mirroring a complete no-op — an instance with a
    URL and a secret and no cutover sends exactly as much as one with
    neither — so an answer that left it out would report the mirror as on
    while nothing moved, which is the failure this exists to end. The two
    kinds are not the same decision, though (credentials say WHERE, the
    cutover says FROM WHEN), which is why the reasons are carried alongside
    the names and every caller states both rather than calling all three
    "missing".

    Two of the reasons exist to explain a value an operator can plainly see
    is set being reported as absent: a secret under
    :data:`MIN_SECRET_LENGTH` and an unparseable cutover both read as unset
    here, deliberately (:func:`_secret`, :func:`cutover_at`), and being told
    only "it is unset" would send them looking for a variable that is
    already there.
    """
    gap: list[tuple[str, str]] = []
    url = intake_url()
    if not url:
        gap.append(
            (
                _ENV_INTAKE_URL,
                "the https endpoint this instance POSTs reports to (or support.intake_url in /admin/server-config)",
            )
        )
    elif not intake_url_is_usable(url):
        # Set, and refused on every send (`support_sender._refuse_cleartext`)
        # because the bearer secret would go out in cleartext. Reporting it as
        # configured would be the same lie as reporting an absent one as set.
        gap.append(
            (
                _ENV_INTAKE_URL,
                (
                    "is set but is not a usable https URL (needs an https scheme AND a host), so "
                    "the sender refuses it rather than put the intake secret on the wire in "
                    "cleartext; nothing is sent"
                ),
            )
        )
    if not intake_secret():
        gap.append(
            (
                _ENV_INTAKE_SECRET,
                (
                    "the shared secret that authenticates this instance to it, from the environment "
                    "or the vault (`agnes admin support-secret set`); a value shorter than "
                    f"{MIN_SECRET_LENGTH} characters is treated as UNSET"
                ),
            )
        )
    if cutover_at() is None:
        gap.append(
            (
                _ENV_CUTOVER_AT,
                (
                    "the ISO-8601 instant before which reports are never mirrored (or "
                    "support.cutover_at in /admin/server-config); anything that will not parse is "
                    "treated as UNSET, and mirrors nothing"
                ),
            )
        )
    return gap


def warn_outbound_unconfigured() -> None:
    """Say, once, why a report that wants mirroring will not be mirrored.

    Called from the one place that knows both halves of the ambiguity: a
    report exists, needs filing, and nothing can file it
    (``app/services/support_sender.py::_deliver_report``). Not from import,
    boot, or a request — an instance that mirrors nowhere and has had nothing
    reported on it is not confusing, and gets no line.

    **Keyed on WHAT is missing rather than on the fact that something is.**
    ``support`` is an editable ``/admin/server-config`` section,
    ``instance.yaml`` is re-read whenever the file changes on disk
    (``app/instance_config.py`` rebuilds on a changed overlay fingerprint,
    including a write from another process), and the secrets are read from
    the vault on every call, so any of the three can start resolving
    mid-process. A key that only
    recorded "something was missing" would then go silent about the rest for
    the life of the process — the same failure one step further in. Still
    bounded at one line per distinct configuration, never one per report,
    which is the property that kept ``_post`` silent in the first place.
    """
    missing = outbound_gap()
    if not missing:
        return
    _warn_once(
        "outbound_unconfigured:" + ",".join(name for name, _ in missing),
        "Issue reports are being filed but outbound mirroring is OFF, so none of them reaches a "
        "support tracker and reporters are told nothing is wrong. Not set, or set to something "
        "unusable: %s. If this instance is meant to mirror nowhere, this is expected and nothing "
        "further will be logged.",
        "; ".join(f"{name} ({hint})" for name, hint in missing),
    )


def outbound_is_untouched() -> bool:
    """True when NONE of :data:`OUTBOUND_ENV_NAMES` carries a value of any kind.

    The difference between "this instance deliberately mirrors nowhere",
    which is an ordinary supported configuration that deserves no alarm, and
    "somebody configured part of it and it cannot run", which is the failure
    in #2655. :func:`outbound_gap` cannot tell them apart on its own and
    neither can the public accessors: :func:`intake_secret` and
    :func:`cutover_at` both report an *unusable* value as absent, and that is
    precisely the state that must NOT read as untouched.

    Reads the raw values rather than the accessors for that reason — a
    short secret or an unparseable cutover is a touched setting. The raw
    secret is resolved from the environment AND the vault: an instance whose
    intake secret lives only in the vault has been configured, and reading
    the environment alone would grade it as deliberately mirroring nowhere.
    A vault row that no longer decrypts (``AGNES_VAULT_KEY`` changed) is a
    touched setting too: it is the "set but unusable" state, not a choice.
    """
    return not any(
        (
            intake_url(),
            _resolve_secret(_ENV_INTAKE_SECRET)[0],
            _setting(_ENV_CUTOVER_AT, "cutover_at"),
        )
    ) and not vault_has_row(_ENV_INTAKE_SECRET)


def outbound_can_reach_tracker() -> bool:
    """Whether a send can leave this instance AT ALL: the two credentials.

    Deliberately **not** the cutover, and the distinction is load-bearing.
    The cutover decides WHICH REPORTS are in scope; the credentials decide
    whether the tracker is reachable. The comment path proves they are
    different questions: ``issue_reports_pg.list_pending_comments`` takes no
    cutover and ``support_sender._deliver_comment`` never consults one — it
    asks only that the comment's report already carries an
    ``external_key``. So on an instance that mirrored for months and then
    lost its cutover, a reporter's follow-up on an already-filed report is
    still deliverable, and a gate that read an absent cutover as "not
    configured" would drop the scheduler row and leave a transiently-failed
    comment unretried for ever.

    This is where #2669's premise needed correcting. "A job that runs for
    ever and sends nothing" is true of the report phase, which
    :func:`cutover_at` genuinely switches off, and false of the comment
    phase. What that issue is really about — the two gates each restating
    the same condition, so they could drift — is fixed by both of them
    reading THIS, once.

    :func:`outbound_gap` remains the answer to the different question the
    doctor and the support bundle ask: is the mirror completely configured.
    An instance can reach its tracker and still mirror no report.

    The URL must also be USABLE, not merely present: an ``http://`` one is
    refused on every send, so a tick scheduled against it would burn the
    queue's retry budget on sends that can only fail locally.
    """
    return bool(intake_url_is_usable(intake_url()) and intake_secret())


def outbound_status(gap: list[tuple[str, str]] | None = None) -> str:
    """One verdict for the outbound mirror, in the ``agnes diagnose`` vocabulary.

    * ``ok`` — every setting in place.
    * ``info`` — none of them set. An ordinary configuration that most
      instances want, and never a mark on a deploy.
    * ``warning`` — part set, and nothing sent. The state in #2655.

    Never ``error``. ``scripts/ops/post-deploy-smoke-test.sh`` maps an
    ``error`` row to a FAIL of the whole post-deploy gate, and a half-set
    mirror loses reports rather than stopping the instance serving anybody.

    **Owned here because three surfaces grade it and must not disagree**: the
    new-instance doctor's ``support-mirror`` check, the support bundle, and
    ``agnes doctor``'s rendering of that bundle. The last of those is a
    client on somebody's laptop with no access to this configuration, which
    is why the bundle carries the verdict rather than the raw facts for the
    renderer to re-grade — the same shape ``retrieval`` already uses. Each
    surface still writes its own wording; only the verdict is shared.

    ``gap`` lets a caller that also reports :func:`outbound_gap` pass the one
    it already resolved, so one verdict and its explanation describe the
    same reading of the vault.
    """
    if not (outbound_gap() if gap is None else gap):
        return "ok"
    return "info" if outbound_is_untouched() else "warning"
