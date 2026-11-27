"""FastAPI main application — unified server for web UI + API."""

# Silence authlib's internal forward-compat note. Authlib emits an
# AuthlibDeprecationWarning from its own _joserfc_helpers when our
# `from authlib.integrations.starlette_client import OAuth` import
# touches `authlib.jose` paths. The warning is upstream-internal — it's
# telling authlib to migrate to joserfc before its 2.0; it's not
# actionable on our side until either authlib ships the fix or we
# rewrite OAuth handling on top of joserfc directly. Filtering here
# (before authlib gets imported transitively) keeps `make local-dev`
# stdout clean without hiding warnings from any other package.
import warnings as _warnings

from src.repositories import (
    BigQueryRegistryIdTaken,
    PoliciedRowDistributionError,
    RequiresPostgresBackend,
    memory_domains_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.service_accounts import (
    ServiceAccountAdminGroupForbidden,
    ServiceAccountEveryoneGroupForbidden,
    ServiceAccountInteractiveLoginError,
    ServiceAccountRightForbidden,
    describe_right_refusal,
)

try:
    from authlib.deprecate import AuthlibDeprecationWarning as _AuthlibDepr

    _warnings.filterwarnings("ignore", category=_AuthlibDepr)
except ImportError:
    # authlib too old / class moved — fall back to message-based match
    # so the filter still keeps startup clean.
    _warnings.filterwarnings(
        "ignore",
        message=r"authlib\.jose module is deprecated.*",
    )

import asyncio
import contextlib
import functools
import gc
import json
import logging
import math
import os
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

# Initialise structured logging BEFORE any module that emits logs at import
# time. setup_logging is idempotent and safe to call once at process start.
from app.logging_config import redact_secret_path, setup_logging

setup_logging("app")

from src.wallet.access_network import install_log_containment

install_log_containment()

from fastapi import Depends, FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app.legacy_cli import upgrade_required_response
from app.middleware.gzip import ContentTypeGZipMiddleware
from app.middleware.request_id import RequestIdMiddleware
from app.version import APP_VERSION, MIN_COMPAT_CLI_VERSION, server_capabilities


def _chat_coordination_backend() -> str:
    """Thin wrapper around :func:`app.coordination.factory.resolve_backend_name`
    so the multi-worker/multi-replica chat gate and the Slack Socket Mode
    preflight (below) resolve the backend the same way every other
    coordination-aware call site does, and so tests can monkeypatch this one
    function (``app.main._chat_coordination_backend``) instead of reaching
    into ``app.coordination.factory``.
    """
    from app.coordination.factory import resolve_backend_name

    return resolve_backend_name()


def _chat_jwt_secret_ok(chat_config) -> bool:
    """Refuse ``chat.enabled=true`` deployments that lack a real
    ``JWT_SECRET_KEY`` (unset or shorter than 32 bytes).

    The chat path mints session JWTs that authenticate the sandboxed
    runner back to the Agnes server.  ``app.auth.jwt._get_secret_key`` is
    fail-closed — production without ``JWT_SECRET_KEY`` refuses to boot,
    and local dev signs with an auto-generated per-instance key — so this
    gate is the narrower, earlier check: it names chat as the reason and
    logs it, rather than letting the deployment die at lifespan with a
    generic message, and it rejects a key local dev would otherwise accept
    (auto-generated or shorter than 32 bytes).  Anything reachable here is
    a misconfiguration, never the committed test constant: that one is
    gated on ``TESTING=1`` in jwt.py and reachable from no server path.

    Returns True when chat is disabled (irrelevant) or when the secret is
    set and >= 32 bytes; False otherwise.
    """
    if not chat_config.enabled:
        return True
    # Bypass when TESTING=1 — pytest-driven sessions deliberately use the
    # short fallback constant and we don't want every chat-touching test
    # to need a manually-set 32+-byte env var.
    if os.environ.get("TESTING", "").lower() in ("1", "true"):
        return True
    secret = os.environ.get("JWT_SECRET_KEY", "")
    if not secret:
        logger = logging.getLogger("app.main")
        logger.error(
            "chat.enabled=true but JWT_SECRET_KEY is unset — "
            "refusing to enable chat. Set a 32+ byte JWT_SECRET_KEY in "
            "the server env before flipping chat.enabled.",
        )
        return False
    if len(secret) < 32:
        logger = logging.getLogger("app.main")
        logger.error(
            "chat.enabled=true but JWT_SECRET_KEY is only %d bytes — refusing to enable chat (minimum 32 bytes).",
            len(secret),
        )
        return False
    return True


def _chat_follows_main_ok(chat_config) -> bool:
    from app.chat.llm_main import dispatcher_set, refusal, refusal_message, switch_on
    from connectors.llm.vertex_provider import invalid_vertex_setting

    log = logging.getLogger("app.main")
    kind = getattr(chat_config, "main_kind", "")
    code = refusal(
        kind,
        llm_auth=getattr(chat_config, "llm_auth", "api_key"),
        dispatcher=dispatcher_set(),
        switch=switch_on(),
    )
    if code:
        log.error("chat.llm.provider=main: %s (%s). Refusing to spawn ChatManager", refusal_message(code, kind), code)
        return False
    if kind != "vertex":
        return True
    project_id = getattr(chat_config, "vertex_project_id", "")
    region = getattr(chat_config, "vertex_region", "")
    if not project_id or not region:
        log.error(
            "chat.llm.provider=main follows a Vertex main provider without ai.vertex.project_id; "
            "refusing to spawn ChatManager"
        )
        return False
    bad = invalid_vertex_setting(project_id, region)
    if bad:
        log.error("chat.llm.provider=main but ai.vertex.%s is malformed; refusing to spawn ChatManager", bad)
        return False
    return True


def _chat_llm_provider_ok(chat_config) -> bool:
    """Validate ``chat.llm.provider`` — refuse unknown values and a
    misconfigured vertex mode at boot.

    Wired into the lifespan elif chain BEFORE ``_chat_anthropic_key_ok`` so
    its message wins over a misleading "ANTHROPIC_API_KEY missing" log. An
    unknown provider is refused rather than silently mapped to ``anthropic``
    (a fallback would switch which credential spends money). Config-shape
    conflicts are checked before the TESTING bypass (mirroring
    ``_chat_kai_agent_ok``); only the ADC credential probe is bypassed under
    tests.
    """
    if not chat_config.enabled:
        return True
    log = logging.getLogger("app.main")
    if getattr(chat_config, "follows_main", False) and not _chat_follows_main_ok(chat_config):
        return False
    provider = getattr(chat_config, "llm_provider", "anthropic") or "anthropic"
    if provider == "anthropic":
        return True
    if provider == "gateway":
        return _chat_llm_gateway_ok(chat_config)
    if provider != "vertex":
        log.error(
            "chat.llm.provider=%r is not a known provider (allowed: anthropic, vertex, gateway); "
            "refusing to spawn ChatManager",
            provider,
        )
        return False
    if getattr(chat_config, "llm_auth", "api_key") == "workload_identity":
        log.error(
            "chat.llm.provider=vertex conflicts with chat.llm.auth=workload_identity — "
            "vertex signs upstream requests with Google ADC, workload_identity federates "
            "to the first-party Anthropic API; pick one. Refusing to spawn ChatManager",
        )
        return False
    if os.environ.get("LLM_DISPATCHER_URL", "").strip():
        log.error(
            "LLM_DISPATCHER_URL is set but chat.llm.provider=vertex — the dispatcher "
            "only speaks the first-party Messages API; unset one of the two. "
            "Refusing to spawn ChatManager",
        )
        return False
    missing = [
        key
        for key, value in (
            ("chat.llm.vertex.project_id", getattr(chat_config, "vertex_project_id", "")),
            ("chat.llm.vertex.region", getattr(chat_config, "vertex_region", "")),
        )
        if not value
    ]
    if missing:
        log.error(
            "chat.llm.provider=vertex requires %s to be set in instance.yaml; refusing to spawn ChatManager",
            " and ".join(missing),
        )
        return False
    # Both values are interpolated into the outbound Vertex URL — the region
    # into the HOSTNAME — and are compared for equality against the project /
    # location a sandbox request's path parses to. A value outside the Google
    # resource-id character set would therefore either 403 every request with
    # no boot-time signal, or send the server-side Google OAuth token to a
    # host that is not Google's. Refuse it here instead.
    from connectors.llm.vertex_provider import invalid_vertex_setting

    bad = invalid_vertex_setting(
        getattr(chat_config, "vertex_project_id", ""),
        getattr(chat_config, "vertex_region", ""),
    )
    if bad:
        log.error(
            "chat.llm.vertex.%s is malformed — it is interpolated into the Vertex API "
            "URL (the region becomes part of the hostname) and matched against the "
            "project/location of every sandbox request, so it is held to the Google "
            "resource-id character set. Refusing to spawn ChatManager",
            bad,
        )
        return False
    if os.environ.get("TESTING", "").lower() in ("1", "true"):
        return True
    from app.auth.vertex_gcp import credentials_resolvable

    ok, detail = credentials_resolvable()
    if not ok:
        log.error(
            "chat.llm.provider=vertex but Google credentials are not resolvable: %s. "
            "Set GOOGLE_APPLICATION_CREDENTIALS, run `gcloud auth application-default "
            "login`, or attach a service account to the workload. Refusing to spawn "
            "ChatManager",
            detail,
        )
        return False
    return True


def _chat_llm_gateway_ok(chat_config) -> bool:
    from app.chat.llm_gateway import (
        BASE_URL_FIELD,
        base_url_problem,
        configured_base_url,
        configured_provider,
        host_allowed,
        named_gateway_field,
        named_gateway_url,
    )

    log = logging.getLogger("app.main")
    if getattr(chat_config, "llm_auth", "api_key") == "workload_identity":
        log.error(
            "chat.llm.provider=gateway conflicts with chat.llm.auth=workload_identity, which signs in to the "
            "first-party Anthropic API; pick one. Refusing to spawn ChatManager",
        )
        return False
    if os.environ.get("LLM_DISPATCHER_URL", "").strip():
        log.warning(
            "LLM_DISPATCHER_URL is set but chat.llm.provider=gateway replaces it, so chat ignores it; unset it",
        )
    name = configured_provider()
    if name:
        base_url = named_gateway_url(name)
        field = named_gateway_field(name)
    else:
        base_url = configured_base_url()
        field = BASE_URL_FIELD
    problem = base_url_problem(base_url, field)
    if problem:
        log.error("chat.llm.provider=gateway but %s; refusing to spawn ChatManager", problem)
        return False
    if not host_allowed(base_url):
        log.error(
            "chat.llm.provider=gateway but the %s host is not on AGNES_LLM_BASE_URL_HOST_ALLOWLIST, so the "
            "gateway's key cannot be sent there; refusing to spawn ChatManager",
            field,
        )
        return False
    return True


def _warn_llm_dispatcher_deprecated() -> None:
    if not os.environ.get("LLM_DISPATCHER_URL", "").strip():
        return
    logging.getLogger("app.main").warning(
        "LLM_DISPATCHER_URL is deprecated and will be removed in a later release. Chat reaches an endpoint you own "
        "through chat.llm.provider: gateway instead: chat.llm.gateway.base_url in instance.yaml with its host on "
        "AGNES_LLM_BASE_URL_HOST_ALLOWLIST and the key through `agnes admin ai-key set --chat-gateway` "
        "(docs/llm-routing.md, Chat through an LLM gateway)."
    )


def _chat_claude_gate(chat_config) -> bool:
    from app.chat.llm_main import record_claude_gate

    allowed = _chat_anthropic_key_ok(chat_config)
    record_claude_gate(refused=not allowed)
    return allowed


def _chat_anthropic_key_ok(chat_config) -> bool:
    """Refuse ``chat.enabled=true`` deployments that lack ``ANTHROPIC_API_KEY``.

    The chat runner inside the sandbox calls the Anthropic API on
    behalf of each user.  If the key is absent the runner silently fails
    on its first API call.  Refuse to enable chat and surface a fatal
    log so the operator finds the cause immediately rather than after
    users start reporting mysterious errors.

    Returns True when chat is disabled (irrelevant) or when
    ``ANTHROPIC_API_KEY`` is set to a non-empty value; False otherwise.
    """
    if not chat_config.enabled:
        return True
    # Vertex mode needs no Anthropic credential at all — its own gate
    # (_chat_llm_provider_ok, ordered before this one) validated the Google
    # credential chain instead.
    if getattr(chat_config, "llm_provider", "anthropic") in ("vertex", "gateway"):
        return True
    # Bypass for TESTING=1 — pytest-driven sessions don't need a real key.
    if os.environ.get("TESTING", "").lower() in ("1", "true"):
        return True
    from app.chat.copilot_providers import chat_needs_claude
    from app.chat.llm_main import claude_credential

    if not claude_credential(chat_config) and not chat_needs_claude(chat_config):
        logging.getLogger("app.main").info(
            "chat has no Claude credential and runs every model it picks by itself on a named provider; starting chat"
        )
        return True
    if getattr(chat_config, "follows_main", False):
        from app.chat.llm_main import main_anthropic_key

        if main_anthropic_key():
            return True
        logging.getLogger("app.main").error(
            "chat.llm.provider=main follows the main AI provider, which has no key (the AI key on "
            "/admin/server-config, `agnes admin ai-key set`, or ai.api_key); refusing to spawn ChatManager",
        )
        return False
    # Keyless (workload_identity): there is NO static ANTHROPIC_API_KEY by
    # design — the broker mints a federated token from the workload's own
    # identity. Validate the federation env instead so a misconfigured WIF
    # deployment fails loudly at startup rather than with a runtime 502 on the
    # first completion.
    if getattr(chat_config, "llm_auth", "api_key") == "workload_identity":
        from app.chat.llm_main import federation_env_missing

        missing = federation_env_missing()
        if missing:
            logging.getLogger("app.main").error(
                "chat.llm.auth=workload_identity requires the federation env to be set "
                "(missing: %s); refusing to spawn ChatManager",
                ", ".join(missing),
            )
            return False
        return True
    if os.environ.get("ANTHROPIC_API_KEY", ""):
        return True
    logging.getLogger("app.main").error(
        "chat.enabled=true requires ANTHROPIC_API_KEY env to be set; refusing to spawn ChatManager",
    )
    return False


def _chat_kai_agent_ok(chat_config) -> bool:
    """Refuse ``chat.provider=kai-agent`` without the engine host wiring.

    The provider authenticates every engine call with a session JWT signed by
    ``KAI_HOST_JWT_SECRET`` (the same shared secret that turns on the
    ``/api/kai/*`` host surface the engine itself depends on — tickets, LLM
    broker, workspace). Without it every spawn would 503 at mint time; refuse
    the manager at boot instead, mirroring the docker gates.
    """
    if not chat_config.enabled:
        return True
    if chat_config.provider != "kai-agent":
        return True
    url = getattr(chat_config, "kai_agent_url", "") or ""
    if not url.startswith(("http://", "https://")):
        # Every engine call carries the session bearer token to this URL —
        # refuse a shape that cannot be the compose-internal engine rather
        # than let a typo ship credentials somewhere surprising.
        logging.getLogger("app.main").error(
            "chat.provider=kai-agent with chat.kai_agent_url=%r — must be an "
            "http(s) URL (default http://kai-agent:3000); refusing to spawn ChatManager",
            url,
        )
        return False
    if os.environ.get("TESTING", "").lower() in ("1", "true"):
        return True
    if os.environ.get("KAI_HOST_JWT_SECRET", "").strip():
        return True
    logging.getLogger("app.main").error(
        "chat.enabled=true with provider=kai-agent requires KAI_HOST_JWT_SECRET "
        "env (the embedded engine's shared secret — the same one that enables "
        "/api/kai/*); refusing to spawn ChatManager",
    )
    return False


def _chat_harness_ok(chat_config) -> bool:
    """Refuse an explicitly configured ``chat.harness`` outside the
    ``APPROVED_HARNESSES`` allowlist (app/chat/harness.py seam).

    Explicit-invalid refuses at boot; the runner separately degrades an
    *inherited* unknown id to the default (version-skew tolerance).
    """
    if not chat_config.enabled:
        return True
    from app.chat.harness import APPROVED_HARNESSES

    harness = getattr(chat_config, "harness", "claude-code")
    if harness == "copilot":
        from sqlalchemy.exc import SQLAlchemyError

        from app.chat import agent_jobs, agent_run_cancel, durable_turns
        from app.chat.copilot_policy import copilot_enabled, current_model_policy, current_routing_policy
        from app.chat.copilot_providers import configured_models
        from src.repositories import agent_job_protocol_repo, chat_turns_repo, copilot_background_runs_repo, use_pg

        if getattr(chat_config, "provider", "") != "docker":
            logging.getLogger("app.main").error("Copilot chat engine requires the Docker sandbox provider")
            return False
        if not use_pg():
            logging.getLogger("app.main").error("Copilot chat engine requires Postgres app-state")
            return False
        if not all(
            (
                copilot_enabled(chat_config),
                durable_turns.enabled(chat_config),
                agent_jobs.durable_runs_enabled(chat_config),
                agent_run_cancel.enabled(chat_config),
            )
        ):
            logging.getLogger("app.main").error(
                "Copilot chat engine requires its rollout and durable-run prerequisites"
            )
            return False
        try:
            from src.repositories import agents_repo

            provider_models = configured_models()
            current_model_policy(purpose="conversation", config=chat_config, provider_models=provider_models)
            current_model_policy(purpose="work", config=chat_config, provider_models=provider_models)
            current_routing_policy(chat_config, provider_models)
            for agent in agents_repo().list(include_managed=True):
                if agent.get("runtime", "sandbox") == "sandbox" and agent.get("model"):
                    current_model_policy(
                        purpose="work",
                        pinned_model=agent["model"],
                        config=chat_config,
                        provider_models=provider_models,
                    )
        except (SQLAlchemyError, RuntimeError, ValueError, TypeError):
            logging.getLogger("app.main").exception("Copilot model policies and agent pins must be compatible")
            return False
        try:
            chat_turns_repo().get_owner("copilot-startup-readiness")
            agent_job_protocol_repo().get_binding("copilot-startup-readiness")
            copilot_background_runs_repo().get_for_job("copilot-startup-readiness")
        except (SQLAlchemyError, RuntimeError):
            logging.getLogger("app.main").exception(
                "Copilot chat engine requires current durable chat, agent-job and background-result migrations"
            )
            return False
    if harness in APPROVED_HARNESSES:
        return True
    logging.getLogger("app.main").error(
        "chat.harness=%r is not an approved harness (approved: %s); "
        "refusing to spawn ChatManager. Fix chat.harness in instance.yaml.",
        harness,
        ", ".join(APPROVED_HARNESSES),
    )
    return False


def _chat_docker_rails_url_ok(chat_config) -> bool:
    """Refuse ``chat.provider=docker`` without a container-reachable rails URL.

    ``sandbox_rails_url("docker")`` falls back to ``http://127.0.0.1:8000`` when
    neither ``AGNES_INTERNAL_URL`` nor ``SERVER_URL`` is set. Inside a
    container's own network namespace that address is the *sandbox*, not
    Agnes, so every brokered call (the sandbox's only network dependency)
    would fail with a connection error deep inside a user's chat. Never
    silently default around it — fail at boot with the fix in the log line.

    The same holds, and used to be only a warning, for a rails URL the sandbox
    network cannot reach: under ``chat.docker_egress_mode: none`` — the secure
    default — the sandbox's only network is an ``internal: true`` bridge with
    no route off the host and no external DNS, so a public origin is not
    merely suboptimal, it is unreachable by construction. That is the exact
    shape a domain instance lands in (``SERVER_URL=https://<domain>``), and it
    produced a healthy-looking instance whose every chat turn died with
    ECONNRESET (#2418). It is a refusal now. ``allowlist`` is deliberately NOT
    refused: its proxy sidecar is dual-homed and can reach a public host, so
    that deployment is recoverable by allowlisting it — it gets the warning
    from ``egress_compose_mismatches`` instead. ``open`` puts the sandbox on a
    routable bridge, where a public origin is simply fine.

    Returns True when chat is disabled or the provider is not ``docker``.
    """
    if not chat_config.enabled:
        return True
    if chat_config.provider != "docker":
        return True
    if os.environ.get("TESTING", "").lower() in ("1", "true"):
        return True
    from app.chat import config as chat_config_mod
    from app.chat.config import rails_source_env_var, sandbox_can_reach_directly, sandbox_rails_url

    log = logging.getLogger("app.main")
    # Resolve through the one function that decides what actually ships, so
    # this gate can never judge a different URL than the sandbox receives.
    url = sandbox_rails_url("docker")
    if not rails_source_env_var("docker"):
        log.error(
            "chat.enabled=true with provider=docker requires AGNES_INTERNAL_URL "
            "(or SERVER_URL) to be set to a URL the sandbox container can "
            "reach (e.g. AGNES_INTERNAL_URL=http://app:8000 under compose, or "
            "http://host.docker.internal:8000 on a bare host); refusing to "
            "spawn ChatManager",
        )
        return False
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1", "0.0.0.0") or host.startswith("127."):
        log.error(
            "chat.enabled=true with provider=docker but the sandbox rails URL "
            "is loopback (%s) — inside the sandbox's network namespace that is "
            "the sandbox itself, not Agnes. Set AGNES_INTERNAL_URL to a "
            "container-reachable address; refusing to spawn ChatManager",
            url,
        )
        return False
    if getattr(chat_config, "docker_egress_mode", "none") == "none" and not sandbox_can_reach_directly(host):
        # `sandbox_can_reach_directly` is lexical and conservative, which is
        # right where it decides a NO_PROXY entry (being wrong is fail-safe)
        # and wrong as the sole basis for a refusal: Docker's embedded DNS
        # resolves network aliases, and an alias may contain dots, so an
        # operator whose Agnes is attached to the sandbox network as
        # `agnes.internal` has a WORKING topology this rule reads as public.
        # A refusal needs positive evidence, so ask DNS. Resolving public is
        # that evidence (the domain-instance case this gate exists for);
        # resolving private is a container/alias address and fine; not being
        # able to tell is a warning, never a refusal (Devin Review on #2418).
        scope = chat_config_mod.resolved_host_scope(host)
        if scope == "public":
            log.error(
                "chat.enabled=true with provider=docker but the sandbox rails URL "
                "resolves from %s to %r, a PUBLIC address sandboxes cannot reach: "
                "chat.docker_egress_mode=none puts them on an internal bridge with "
                "no route off the host and no external DNS, so every turn would "
                "fail with a connection error. Set AGNES_INTERNAL_URL to a "
                "container-reachable address (e.g. http://app:8000 under compose, "
                "http://host.docker.internal:8000 on a bare host) — it takes "
                "precedence over SERVER_URL for the chat rails, so the public "
                "origin stays as it is; refusing to spawn ChatManager",
                rails_source_env_var("docker"),
                host,
            )
            return False
        if scope == "unknown":
            log.warning(
                "provider=docker: the sandbox rails URL resolves from %s to %r, "
                "which does not look like a container-reachable address and which "
                "this host could not resolve either. Under "
                "chat.docker_egress_mode=none the sandbox has no route off the "
                "host and no external DNS, so if that name is not a Docker "
                "network alias every turn will fail — verify it, or set "
                "AGNES_INTERNAL_URL to e.g. http://app:8000",
                rails_source_env_var("docker"),
                host,
            )
    if url.lower().startswith("https://"):
        # Not a refusal — a public-CA cert verifies fine from the sandbox —
        # but the common self-hosted shape (reverse proxy with a private-CA
        # cert) fails every brokered call, and even a valid public origin
        # routes sandbox↔Agnes traffic out through the proxy. docs/cloud-chat.md
        # says to prefer the plain-HTTP internal address.
        log.warning(
            "provider=docker: the sandbox rails URL resolves to an https:// "
            "origin (%s). If that certificate is from a private CA the "
            "in-sandbox relay will reject it (no CA-bundle knob) and every "
            "brokered call will fail — prefer AGNES_INTERNAL_URL with the "
            "plain-HTTP internal address (e.g. http://app:8000)",
            url,
        )
    return True


async def _chat_docker_sandbox_ok(chat_config) -> bool:
    """Refuse ``chat.provider=docker`` when the sandbox runner isn't usable.

    Probes the apps-runner sidecar (the only process holding the Docker socket)
    for daemon reachability + the configured image. A present-but-unbuilt setup
    otherwise only surfaces at the first user's spawn.

    Never raises: a transport failure is a refusal with an actionable log line,
    mirroring the other chat boot gates' behavior.
    """
    if not chat_config.enabled:
        return True
    if chat_config.provider != "docker":
        return True
    if os.environ.get("TESTING", "").lower() in ("1", "true"):
        return True
    from app.chat.sandbox_runner_client import SandboxRunnerClient

    image = getattr(chat_config, "docker_image", "") or ""
    try:
        # Short deadline: this runs inline in the lifespan, and the client's
        # 60 s default would stall the whole server start on a black-holing
        # sidecar address — long enough to trip container health checks.
        # 8 s matches the admin test-connections probe for the same sidecar.
        result = await SandboxRunnerClient(timeout=8.0).probe(image)
    except Exception as exc:  # noqa: BLE001 — classify, never break the lifespan
        logging.getLogger("app.main").error(
            "chat.enabled=true with provider=docker but the apps-runner sidecar "
            "is unreachable (%s). Start it with `docker compose --profile apps up "
            "-d apps-runner` (or `python -m services.apps_runner` on a bare host) "
            "and set APPS_RUNNER_URL/APPS_RUNNER_TOKEN; refusing to spawn ChatManager",
            exc,
        )
        return False
    if not result.get("ok"):
        logging.getLogger("app.main").error(
            "chat.enabled=true with provider=docker but the sandbox runner is not "
            "ready: %s. Build the image from app/initial_workspace_default/"
            "docker-sandbox/ and set chat.docker_image; refusing to spawn ChatManager",
            result.get("detail", "unknown"),
        )
        return False
    if type(result.get("container_identity_protocol")) is not int or result["container_identity_protocol"] != 1:
        logging.getLogger("app.main").error(
            "Docker chat requires apps-runner immutable container identity protocol 1; "
            "update apps-runner to the matching application release before adopting the gateway"
        )
        return False
    if type(result.get("metadata_guard_protocol")) is not int or result["metadata_guard_protocol"] != 1:
        logging.getLogger("app.main").error(
            "Docker chat requires apps-runner metadata guard protocol 1; "
            "update apps-runner to the matching application release before adopting the gateway"
        )
        return False
    if getattr(chat_config, "harness", "claude-code") == "copilot":
        contract = result.get("contract_version")
        if not isinstance(contract, int) or isinstance(contract, bool) or contract < 10:
            logging.getLogger("app.main").error(
                "Copilot chat engine requires sandbox contract 10 or newer; update the sandbox image and apps-runner"
            )
            return False
    return True


#: Connect attempts (and the seconds between them) the allowlist gate below
#: gives the egress proxy. Compose creates `app` and `egress-proxy` at the same
#: time, so a single attempt would race the proxy's own bind on a cold boot;
#: three cheap attempts cover that without turning a genuinely absent sidecar
#: into a long stall (an unstarted container's name does not resolve at all, so
#: those attempts fail in milliseconds).
_EGRESS_PROXY_PROBE_ATTEMPTS = 3
_EGRESS_PROXY_PROBE_INTERVAL = 1.0
_EGRESS_PROXY_PROBE_TIMEOUT = 2.0


async def _chat_docker_egress_proxy_ok(chat_config) -> bool:
    """Refuse ``chat.docker_egress_mode=allowlist`` without a reachable proxy.

    Allowlist mode is two halves that must both be running: the app puts every
    sandbox on an ``internal: true`` network with no route off the host, and
    the ``services/egress_proxy`` sidecar — behind the ``chat-docker-egress``
    compose profile — is the only way out of it. Missing the sidecar is
    fail-CLOSED for security, but it used to be *silent*: sandboxes came up
    with zero egress, package installs and allowlisted APIs failed one by one
    inside users' sessions, and nothing named the cause. With the profile
    inactive compose does not even manage the container, so a proxy that
    exited stayed exited and invisible to ``docker compose up -d`` (#1250).

    So an instance configured for allowlist mode must not come up serving chat
    without it. Probed with a TCP connect, not an HTTP request: the proxy
    speaks raw CONNECT/absolute-form and serves no health path — the same
    reason its compose healthcheck is a connect (tests/test_compose_hardening).

    Also the single place the ``egress_compose_mismatches`` warnings are
    emitted for a docker deployment: they answer *which knob is wrong*, which
    is precisely what an operator needs when the probe then refuses, so they
    must precede the refusal rather than only reach the happy path.

    Never raises: a probe failure is a refusal with an actionable log line,
    mirroring the other chat boot gates.
    """
    log = logging.getLogger("app.main")
    if not chat_config.enabled:
        return True
    if chat_config.provider != "docker":
        return True

    from app.chat.config import egress_compose_mismatches

    for _mismatch in egress_compose_mismatches(chat_config):
        log.warning("chat egress: %s", _mismatch)

    if chat_config.docker_egress_mode != "allowlist":
        # `open` (plain bridge) and `none` (internal, by design no way out)
        # have no sidecar in the picture at all — nothing to probe, nothing
        # this gate can say. The default instance never reaches the probe.
        return True
    if os.environ.get("TESTING", "").lower() in ("1", "true"):
        return True

    import asyncio
    from urllib.parse import urlparse

    proxy_url = (getattr(chat_config, "docker_egress_proxy_url", "") or "").strip()
    # The value is handed to sandboxes verbatim as HTTP_PROXY, and proxy env
    # vars are conventionally accepted schemeless (`host:3128`) — so parse that
    # shape too rather than refusing a deployment that actually works.
    fix = (
        "Start it with `docker compose --profile chat-docker-egress up -d egress-proxy` "
        "(a provisioned VM derives that profile from chat.docker_egress_mode itself), or "
        "point chat.docker_egress_proxy_url at an address this process can reach"
    )
    try:
        parsed = urlparse(proxy_url if "//" in proxy_url else f"//{proxy_url}")
        host, port = parsed.hostname or "", parsed.port or 3128
    except ValueError as exc:
        # `.port` — not `urlparse` itself — raises for a non-numeric or
        # out-of-range port, and it raises on ATTRIBUTE ACCESS, which is easy
        # to miss reading this line. Unguarded it escapes the lifespan gate
        # chain and takes the whole instance down (API, admin UI, scheduler)
        # over a chat-only sidecar's URL — the opposite of this gate's
        # contract, which is to refuse chat and leave the rest running.
        log.error(
            "chat.docker_egress_mode=allowlist but chat.docker_egress_proxy_url (%r) is not a "
            "usable address (%s). %s; refusing to spawn ChatManager",
            proxy_url,
            exc,
            fix,
        )
        return False
    if not host:
        log.error(
            "chat.docker_egress_mode=allowlist but chat.docker_egress_proxy_url (%r) has no "
            "host — every sandbox would run with no egress at all. %s; refusing to spawn "
            "ChatManager",
            proxy_url,
            fix,
        )
        return False

    detail = ""
    for _attempt in range(max(1, _EGRESS_PROXY_PROBE_ATTEMPTS)):
        if _attempt:
            await asyncio.sleep(_EGRESS_PROXY_PROBE_INTERVAL)
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port),
                timeout=_EGRESS_PROXY_PROBE_TIMEOUT,
            )
        except Exception as exc:  # noqa: BLE001 — classify, never break the lifespan
            detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            continue
        writer.close()
        # The connect already answered the question; a teardown hiccup is not
        # the proxy being down.
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        return True

    log.error(
        "chat.docker_egress_mode=allowlist but the egress proxy at %s:%s is unreachable (%s). "
        "In allowlist mode the sandbox network is internal — the proxy is the ONLY route out — "
        "so every session would come up with no egress at all. %s; refusing to spawn ChatManager",
        host,
        port,
        detail or "no answer",
        fix,
    )
    return False


from app.api.access import me_router as me_access_router
from app.api.access import router as access_router
from app.api.activity import router as activity_router
from app.api.admin import router as admin_router
from app.api.admin_adoption import router as admin_adoption_router
from app.api.admin_agents import router as admin_agents_router
from app.api.admin_ai_key import router as admin_ai_key_router
from app.api.package_access_requests import router as package_access_requests_router
from app.api.admin_sensitivity_provider_key import router as admin_sensitivity_provider_key_router
from app.api.admin_analytics import router as admin_analytics_router
from app.api.admin_artifact_data_approvals import router as admin_artifact_data_approvals_router
from app.api.admin_artifact_guests import router as admin_artifact_guests_router
from app.api.admin_bigquery_test import router as admin_bigquery_test_router
from app.api.admin_chat import router as admin_chat_router
from app.api.admin_contributed_skills import router as admin_contributed_skills_router
from app.api.admin_dashboard import router as admin_dashboard_router
from app.api.admin_data_app_files_secrets import router as admin_data_app_files_secrets_router
from app.api.admin_data_apps import router as admin_data_apps_router
from app.api.admin_datasource_secrets import router as admin_datasource_secrets_router
from app.api.admin_directory import router as admin_directory_router
from app.api.admin_directory_absences import job_router as directory_absences_job_router
from app.api.admin_directory_absences import router as admin_directory_absences_router
from app.api.admin_unit_groups import router as admin_unit_groups_router
from app.api.admin_directory_imports import job_router as directory_import_job_router
from app.api.admin_directory_imports import router as admin_directory_imports_router
from app.api.admin_directory_review import router as admin_directory_review_router
from app.api.admin_directory_sources import router as admin_directory_sources_router
from app.api.admin_directory_sync import router as admin_directory_sync_router
from app.api.admin_people import router as admin_people_router
from app.api.admin_doctor import router as admin_doctor_router
from app.api.admin_extraction import router as admin_extraction_router
from app.api.admin_graph import legacy_router as admin_graph_legacy_router
from app.api.admin_graph import router as admin_graph_router
from app.api.admin_group_sources import router as admin_group_sources_router
from app.api.admin_group_sources_entra import router as admin_group_sources_entra_router
from app.api.admin_group_sources_google import router as admin_group_sources_google_router
from app.api.admin_issue_triage import router as admin_issue_triage_router
from app.api.admin_jira_secrets import router as admin_jira_secrets_router
from app.api.admin_kai_e2b_key import router as admin_kai_e2b_key_router
from app.api.admin_keboola_test import router as admin_keboola_test_router
from app.api.admin_mcp import router as admin_mcp_router
from app.api.admin_mcp_member_access import router as admin_mcp_member_access_router
from app.api.admin_mcp_source_instructions import router as admin_mcp_source_instructions_router
from app.api.admin_memory_notes import router as admin_memory_notes_router
from app.api.admin_ops_export import router as admin_ops_export_router
from app.api.admin_otlp_headers import router as admin_otlp_headers_router
from app.api.admin_processes import router as admin_processes_router
from app.api.admin_scheduler import router as admin_scheduler_router
from app.api.admin_product_events import router as admin_product_events_router
from app.api.admin_cards import router as admin_cards_router
from app.api.admin_push_secrets import router as admin_push_secrets_router
from app.api.admin_reports import router as admin_reports_router
from app.api.admin_route_compare import router as admin_route_compare_router
from app.api.admin_service_accounts import router as admin_service_accounts_router
from app.api.own_groups import router as own_groups_router
from app.api.service_problems import router as service_problems_router
from app.api.access_policies import router as access_policies_router
from app.api.issue_connectors import admin_router as issue_connectors_admin_router
from app.api.issue_connectors import connector_router as issue_connector_router
from app.api.admin_session_analysis import router as admin_session_analysis_router
from app.api.admin_session_sensitivity import router as admin_session_sensitivity_router
from app.api.admin_session_history import router as admin_session_history_router
from app.api.admin_session_taxonomy import router as admin_session_taxonomy_router
from app.api.admin_session_taxonomy_findings import router as admin_session_taxonomy_findings_router
from app.api.admin_session_taxonomy_health import router as admin_session_taxonomy_health_router
from app.api.admin_sessions import router as admin_sessions_router
from app.api.admin_sharepoint import router as admin_sharepoint_router
from app.api.admin_sharepoint_access import router as admin_sharepoint_access_router
from app.api.admin_sharepoint_labels import router as admin_sharepoint_labels_router
from app.api.admin_sharepoint_server_credentials import router as admin_sharepoint_server_credentials_router
from app.api.sharepoint_sites import admin_router as sharepoint_sites_admin_router
from app.api.sharepoint_sites import router as sharepoint_sites_router
from app.api.admin_slack_secrets import router as admin_slack_secrets_router
from app.api.admin_source_connections import router as source_connections_admin_router
from app.api.admin_source_discovery import router as source_discovery_admin_router
from app.api.admin_sso import router as admin_sso_router
from app.api.admin_support_secrets import router as admin_support_secrets_router
from app.api.admin_google_chat import router as admin_google_chat_router
from app.api.admin_teams_secrets import router as admin_teams_secrets_router
from app.api.admin_telemetry_health import router as admin_telemetry_health_router
from app.api.admin_worker_load import router as admin_worker_load_router
from app.api.admin_telemetry_ingest import router as admin_telemetry_ingest_router
from app.api.admin_upgrade_freeze import router as admin_upgrade_freeze_router
from app.api.admin_usage import router as admin_usage_router
from app.api.admin_usage_summary import router as admin_usage_summary_router
from app.api.admin_user_memory import router as admin_user_memory_router
from app.api.admin_user_sessions import router as admin_user_sessions_router
from app.api.admin_daily_budget import router as admin_daily_budget_router
from app.api.admin_search_key import router as admin_search_key_router
from app.api.admin_voice_secrets import router as admin_voice_secrets_router
from app.api.admin_wallet_secrets import router as admin_wallet_secrets_router
from app.api.admin_workflow_reply_mailbox import router as admin_workflow_reply_mailbox_router
from app.api.agent_builder import router as agent_builder_router
from app.api.agent_builder_page import router as agent_builder_page_router
from app.api.agent_computer import router as agent_computer_router
from app.api.agent_conversations import router as agent_conversations_router
from app.api.agent_credentials import router as agent_credentials_router
from app.api.agent_delegation import router as agent_delegation_router
from app.api.agent_exchanges import router as agent_exchanges_router
from app.api.agent_execution_profile import router as agent_execution_profile_router
from app.api.agent_handoffs import router as agent_handoffs_router
from app.api.agent_instruction_revisions import router as agent_instruction_revisions_router
from app.api.agent_instructions import router as agent_instructions_router
from app.api.chief_of_staff import router as chief_of_staff_router
from app.api.agent_memory import router as agent_memory_router
from app.api.agent_panel import router as agent_panel_router
from app.api.agent_pause import router as agent_pause_router
from app.api.agent_questions import router as agent_questions_router
from app.api.agent_runtime import router as agent_runtime_router
from app.api.agent_runtime import shared_files_router as agent_runtime_shared_files_router
from app.api.agent_schedule_proposals import router as agent_schedule_proposals_router
from app.api.conversational_agents import router as conversational_agents_router
from app.api.agent_settings_changes import router as agent_settings_changes_router
from app.api.agent_settings_changes import undo_router as agent_settings_undo_router
from app.api.chat_connections import router as chat_connections_router
from app.api.agent_schedules import admin_router as agent_schedules_admin_router
from app.api.agent_schedules import own_router as own_schedules_router
from app.api.agent_schedules import router as agent_schedules_router
from app.api.agent_self_settings import router as own_settings_router
from app.api.agent_sessions import router as agent_sessions_router
from app.api.agent_tasks import router as agent_tasks_router
from app.api.agent_templates import router as agent_templates_router
from app.api.agent_tool_approvals import router as agent_tool_approvals_router
from app.api.agent_topics import router as agent_topics_router
from app.api.agent_triggers import public_router as agent_triggers_public_router
from app.api.agent_triggers import router as agent_triggers_router
from app.api.agent_voice import router as agent_voice_router
from app.api.agent_webhooks import router as agent_webhooks_router
from app.api.agents_admin import router as agents_admin_router
from app.api.agnes_features import router as agnes_features_router
from app.api.artifact_actions import router as artifact_actions_router
from app.api.artifact_spaces import router as artifact_spaces_router
from app.api.artifact_comments import router as artifact_comments_router
from app.api.artifact_content_grants import router as artifact_content_grants_router
from app.api.artifact_decisions import router as artifact_decisions_router
from app.api.artifact_editor_assistant import router as artifact_editor_assistant_router
from app.api.artifact_follows import router as artifact_follows_router
from app.api.artifact_recent_opens import router as artifact_recent_opens_router
from app.api.artifact_viewer_state import router as artifact_viewer_state_router
from app.api.artifact_assets import router as artifact_assets_router
from app.api.artifact_pages import router as artifact_pages_router
from app.api.artifact_sheets import router as artifact_sheets_router
from app.api.artifact_edits import router as artifact_edits_router
from app.api.render import router as render_router
from app.api.artifact_starters import router as artifact_starters_router
from app.api.artifact_guests import router as artifact_guests_router
from app.api.artifact_watches import router as artifact_watches_router
from app.api.artifact_working_copies import router as artifact_working_copies_router
from app.api.artifact_thumbs import router as artifact_thumbs_router
from app.api.artifacts import router as artifacts_router
from app.api.artifacts_access_requests import router as artifacts_access_requests_router
from app.api.artifacts_admin import router as artifacts_admin_router
from app.api.artifacts_admin_overview import router as artifacts_admin_overview_router
from app.api.artifacts_handover import router as artifacts_handover_router
from app.api.artifacts_gc import router as artifacts_gc_router
from app.api.artifacts_ownership import router as artifacts_ownership_router
from app.api.artifacts_store_credentials_admin import router as artifacts_store_credentials_admin_router
from app.api.artifacts_usage_telemetry_admin import router as artifacts_usage_telemetry_admin_router
from app.api.attachments import router as attachments_router
from app.api.authoring_suggestions import (
    admin_router as authoring_suggestions_admin_router,
)
from app.api.authoring_suggestions import (
    public_router as authoring_suggestions_public_router,
)
from app.api.bq_metadata_refresh import router as bq_metadata_refresh_router
from app.api.broker import router as broker_router
from app.api.cache_warmup import router as cache_warmup_router
from app.api.cant_answer import router as cant_answer_router
from app.api.catalog import router as catalog_router
from app.api.certification_requests import admin_router as certification_requests_admin_router
from app.api.certification_requests import router as certification_requests_router
from app.api.certified_queries import admin_router as certified_queries_admin_router
from app.api.certified_queries import router as certified_queries_router
from app.api.chat import router as chat_router
from app.api.chat_admin_changes import router as chat_admin_changes_router
from app.api.chat_channel_contributions import router as chat_channel_contributions_router
from app.api.chat_channels import admin_router as chat_channels_admin_router
from app.api.chat_channels import agent_router as chat_channels_agent_router
from app.api.chat_channels import router as chat_channels_router
from app.api.chat_citation import router as chat_citation_router
from app.api.chat_session_files import router as chat_session_files_router
from app.api.chat_uploads import router as chat_uploads_router
from app.api.claude_md import router as claude_md_router
from app.api.cli_artifacts import router as cli_artifacts_router
from app.api.cli_auth import router as cli_auth_router
from app.api.collaborative_artifact import router as collaborative_artifact_router
from app.api.collaborative_seat import router as collaborative_seat_router
from app.api.collaborative_sessions import router as collaborative_sessions_router
from app.api.collection_folder_reindex import router as collection_folder_reindex_router
from app.api.collections import router as collections_router
from app.api.company_decisions import router as company_decisions_router
from app.api.computer_logins import router as computer_logins_router
from app.api.computer_screens import router as computer_screens_router
from app.api.computer_teach import router as computer_teach_router
from app.api.computers import router as computers_router
from app.api.computers_view import router as computers_view_router
from app.api.config_surface import router as config_surface_router
from app.api.connectors import router as connectors_router
from app.api.content_system_examples import router as content_system_examples_router
from app.api.content_systems import router as content_systems_router
from app.api.conversations_export import router as conversations_export_router
from app.api.cowork_bundle import (
    auth_router as cowork_auth_router,
)
from app.api.cowork_bundle import (
    user_router as cowork_user_router,
)
from app.api.data import router as data_router
from app.api.data_apps import router as data_apps_router
from app.api.data_apps_alerts import router as data_apps_alerts_router
from app.api.data_apps_jobs import router as data_apps_jobs_router
from app.api.data_apps_code import router as data_apps_code_router
from app.api.data_apps_collaborators import router as data_apps_collaborators_router
from app.api.data_apps_deployments import router as data_apps_deployments_router
from app.api.data_apps_files import router as data_apps_files_router
from app.api.data_apps_git import router as data_apps_git_router
from app.api.data_apps_proxy import router as data_apps_proxy_router
from app.api.data_apps_query_cost import router as data_apps_query_cost_router
from app.api.data_apps_secrets import router as data_apps_secrets_router
from app.api.data_apps_tables import router as data_apps_tables_router
from app.api.data_apps_views import router as data_apps_views_router
from app.api.data_apps_usage import router as data_apps_usage_router
from app.api.data_packages import router as data_packages_router
from app.api.db_state import router as db_state_router
from app.api.decision_requests import router as decision_requests_router
from app.api.design_systems import admin_router as design_systems_admin_router
from app.api.design_systems import router as design_systems_router
from app.api.desktop_artifacts import router as desktop_artifacts_router
from app.api.directory import router as directory_router
from app.api.people import router as people_router
from app.api.capabilities import router as capabilities_router
from app.api.people_corrections import router as people_corrections_router
from app.api.documentation import router as documentation_router
from app.api.entity_builder import router as entity_builder_router
from app.api.glossary import router as glossary_router
from app.api.graph import admin_router as graph_admin_router
from app.api.graph import legacy_admin_router as graph_legacy_admin_router
from app.api.graph import legacy_router as graph_legacy_router
from app.api.graph import router as graph_router
from app.api.help_records import router as help_records_router
from app.api.capability_evidence import router as capability_evidence_router
from app.api.health import router as health_router
from app.api.home import router as home_api_router
from app.api.home_brief import router as home_brief_router
from app.api.home_day import router as home_day_router
from app.api.home_layout import router as home_layout_router
from app.api.home_pins import router as home_pins_router
from app.api.nav_pins import router as nav_pins_router
from app.api.data_apps_signals import router as data_apps_signals_router
from app.api.monitoring import router as monitoring_router
from app.api.initial_workspace import router as initial_workspace_router
from app.api.issues import router as issues_router
from app.api.jira_webhooks import router as jira_webhooks_router
from app.api.jobs import router as jobs_router
from app.api.kai import router as kai_router
from app.api.keboola_semantic_layer_refresh import router as keboola_semantic_layer_refresh_router
from app.api.knowledge_digests import router as knowledge_digests_router
from app.api.knowledge_memory import router as knowledge_memory_router
from app.api.knowledge_topics import router as knowledge_topics_router
from app.api.knowledge_reports import router as knowledge_reports_router
from app.api.knowledge_repository import admin_router as knowledge_repository_admin_router
from app.api.knowledge_repository import router as knowledge_repository_router
from app.api.knowledge_repository_git import router as knowledge_repository_git_router
from app.api.knowledge_repository_shares import router as knowledge_repository_shares_router
from app.api.shared_knowledge import router as shared_knowledge_router
from app.api.knowledge_search import router as knowledge_search_router
from app.api.library import router as library_router
from app.api.library_collection import router as library_collection_router
from app.api.library_collection_file import router as library_collection_file_router
from app.api.llms_txt import router as llms_txt_router
from app.api.login_options import router as login_options_router
from app.api.marketplace import router as marketplace_router
from app.api.marketplaces import router as marketplaces_router
from app.api.mcp_builder import router as mcp_builder_router
from app.api.mcp_connect import router as mcp_connect_router
from app.api.mcp_http import make_sse_app as _make_mcp_sse_app
from app.api.mcp_oauth_connect import router as mcp_oauth_connect_router
from app.api.mcp_passthrough import router as mcp_passthrough_router
from app.api.mcp_per_table import router as mcp_per_table_router
from app.api.mcp_streamable import _make_streamable_app as _make_mcp_streamable_app
from app.api.mcp_streamable import _mcp_oauth_discovery_routes
from app.api.mcp_streamable import mount_root_route as _mcp_streamable_mount_root_route
from app.api.mcp_user_secrets import router as mcp_user_secrets_router
from app.api.me import router as me_router
from app.api.me_conversations import router as me_conversations_router
from app.api.me_memory import router as me_memory_router
from app.api.me_phone_numbers import router as me_phone_numbers_router
from app.api.me_preferences import router as me_preferences_router
from app.api.me_product_events import router as me_product_events_router
from app.api.me_session_ratings import router as me_session_ratings_router
from app.api.me_stats import router as me_stats_router
from app.api.memory import router as memory_router
from app.api.memory_domain_suggestions import (
    admin_router as memory_domain_suggestions_admin_router,
)
from app.api.memory_domain_suggestions import (
    public_router as memory_domain_suggestions_public_router,
)
from app.api.memory_domains import router as memory_domains_router
from app.api.memory_open_questions import curated_router as memory_curated_questions_router
from app.api.memory_open_questions import improvements_router as memory_improvements_router
from app.api.memory_open_questions import router as memory_open_questions_router
from app.api.memory_question_offers import router as memory_question_offers_router
from app.api.memory_question_asks import router as memory_question_asks_router
from app.api.decision_offers import router as decision_offers_router
from app.api.memory_source_gaps import router as memory_source_gaps_router
from app.api.memory_received import router as memory_received_router
from app.api.brain_pages import router as brain_pages_router
from app.api.memory_review import admin_router as memory_review_admin_router
from app.api.memory_review import router as memory_review_router
from app.api.memory_signals import router as memory_signals_router
from app.api.metadata import router as metadata_router
from app.api.metric_approvals import admin_router as metric_approvals_admin_router
from app.api.metric_approvals import router as metric_approvals_router
from app.api.metric_owner_waiting import router as metric_owner_waiting_router
from app.api.metrics import router as metrics_router
from app.api.my_stack import router as my_stack_router
from app.api.news import reader_router as news_reader_router
from app.api.news import router as news_router
from app.api.notifications_inbox import router as notifications_inbox_router
from app.api.notifications_ws import router as notifications_ws_router
from app.api.observability import router as observability_router
from app.api.ontology import router as ontology_router
from app.api.otlp import router as otlp_router
from app.api.package_builder import router as package_builder_router  # data-package builder turns
from app.api.page_data import router as page_data_router
from app.api.prompts import router as prompts_router
from app.api.push_devices import opened_router as push_opened_router
from app.api.push_devices import router as push_devices_router
from app.api.query import router as query_router
from app.api.query_hybrid import router as query_hybrid_router
from app.api.recipes import (
    admin_router as recipes_admin_router,
)
from app.api.recipes import (
    public_router as recipes_public_router,
)
from app.api.scripts import router as scripts_router
from app.api.semantic_annotations import router as semantic_annotations_router
from app.api.semantic_dataset_links import router as semantic_dataset_links_router
from app.api.semantic_feedback import router as semantic_feedback_router
from app.api.semantic_layer_coverage import router as semantic_layer_coverage_router
from app.api.semantic_model_builder import router as semantic_model_builder_router  # semantic-model builder turns
from app.api.semantic_models import router as semantic_models_router
from app.api.semantic_sources_refresh import router as semantic_sources_refresh_router
from app.api.settings import router as settings_router
from app.api.setup_advanced import router as setup_advanced_router
from app.api.setup_install import router as setup_install_router
from app.api.share_requests_admin import router as share_requests_admin_router  # C6: agent-share approval queue
from app.api.scim import router as scim_router
from app.api.scim import scim_error_handler
from src.directory.scim import ScimError
from app.api.sharepoint_webhooks import router as sharepoint_webhooks_router
from app.api.sharing import router as sharing_router
from app.api.slack import router as slack_router
from app.api.teams import router as teams_router
from app.api.source_credentials import router as source_credentials_router
from app.api.stack import router as stack_router
from app.api.stack_views import router as stack_views_router
from app.api.standing_instructions import router as standing_instructions_router
from app.api.store import router as store_router
from app.api.store_lint_admin import router as store_lint_admin_router
from app.api.support import router as support_router
from app.api.sync import router as sync_router
from app.api.telegram import router as telegram_router
from app.api.tokens import admin_router as tokens_admin_router
from app.api.tokens import router as tokens_router
from app.api.ui_previews import router as ui_previews_router
from app.api.upload import router as upload_router
from app.api.uploads import router as admin_uploads_router
from app.api.users import router as users_router
from app.api.v2_catalog import router as v2_catalog_router
from app.api.v2_marketplace import router as v2_marketplace_router
from app.api.v2_sample import router as v2_sample_router
from app.api.v2_scan import router as v2_scan_router
from app.api.v2_schema import router as v2_schema_router
from app.api.voice_browser import router as voice_browser_router
from app.api.voice_browser import ws_router as voice_browser_ws_router
from app.api.voice_twilio import router as voice_twilio_router
from app.api.voice_twilio import ws_router as voice_twilio_ws_router
from app.api.wallet_access import router as wallet_access_router
from app.api.wallet_finance import router as wallet_finance_router
from app.api.wallet_finance_access import router as wallet_finance_access_router
from app.api.wallet_history import router as wallet_history_router
from app.api.wallet_mandates import router as wallet_mandates_router
from app.api.wallet_notice_settings import router as wallet_notice_settings_router
from app.api.wallet_purchases import router as wallet_purchases_router
from app.api.wallet_reports import router as wallet_reports_router
from app.api.web_telemetry import router as web_telemetry_router
from app.api.welcome import router as welcome_router
from app.api.whats_new import router as whats_new_router
from app.api.workflow_approvals import router as workflow_approvals_router
from app.api.workflow_event_webhooks import router as workflow_event_webhooks_router
from app.api.workflow_recipients import router as workflow_recipients_router
from app.api.workflow_forms import router as workflow_forms_router
from app.api.workflow_run_card import router as workflow_run_card_router
from app.api.workflow_runs import router as workflow_runs_router
from app.api.workflow_tasks import router as workflow_tasks_router
from app.api.workflow_triggers import public_router as workflow_triggers_public_router
from app.api.workflow_triggers import router as workflow_triggers_router
from app.api.workflows import designer_router as workflow_designer_router
from app.api.workflows import router as workflows_router
from app.api.workflows_authority import router as workflows_authority_router
from app.api.workflows_authority import safety_router as workflows_safety_router
from app.api.workflows_bpmn import router as workflows_bpmn_router
from app.api_paths import API_PATH_PREFIXES
from app.auth.mcp_oauth import make_consent_routes as _make_mcp_consent_routes
from app.auth.rate_limit import (
    RateLimitExceeded as _AuthRateLimitExceeded,
)
from app.auth.rate_limit import (
    _rate_limit_exceeded_handler as _auth_rate_limit_handler,
)
from app.auth.rate_limit import (
    limiter as _auth_rate_limiter,
)
from app.auth.router import router as auth_router
from app.instance_config import get_slack_transport
from app.marketplace_server.git_router import router as marketplace_git_router
from app.marketplace_server.router import router as marketplace_server_router
from app.web.server_routes import router as web_router
from app.web.spa import install_shell_catch_all
from services.slack_bot.socket_mode_client import (
    SocketModeDispatcher,
    socket_mode_preflight,
    socket_mode_runtime_preflight,
)

logger = logging.getLogger(__name__)


def _maybe_rebuild_on_boot() -> bool:
    """When AGNES_REBUILD_ON_BOOT=1, ATTACH all baked extracts and build
    master views before serving. For images that ship baked data and have
    no scheduler (ephemeral/demo). Returns True if a rebuild ran.

    Blocking by design: the dataset is small and baked, and views must
    exist before the first request. Soft-fails (logs) so a corrupt extract
    never wedges boot.
    """
    if os.environ.get("AGNES_REBUILD_ON_BOOT", "").lower() not in ("1", "true"):
        return False
    try:
        from src.orchestrator import SyncOrchestrator

        SyncOrchestrator().rebuild()
        logger.info("AGNES_REBUILD_ON_BOOT: master views rebuilt from baked extracts")
        return True
    except Exception:
        logger.exception("AGNES_REBUILD_ON_BOOT rebuild failed (non-fatal)")
        return False


async def _start_slack_socket_transport(app) -> None:
    """If chat.slack.transport=socket, start one Socket Mode WS behind
    fail-closed gates. On any miss -> log + leave Slack HTTP-only; never
    crash and never start a dead WS.

    Once a process passes those gates, it races every other
    Role.GATEWAY replica for the `slack-socket-mode` leader lease (see
    app/coordination/leases.py) — Slack's Socket Mode protocol allows
    multiple concurrent WS connections per app, but each delivers a
    disjoint slice of at-least-once events, so multiple replicas
    dispatching independently would double-handle events. The lease
    task is stashed on app.state for shutdown (cancelling it runs the
    lease's own stop()+release() path — see the lifespan teardown
    below).

    FLUSHALL story: if the coordination backend loses its state (Redis
    FLUSHALL/restart, or an outage outliving one ttl_s), this replica's
    lease renew fails -> the dispatcher is stopped -> the lease loop
    re-enters acquire-polling -> some gateway replica (maybe this one)
    re-acquires and reconnects within one ttl_s. In the default `memory`
    backend (single-process) this never happens — the lease is
    process-local and always immediately acquired, so behavior is
    unchanged from before leases existed.
    """
    from app.roles import Role, role_enabled

    app.state.slack_socket_dispatcher = None
    app.state.slack_socket_lease_task = None
    if not role_enabled(Role.GATEWAY):
        logger.info("slack socket mode: skipped (not a gateway-role process)")
        return
    if get_slack_transport() != "socket":
        return
    ok, reason = socket_mode_runtime_preflight(workers=_uvicorn_workers(), backend=_chat_coordination_backend())
    if not ok:
        logger.error("Slack Socket Mode disabled: %s", reason)
        return

    lease_ttl_s = _SLACK_LEASE_TTL_S
    if not hasattr(app.state, "slack_socket_wake"):
        app.state.slack_socket_wake = asyncio.Event()
    app.state.slack_socket_supervisor = None

    async def _start() -> None:
        app.state.slack_socket_supervisor = asyncio.create_task(
            _supervise_slack_dispatcher(app, deadline_s=lease_ttl_s), name="slack-socket-supervisor"
        )

    async def _stop() -> None:
        supervisor = app.state.slack_socket_supervisor
        if supervisor is not None:
            supervisor.cancel()
            await _settle(supervisor)
        app.state.slack_socket_supervisor = None

    from app.coordination.leases import default_holder_id, run_with_lease

    app.state.slack_socket_lease_task = asyncio.create_task(
        run_with_lease("slack-socket-mode", default_holder_id(), ttl_s=lease_ttl_s, start=_start, stop=_stop),
        name="slack-socket-lease",
    )
    await asyncio.sleep(0)


def _slack_recheck_s() -> float:
    from app.instance_config import SLACK_RECHECK_MAX_SECONDS, get_value

    raw = get_value("chat", "slack_recheck_seconds", default=15)
    if not isinstance(raw, int) or isinstance(raw, bool) or not 0 < raw <= SLACK_RECHECK_MAX_SECONDS:
        logger.warning(
            "chat.slack_recheck_seconds=%r is not an integer from 1 to %s; using 15", raw, SLACK_RECHECK_MAX_SECONDS
        )
        return 15.0
    return float(raw)


_SLACK_LEASE_TTL_S = 15
_SLACK_READ_BOUND_S = _SLACK_LEASE_TTL_S / 3


def _uvicorn_workers() -> int:
    try:
        return int(os.environ.get("UVICORN_WORKERS", "1"))
    except ValueError:
        return 1


def _read_slack_socket_tokens(timeout_s: float) -> tuple[str, str]:
    return _read_slack_secret_bounded("SLACK_APP_TOKEN", timeout_s), _read_slack_secret_bounded(
        "SLACK_BOT_TOKEN", timeout_s
    )


def _read_slack_secret_bounded(name: str, timeout_s: float) -> str:
    from services.slack_bot.secrets import read_slack_secret
    from src.db_pg import bounded_statements

    with bounded_statements(int(timeout_s * 1000)):
        return read_slack_secret(name) or ""


async def _settle(task: asyncio.Future, *, timeout_s: float | None = None) -> bool:
    loop = asyncio.get_running_loop()
    deadline = None if timeout_s is None else loop.time() + timeout_s
    caller_cancelled = False
    while not task.done():
        remaining = None if deadline is None else deadline - loop.time()
        if remaining is not None and remaining <= 0:
            break
        try:
            await asyncio.wait({task}, timeout=remaining)
        except asyncio.CancelledError:
            caller_cancelled = True
    if task.done() and not task.cancelled():
        failure = task.exception()
        if caller_cancelled and failure is not None:
            logger.error("background cleanup failed while its caller was cancelled", exc_info=failure)
    if caller_cancelled:
        raise asyncio.CancelledError
    return task.done()


async def _stop_dispatcher(dispatcher, *, timeout_s: float) -> None:
    stopping = asyncio.ensure_future(dispatcher.stop())
    if not await _settle(stopping, timeout_s=timeout_s):
        logger.error("Slack Socket Mode dispatcher did not stop within %ss; abandoning it", timeout_s)
        return
    if not stopping.cancelled() and stopping.exception() is not None:
        logger.error("Slack Socket Mode dispatcher stop failed", exc_info=stopping.exception())


async def _connect_slack_dispatcher(app, app_token: str, bot_token: str, *, timeout_s: float) -> None:
    dispatcher = SocketModeDispatcher(app=app, app_token=app_token, bot_token=bot_token)
    try:
        await asyncio.wait_for(dispatcher.start(), timeout_s)
    except BaseException:
        await _stop_dispatcher(dispatcher, timeout_s=timeout_s)
        raise
    app.state.slack_socket_dispatcher = dispatcher


async def _disconnect_slack_dispatcher(app, *, timeout_s: float) -> None:
    dispatcher = getattr(app.state, "slack_socket_dispatcher", None)
    if dispatcher is None:
        return
    try:
        await _stop_dispatcher(dispatcher, timeout_s=timeout_s)
    finally:
        app.state.slack_socket_dispatcher = None


async def _hand_off_slack_lease(app, *, backoff_s: float) -> None:
    task = getattr(app.state, "slack_socket_lease_task", None)
    app.state.slack_socket_lease_task = None
    if task is not None:
        task.cancel()
        await _settle(task)
    await asyncio.sleep(backoff_s)
    if not getattr(app.state, "slack_socket_closed", False):
        await _start_slack_socket_transport(app)


async def _slack_dispatcher_connected(dispatcher) -> bool:
    probe = getattr(dispatcher, "is_connected", None)
    if probe is None:
        return True
    try:
        return bool(await probe())
    except Exception:
        logger.exception("Slack Socket Mode health check failed")
        return False


async def _supervise_slack_dispatcher(app, *, deadline_s: float) -> None:
    connected_tokens: tuple[str, str] | None = None
    unhealthy_since: float | None = None
    refused_reason = ""
    wake: asyncio.Event = app.state.slack_socket_wake
    loop = asyncio.get_running_loop()
    probe_s = deadline_s / 3
    next_read_at = loop.time()
    next_probe_at = loop.time()
    woken = True
    app.state.slack_socket_token_generation = getattr(app.state, "slack_socket_token_generation", 0) + 1

    def _hand_off(backoff_s: float = deadline_s) -> None:
        if not getattr(app.state, "slack_socket_closed", False):
            app.state.slack_socket_handoff = asyncio.create_task(
                _hand_off_slack_lease(app, backoff_s=backoff_s), name="slack-socket-handoff"
            )

    def _vault_unreadable(message: str) -> None:
        if getattr(app.state, "slack_socket_vault_failing", False):
            logger.debug(message)
        else:
            logger.error(message)
        app.state.slack_socket_vault_failing = True

    try:
        while True:
            recheck_s = _slack_recheck_s()
            fresh: tuple[str, str] | None = None
            fresh_generation = 0
            pending = getattr(app.state, "slack_socket_token_read", None)
            read_task = pending[0] if pending is not None else None
            if read_task is not None and read_task.done():
                app.state.slack_socket_token_read = None
                current = pending[1] == app.state.slack_socket_token_generation and not read_task.cancelled()
                try:
                    result = None if read_task.cancelled() else read_task.result()
                    if current:
                        fresh = result
                        fresh_generation = pending[1]
                        next_read_at = loop.time() + recheck_s
                        app.state.slack_socket_vault_failing = False
                except Exception:
                    if current and app.state.slack_socket_dispatcher is None:
                        _vault_unreadable("Slack Socket Mode: the vault could not be read; releasing the lease")
                        _hand_off(max(deadline_s, recheck_s))
                        return
                    _vault_unreadable("Slack Socket Mode: the vault could not be read; keeping the current connection")
                    if current:
                        next_read_at = loop.time() + recheck_s
                if not current:
                    woken = True
                read_task = None
            if read_task is None and (woken or loop.time() >= next_read_at):
                read_task = asyncio.ensure_future(asyncio.to_thread(_read_slack_socket_tokens, probe_s))
                read_task.add_done_callback(lambda done: done.cancelled() or done.exception())
                app.state.slack_socket_token_read = (read_task, app.state.slack_socket_token_generation, loop.time())
                woken = False
            if fresh is not None and fresh != connected_tokens:
                ok, reason = socket_mode_preflight(
                    workers=_uvicorn_workers(),
                    app_token=fresh[0],
                    bot_token=fresh[1],
                    backend=_chat_coordination_backend(),
                )
                await _disconnect_slack_dispatcher(app, timeout_s=deadline_s)
                connected_tokens = None
                unhealthy_since = None
                if not ok:
                    if reason != refused_reason:
                        logger.error("Slack Socket Mode off: %s", reason)
                    refused_reason = reason
                elif fresh_generation != app.state.slack_socket_token_generation:
                    woken = True
                else:
                    refused_reason = ""
                    try:
                        await _connect_slack_dispatcher(app, *fresh, timeout_s=deadline_s)
                        connected_tokens = fresh
                    except Exception:
                        logger.exception("Slack Socket Mode connect failed; releasing the lease for %ss", deadline_s)
                        _hand_off()
                        return
            dispatcher = app.state.slack_socket_dispatcher
            if dispatcher is not None and loop.time() >= next_probe_at:
                next_probe_at = loop.time() + probe_s
                now = loop.time()
                if await _slack_dispatcher_connected(dispatcher):
                    unhealthy_since = None
                elif unhealthy_since is None:
                    unhealthy_since = now
                elif now - unhealthy_since >= deadline_s:
                    logger.error("Slack Socket Mode has not reconnected; releasing the lease")
                    _hand_off()
                    return
            deadlines = []
            if app.state.slack_socket_dispatcher is not None:
                deadlines.append(next_probe_at)
            if read_task is not None:
                stalled_at = app.state.slack_socket_token_read[2] + deadline_s
                if loop.time() >= stalled_at:
                    abandoned = getattr(app.state, "slack_socket_abandoned_read", None)
                    if abandoned is None or abandoned.done():
                        app.state.slack_socket_abandoned_read = read_task
                        app.state.slack_socket_token_read = None
                        read_task = None
                        woken = True
                    if app.state.slack_socket_dispatcher is None:
                        _vault_unreadable("Slack Socket Mode: the vault read is not finishing; releasing the lease")
                        _hand_off(max(deadline_s, recheck_s))
                        return
                    _vault_unreadable(
                        "Slack Socket Mode: the vault read is not finishing; keeping the current connection"
                    )
                else:
                    deadlines.append(stalled_at)
            if read_task is None:
                deadlines.append(next_read_at)
            timeout_s = max(0.0, min(deadlines) - loop.time()) if deadlines else None
            wake_waiter = asyncio.ensure_future(wake.wait())
            waiters = {wake_waiter} if read_task is None else {wake_waiter, read_task}
            try:
                await asyncio.wait(waiters, timeout=timeout_s, return_when=asyncio.FIRST_COMPLETED)
            finally:
                wake_waiter.cancel()
            if wake.is_set():
                woken = True
                wake.clear()
    except Exception:
        logger.exception("Slack Socket Mode supervisor failed; releasing the lease")
        _hand_off()
    finally:
        await _disconnect_slack_dispatcher(app, timeout_s=deadline_s)


async def _close_slack_socket_transport(app) -> None:
    app.state.slack_socket_closed = True
    handoff = getattr(app.state, "slack_socket_handoff", None)
    app.state.slack_socket_handoff = None
    if handoff is not None:
        handoff.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await handoff
    unsubscribe = getattr(app.state, "slack_secrets_unsubscribe", None)
    app.state.slack_secrets_unsubscribe = None
    if unsubscribe is not None:
        try:
            unsubscribe()
        except Exception:
            logger.exception("slack-secrets-changed unsubscribe failed (non-fatal)")
    reconciler = getattr(app.state, "slack_identity_reconciler", None)
    app.state.slack_identity_reconciler = None
    if reconciler is not None:
        reconciler.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reconciler
    task = getattr(app.state, "slack_socket_lease_task", None)
    app.state.slack_socket_lease_task = None
    if task is not None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    supervisor = getattr(app.state, "slack_socket_supervisor", None)
    app.state.slack_socket_supervisor = None
    if supervisor is not None:
        supervisor.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await supervisor


async def _reconcile_slack_bot_identity(app, initial_identity: tuple[str, int, str] | None = None) -> None:
    from services.slack_bot.identity import resolve_bot_user_id

    resolved_for: str | None = None
    resolved_generation: int | None = None
    resolved_identity: str | None = None
    if initial_identity is not None:
        token, generation, identity = initial_identity
        if identity and identity == app.state.slack_bot_user_id:
            resolved_for = token
            resolved_generation = generation
            resolved_identity = identity
    pending_identity: tuple[str, int, str] | None = None
    vault_failing = False
    wake: asyncio.Event = app.state.slack_identity_wake
    while True:
        generation = getattr(app.state, "slack_socket_token_generation", 0)
        try:
            bot_token = await asyncio.to_thread(_read_slack_secret_bounded, "SLACK_BOT_TOKEN", _SLACK_READ_BOUND_S)
            vault_failing = False
        except Exception:
            if not vault_failing:
                logger.warning("Slack bot user id not refreshed: the vault could not be read")
            vault_failing = True
            bot_token = None
        if generation != getattr(app.state, "slack_socket_token_generation", 0):
            continue
        if pending_identity is not None:
            token, token_generation, identity = pending_identity
            pending_identity = None
            if bot_token == token and generation == token_generation:
                app.state.slack_bot_user_id = identity
                resolved_for = token
                resolved_generation = generation
                resolved_identity = identity
        if bot_token is not None and (bot_token != resolved_for or generation != resolved_generation):
            if bot_token != resolved_for:
                app.state.slack_bot_user_id = None
                resolved_for = None
                resolved_generation = None
                resolved_identity = None
            elif resolved_identity and app.state.slack_bot_user_id is None:
                app.state.slack_bot_user_id = resolved_identity
            if not bot_token:
                resolved_for = bot_token
                resolved_generation = generation
            else:
                resolved = await resolve_bot_user_id(bot_token)
                if resolved:
                    pending_identity = (bot_token, generation, resolved)
                    continue
                else:
                    logger.warning("Slack bot user id could not be refreshed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(wake.wait(), _slack_recheck_s())
        wake.clear()


def _follow_slack_secret_changes(app, *, initial_identity: tuple[str, str] | None = None) -> None:
    from app.coordination.factory import coordination
    from services.slack_bot.secrets import SLACK_SECRETS_CHANGED_CHANNEL

    loop = asyncio.get_running_loop()
    app.state.slack_identity_wake = asyncio.Event()
    initial_binding = (
        (initial_identity[0], getattr(app.state, "slack_socket_token_generation", 0), initial_identity[1])
        if initial_identity is not None
        else None
    )
    app.state.slack_identity_reconciler = loop.create_task(
        _reconcile_slack_bot_identity(app, initial_binding), name="slack-identity-reconciler"
    )

    def _apply_slack_secret_change(changed_name: str) -> None:
        if getattr(app.state, "slack_socket_closed", False):
            return
        if changed_name == "SLACK_SIGNING_SECRET":
            return
        app.state.slack_socket_token_generation = getattr(app.state, "slack_socket_token_generation", 0) + 1
        if changed_name != "SLACK_APP_TOKEN":
            app.state.slack_bot_user_id = None
        for name in ("slack_socket_wake", "slack_identity_wake"):
            wake = getattr(app.state, name, None)
            if wake is not None:
                wake.set()

    def _on_slack_secrets_changed(message: str) -> None:
        loop.call_soon_threadsafe(_apply_slack_secret_change, message)

    app.state.slack_secrets_unsubscribe = coordination().subscribe(
        SLACK_SECRETS_CHANGED_CHANNEL, _on_slack_secrets_changed
    )


def _state_checkpoint_interval_s() -> float:
    """Interval for the periodic system.duckdb CHECKPOINT task (#710).

    ``AGNES_STATE_CHECKPOINT_INTERVAL_S`` env override; default 300 s.
    ``0`` (or any non-positive value) disables the task. Unparsable
    values fall back to the default rather than silently disabling a
    durability safeguard.
    """
    raw = os.environ.get("AGNES_STATE_CHECKPOINT_INTERVAL_S")
    if raw is None or raw.strip() == "":
        return 300.0
    try:
        interval = float(raw)
    except ValueError:
        logger.warning("AGNES_STATE_CHECKPOINT_INTERVAL_S=%r is not a number; using default 300s", raw)
        return 300.0
    if not math.isfinite(interval):
        # nan would silently disable the task (max(nan, 0) is nan, nan > 0 is
        # False) and inf would sleep forever — both defeat a durability
        # safeguard, so treat them like unparsable input.
        logger.warning("AGNES_STATE_CHECKPOINT_INTERVAL_S=%r is not finite; using default 300s", raw)
        return 300.0
    return max(interval, 0.0)


async def _state_checkpoint_loop(interval_s: float) -> None:
    """Periodically fold the system.duckdb WAL into the main file (#710),
    and — on the cadence configured separately — refresh the rolling
    recovery snapshot (#380).

    The app's long-lived singleton connection makes DuckDB defer its own
    threshold checkpoint indefinitely, so without this loop the state-DB
    WAL grows unbounded between graceful restarts (observed: 18.7 MB /
    2 days on prod) and a non-graceful exit puts days of user/PAT/grant
    writes at the mercy of a cross-version WAL replay. CHECKPOINT runs in
    a worker thread — it can block while DuckDB flushes a large WAL.
    Threaded calls go through ``to_thread_drain_on_cancel`` so shutdown
    cancellation waits for an in-flight CHECKPOINT/read instead of letting
    the lifespan's ``close_system_db()`` race it (see that helper's
    docstring in ``app/api/health_probes.py``).

    ``refresh_rolling_snapshot`` piggybacks on this same tick rather than
    getting its own loop/timer: it needs the identical locking discipline
    (the app's own ``system.duckdb`` singleton, never a second connection),
    so reusing this loop is both the simplest wiring and the only safe one.
    It self-gates on its own (much coarser) cadence — see
    ``backups.rolling_snapshot_interval_hours`` — so most ticks here no-op
    for it in a single mtime check.
    """
    from app.api.health_probes import to_thread_drain_on_cancel
    from app.secrets import reapply_all_overlay_tokens_from_vault
    from src.db import checkpoint_operational_db, checkpoint_system_db, refresh_rolling_snapshot

    while True:
        await asyncio.sleep(interval_s)
        try:
            await to_thread_drain_on_cancel(checkpoint_system_db)
            # operational.duckdb is a second long-lived singleton with the same
            # unbounded-WAL exposure; both accessors no-op when their singleton
            # isn't open, so this is cheap on every backend.
            await to_thread_drain_on_cancel(checkpoint_operational_db)
        except Exception:
            # checkpoint_*_db already swallow DB errors; this guards the loop
            # itself (e.g. to_thread failure) so it never dies.
            logger.exception("state-checkpoint tick failed; loop continues")
        try:
            # No-ops instantly on a Postgres-state instance, when no
            # system.duckdb singleton is open yet, or when the rolling
            # snapshot is still within its configured cadence — the
            # EXPORT DATABASE cost only actually runs on the (rare) stale tick.
            await to_thread_drain_on_cancel(refresh_rolling_snapshot)
        except Exception:
            logger.exception("rolling-snapshot refresh tick failed; loop continues")
        try:
            # Belt-and-braces piggyback (wave 2C task 6): re-apply every
            # env_overlay/* vault row to os.environ on every tick. Covers a
            # replica that missed the env-overlay-changed pub/sub event (e.g.
            # it wasn't subscribed yet, or a Redis FLUSHALL dropped it) — see
            # app.secrets.persist_overlay_token's FLUSHALL note. Cheap:
            # no-ops instantly when the vault isn't configured, otherwise one
            # small indexed table scan plus a handful of decrypts.
            await to_thread_drain_on_cancel(reapply_all_overlay_tokens_from_vault)
        except Exception:
            logger.exception("vault overlay periodic re-read failed; loop continues")


def _on_cache_invalidate(message: str) -> None:
    """Coordination-backend subscriber for the ``cache-invalidate`` channel
    (wave 2C) — drops THIS process's local v2 catalog/schema/sample TTL
    caches to mirror a table-registry mutation handled by (usually) another
    api-serving replica.

    ``message`` is ``json.dumps({"scope": "table"|"all", "table": <id or
    None>})`` — see ``app.api.v2_catalog._publish_cache_invalidate``. Routes
    into ``v2_catalog.invalidate_for_table`` / ``invalidate_all`` with
    ``_publish=False`` so reacting to an incoming event never re-publishes
    it — no echo loop back onto the channel (the process that originated
    the invalidation already cleared its own caches before publishing).
    """
    import json

    try:
        payload = json.loads(message)
    except (ValueError, TypeError):
        logger.warning("cache-invalidate: unparseable message %r", message)
        return

    from app.api import v2_catalog

    scope = payload.get("scope")
    if scope == "all":
        v2_catalog.invalidate_all(_publish=False)
    elif scope == "table":
        table = payload.get("table")
        if table:
            v2_catalog.invalidate_for_table(table, _publish=False)
    else:
        logger.warning("cache-invalidate: unknown scope %r", scope)


def _on_env_overlay_changed(env_name: str) -> None:
    """Coordination-backend subscriber for the ``env-overlay-changed``
    channel (wave 2C task 6) — re-reads ``env_name``'s current value from
    the control-plane vault and re-applies it to THIS process's
    ``os.environ``, so an admin rotating a marketplace PAT / chat-sandbox
    key on one api-serving replica propagates to every other
    api/worker/gateway replica without a restart.

    ``message`` is the bare env var name (see
    ``app.secrets.persist_overlay_token``'s vault-write path) — unlike
    ``cache-invalidate`` there's no JSON envelope to parse. Log-and-continue:
    a lookup failure here (vault key rotated mid-flight, transient DB
    hiccup) must not crash the subscriber dispatch loop — the periodic
    belt-and-braces sweep in ``_state_checkpoint_loop`` will retry.
    """
    from app.secrets import reapply_overlay_token_from_vault

    try:
        reapply_overlay_token_from_vault(env_name)
    except Exception:
        logger.exception("env-overlay-changed handler failed for %s (non-fatal)", env_name)


def _register_ducklake_readyz_check() -> None:
    """Register the DuckLake ``/readyz`` check (``app.api.health_probes``)
    UNCONDITIONALLY when the analytics backend is ``ducklake`` — i.e.
    independent of whether the best-effort reader warm-up in the lifespan
    (right after this call) succeeds.

    Why unconditional (wave-2G Task 5 review carry-over, finding 4): this
    registration used to happen only *after* the warm-up call
    (``get_ducklake_read().close()``) had already succeeded, inside the
    same ``try`` block. The single most likely failure window — the
    Postgres catalog not yet reachable at boot (e.g. a rolling deploy
    racing the catalog's own restart) — hit that block's ``except``
    branch, which swallowed the warm-up failure AND skipped registration
    in the same step. The result: a replica whose DuckLake attach is
    actually broken reported ``/readyz`` as fully ready (no ``"ducklake"``
    entry ever appeared in ``failed_checks`` because the check was never
    registered at all), so the load balancer kept routing traffic to
    it — exactly the failure this check exists to surface. Registering
    here, before any warm-up attempt, means a later periodic ``/readyz``
    poll still catches a catalog that was unreachable at boot (and
    recovers if it comes back, or correctly keeps the replica out of
    rotation if it never does).

    The check function itself is a cheap liveness probe: it calls
    :func:`src.ducklake_session.get_ducklake_read` directly (which opens
    the singleton lazily if the warm-up below never ran or failed) and
    issues ``SELECT 1`` on the returned cursor — safe to call whether or
    not the session is already warm.
    """
    from src.analytics_backend import analytics_backend

    if analytics_backend() != "ducklake":
        return

    def _ducklake_readyz_check() -> bool:
        from src.ducklake_session import get_ducklake_read

        try:
            cur = get_ducklake_read()
        except Exception:
            logger.warning("ducklake readyz check: get_ducklake_read() failed", exc_info=True)
            return False
        try:
            cur.execute("SELECT 1").fetchone()
            return True
        except Exception:
            logger.warning("ducklake readyz check: SELECT 1 probe failed", exc_info=True)
            return False
        finally:
            try:
                cur.close()
            except Exception:
                pass

    from app.api.health_probes import register_readiness_check

    register_readiness_check("ducklake", _ducklake_readyz_check)


_SERVER_GIL_SWITCH_INTERVAL_S = 0.001


def _tune_server_runtime() -> None:
    if threading.current_thread() is threading.main_thread():
        _tune_server_runtime_once()


@functools.cache
def _tune_server_runtime_once() -> None:
    sys.setswitchinterval(_SERVER_GIL_SWITCH_INTERVAL_S)
    gc.collect()
    gc.freeze()


@asynccontextmanager
async def lifespan(app):
    # Refuse to boot an unsafe multi-process topology (role split or
    # UVICORN_WORKERS>1) before any DB/backend is touched — spec §3.2.
    # No-op in default all-in-one, single-worker mode.
    from app.startup_guards import validate_deployment

    validate_deployment()

    from app.process_restart_watch import capture_start_baseline

    _restart_start_baseline = await capture_start_baseline()

    from app.startup_guards import validate_artifacts

    validate_artifacts()

    # OTLP trace export (docs/observability.md → "OpenTelemetry export").
    # Idempotent: setup_logging already installed the provider at import.
    from src.observability.otel import configure_otel

    configure_otel(role=os.environ.get("AGNES_ROLE") or "app")

    from src.observability.content_policy import announce_content_export_policy

    announce_content_export_policy()

    # Surface an unsafe/no-op data-apps posture at startup: enabled, but
    # same-origin serving off and no isolated origin configured, so no hosted
    # app can actually be served (see data_apps_proxy._same_origin_serving_refused).
    from app.api.data_apps import same_origin_serving_warning

    _same_origin_msg = same_origin_serving_warning()
    if _same_origin_msg:
        logger.error("%s", _same_origin_msg)

    # Fail-closed: refuse to serve with a weak/absent JWT signing key in
    # production. Cheap, runs before any request is accepted.
    from app.auth.jwt import validate_jwt_secret_or_raise

    validate_jwt_secret_or_raise()

    # Resolve the instance's absolute base URL once and stash it on app.state
    # so request-less surfaces can build absolute links. The Slack bot (Socket
    # Mode) has no inbound request to derive the host from, so without this its
    # /slack/bind magic links and /chat deep links come out root-relative and
    # are not clickable from Slack. Set before _start_slack_socket_transport so
    # the dispatcher's handlers see it. Empty when PUBLIC_URL / server.public_url
    # is unset — callers degrade to a relative path.
    from app.instance_config import get_public_url

    app.state.public_url = get_public_url()

    # Sweep DuckDB spill files orphaned by a previous hard death (SIGKILL,
    # crash, container stop timeout) — DuckDB never cleans these up itself
    # and they accumulate as multi-GB dead weight. Safe here: this process
    # is the only DuckDB writer for the state dir and no connection exists
    # yet. Fail-soft — a cleanup hiccup must never block startup.
    try:
        from src.db import cleanup_orphaned_temp_files

        cleanup_orphaned_temp_files()
    except Exception:
        logger.exception("duckdb-tmp orphan sweep failed (non-fatal)")

    # Install operator-provided stdio-MCP wheels from the persistent data
    # volume (${DATA_DIR}/mcp/wheels) and put ~/.local/bin on PATH so their
    # console scripts resolve when the stdio client spawns them. Without
    # this, a wheel installed by hand into the container is wiped on every
    # recreate and the source's scheduled materialize silently breaks with
    # command-not-found. Fail-soft: a bad wheel logs and is retried next
    # boot; never blocks startup.
    try:
        from connectors.mcp.wheel_bootstrap import (
            ensure_user_bin_on_path,
            install_operator_wheels,
        )

        ensure_user_bin_on_path()
        install_operator_wheels()
    except Exception:
        logger.exception("mcp wheel bootstrap failed (non-fatal)")

    # Issue #81 Group A — log the effective remote_attach allowlist at
    # startup so an operator's typo in AGNES_REMOTE_ATTACH_EXTENSIONS
    # (which REPLACES, not extends, the default) is visible.
    try:
        from src.orchestrator_security import log_effective_policy

        log_effective_policy()
    except Exception:
        pass  # never block startup on a logging convenience
    _warn_llm_dispatcher_deprecated()

    try:
        from app.api.mcp_policy import report_refused_mcp_source_urls

        report_refused_mcp_source_urls()
    except Exception:
        logger.exception("mcp source url policy startup report failed")

    # Validate auth.providers at boot so an all-unknown value (a typo in
    # instance.yaml / AGNES_AUTH_PROVIDERS) surfaces its error in the startup
    # log, not only lazily on the first /auth request. configured_allowlist()
    # logs the error itself and fails open (all providers) so a bad value can
    # never lock the instance out; the admin API rejects the same value at
    # set-time. Fail-soft — a config-read hiccup must not block startup.
    try:
        from app.auth.provider_registry import configured_allowlist

        configured_allowlist()
    except Exception:
        pass

    try:
        from src.llm_vertex_labels import prefetch_gcp_project_if_vertex

        prefetch_gcp_project_if_vertex()
    except Exception:
        logger.warning("vertex label metadata prefetch could not start", exc_info=True)

    # Same reason for the operator brand file: it is read lazily by the render
    # path, so a file that fails the schema used to announce itself on the first
    # themed page view — or, on a quiet instance, not at all. `docs/branding.md`
    # promises the operator learns at startup, and a restart is exactly when
    # they have just mounted the file. `get_brand()` logs the failure itself and
    # falls back to the bundled default, so this only moves WHEN that happens;
    # it warms the cache too. Fail-soft — branding must never block startup.
    try:
        from app.branding import get_brand

        get_brand()
    except Exception:
        pass

    # Bump anyio's default thread pool size from 40 → AGNES_THREADPOOL_SIZE
    # (default 200). FastAPI auto-runs every plain `def` route handler AND
    # every plain `def` dependency in this pool — the Tier 1 endpoints
    # converted in PR #188 (`/api/query`, `/api/v2/scan`, `/api/v2/sample`,
    # `/api/v2/schema`) all block on synchronous DuckDB / BQ-extension calls
    # inside the handler body, and the auth/RBAC dependencies that run on
    # nearly every request (`get_current_user`, `get_optional_user`,
    # `require_session_token`, `require_admin`, `require_resource_access`'s
    # inner dep, `require_broker_ticket`) block on synchronous system-DB reads
    # (Postgres via the sync SQLAlchemy engine in prod) — all would otherwise
    # serialise on the single event loop once 40 are in flight, and a slow
    # auth read would freeze every other request (→ 503 "system unavailable").
    # 200 keeps the per-process working set well under the BQ extension's
    # connection cap while leaving headroom for concurrent UI / health probes.
    try:
        import anyio.to_thread

        size = int(os.environ.get("AGNES_THREADPOOL_SIZE", "200"))
        anyio.to_thread.current_default_thread_limiter().total_tokens = size
        logger.info("anyio thread pool capacity set to %d", size)
    except Exception as e:
        logger.warning("failed to bump anyio thread pool capacity: %s", e)

    from src.db_pg import reserve_connections_for_running_loop

    reserve_connections_for_running_loop()

    from app.api.cache_warmup import maybe_schedule_startup_warmup
    from app.roles import Role, role_enabled

    if role_enabled(Role.WORKER):
        maybe_schedule_startup_warmup()

    # DuckLake reader warm-up (wave-2G Task 5). When analytics.backend is
    # ducklake, open the long-lived reader singleton (src.ducklake_session
    # .get_ducklake_read()) here at boot rather than leaving it fully lazy —
    # so the ``ducklake`` extension INSTALL/LOAD, the catalog ATTACH (a real
    # libpq connection on a Postgres catalog), and the one-time remote-mode
    # extract-source attach all happen during startup instead of stalling
    # the very first analyst query (app/api/query.py, app/api/query_hybrid.py
    # — the two callers of ``src.db.get_analytics_db_readonly()``, which
    # dispatches to the DuckLake reader when this backend is active).
    #
    # Role scope — api AND gateway, not just api: every role process mounts
    # the exact same FastAPI app with every router registered (role gating
    # in this codebase controls which background loops run, not which HTTP
    # routes exist — see the ``include_router`` calls below, none of which
    # are role-conditional), so a gateway-role replica can still serve a
    # query request in principle (e.g. a future in-process agent tool call,
    # or an operator hitting its internal port directly). Warming there too
    # is cheap (one extra ATTACH at boot) and removes that latent
    # cold-start gap; there is no reason to reserve the warm-up for api
    # only. The worker role deliberately does NOT warm the writer here —
    # ``get_ducklake_write()`` opens lazily on the worker's first rebuild
    # (``src.orchestrator``) or ``ducklake-maintenance`` job run
    # (``app/worker/kinds.py``), matching the existing lazy-open contract
    # for both DuckLake singletons.
    #
    # Fail-soft: a warm-up hiccup (e.g. the catalog is briefly unreachable)
    # must never block startup — the same reader opens lazily, exactly as
    # today, on the first real request that needs it.
    if role_enabled(Role.API) or role_enabled(Role.GATEWAY):
        # Registered UNCONDITIONALLY, before the warm-up attempt below —
        # see _register_ducklake_readyz_check's docstring for why this
        # must not live inside the warm-up's own try/except (finding 4:
        # a catalog unreachable at boot must still surface via periodic
        # /readyz polls, the m-tier smoke harness
        # (scripts/dev/mtier-smoke.sh) asserts on this). Its own
        # analytics_backend() resolution is wrapped here too, so a
        # config-resolution error can't block startup either.
        try:
            _register_ducklake_readyz_check()
        except Exception:
            logger.exception("ducklake readyz-check registration failed at startup (non-fatal)")

        # Community extensions that `query_mode='remote'` rows need must be on
        # disk before the first query: the query path LOADs without INSTALL (so
        # a read-only query never reaches the network), and DuckDB's extension
        # directory does not survive a container recreate. Without this, every
        # restart left remote rows answering `Catalog "<alias>" does not exist`
        # until someone re-saved the registration by hand — the ATTACH is
        # skipped silently, so nothing in the response said why.
        try:
            from src.remote_extension_prewarm import prewarm_from_env

            _prewarm = prewarm_from_env()
            if _prewarm["installed"] or _prewarm["failed"] or _prewarm["refused"]:
                logger.info(
                    "remote-attach extension prewarm: installed=%s failed=%s refused=%s",
                    _prewarm["installed"],
                    _prewarm["failed"],
                    _prewarm["refused"],
                )
        except Exception:
            logger.exception(
                "remote-attach extension prewarm failed at startup (non-fatal; remote "
                "rows may answer 'Catalog does not exist' until their extension installs)"
            )

        try:
            from src.analytics_backend import analytics_backend

            if analytics_backend() == "ducklake":
                from src.ducklake_session import get_ducklake_read

                get_ducklake_read().close()  # closes the cursor only; the underlying attach stays open
                logger.info("DuckLake reader session warmed at startup")
        except Exception:
            logger.exception(
                "DuckLake reader warm-up failed at startup (non-fatal; opens lazily on first query, "
                "surfaced via the /readyz check registered above)"
            )

    # Sweep stale materialize parquet locks left behind by previous runs
    # that were SIGKILL'd mid-materialize. Lazy reclaim at next acquire
    # already handles correctness, but an active sweep at startup keeps
    # the data directory tidy and gives operators a clear "swept N" log
    # line instead of zombie 0-byte files lingering for days (issue #260).
    try:
        from connectors.bigquery.extractor import sweep_stale_parquet_locks
        from src.db import _get_data_dir as _ddir

        sweep_stale_parquet_locks(_ddir() / "extracts")
    except Exception:
        logger.exception("startup parquet-lock sweep failed (non-fatal)")

    # Subscribe this process to the coordination backend's cache-invalidate
    # channel (wave 2C) — v2 catalog/schema/sample TTL caches are process-
    # local, so a registry mutation handled by ONE api-serving replica must
    # tell every other replica to drop its own copies. Unconditional (not
    # role-gated): the /api/v2/* routers that own these caches are mounted
    # in every role combination, not just Role.API. Memory backend: this is
    # a same-process, in-memory subscriber list — harmless, and behaves
    # exactly like today's single-process-only invalidation. FLUSHALL story:
    # not applicable to pub/sub (nothing to lose but in-flight messages);
    # a message dropped mid-flight just means a stale cache serves until its
    # own TTL expires, same as if this feature didn't exist.
    try:
        from app.coordination.factory import coordination

        app.state.cache_invalidate_unsubscribe = coordination().subscribe("cache-invalidate", _on_cache_invalidate)
    except Exception:
        logger.exception("cache-invalidate subscribe failed (non-fatal)")
        app.state.cache_invalidate_unsubscribe = None

    # Subscribe this process to the coordination backend's env-overlay-changed
    # channel (wave 2C task 6) — see app.secrets.persist_overlay_token and
    # _on_env_overlay_changed above. Unconditional/non-role-gated for the same
    # reason as cache-invalidate above: every role combination (api/worker/
    # gateway/all) reads these env vars (ANTHROPIC_API_KEY, marketplace PATs,
    # ...) somewhere. Harmless when the vault isn't configured (keyless
    # S-tier) — this channel is simply never published to in that mode.
    try:
        from app.coordination.factory import coordination

        app.state.env_overlay_unsubscribe = coordination().subscribe("env-overlay-changed", _on_env_overlay_changed)
    except Exception:
        logger.exception("env-overlay-changed subscribe failed (non-fatal)")
        app.state.env_overlay_unsubscribe = None

    try:
        from app.coordination.factory import coordination
        from src.sharepoint_access import readability_cache

        app.state.sp_readability_unsubscribe = coordination().subscribe(
            readability_cache.INVALIDATE_CHANNEL, lambda _message: readability_cache.invalidate()
        )
    except Exception:
        logger.exception("sp-readability-invalidate subscribe failed (non-fatal)")
        app.state.sp_readability_unsubscribe = None

    # Baked-data images (no scheduler) need master views built at boot.
    if role_enabled(Role.WORKER):
        _maybe_rebuild_on_boot()

    from src.repositories import use_pg as _use_pg

    if not _use_pg():
        try:
            from src.db import get_system_db
            from src.fts import ensure_glossary_fts_index

            ensure_glossary_fts_index(get_system_db())
        except Exception:
            logger.exception("startup glossary FTS index rebuild failed; glossary search falls back to ILIKE")

    # Surface BQ config gaps at startup so the operator sees them in
    # the boot log instead of as cryptic "provider returned no data" /
    # "403 serviceusage" later. Issue #343 — these are the same gaps
    # that silently failed every remote BQ query on a customer prod
    # instance for several days in mid-May 2026 before the cause was
    # traced. Non-fatal: warnings only, no startup abort.
    try:
        from connectors.bigquery.access import validate_bigquery_startup_config

        for warning in validate_bigquery_startup_config():
            logger.warning("BQ config check: %s", warning)
    except Exception:
        logger.exception("BQ startup config validation crashed (non-fatal)")

    try:
        from src.orchestrator import queue_bigquery_attach_rewrite_if_drifted

        queue_bigquery_attach_rewrite_if_drifted()
    except Exception:
        logger.exception("BigQuery extract drift check at startup failed (non-fatal)")

    # Microsoft Entra ID: a tenant that fails the single-tenant check leaves
    # the provider unavailable (the login button silently disappears), and an
    # available provider without auth.allowed_domain has no identity boundary
    # against the tenant's B2B guests. Both must reach the boot log.
    try:
        from app.auth.providers.microsoft import startup_warnings as microsoft_startup_warnings

        for warning in microsoft_startup_warnings():
            logger.warning("Microsoft auth check: %s", warning)
    except Exception:
        logger.exception("Microsoft auth startup check crashed (non-fatal)")

    # Google: unlike Microsoft, there is no tenant to serve as even a partial
    # identity boundary — an enabled provider without auth.allowed_domain
    # means ANY Google account can sign in and self-provision. Same wiring as
    # the Microsoft check above (RBAC review on PR #1569).
    try:
        from app.auth.providers.google import startup_warnings as google_startup_warnings

        for warning in google_startup_warnings():
            logger.warning("Google auth check: %s", warning)
    except Exception:
        logger.exception("Google auth startup check crashed (non-fatal)")

    # External SSO: an enabled config means a THIRD PARTY's tenant may assert
    # identities for the permitted domains — always announced; an enabled row
    # whose secret no longer decrypts is a loud error (the login button
    # silently disappeared). Same wiring as the Microsoft/Google checks.
    try:
        from app.auth.providers.sso import startup_warnings as sso_startup_warnings

        for warning in sso_startup_warnings():
            logger.warning("External SSO auth check: %s", warning)
    except Exception:
        logger.exception("External SSO auth startup check crashed (non-fatal)")

    # Bring the Postgres schema to the app's expected Alembic head. The
    # DuckDB ladder self-migrates on every connect (src/db.py); Postgres
    # now mirrors that at startup — when the DB is behind, the pending
    # migrations are applied in-process under a Postgres advisory lock
    # (replica-safe). A DB AHEAD of the image (app rollback) still refuses
    # to boot, as does a failed upgrade — never serve on a half-migrated
    # schema (issue #636). AGNES_PG_AUTO_MIGRATE=0 restores the
    # fail-closed check for pipeline-controlled deployments;
    # AGNES_SKIP_PG_REVISION_CHECK=1 skips everything (emergency boots).
    from src.repositories import use_pg

    if use_pg():
        from src.db_pg import ensure_pg_at_head

        ensure_pg_at_head()

    try:
        from connectors.internal.registry import (
            ensure_internal_package_seeded,
            ensure_internal_tables_registered,
        )

        newly_registered_internal = ensure_internal_tables_registered()
        ensure_internal_package_seeded(newly_registered=newly_registered_internal)
    except Exception:
        logger.exception("internal data-source seed failed; continuing")

    from src.db_pg import seed_lease

    with seed_lease():
        # Seed default source connections from env/yaml on first boot
        # (spec 2026-06-12 §3.4). MUST run after ensure_pg_at_head(): on a
        # Postgres backend the source_connections table is created by Alembic
        # 0026, which ensure_pg_at_head() applies — seeding earlier hits a
        # missing table, gets swallowed by the try/except, and silently no-ops
        # until the next restart (Devin Review on #671). DuckDB is unaffected
        # (get_system_db lazily runs _ensure_schema). One-time; registry rules after.
        try:
            from app.connections_seed import seed_default_connections

            seed_default_connections()
        except Exception:
            logger.exception("source-connection seed failed; continuing")

        # Seed the Admin/Everyone system groups into the ACTIVE state backend.
        # On DuckDB this duplicates src.db._seed_system_groups (idempotent), but
        # that runs ONLY on a DuckDB connect — nothing seeds these groups on a
        # Postgres instance, so without this a fresh PG deploy has no Admin group
        # (require_admin can never pass) and no Everyone group (Everyone-scoped
        # grants like Required onboarding never surface). ensure_system is
        # idempotent and routes through the factory, so it is correct on either
        # backend.
        try:
            from src.db import _SYSTEM_GROUPS_SEED, SYSTEM_SUPER_ADMIN_GROUP

            _ug_repo = user_groups_repo()
            for _grp_name, _grp_desc in _SYSTEM_GROUPS_SEED:
                _ug_repo.ensure_system(_grp_name, _grp_desc)
            _ug_repo.ensure_system_strict(SYSTEM_SUPER_ADMIN_GROUP, "System: super admins")
        except Exception as e:
            logger.warning("Could not seed system groups: %s", e)

        # Seed the chat resource grant for Everyone on first boot. Chat
        # visibility is gated on an EXPLICIT grant (app.web.router::
        # _compute_can_chat uses has_explicit_grant, deliberately NOT
        # can_access — admin god-mode does not reveal chat). A fresh
        # instance with chat.enabled: true and no grant ships with a fully
        # working chat backend that nobody, including admins, can see
        # without hand-typing /chat. See app/chat/grant_seed.py for the
        # first-boot-vs-revoked reasoning.
        try:
            from app.chat.config import load_chat_config
            from app.chat.grant_seed import seed_everyone_chat_grant
            from app.secrets import _state_dir as _seed_chat_state_dir

            _chat_cfg_early = load_chat_config(_seed_chat_state_dir() / "instance.yaml")
            if seed_everyone_chat_grant(chat_enabled=_chat_cfg_early.enabled):
                logger.info("Seeded chat resource grant for Everyone (fresh instance, chat.enabled=true)")
        except Exception as e:
            logger.warning("Could not seed chat resource grant: %s", e)

        # Seed the six canonical memory domains into the ACTIVE state backend.
        # On DuckDB the schema ladder already seeds them (fresh-install branch /
        # _v51_to_v52), so ensure_seed no-ops; on Postgres nothing else does —
        # Alembic creates the table empty. ensure_seed never touches an existing
        # row (a soft-deleted row still holds its slug), so admin renames and
        # deletions are not overwritten or resurrected on reboot.
        try:
            from src.db import _CANONICAL_MEMORY_DOMAINS_SEED

            _md_repo = memory_domains_repo()
            for _md_id, _md_slug, _md_name, _md_icon, _md_color in _CANONICAL_MEMORY_DOMAINS_SEED:
                _md_repo.ensure_seed(
                    domain_id=_md_id,
                    slug=_md_slug,
                    name=_md_name,
                    icon=_md_icon,
                    color=_md_color,
                )
        except Exception as e:
            logger.warning("Could not seed canonical memory domains: %s", e)

        try:
            from app.services.memory_improvement_profile import ensure_memory_improvement_agent_profile

            ensure_memory_improvement_agent_profile()
        except Exception as e:
            logger.warning("Could not seed memory-improvement agent profile: %s", e)

        try:
            from app.auth.system_users import ensure_memory_check_runner_user

            ensure_memory_check_runner_user()
        except Exception as e:
            logger.warning("Could not seed memory-check-runner user: %s", e)

        from app.services.admin_queue_notify import request_refresh

        request_refresh()

        # The DuckDB half of migration 0098 — "everyone" becoming a scope on
        # the grant instead of a group, and `marketplace_plugins.is_system`
        # becoming an ordinary required grant. Alembic runs on Postgres only
        # (`src/db_pg.py::ensure_pg_at_head`) and the DuckDB ladder is frozen
        # (A3), so without this a DuckDB instance takes the new reader code
        # while its data still says `is_system` — and every plugin an admin
        # made automatic silently reaches nobody. Idempotent, no-op on
        # Postgres, and the ORDER of its steps is load-bearing: see
        # src/system_plugin_reconcile.py.
        #
        # BEFORE the built-in marketplace seed below, which writes an
        # everyone-reaching grant of its own: on a previously-narrowed
        # instance that grant must land on a group that already means every
        # account, and this is what makes it mean that.
        try:
            from src.system_plugin_reconcile import reconcile_system_plugin_flags

            reconcile_system_plugin_flags()
        except Exception as e:
            logger.warning("Could not reconcile system-plugin flags: %s", e)

        # Seed (or re-bake) the built-in marketplace from the wheel bundle. Runs
        # after system-groups are ensured so the RBAC seed can look up Admin/Everyone.
        # Non-fatal: a missing bundle dir only means the plugin cache is empty.
        try:
            from src.marketplace import seed_builtin_marketplace

            seed_builtin_marketplace()
        except Exception as e:
            logger.warning("Could not seed built-in marketplace: %s", e)

        # Grandfather every already-registered MCP source onto the Everyone
        # group under the new ResourceType.MCP_SOURCE gate (TCRD-236) —
        # without this, shipping a default-deny source-level gate would drop
        # every existing MCP connection the moment this boots. Idempotent;
        # a source an admin later narrows keeps a grant row of its own and is
        # left alone on every subsequent boot. See src/mcp_source_grants.py.
        try:
            from src.mcp_source_grants import seed_default_mcp_source_grants

            seed_default_mcp_source_grants()
        except Exception as e:
            logger.warning("Could not seed default mcp_source grants: %s", e)

        # Seed admin user (SEED_ADMIN_EMAIL) and add them to the Admin user_group.
        # Optional SEED_ADMIN_PASSWORD lets the seeded user sign in immediately
        # without going through bootstrap; never overwritten if already set.
        # The Admin/Everyone user_groups were ensured just above (factory →
        # active backend), so this hook only has to handle membership for the
        # seed admin — looking the groups up through the factory too, so it gets
        # the active backend's group ids (a raw DuckDB read returned a DuckDB-only
        # group id that does not exist on a Postgres instance).
        # Lives in lifespan (worker-only), NOT create_app(): the latter runs
        # in the uvicorn --reload master too, and duckdb >=1.5 holds an
        # exclusive per-process file lock on system.duckdb that would then
        # block the worker.
        from app.auth.dependencies import get_local_dev_email, is_local_dev_mode
        from src.user_identity import normalize_email

        # Normalized on the way in: this is an account-CREATING path, and a
        # mixed-case SEED_ADMIN_EMAIL over an existing normalized row used to
        # mint a second account and put Admin/Everyone on the copy the person
        # never signs in as (every auth door resolves the OLDEST match).
        seed_email = normalize_email(
            os.environ.get("SEED_ADMIN_EMAIL") or (get_local_dev_email() if is_local_dev_mode() else None) or ""
        )
        if seed_email:
            try:
                from src.db import SYSTEM_ADMIN_GROUP, SYSTEM_EVERYONE_GROUP

                repo = users_repo()
                groups_repo = user_groups_repo()
                members_repo = user_group_members_repo()
                seed_password = os.environ.get("SEED_ADMIN_PASSWORD") or None
                password_hash = None
                if seed_password:
                    from argon2 import PasswordHasher

                    password_hash = PasswordHasher().hash(seed_password)
                existing = repo.get_by_email_ci(seed_email)
                if not existing:
                    import uuid

                    user_id = str(uuid.uuid4())
                    repo.create(
                        id=user_id,
                        email=seed_email,
                        name="Admin",
                        password_hash=password_hash,
                        # A seeded password is communicated in plaintext (emailed by
                        # the cloud control-plane, or shared by an operator), so force
                        # a change on first sign-in. SSO-only seed admins (no
                        # password) have nothing to rotate and stay unflagged.
                        must_change_password=bool(password_hash),
                    )
                    logger.info("Seeded admin user: %s (password=%s)", seed_email, "yes" if password_hash else "no")
                else:
                    user_id = existing["id"]
                    if password_hash and not existing.get("password_hash"):
                        # Only fires for a still-password-less seed admin, so a user
                        # who already rotated (has a hash) is never re-flagged on a
                        # restart. The seeded password must still be changed.
                        repo.update(id=user_id, password_hash=password_hash, must_change_password=True)
                        logger.info("Set password on existing seed admin: %s", seed_email)
                from app.auth.provisioning import ensure_default_agent

                ensure_default_agent(user_id)
                # Make sure the seed admin is actually in the Admin group — this
                # is what gives them admin access in v12. Idempotent. Look the
                # group up through the factory so we get the ACTIVE backend's id
                # (raw DuckDB read returned a DuckDB group id absent from Postgres).
                admin_group = groups_repo.get_by_name(SYSTEM_ADMIN_GROUP)
                if admin_group:
                    members_repo.add_member(
                        user_id=user_id,
                        group_id=admin_group["id"],
                        source="system_seed",
                        added_by="app.main:seed_admin",
                    )
                # Also seed Everyone membership — Everyone-scoped grants are the
                # canonical "every-user-sees-this" pattern (Required onboarding,
                # default reference packages). The seed admin not being in
                # Everyone meant their own Required grants didn't surface on
                # /catalog as Required for them, which read as a bug.
                everyone_group = groups_repo.get_by_name(SYSTEM_EVERYONE_GROUP)
                if everyone_group:
                    members_repo.add_member(
                        user_id=user_id,
                        group_id=everyone_group["id"],
                        source="system_seed",
                        added_by="app.main:seed_admin",
                    )
            except Exception as e:
                # Loud on purpose (issue: 26h burned on a customer deploy
                # diagnosing a silent seed failure). "Bootstrap the admin
                # user" is step 6/9 in docs/ONBOARDING.md — a failed seed
                # means the fresh instance has NO working way in, and that
                # used to be visible only by reading container logs on the
                # VM. ERROR + exc_info puts the traceback in the boot log;
                # the audit_log row makes it durable and queryable from
                # /admin/activity (action=startup.seed_admin_failed) even
                # by an operator who only found the instance later. Still
                # Exception (never BaseException) — a hard crash here would
                # take down an instance that may still be reachable by other
                # means (existing OAuth users, an already-provisioned admin).
                logger.error("Seed admin failed for %s: %s", seed_email, e, exc_info=True)
                try:
                    from src.repositories import audit_repo

                    audit_repo().log(
                        user_id=None,
                        action="startup.seed_admin_failed",
                        resource=seed_email,
                        result="error",
                        params={"error": str(e)},
                    )
                except Exception:
                    # A second failure here must never mask the ERROR
                    # already logged above, nor crash startup.
                    logger.debug("Could not record seed-admin failure to audit_log", exc_info=True)

    # Seed the synthetic scheduler user when SCHEDULER_API_TOKEN is configured,
    # so the very first cron tick after a fresh deploy already has a valid
    # actor to attribute audit-log entries to. The lazy seed in
    # `app.auth.scheduler_token.get_scheduler_user` covers the case where the
    # secret is rotated mid-life, but doing it here keeps startup observable.
    from app.auth.scheduler_token import get_scheduler_secret

    if get_scheduler_secret():
        try:
            from app.auth.scheduler_token import (
                SCHEDULER_TOKEN_MIN_LENGTH,
                ensure_scheduler_user,
            )
            from src.db import get_system_db

            secret = get_scheduler_secret()
            if len(secret) < SCHEDULER_TOKEN_MIN_LENGTH:
                logger.warning(
                    "SCHEDULER_API_TOKEN is set but only %d chars — auth path"
                    " disabled (minimum %d). Generate a longer secret in .env.",
                    len(secret),
                    SCHEDULER_TOKEN_MIN_LENGTH,
                )
            else:
                # ensure_scheduler_user routes its reads/writes through the
                # repository factory (honors use_pg()) and ignores ``conn``, so
                # on Postgres pass None — opening the system DuckDB there would
                # create a stale system.duckdb (forbidden invariant).
                from src.repositories import use_pg

                conn = None if use_pg() else get_system_db()
                try:
                    ensure_scheduler_user(conn)
                finally:
                    if conn is not None:
                        conn.close()
        except Exception as e:
            logger.warning(f"Could not seed scheduler user: {e}")

    # C8: Warn when no user has a password_hash — bootstrap endpoint is open.
    # This is intentional UX (operator can claim seed admin), but the open
    # window should be visible in startup logs so it's not forgotten.
    if not is_local_dev_mode():
        try:
            from src.db import get_system_db
            from src.repositories import use_pg

            # users_repo() is factory-routed and ignores ``conn``; on Postgres
            # pass None so the system DuckDB is never opened (forbidden).
            conn = None if use_pg() else get_system_db()
            try:
                from app.auth.scheduler_token import SCHEDULER_USER_EMAIL
                from src.db import SYSTEM_ADMIN_GROUP

                admin_group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
                admin_members = (
                    user_group_members_repo().list_members_for_group(admin_group["id"]) if admin_group else []
                )
                # Exclude the synthetic scheduler service user — mirrors the
                # /auth/bootstrap lock so this warning agrees with actual
                # reachability (the scheduler user is auto-added to Admin but
                # doesn't count as a human admin).
                admin_exists = any(m.get("email") != SCHEDULER_USER_EMAIL for m in admin_members)
                has_password = any(u.get("password_hash") for u in users_repo().list_all())
                # /auth/bootstrap is reachable UNAUTHENTICATED only until an admin
                # exists (or a password-holding user does); after that it is locked
                # unless AGNES_BOOTSTRAP_TOKEN is presented. Surface the open window.
                if not admin_exists and not has_password:
                    logger.warning(
                        "No admin exists yet — /auth/bootstrap is reachable UNAUTHENTICATED. "
                        "Provision the first admin (SEED_ADMIN_EMAIL / SEED_ADMIN_PASSWORD, or a "
                        "one-time bootstrap) before exposing the URL; set AGNES_BOOTSTRAP_TOKEN to "
                        "gate later re-bootstraps."
                    )
            finally:
                if conn is not None:
                    conn.close()
        except Exception:
            pass  # never block startup on a logging convenience

    # --- CHAT-INIT -----------------------------------------------------------
    # Always create chat_repo + chat_config regardless of chat.enabled so that
    # the admin_chat and chat API routers (which use app.state.chat_repo) work
    # even when chat is disabled — they degrade gracefully via _get_manager().
    try:
        from app.chat.config import load_chat_config
        from app.chat.persistence import ChatRepository
        from src.db import _get_data_dir as _get_data_dir_chat
        from src.db import get_system_db as _get_system_db_chat
        from src.repositories import use_pg as _use_pg_chat

        _chat_data_dir = _get_data_dir_chat()
        # ChatRepository delegates to the *_pg repositories under use_pg() and
        # leaves ``conn`` unused there; on Postgres pass None so the system
        # DuckDB is never opened (forbidden invariant).
        _chat_conn = None if _use_pg_chat() else _get_system_db_chat()
        app.state.chat_repo = ChatRepository(_chat_conn)
        app.state.chat_data_dir = _chat_data_dir

        # Overlay location must honor STATE_DIR: the admin overlay WRITER
        # (app/api/admin.py) and load_instance_config both resolve via
        # app.secrets._state_dir(), so a flat-mount deployment (STATE_DIR
        # outside DATA_DIR/state) would otherwise toggle chat in a file this
        # bootstrap never reads (Devin review on #1076).
        from app.secrets import _state_dir as _chat_state_dir

        _chat_instance_yaml = _chat_state_dir() / "instance.yaml"
        app.state.chat_config = load_chat_config(_chat_instance_yaml)
        from app.chat.config import docker_chat_config_warning

        _chat_config_warning = docker_chat_config_warning(app.state.chat_config, _chat_instance_yaml)
        if _chat_config_warning:
            logging.getLogger("app.main").warning(_chat_config_warning)

        def _get_marketplace_sha() -> str:
            """Return combined SHA over all synced marketplace repos.

            The marketplace ingest pipeline writes
            ``${DATA_DIR}/marketplaces/.combined-sha`` after each nightly
            sync. Read it when it exists; otherwise return empty string so
            WorkdirManager.needs_reinit() falls through to the version check.
            """
            p = _chat_data_dir / "marketplaces" / ".combined-sha"
            try:
                return p.read_text().strip() if p.exists() else ""
            except Exception:
                return ""

        def _server_template_status():
            """Return TemplateStatus if an initial-workspace template is configured."""
            try:
                from app.api.initial_workspace import _read_section
                from src.initial_workspace import TemplateStatus

                section = _read_section()
                if not section.get("url"):
                    return None
                synced = bool(section.get("last_commit_sha"))
                return TemplateStatus(
                    configured=True,
                    synced=synced,
                    template_source=section.get("url"),
                    template_sha=section.get("last_commit_sha"),
                    synced_at=section.get("last_synced_at"),
                )
            except Exception:
                logger.exception("_server_template_status failed (non-fatal)")
                return None

        def _fetch_local_template_zip() -> bytes:
            """Read the cached template zip from disk.

            Passes a system-DB conn so the workspace-prompt admin overlay
            (source_mode='editor') replaces the clone's CLAUDE.md, keeping
            cloud-chat workdirs byte-compatible with laptop override-mode
            `agnes init` (#622)."""
            try:
                from src.db import get_system_db
                from src.initial_workspace import build_zip
                from src.repositories import use_pg

                # On Postgres pass conn=None — build_zip resolves the admin
                # workspace-prompt overlay through the repository factory when
                # use_pg() is true (opening the system DuckDB is forbidden).
                conn = None if use_pg() else get_system_db()
                try:
                    return build_zip(conn)
                finally:
                    if conn is not None:
                        conn.close()
            except Exception:
                logger.exception("_fetch_local_template_zip failed (non-fatal)")
                return b""

        if app.state.chat_config.enabled:
            if not role_enabled(Role.GATEWAY):
                logger.info("chat: disabled in this process (role split; gateway role owns chat)")
                app.state.chat_manager = None
            elif app.state.chat_config.provider not in ("docker", "kai-agent"):
                if app.state.chat_config.provider == "e2b":
                    logger.error(
                        "chat.provider=e2b is no longer supported — the E2B "
                        "provider was removed in 0.89.0. Set chat.provider in "
                        "instance.yaml (or AGNES_CHAT_PROVIDER / the "
                        "customer-instance module's chat_provider field) to "
                        "'kai-agent' (the embedded turn engine) or 'docker' "
                        "(self-hosted containers via the apps-runner sidecar; "
                        "see docs/cloud-chat.md), then restart. Chat stays "
                        "disabled until then.",
                    )
                else:
                    logger.error(
                        "chat.provider=%r is not supported — the accepted values are "
                        "'docker' (self-hosted containers via the apps-runner "
                        "sidecar) and 'kai-agent' (the embedded kai-agent turn "
                        "engine; see docs/cloud-chat.md). There is deliberately "
                        "no mock provider. Set chat.provider in instance.yaml "
                        "to one of those, or flip chat.enabled: false.",
                        app.state.chat_config.provider,
                    )
                app.state.chat_manager = None
            elif int(os.environ.get("UVICORN_WORKERS", "1")) > 1 and _chat_coordination_backend() != "redis":
                # Multi-worker/multi-replica chat needs its state (tickets,
                # session-routing leases + takeover, frame replay, inbound
                # command streams, notifications) shared across processes —
                # only the redis coordination backend provides that (and
                # app.startup_guards.validate_deployment already refuses to
                # boot that combo without Postgres app-state + explicit
                # secrets, so reaching here with backend=="redis" means the
                # rest of the multi-process contract is already satisfied).
                # The default ``memory`` backend keeps process-local state,
                # so a second worker would silently miss tickets/leases
                # owned by its sibling — same unsafe posture as before.
                logger.error(
                    "chat.enabled=true but UVICORN_WORKERS > 1 and "
                    "coordination.backend != 'redis' — multi-worker/replica "
                    "cloud chat requires the redis coordination backend; "
                    "chat_manager disabled"
                )
                app.state.chat_manager = None
            elif not _chat_jwt_secret_ok(app.state.chat_config):
                # Fatal already logged inside the helper.  Disable chat so the
                # runner never spawns with a public-constant secret.
                app.state.chat_manager = None
            elif not _chat_llm_provider_ok(app.state.chat_config):
                # Fatal already logged inside the helper. Ordered BEFORE the
                # anthropic-key gate so a vertex misconfiguration reports its
                # own cause, not a misleading missing-key message.
                app.state.chat_manager = None
            elif not _chat_claude_gate(app.state.chat_config):
                # Fatal already logged inside the helper.  No key → no runner.
                logger.error(
                    "chat's LLM credential is missing; disabling chat",
                )
                app.state.chat_manager = None
            elif (
                not _chat_kai_agent_ok(app.state.chat_config)
                or not _chat_harness_ok(app.state.chat_config)
                or not _chat_docker_rails_url_ok(app.state.chat_config)
                or not await _chat_docker_sandbox_ok(app.state.chat_config)
            ):
                # Fatal already logged inside the helper.
                app.state.chat_manager = None
            elif not await _chat_docker_egress_proxy_ok(app.state.chat_config):
                # Fatal already logged inside the helper. Ordered last: it is
                # the gate whose answer depends on another container being up,
                # so every cheaper, purely local certainty is settled first.
                app.state.chat_manager = None
            else:
                from app.chat.manager import ChatManager, agnes_server_url
                from app.chat.workdir import WorkdirManager
                from app.version import APP_VERSION as _APP_VERSION_CHAT

                # Same resolution as the sandbox env (AGNES_SERVER in
                # manager.py), including the provider — the workspace seed
                # names the rails URL the in-sandbox CLI will actually use, so
                # resolving it with a different precedence here would hand the
                # agent a server address its own transport disagrees with.
                _server_url = agnes_server_url(getattr(app.state.chat_config, "provider", ""))

                def _render_workspace_prompt(user_email: str) -> str | None:
                    """Render the analyst CLAUDE.md for the chat sandbox.

                    Delegates so the embedded `kai-agent` turn engine, which
                    ships the same prompt inside its workspace tarball
                    (`app/api/kai.py`), cannot drift from what the native
                    sandbox seeds. Returns None on any failure so workdir init
                    falls back to the bundled static CLAUDE.md."""
                    from app.chat.workspace_prompt import render_sandbox_workspace_prompt
                    from src.db import get_system_db
                    from src.repositories import use_pg

                    # Conn resolution stays HERE rather than moving into the
                    # shared helper: the helper opens no connection of its own,
                    # so it needs no `get_system_db()` grandfather entry, and
                    # this path keeps the exact behaviour it had — the
                    # DuckDB-mode conn is handed in, and on Postgres it is None
                    # so the system DuckDB is never opened (forbidden
                    # invariant). Devin review on this PR.
                    conn = None if use_pg() else get_system_db()
                    try:
                        return render_sandbox_workspace_prompt(user_email, server_url=_server_url, conn=conn)
                    finally:
                        if conn is not None:
                            conn.close()

                def _export_marketplace(identity: object, dest: Path) -> "list[str]":
                    import shutil

                    from app.chat.marketplace_payload import export_marketplace_tree, skills_only_unloaded_components
                    from app.chat.skills_catalog import DELIVERY_SKILLS, marketplace_delivery
                    from src.db import get_system_db
                    from src.repositories import use_pg, users_repo

                    if app.state.chat_config.provider == "kai-agent":
                        shutil.rmtree(dest, ignore_errors=True)
                        return []
                    user = users_repo().get_by_email(identity) if isinstance(identity, str) else identity
                    if user is None:
                        shutil.rmtree(dest, ignore_errors=True)
                        return []
                    skills_only = marketplace_delivery(app.state.chat_config) == DELIVERY_SKILLS
                    conn = None if use_pg() else get_system_db()
                    try:
                        names = export_marketplace_tree(conn, user, dest, skills_only=skills_only)
                    finally:
                        if conn is not None:
                            conn.close()
                    if skills_only:
                        for plugin, kinds in skills_only_unloaded_components(dest).items():
                            logger.warning(
                                "marketplace plugin %s ships %s, which chat.harness copilot does not load",
                                plugin,
                                ", ".join(kinds),
                            )
                    return names

                def _marketplace_fingerprint(identity: object) -> str:
                    from app.marketplace_server.packager import compute_etag_for_user
                    from src.db import get_system_db
                    from src.repositories import use_pg, users_repo

                    if app.state.chat_config.provider == "kai-agent":
                        return ""
                    user = users_repo().get_by_email(identity) if isinstance(identity, str) else identity
                    if user is None:
                        raise ValueError("marketplace identity unavailable")
                    conn = None if use_pg() else get_system_db()
                    try:
                        etag, plugins = compute_etag_for_user(conn, user)
                        return etag if plugins else ""
                    finally:
                        if conn is not None:
                            conn.close()

                def _materialize_memory_rules(user_email: str, workspace: Path) -> int:
                    """Write the user's granted corporate memory into the chat
                    workspace as `.claude/rules/km_*.md` — the same channel
                    `agnes pull` writes on a laptop, so an item marked
                    *required* is required on the web chat too (#2293).

                    Delegates for the same reason `_render_workspace_prompt`
                    does: the embedded `kai-agent` engine ships these files
                    inside its workspace tarball (`app/api/kai.py`) and must
                    not drift from what the native sandbox gets.

                    Conn resolution mirrors the two hooks above — handed in
                    under DuckDB, None on Postgres, where opening the system
                    DuckDB is a forbidden invariant.
                    """
                    from app.chat.memory_rules import materialize_memory_rules
                    from src.db import get_system_db
                    from src.repositories import use_pg

                    conn = None if use_pg() else get_system_db()
                    try:
                        return materialize_memory_rules(user_email, workspace, conn=conn)
                    finally:
                        if conn is not None:
                            conn.close()

                workdir_mgr = WorkdirManager(
                    data_dir=_chat_data_dir,
                    repo=app.state.chat_repo,
                    bundled_template_dir=Path("app/initial_workspace_default"),
                    server_url=_server_url,
                    agnes_version=_APP_VERSION_CHAT,
                    get_marketplace_sha=_get_marketplace_sha,
                    get_template_status=_server_template_status,
                    fetch_template_zip=_fetch_local_template_zip,
                    render_workspace_prompt=_render_workspace_prompt,
                    export_marketplace=_export_marketplace,
                    marketplace_fingerprint=_marketplace_fingerprint,
                    materialize_memory_rules=_materialize_memory_rules,
                    marketplace_sha_debounce_seconds=app.state.chat_config.marketplace_sha_debounce_seconds,
                    native_session_context=app.state.chat_config.provider == "docker",
                )
                if app.state.chat_config.provider == "docker":
                    from app.chat.docker_provider import DockerSandboxProvider

                    if _chat_coordination_backend() == "redis":
                        # Not a refusal: single-host role-split (api/gateway/
                        # worker on one daemon) is supported and looks the
                        # same from here. What docs/cloud-chat.md rules out is
                        # multi-HOST gateways — each host's daemon only sees
                        # its own containers, so cross-gateway takeover cannot
                        # destroy the other host's sandbox. Boot can't tell
                        # the two apart; say it loudly and continue.
                        logging.getLogger("app.main").warning(
                            "provider=docker with coordination.backend=redis: "
                            "multi-HOST gateways are unsupported with the docker "
                            "provider (each host's daemon only sees its own "
                            "containers; cross-gateway takeover cannot reach the "
                            "other host's sandbox — see docs/cloud-chat.md "
                            "Limitations). Single-host role-split is fine.",
                        )
                    # No lifetime clamp: a local container has no platform cap,
                    # so chat.max_session_seconds (default 4 h) applies as
                    # configured and the idle/lifetime reapers enforce it.
                    provider = DockerSandboxProvider(
                        image=app.state.chat_config.docker_image,
                        images=app.state.chat_config.docker_images,
                        network=app.state.chat_config.docker_network,
                        mem_limit=app.state.chat_config.docker_mem_limit,
                        cpus=app.state.chat_config.docker_cpus,
                        pids_limit=app.state.chat_config.docker_pids_limit,
                        egress_mode=app.state.chat_config.docker_egress_mode,
                        egress_proxy_url=app.state.chat_config.docker_egress_proxy_url,
                        max_total_sandboxes=app.state.chat_config.docker_max_total_sandboxes,
                    )
                    from app.chat.computer_provider import ComputerSandboxProvider

                    computer_provider = ComputerSandboxProvider(data_dir=_chat_data_dir)
                    # (The "which knob is wrong" mismatch warnings are
                    # emitted by _chat_docker_egress_proxy_ok, one gate up:
                    # they are needed MOST on the path where that gate
                    # refuses, which never reaches this branch.)
                else:  # kai-agent — the allowlist above guarantees membership
                    computer_provider = None
                    from app.chat.kai_engine_provider import KaiEngineProvider

                    # Sessions run on the embedded kai-agent turn engine: the
                    # engine owns the agent loop, the transcript store and the
                    # remote sandbox, so there is nothing to spawn locally —
                    # the provider's handles translate the engine's SSE stream
                    # into the runner frame protocol. Gated above on
                    # KAI_HOST_JWT_SECRET (_chat_kai_agent_ok).
                    def _engine_history_seed(session_id: str) -> str | None:
                        """The engine's first-turn seed: the transcript the
                        manager queued for a conversation handed over from the
                        docker provider (consumed once), else the voice
                        handoff default. Resolved per turn through app.state
                        because the manager is built after the provider."""
                        from app.chat.kai_engine_provider import _default_history_seed

                        manager = getattr(app.state, "chat_manager", None)
                        seed = manager.engine_history_seed(session_id) if manager is not None else None
                        return seed or _default_history_seed(session_id)

                    provider = KaiEngineProvider(
                        base_url=app.state.chat_config.kai_agent_url,
                        chat_config=app.state.chat_config,
                        history_seed=_engine_history_seed,
                    )
                    # `daily_anthropic_spend_usd` and `max_session_tokens` are
                    # metered on this provider too, from the usage the broker
                    # observes while forwarding the engine's LLM calls
                    # (app/chat/turn_usage.py) — no "not enforced" warning here.
                mgr = ChatManager(
                    provider=provider,
                    workdir_mgr=workdir_mgr,
                    repo=app.state.chat_repo,
                    config=app.state.chat_config,
                    computer_provider=computer_provider,
                )
                mgr.start_idle_reaper()
                app.state.chat_manager = mgr
                from app.roles import is_all_in_one as _chat_is_all_in_one

                _chat_topology = (
                    "single-process"
                    if int(os.environ.get("UVICORN_WORKERS", "1")) <= 1 and _chat_is_all_in_one()
                    else "multi-worker/replica (coordination.backend=redis)"
                )
                if app.state.chat_config.provider == "docker":
                    _chat_sandbox_desc = (
                        f"image={app.state.chat_config.docker_image}, egress={app.state.chat_config.docker_egress_mode}"
                    )
                else:
                    _chat_sandbox_desc = f"engine={app.state.chat_config.kai_agent_url}"
                logger.info(
                    "chat.enabled: ChatManager started (provider=%s, "
                    "%s, idle_ttl=%ds, concurrency_per_user=%d, "
                    "topology=%s)",
                    app.state.chat_config.provider,
                    _chat_sandbox_desc,
                    app.state.chat_config.idle_ttl_seconds,
                    app.state.chat_config.concurrency_per_user,
                    _chat_topology,
                )
        else:
            app.state.chat_manager = None
            logger.info("chat.enabled=false; ChatManager not started")
    except Exception:
        logger.exception("CHAT-INIT failed (non-fatal); chat features will be unavailable")
        app.state.chat_manager = None
    # Mirror whatever CHAT-INIT settled on (a real manager, or None) onto the
    # process-wide singleton the `agent_response` job-worker handler reads —
    # it has no `Request`/`app` in scope to read `app.state.chat_manager`
    # from directly (see app.chat.manager.get_current_chat_manager).
    from app.chat.manager import set_current_chat_manager

    set_current_chat_manager(app.state.chat_manager)
    if app.state.chat_manager is not None:
        from app.chat.agent_job_turns import register_agent_job_outcome_processor
        from app.chat.agent_jobs import process_envelope

        register_agent_job_outcome_processor(process_envelope)
    # --- end CHAT-INIT -------------------------------------------------------

    # --- SLACK-INIT: resolve bot user id once (mention loop-guard / strip) ---
    app.state.slack_bot_user_id = None
    startup_identity = None
    try:
        from services.slack_bot.identity import resolve_bot_user_id

        try:
            startup_bot_token = await asyncio.to_thread(
                _read_slack_secret_bounded, "SLACK_BOT_TOKEN", _SLACK_READ_BOUND_S
            )
        except Exception:
            startup_bot_token = ""
        app.state.slack_bot_user_id = await resolve_bot_user_id(startup_bot_token) if startup_bot_token else None
        if app.state.slack_bot_user_id:
            startup_identity = (startup_bot_token, app.state.slack_bot_user_id)
            logger.info("slack bot user id resolved: %s", app.state.slack_bot_user_id)
    except Exception:
        logger.exception("SLACK-INIT failed (non-fatal); bot user id unresolved")
    # --- end SLACK-INIT ------------------------------------------------------

    # --- SLACK SOCKET MODE (optional inbound transport) ----------------------
    # Boot-safety boundary: a Slack misconfig (bad transport value, preflight
    # raising, etc.) must NEVER crash app startup. The helper self-guards
    # start(); this covers everything before it.
    app.state.slack_socket_closed = False
    app.state.slack_socket_wake = asyncio.Event()
    app.state.slack_socket_token_read = None
    app.state.slack_socket_abandoned_read = None
    app.state.slack_socket_vault_failing = False
    try:
        await _start_slack_socket_transport(app)
    except Exception:
        logger.exception("Slack Socket Mode wiring failed (non-fatal)")
    if role_enabled(Role.GATEWAY) or role_enabled(Role.API):
        try:
            _follow_slack_secret_changes(app, initial_identity=startup_identity)
        except Exception:
            logger.exception("slack-secrets-changed subscribe failed (non-fatal)")
    # --- end SLACK SOCKET MODE -----------------------------------------------

    # Run the streamable MCP session manager for the app's lifetime. Starlette
    # does not run a mounted sub-app's lifespan, so the streamable OAuth MCP
    # endpoint would otherwise raise "Task group is not initialized".
    from app.api.mcp_streamable import streamable_session_manager_lifespan

    # Periodic system.duckdb CHECKPOINT (#710) — see _state_checkpoint_loop.
    # Started here (worker-only), not create_app(): the uvicorn --reload
    # master must not touch system.duckdb (same reasoning as the seeding
    # above). This applies only when the system DuckDB singleton is actually
    # open, i.e. on DuckDB-state instances: checkpoint_system_db() never opens
    # one implicitly (it no-ops when no singleton is held). Postgres-state
    # instances must NOT open the system DuckDB — get_system_db() raises under
    # use_pg(), the startup FTS rebuild is skipped there, and every remaining
    # opener routes through the repository factory — so on Postgres the
    # checkpoint_system_db() arm no-ops, while the same loop still folds the
    # operational.duckdb WAL (checkpoint_operational_db) once a CLI login /
    # Slack bind has opened it.
    _checkpoint_interval = _state_checkpoint_interval_s()
    _checkpoint_task = None
    if _checkpoint_interval > 0:
        _checkpoint_task = asyncio.create_task(_state_checkpoint_loop(_checkpoint_interval), name="state-checkpoint")
        logger.info("Periodic state-DB CHECKPOINT every %.0fs", _checkpoint_interval)
    else:
        logger.info("Periodic state-DB CHECKPOINT disabled (AGNES_STATE_CHECKPOINT_INTERVAL_S=0)")

    # Background write-canary for /readyz — see app.api.health_probes. Same
    # placement/lifecycle as the checkpoint task above: started here (in the
    # uvicorn worker process), not create_app() (the --reload master must not
    # touch the DB). "Worker" means the uvicorn worker process, not
    # `Role.WORKER` — this task is intentionally NOT role-gated. Every
    # replica (api/gateway/worker) serves /readyz and must self-report its
    # own write-path health, so the canary runs on all of them.
    from app.api.health_probes import canary_loop

    _canary_task = asyncio.create_task(canary_loop(), name="readiness-canary")

    # Admin-triggered restart watcher (spec 2026-09-29) — every process, any
    # role, like the canary: a restart request addresses processes by role, so
    # each one decides for itself. Returns at once on the DuckDB backend.
    from app.process_restart_watch import restart_watch_loop

    _restart_watch_task = asyncio.create_task(
        restart_watch_loop(start_baseline=_restart_start_baseline), name="process-restart-watch"
    )

    from src.session_telemetry.ledger import flush_loop as otlp_ledger_flush_loop

    _otlp_ledger_task = asyncio.create_task(otlp_ledger_flush_loop(), name="otlp-outcome-ledger")

    from src.observability.worker_load import run_loop as worker_load_loop

    _worker_load_task = asyncio.create_task(worker_load_loop(), name="worker-load-metrics")

    # Worker runtime loop (wave-2B job queue, spec §3.3) — claims and runs
    # jobs off the `jobs` table (src/repositories/jobs.py) via heavy/light
    # lanes (app/worker/runtime.py). Role-gated like the seeds/rebuild-on-boot
    # blocks above, NOT unconditional like the canary above: only a process
    # serving Role.WORKER should poll for and execute work. `all` mode (the
    # default, single-container topology) always includes Role.WORKER, so
    # this is by design still running there — enqueued work keeps executing
    # in-process within seconds, no new deployment requirement for existing
    # single-container operators. Same task-create/cancel placement as the
    # canary task above (started here, in the uvicorn worker process, not
    # create_app() — the --reload master must not touch the DB).
    from app.worker.kinds import register_all_kinds
    from app.worker.runtime import default_worker_id, selected_lanes, worker_loop

    # Populate the process-wide JOB_KINDS registry before the loop starts
    # claiming work — a lane slot that claims a job whose kind isn't yet
    # registered fails it outright (see `_lane_slot`'s "no registered
    # handler" branch). Registration itself is cheap (dict population, no
    # I/O) and idempotent, so it runs unconditionally here, not gated by
    # `role_enabled(Role.WORKER)` below — a non-worker process importing
    # this module (e.g. a one-off script) gets a harmless no-op registry.
    register_all_kinds()

    _worker_task = None
    if role_enabled(Role.WORKER):
        # Fail fast, synchronously, on a bad AGNES_WORKER_LANES token — same
        # posture as the AGNES_ROLE check `role_enabled()` above already
        # depends on (`app.roles.active_roles()` raises at first call).
        # `worker_loop()` re-derives the same value once it actually starts
        # running as a task; calling it here too means a typo'd lane crashes
        # startup instead of merely failing an unawaited background task.
        selected_lanes()
        _worker_task = asyncio.create_task(worker_loop(worker_id=default_worker_id()), name="worker-loop")

    _tune_server_runtime()
    async with streamable_session_manager_lifespan(app):
        from app.process_restart_watch import mark_serving

        mark_serving()
        yield
    # Start the shared drain budget before cancelling anything: the loops
    # cancelled below drain their in-flight DB call, and they must share one
    # bound rather than get a full one each (see health_probes._drain_budget_s).
    from app.api.health_probes import begin_shutdown

    begin_shutdown()
    try:
        if _checkpoint_task is not None:
            _checkpoint_task.cancel()
            try:
                await _checkpoint_task
            except (asyncio.CancelledError, Exception):
                pass  # shutdown path — close_system_db() below does the final CHECKPOINT
        _canary_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _canary_task
        _restart_watch_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _restart_watch_task
        _otlp_ledger_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _otlp_ledger_task
        _worker_load_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _worker_load_task
        # Drain cloud-chat sessions (#2480): pause them (on_detach='pause')
        # so they survive the restart with memory + running processes
        # intact, or kill them with a user-facing "server restarting" notice
        # so a client whose turn was in flight unwedges its composer instead
        # of sitting in the "running" state forever. `ChatManager.shutdown()`
        # implemented all of that from the start but was never called outside
        # tests, so none of it reached a real restart.
        #
        # Placement. After the checkpoint/canary cancels above — those are
        # sub-millisecond in the healthy case and are the drains that most
        # directly protect `close_system_db()` below from an abandoned
        # thread. Before the worker cancel below — the worker's handler
        # drain has its own, far larger budget (AGNES_WORKER_DRAIN_TIMEOUT_S,
        # 45s), and queueing the user-visible notice behind it would
        # routinely push it past the container's stop_grace_period, i.e.
        # SIGKILL and no notice at all. And well before the DB closes: a
        # pause writes `sandbox_paused_at` through the session repo.
        #
        # Bounded by what remains of the SHARED shutdown budget, never a
        # fresh one: pausing N sandboxes is N remote round-trips, and an
        # unbounded wait here is how a graceful stop turns into the SIGKILL
        # it exists to avoid. Nothing here is role-gated — CHAT-INIT already
        # leaves `chat_manager` None on every non-gateway process, so an
        # api/worker replica simply has nothing to drain.
        _chat_mgr = getattr(app.state, "chat_manager", None)
        if _chat_mgr is not None:
            try:
                from app.api.health_probes import drain_budget_s
                from app.chat.manager import set_current_chat_manager

                # Stop handing the manager out first: the worker loop is
                # still running below us and its `agent_response` handler
                # resolves chat through this singleton. None is a state it
                # already handles (503 chat_disabled) — a half-drained
                # manager is not.
                set_current_chat_manager(None)
                await _chat_mgr.shutdown(budget_s=drain_budget_s())
            except Exception:
                logger.exception("chat session drain failed during shutdown (non-fatal)")
        try:
            from app.api.health_probes import drain_budget_s
            from src.voice.config import voice_config
            from src.voice.session import voice_registry

            await voice_registry().drain(min(float(voice_config().drain_timeout_s), drain_budget_s()))
        except Exception:
            logger.exception("voice call drain failed during shutdown (non-fatal)")
        if _worker_task is not None:
            _worker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await _worker_task
        # Cancelling the lease task runs run_with_lease's own cancellation path
        # (stop() the dispatcher if held, then lease_release) — see
        # app/coordination/leases.py and _start_slack_socket_transport above.
        await _close_slack_socket_transport(app)
        # Unsubscribe from the cache-invalidate channel — see the subscribe call
        # earlier in this function for why it's unconditional/non-role-gated.
        _cache_invalidate_unsubscribe = getattr(app.state, "cache_invalidate_unsubscribe", None)
        if _cache_invalidate_unsubscribe is not None:
            try:
                _cache_invalidate_unsubscribe()
            except Exception:
                logger.exception("cache-invalidate unsubscribe failed (non-fatal)")
        # Unsubscribe from the env-overlay-changed channel — see the subscribe
        # call earlier in this function.
        _env_overlay_unsubscribe = getattr(app.state, "env_overlay_unsubscribe", None)
        if _env_overlay_unsubscribe is not None:
            try:
                _env_overlay_unsubscribe()
            except Exception:
                logger.exception("env-overlay-changed unsubscribe failed (non-fatal)")
        _sp_readability_unsubscribe = getattr(app.state, "sp_readability_unsubscribe", None)
        if _sp_readability_unsubscribe is not None:
            try:
                _sp_readability_unsubscribe()
            except Exception:
                logger.exception("sp-readability-invalidate unsubscribe failed (non-fatal)")
        # Flush any buffered llm_usage rows (broker Task 8 — batched ledger
        # writes) BEFORE the system DB closes, so a graceful shutdown doesn't
        # drop the tail of usage the accumulator hadn't hit a size/age
        # threshold for yet.
        try:
            from app.api.broker_agent_policy import usage_accumulator

            usage_accumulator.flush()
        except Exception:
            logger.exception("llm_usage accumulator flush failed during shutdown (non-fatal)")
        # Warm stdio MCP sessions are child processes owned by keeper tasks on
        # THIS loop. Closing them here lets each anyio task group unwind and
        # terminate its subprocess while the loop is still running, instead of
        # leaving them to be reaped when this process dies.
        try:
            from connectors.mcp.session_pool import close_all as close_mcp_sessions

            await close_mcp_sessions()
        except Exception:
            logger.exception("MCP session pool close failed during shutdown (non-fatal)")
        # The broker's shared keep-alive client for the LLM forward
        # (app/api/broker.py::_upstream_client) holds pooled upstream
        # connections on THIS loop; close them while it is still running.
        try:
            from app.api.broker import close_upstream_clients

            await close_upstream_clients()
        except Exception:
            logger.exception("broker upstream client close failed during shutdown (non-fatal)")
        try:
            from app.auth.directory_sync.person import shutdown as stop_directory_profile_writes

            stop_directory_profile_writes()
        except Exception:
            logger.exception("directory profile write queue shutdown failed (non-fatal)")
        # Flush buffered OTLP spans while the loop is still up (no-op when
        # export is off) — a BatchSpanProcessor's own atexit hook would run
        # too late for a graceful compose stop.
        try:
            from src.observability.otel import shutdown_otel

            shutdown_otel()
        except Exception:
            logger.exception("otel shutdown failed (non-fatal)")
        from app.api.health_probes import drain_budget_s
        from app.services.admin_dashboard import setup_rail_refresh_barred
        from src.db import close_analytics_db, close_operational_db, close_system_db

        with setup_rail_refresh_barred(drain_budget_s()) as refresh_barred:
            if refresh_barred:
                close_system_db()
                close_analytics_db()
        close_operational_db()
        # DuckLake reader/writer singletons (wave-2G Task 5) — mirrors the
        # subprocess-handoff path (src.db.close_singleton_connections(), used
        # before a DB-migrator subprocess spawns) which already closes these;
        # graceful process shutdown needs the same release so an open catalog
        # ATTACH (a held libpq connection on a Postgres catalog, or an
        # exclusive file lock on a DuckDB-file catalog) doesn't linger past
        # this process's lifetime. Safe to call unconditionally: a no-op when
        # analytics.backend is legacy or no DuckLake session was ever opened.
        try:
            from src.ducklake_session import close_ducklake_sessions

            close_ducklake_sessions()
        except Exception:
            logger.exception("close_ducklake_sessions failed during shutdown (non-fatal)")

    finally:
        # Paired with begin_shutdown() in a finally: any step above can
        # raise, and leaving the budget marked spent would silently strip
        # the drain from the rest of this process's life.
        from app.api.health_probes import end_shutdown

        end_shutdown()


def _is_truthy_env(name: str) -> bool:
    return os.environ.get(name, "").lower() in ("1", "true", "yes")


def _debug_enabled() -> bool:
    """Whether the FastAPI debug toolbar is mounted. Opt-in via ``DEBUG`` only.

    ``LOCAL_DEV_MODE`` (auth-bypassed dev) used to imply DEBUG, so an operator
    needn't set both. That convenience cost far more than it saved: the
    toolbar's per-request instrumentation (incl. the compose healthcheck) pegs
    CPU on heavy HTML pages, and the local-dev command everyone runs sets
    LOCAL_DEV_MODE. ``/library`` — the heaviest template in the product — took
    MINUTES to answer while ``/api/version`` stayed instant, which reads as a
    database or template fault rather than a middleware one (TCRD-247 was
    filed, and first diagnosed, against schema healing on that evidence).

    A profiler that attaches itself because a *different* flag is set is a trap
    whatever its default, so the toolbar is now armed only by ``DEBUG`` being
    explicitly truthy. Local dev with the toolbar is ``DEBUG=1 LOCAL_DEV_MODE=1``
    — which is what ``docs/development.md`` has always documented.
    """
    return _is_truthy_env("DEBUG")


DEBUG = _debug_enabled()


# Background poll / low-signal endpoints the debug toolbar must NOT attach to.
# They run ~no application queries but fire repeatedly, and every instrumented
# response rewrites the `dtRefresh` cookie — `refresh.js` then repoints the
# toolbar to that request's (near-empty) store and wipes the panel content you
# were reading (the "flickers to 0 / stuck spinner" symptom). Skipping ONLY
# these keeps data XHRs (e.g. /api/marketplace/items, /api/store/entities, whose
# Postgres queries are exactly what you want to inspect) instrumented while the
# pollers stay out of the way. Tunable: add high-frequency, low-signal paths.
#
# Two sets: EXACT skips only the listed path verbatim (so e.g. `/api/health`
# does NOT inadvertently skip `/api/health/detailed`, which is a separate
# authenticated admin diagnostics endpoint — see app/api/health.py). PREFIXES
# skips the listed path AND any sub-path (whole subtree is a poll surface).
_TOOLBAR_SKIP_EXACT = (
    "/api/version",
    "/api/health",
)
_TOOLBAR_SKIP_PREFIXES = ("/api/notifications",)


def _toolbar_show_callback(request, settings) -> bool:
    """Decide whether the debug toolbar attaches to a request.

    Replaces the upstream default (which reads `request.app.debug`) — we keep
    `app.debug=False` so our @app.exception_handler(Exception) runs instead of
    Starlette's debug-only ServerErrorMiddleware, but we still want the
    toolbar mounted. Read DEBUG / LOCAL_DEV_MODE env directly so operators who
    flip the env at runtime (rare) see the change without re-import.

    Document navigations AND data XHRs are instrumented (so async/XHR-loaded
    listings show their queries); only the toolbar's own ``/_debug_toolbar``
    endpoints (always allowed) and the background pollers in
    ``_TOOLBAR_SKIP_PREFIXES`` are special-cased. See that constant for why the
    pollers must be excluded. For comprehensive, request-independent capture of
    EVERY query (incl. async/threadpool), see the DEBUG-gated logger in
    ``app/debug/postgres_panel.py`` (logger ``agnes.db.postgres``).
    """
    if not _debug_enabled():
        return False
    path = request.url.path
    if path.startswith("/_debug_toolbar"):
        return True  # toolbar's own render_panel + static — always, or panels can't load
    if path in _TOOLBAR_SKIP_EXACT:
        return False
    if any(path == p or path.startswith(p + "/") for p in _TOOLBAR_SKIP_PREFIXES):
        return False
    return True


def create_app() -> FastAPI:
    from app.serialization import AgnesJSONResponse

    app = FastAPI(
        title="AI Harness",
        description="Self-hosted AI harness: governed data access, skills marketplace, corporate memory, and agent workspaces",
        version=APP_VERSION,
        lifespan=lifespan,
        # Swagger UI / OpenAPI JSON gated behind authentication — custom
        # routes added below before the web_router catch-all. Setting these
        # to None disables FastAPI's default unauthenticated endpoints.
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        # All JSON responses label datetime fields with an explicit UTC
        # offset — see app/serialization.py for the why.
        default_response_class=AgnesJSONResponse,
        # Intentionally NOT debug=DEBUG: FastAPI's debug=True installs
        # Starlette's ServerErrorMiddleware which intercepts unhandled
        # Exceptions and renders a plain-HTML traceback BEFORE our
        # @app.exception_handler(Exception) can run — robbing the 500 page
        # of its chrome and the debug toolbar. We get the toolbar back via
        # SHOW_TOOLBAR_CALLBACK below (reads DEBUG env directly instead of
        # request.app.debug).
        debug=False,
    )

    from app.middleware.enforcement_snapshot import EnforcementSnapshotMiddleware
    from app.middleware.head_as_get import HeadAsGetMiddleware
    from app.middleware.sharepoint_turn_marks import SharePointTurnMarksMiddleware

    from app.middleware.worker_load import RouteCpuMiddleware

    app.add_middleware(RouteCpuMiddleware)
    app.add_middleware(SharePointTurnMarksMiddleware)
    app.add_middleware(EnforcementSnapshotMiddleware)
    app.add_middleware(HeadAsGetMiddleware)

    @app.middleware("http")
    async def _admin_elevation(request, call_next):
        # Admin elevation consent gate (app/auth/elevation.py): stamp the
        # request-scoped paused/elevated flag from the cookie (or instance
        # default) before any authorization runs, reset after. Only ever
        # REDUCES privilege — see the module docstring.
        from app.auth.elevation import (
            ELEVATION_COOKIE,
            request_is_noninteractive,
            reset_for_request,
            resolve_from_cookie,
            set_paused_for_request,
        )

        token = set_paused_for_request(
            resolve_from_cookie(
                request.cookies.get(ELEVATION_COOKIE),
                # Non-interactive callers (Bearer CLI/PAT/service tokens, or a
                # sole X-StorageApi-Token header) have no cookie jar to
                # re-elevate with, so the instance-wide default must not apply
                # (an explicit paused cookie still would). A request carrying a
                # session cookie stays interactive even if it also sends the
                # header — see request_is_noninteractive (Devin review #1288).
                bearer_auth=request_is_noninteractive(
                    authorization=request.headers.get("authorization", ""),
                    has_session_cookie=bool(request.cookies.get("access_token")),
                    has_sapi_header=bool(request.headers.get("x-storageapi-token")),
                ),
            )
        )
        try:
            return await call_next(request)
        finally:
            reset_for_request(token)

    @app.middleware("http")
    async def _add_version_headers(request, call_next):
        response = await call_next(request)
        # /api/* only — headers are advisory to the agnes CLI; UI/docs/marketplace
        # traffic doesn't consume them.
        if request.url.path.startswith("/api/"):
            response.headers["X-Agnes-Latest-Version"] = APP_VERSION
            response.headers["X-Agnes-Min-Version"] = MIN_COMPAT_CLI_VERSION
            response.headers["X-Agnes-Accepts"] = server_capabilities()
            response.headers["X-Agnes-New-Version-Notice"] = "on"
        # Server-rendered HTML must not be heuristically cached by the browser.
        # The setup hero (/home, /setup, /install) bakes render-time values
        # into the markup — RBAC-filtered plugin grants, the live connector
        # manifest, the operator's instance brand/host. (The install prompt's
        # CLI step used to also bake a version-pinned `/cli/wheel/{name}` URL
        # that 404s the moment the server upgrades between render and
        # execution; it now downloads via the unversioned `/cli/download`
        # endpoint instead, which is immune to that race — but the page as a
        # whole still isn't safe to cache.) Without an explicit directive a
        # browser reuses a stale cached document across a redeploy. `no-store`
        # forces a fresh render on every load. Scoped to text/html so JSON
        # APIs and the immutable-cached static / marketplace-image assets are
        # untouched; an explicit Cache-Control set by a route still wins.
        ctype = response.headers.get("content-type", "")
        if ctype.startswith("text/html") and "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.middleware("http")
    async def _refuse_cli_that_cannot_self_upgrade(request, call_next):
        if request.url.path.startswith("/api/"):
            refusal = upgrade_required_response(request)
            if refusal is not None:
                return refusal
        return await call_next(request)

    # FastAPI debug toolbar — only when DEBUG=1 in env. Injects per-request
    # HTML overlay (headers, routes, timer, profiling, logs) on any HTML
    # response; harmless on JSON. Inner try/except is for the import only:
    # if a developer sets DEBUG=1 without installing dev deps, log a warning
    # instead of crashing. The middleware mount itself fails loud if broken.
    #
    # Mounted FIRST (innermost on response) so it sees the raw HTML BEFORE
    # GZip compresses it — debug_toolbar.middleware decodes response bodies
    # as UTF-8 to inject markup, and a gzipped body fails that decode (the
    # toolbar's own `Accept-Encoding` skip-check reads response headers, not
    # request headers, so it never trips).
    if DEBUG:
        try:
            from debug_toolbar.middleware import DebugToolbarMiddleware
            from jinja2 import FileSystemLoader

            # debug_toolbar.middleware splats **kwargs into DebugToolbarSettings
            # (a pydantic-settings model with case-insensitive UPPERCASE fields).
            # Pass field names as kwargs to add_middleware — `panels` becomes
            # `PANELS`, etc. Do NOT wrap them in a `settings={...}` dict —
            # that hits the model's actual `SETTINGS` field (Sequence[BaseSettings])
            # and fails validation. Field reference:
            # https://github.com/mongkok/fastapi-debug-toolbar/blob/master/debug_toolbar/settings.py
            # ProfilingPanel (pyinstrument) is intentionally omitted: it
            # raises "There is already a profiler running" under uvicorn's
            # async context because pyinstrument's stack sampler can't be
            # nested per task. Re-enable per-developer if you really want it
            # via env override; the rest of the panels are async-safe.
            #
            # JINJA_LOADERS prepends our app/debug/templates so DuckDBPanel
            # can resolve `panels/duckdb.html`. The toolbar's built-in loader
            # (PackageLoader for debug_toolbar/templates) stays appended via
            # ChoiceLoader, so first-party panels still render.
            _debug_templates_dir = Path(__file__).parent / "debug" / "templates"
            _toolbar_settings = dict(
                panels=[
                    "debug_toolbar.panels.headers.HeadersPanel",
                    "debug_toolbar.panels.routes.RoutesPanel",
                    "debug_toolbar.panels.settings.SettingsPanel",
                    "debug_toolbar.panels.versions.VersionsPanel",
                    "debug_toolbar.panels.timer.TimerPanel",
                    "debug_toolbar.panels.logging.LoggingPanel",
                    "app.debug.duckdb_panel.DuckDBPanel",
                    "app.debug.postgres_panel.PostgresPanel",
                ],
                jinja_loaders=[FileSystemLoader(str(_debug_templates_dir))],
                show_toolbar_callback="app.main._toolbar_show_callback",
            )
            # Eagerly register the toolbar's own routes
            # (/_debug_toolbar/render_panel/ + /_debug_toolbar/static mount)
            # NOW, before app.web.router's /{full_path:path} catch-all gets
            # added by include_router(web_router). Otherwise the catch-all
            # swallows the toolbar's own GET requests and the panel scripts
            # render our 404 page. We can't construct DebugToolbarMiddleware
            # directly on the FastAPI app (its `while not isinstance(...,
            # APIRouter): self.router = self.router.app` walk fails — FastAPI
            # has `.router`, not `.app`), so call init_toolbar's body
            # ourselves on the APIRouter directly. add_middleware below still
            # works lazily; init_toolbar's NoMatchFound guard skips re-adding
            # routes when called the second time.
            from debug_toolbar.api import render_panel as _render_panel_view
            from debug_toolbar.middleware import show_toolbar as _show_toolbar
            from debug_toolbar.settings import DebugToolbarSettings
            from fastapi import HTTPException as _HTTPException
            from fastapi import status as _status
            from fastapi.staticfiles import StaticFiles as _StaticFiles

            _eager_settings = DebugToolbarSettings(**_toolbar_settings)

            async def _require_show_toolbar(request, call_next=None):
                """Mirror DebugToolbarMiddleware.require_show_toolbar: 404 the
                toolbar API for clients that wouldn't see the toolbar."""
                if not _show_toolbar(request, _eager_settings):
                    raise _HTTPException(status_code=_status.HTTP_404_NOT_FOUND)
                return await _render_panel_view(request)

            app.router.get(
                _eager_settings.API_URL,
                name="debug_toolbar.render_panel",
                include_in_schema=False,
            )(_render_panel_view)
            app.router.mount(
                _eager_settings.STATIC_URL,
                _StaticFiles(packages=["debug_toolbar"]),
                name="debug_toolbar.static",
            )

            app.add_middleware(DebugToolbarMiddleware, **_toolbar_settings)
        except ImportError:
            logger.warning(
                "DEBUG=1 but fastapi-debug-toolbar not installed; toolbar disabled",
            )

    app.add_middleware(ContentTypeGZipMiddleware, minimum_size=1024)

    app.state.limiter = _auth_rate_limiter
    app.add_exception_handler(_AuthRateLimitExceeded, _auth_rate_limit_handler)
    app.add_exception_handler(ScimError, scim_error_handler)

    # Session middleware (required for OAuth state)
    from app.secrets import get_session_secret

    session_secret = get_session_secret()
    if len(session_secret) < 32:
        # Same gate JWT applies (app/auth/jwt.py:_get_secret_key) — keeps the
        # two HMAC surfaces consistent. session_internal_roles + google_groups
        # are trusted off the cookie signature; a weak SESSION_SECRET means
        # those gates are weak too.
        import warnings as _warnings

        _warnings.warn(
            f"SESSION_SECRET is {len(session_secret)} chars — minimum 32 recommended",
            UserWarning,
            stacklevel=2,
        )
    app.add_middleware(SessionMiddleware, secret_key=session_secret)

    # CORS for CLI and external clients
    cors_origins = [
        o.strip()
        for o in os.environ.get("CORS_ORIGINS", "http://localhost:3000,http://localhost:8000").split(",")
        if o.strip()
    ]
    cors_allow_credentials = True
    # Captured HERE, from the same read the middleware is configured with:
    # the readiness handler's per-app CORS grant must agree with the
    # middleware about whether a wildcard is in force, and `create_app`
    # loads overlay env AFTER this point — a request-time env re-read could
    # see a different value than the middleware did (Devin on #1321).
    app.state.cors_has_wildcard = "*" in cors_origins
    # Data-app subdomains are deliberately NOT allowed here. The holding
    # page's readiness poll (data_app_waking.html on `<slug>.<base>`) does
    # need a credentialed cross-origin read of ONE response — but this
    # middleware is app-wide, those subdomains serve user-authored app code,
    # and the session cookie already rides to the main host from them
    # (`Domain=.<parent>`, same-site). A subdomain `allow_origin_regex`
    # paired with `allow_credentials=True` therefore let any hosted app's JS
    # read every authenticated endpoint as its viewer. The poll's allowance
    # lives route-scoped and per-app instead:
    # `app.api.data_apps._readiness_cors_headers` (Devin Review on this PR).
    if "*" in cors_origins:
        # SECURITY: Starlette's CORSMiddleware, when allow_origins contains "*"
        # AND allow_credentials=True, reflects the caller's Origin into
        # Access-Control-Allow-Origin and returns Allow-Credentials: true — an
        # any-origin-with-credentials policy (cookies / Authorization usable
        # from any website), not the browser-rejected literal "*". Refuse that
        # combination: keep the wildcard but drop credentials, so a
        # misconfigured CORS_ORIGINS can't expose authenticated endpoints
        # cross-origin. Operators who need credentialed CORS must list explicit
        # origins.
        logger.error(
            "CORS_ORIGINS contains '*': disabling allow_credentials to avoid an "
            "any-origin-with-credentials CORS policy. Set an explicit origin allowlist."
        )
        cors_allow_credentials = False
        # The wildcard also OVERWRITES per-route CORS grants: with
        # allow_all_origins the middleware stamps `Access-Control-Allow-Origin:
        # *` (credential-less) over response headers a handler set, which
        # breaks the data-app readiness poll's per-app credentialed grant
        # (app/api/data_apps.py::_readiness_cors_headers) — the subdomain
        # holding page then polls forever. Say so where the operator is
        # already being told their CORS config is wrong.
        try:
            from app.instance_config import get_data_apps_config

            if (get_data_apps_config().get("subdomain_base") or "").strip():
                logger.error(
                    "CORS_ORIGINS='*' with data_apps.subdomain_base configured: the "
                    "readiness poll on data-app subdomains needs a credentialed "
                    "per-app CORS grant, which the wildcard overrides — subdomain "
                    "holding pages will not detect the app coming up until "
                    "CORS_ORIGINS lists explicit origins."
                )
        except Exception:
            pass

    # CSRF gate for cookie-authenticated state-changing requests (F2). The
    # double-submit `web_csrf` token covers only the HTML form handlers; the
    # `/api/**` JSON surface is cookie-session authed with no token and its
    # protection was implicit (Pydantic bodies force a pre-flighted
    # `application/json`, `SameSite=Lax` drops a cross-site cookie). That misses
    # no-body mutations (`POST /api/sync/trigger`, the admin `run-*` family are
    # CORS-simple) and the sibling-sub-domain case (a data-app on `.<base>` is
    # same-site, so Lax keeps the cookie). This gate refuses a cookie-only
    # state-changing request the browser reports as cross-origin. Added BEFORE
    # CORSMiddleware so it is the INNERMOST app-wide middleware: it runs after
    # DataAppSubdomainMiddleware rewrites a sub-domain request to
    # `/apps/<slug>/...`, so its proxy-path skip matches those too. It reuses the
    # same parsed `cors_origins`, so an operator's explicit credentialed
    # cross-origin allowlist is honored in one place. The env kill switch
    # mirrors the CORS_ORIGINS / AGNES_TRUSTED_PROXY_HOPS operator-config
    # precedent (a plain env read, not a user-facing switch).
    from app.middleware.csrf_origin import CsrfOriginMiddleware

    csrf_origin_enforce = os.environ.get("AGNES_CSRF_ORIGIN_ENFORCE", "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }
    app.add_middleware(
        CsrfOriginMiddleware,
        allowed_origins=set(cors_origins),
        enabled=csrf_origin_enforce,
    )

    from app.middleware.nul_character import NulCharacterMiddleware

    app.add_middleware(NulCharacterMiddleware)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=cors_allow_credentials,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Artifacts reader host, live-data routes only: a published document is
    # sandboxed into an opaque origin, so its helper's token-authenticated
    # fetches carry `Origin: null`, which the middleware above rejects at
    # preflight. Added AFTER it so it runs OUTSIDE it (answers the preflight
    # first, stamps the response last) and still INSIDE the artifacts-host
    # rewrite below (which tags the scope it keys on). Inert everywhere else.
    from app.artifacts.data_cors import ReaderDataCorsMiddleware

    app.add_middleware(ReaderDataCorsMiddleware)

    from app.middleware.chat_admin_change import ChatAdminChangeMiddleware

    app.add_middleware(ChatAdminChangeMiddleware)

    # Data-apps subdomain rewrite (Task 8): `<slug>.<subdomain_base>` host
    # requests get `scope["path"]` rewritten to `/apps/<slug>/...` before
    # routing. Pure passthrough (a no-op) unless `data_apps.subdomain_base`
    # is configured. Position among the other middlewares doesn't matter —
    # routing itself is innermost regardless of add_middleware order — but
    # it must run for both "http" and "websocket" scopes (the data-app WS
    # bridge lives at the same rewritten path), which rules out
    # http-only middlewares like CORSMiddleware/SessionMiddleware as a
    # model to imitate ordering from.
    from app.data_apps_subdomain import DataAppSubdomainMiddleware

    app.add_middleware(DataAppSubdomainMiddleware)

    # Artifacts host (spec 2026-09-15 §8): a request whose `Host` is
    # `artifacts.host` is tagged and rewritten onto the internal `/_pub`
    # prefix that `app/api/artifacts_reader.py` owns. Same pure-ASGI shape
    # and the same reason as the data-apps rewrite above — the reader streams
    # author HTML, so nothing here may buffer a body. Inert when
    # `artifacts.host` is unset (the default).
    from app.artifacts.host_middleware import ArtifactsHostMiddleware

    app.add_middleware(ArtifactsHostMiddleware)

    # Read-only "view this page as another user" (app/auth/view_as.py): stamp
    # the request-scoped ticket, and refuse every non-GET/HEAD request (and
    # every WebSocket handshake) while one is active. Pure ASGI, so it covers
    # the "websocket" scope too — an http-only middleware would leave the one
    # bidirectional channel in the app outside a read-only mode.
    #
    # Position is not load-bearing beyond "outside routing": the guard refuses
    # by METHOD before the handler runs, and the two authorization guards it
    # feeds (app.auth.access.is_user_admin, app.auth.elevation.elevation_paused)
    # read a contextvar, not middleware order. Registered here so the refusal
    # still gets security headers and a request id.
    from app.middleware.view_as_readonly import ViewAsReadOnlyMiddleware

    app.add_middleware(ViewAsReadOnlyMiddleware)

    from app.middleware.admin_gate_closed import AdminGateClosedMiddleware

    app.add_middleware(AdminGateClosedMiddleware)

    # Refuse an oversized Artifacts write body before it is buffered (the
    # `max_html_bytes` check only runs after the JSON is parsed).
    from app.middleware.artifacts_body_limit import ArtifactsBodyLimitMiddleware

    app.add_middleware(ArtifactsBodyLimitMiddleware)

    # Baseline security response headers (non-breaking CSP subset,
    # X-Frame-Options, nosniff, Referrer-Policy, HSTS on https) — set at the app
    # layer so protection is independent of which TLS terminator is deployed,
    # not only the bundled Caddy. Pure ASGI (SSE-safe). See
    # app/middleware/security_headers.py.
    from app.middleware.security_headers import SecurityHeadersMiddleware

    app.add_middleware(SecurityHeadersMiddleware)

    from app.middleware.identity_fingerprint import IdentityFingerprintMiddleware

    app.add_middleware(IdentityFingerprintMiddleware)

    # Fallback audit safety net (F1 — audit-full-coverage plan, Task 2) —
    # writes a generic `http.request` row for any authenticated mutating
    # request whose handler wrote no audit row of its own. Added BEFORE
    # AuditTimingMiddleware below so it ends up the more INNER of the two:
    # by the time its post-response check runs (after `await self.app(...)`
    # returns), AuditTimingMiddleware's "before" phase has already stamped
    # the correlation_id contextvar this middleware reads as a tie-break.
    # See app/middleware/audit_fallback.py for the full mechanism (and why
    # it does NOT lean on the audit-identity contextvar alone).
    from app.middleware.audit_fallback import AuditFallbackMiddleware

    app.add_middleware(AuditFallbackMiddleware)

    # Audit-timing + request-meta contextvars (pure ASGI, zero hot-path
    # overhead) — lets AuditRepository.log() auto-fill duration_ms,
    # client_ip and correlation_id for every HTTP-triggered audit write;
    # see src/audit_context.py. Added BEFORE RequestIdMiddleware below so
    # RequestIdMiddleware ends up the more OUTER of the two (see the next
    # comment) and this middleware can read request_id_var already set.
    from app.middleware.audit_timing import AuditTimingMiddleware

    app.add_middleware(AuditTimingMiddleware)

    # RequestIdMiddleware mounted LAST (of this pair) — Starlette inserts
    # middleware at index 0, so the last add_middleware call ends up
    # OUTERMOST and runs FIRST per request. The request_id ContextVar is
    # set before any downstream middleware or handler runs (including
    # AuditTimingMiddleware just above, which reads it for correlation_id),
    # and every response gets the x-request-id header.
    app.add_middleware(RequestIdMiddleware)

    # HTTP request metrics (three-plane wave 2D, task 1) — registered as an
    # `@app.middleware("http")` function (not add_middleware) so it becomes
    # the true OUTERMOST layer, even later than RequestIdMiddleware above:
    # duration then captures the full per-request latency including every
    # other middleware (gzip, CORS, session, rate limiting, request-id).
    # Skips METRICS_PATH itself — scraping must never grow the series it's
    # reading. Uses the FastAPI-matched route TEMPLATE
    # (request.scope["route"].path), never the raw path, to keep label
    # cardinality bounded; falls back to UNMATCHED_PATH when no route
    # matched at all (e.g. a CORS preflight short-circuited before routing
    # ran). See app/observability/metrics.py.
    import time as _time

    from app.observability.metrics import METRICS_PATH, observe_http, path_template_of

    @app.middleware("http")
    async def _observe_http_metrics(request, call_next):
        if request.url.path == METRICS_PATH:
            return await call_next(request)
        start = _time.monotonic()
        try:
            response = await call_next(request)
            duration = _time.monotonic() - start
            observe_http(request.method, path_template_of(request.scope), response.status_code, duration)
            return response
        except Exception:
            duration = _time.monotonic() - start
            observe_http(request.method, path_template_of(request.scope), 500, duration)
            raise

    from app.middleware.worker_load import WorkerLoadMiddleware

    app.add_middleware(WorkerLoadMiddleware)

    # Load .env_overlay (persisted by /api/admin/configure)
    from app.secrets import _state_dir, remember_server_env

    remember_server_env()

    _overlay = _state_dir() / ".env_overlay"
    if _overlay.exists():
        for line in _overlay.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                # Override, NOT setdefault: the overlay is the admin's
                # persisted runtime configuration (secrets set via
                # /api/admin/configure and the chat "configure secrets" UI,
                # e.g. ANTHROPIC_API_KEY, marketplace PATs). It
                # MUST win over an image-baked default of the same name.
                # With setdefault, a stale baked key already occupying
                # os.environ shadowed the overlay, so rotating a key via the
                # UI was silently discarded on the next restart and chat broke
                # with a 401. This matches persist_overlay_token's own
                # ``os.environ[k] = v`` write semantics — set once at the UI,
                # win consistently across restarts.
                os.environ[k.strip()] = v.strip()

    # Vault-mode overlay tokens (wave 2C task 6) — loaded AFTER the legacy
    # file above so a vault row for the same env_name wins on conflict. This
    # is the vault-mode analogue of the file load: an admin save under
    # AGNES_VAULT_KEY goes straight to the vault (see
    # app.secrets.persist_overlay_token), never touching the file, so this
    # process must also read the vault to see it. No-ops when the vault
    # isn't configured (keyless/S-tier) or has no env_overlay/* rows yet.
    try:
        from app.secrets import reapply_all_overlay_tokens_from_vault

        reapply_all_overlay_tokens_from_vault()
    except Exception:
        logger.exception("vault overlay token load failed at boot (non-fatal)")

    # Load instance config on startup
    try:
        from app.instance_config import InstanceConfigUnreadable, load_instance_config, reset_cache

        # `strict=True` + a cache drop: this is THE boot check, and it has to
        # actually read the file. Importing this module already loads the
        # config once, so without the reset the startup call returns the cache
        # and inspects nothing — which is how the refusal quietly stopped
        # existing when it was gated on a "have we booted yet" flag instead.
        reset_cache()
        load_instance_config(strict=True)
        logger.info("Instance config loaded")
    except InstanceConfigUnreadable:
        # Re-raised, unlike everything else here. The broad `except` below is
        # deliberate — a soft config problem should not stop an instance from
        # serving — but an overlay that exists and cannot be READ is not soft:
        # `database.backend` lives in it, so continuing means either running
        # against the wrong store or 500ing every `get_value()` consumer while
        # looking healthy from the outside. Refusing at boot is the whole point
        # of raising it, and swallowing it here would have made that a comment
        # rather than a behaviour.
        logger.critical("instance config overlay is unreadable — refusing to start")
        raise
    except Exception as e:
        logger.warning(f"Could not load instance config: {e}")

    # Warm the two retired-knob resolvers (`ui_layout`, `experience`) so their
    # one-time warnings land in the BOOT log, which is where an operator
    # upgrading a deployment looks and what CONFIGURATION.md /
    # instance.yaml.example promise ("a one-time startup warning").
    # `_warn_once` fires on first call; without this the first call was
    # whatever request happened to render a page first, so the warning appeared
    # minutes later, interleaved with traffic — or never, on an instance nobody
    # opened. Both resolvers must be called: each owns its own warning.
    try:
        from app.instance_config import get_experience, get_ui_layout, warn_retired_bigquery_enforcement_mode

        get_ui_layout()
        get_experience()
        warn_retired_bigquery_enforcement_mode()
    except Exception as e:  # a warning must never be able to stop a boot
        logger.debug(f"Could not warm retired-knob resolvers: {e}")

    # Startup banner
    from src.db import SCHEMA_VERSION

    logger.info(
        "Agnes %s | channel: %s | schema v%s",
        os.environ.get("AGNES_VERSION", "dev"),
        os.environ.get("RELEASE_CHANNEL", "dev"),
        SCHEMA_VERSION,
    )

    # LOCAL_DEV_MODE: bypass authentication for local development. DO NOT enable in prod.
    # When on, every protected route auto-logs in as a seeded admin user (default dev@localhost).
    from app.auth.dependencies import (
        get_local_dev_email,
        get_local_dev_groups,
        is_local_dev_mode,
    )

    if is_local_dev_mode():
        logger.warning("=" * 60)
        logger.warning("LOCAL_DEV_MODE is ON — authentication is bypassed.")
        logger.warning("All requests auto-authenticate as: %s", get_local_dev_email())
        # Validate + report LOCAL_DEV_GROUPS at startup so a malformed JSON
        # value gets surfaced loudly here instead of silently warning on the
        # first authenticated request. Empty when unset is fine — just say so.
        raw_groups_env = os.environ.get("LOCAL_DEV_GROUPS", "").strip()
        mocked_groups = get_local_dev_groups()
        if raw_groups_env and not mocked_groups:
            logger.warning(
                "LOCAL_DEV_GROUPS is set but produced no valid groups — check the WARNING above for the parse error.",
            )
        elif mocked_groups:
            logger.warning(
                "LOCAL_DEV_GROUPS: mocking %d group(s) into session: %s",
                len(mocked_groups),
                ", ".join(g["id"] for g in mocked_groups),
            )
        else:
            logger.warning("LOCAL_DEV_GROUPS is unset — session.google_groups will be empty.")
        logger.warning("NEVER enable this in a deployment reachable from the internet.")
        logger.warning("=" * 60)

    # Guardrails misconfig surface — fail-CLOSED matrix means an enabled
    # pipeline with no LLM credentials in env will hold every submission
    # at `pending_llm` indefinitely. Surface this LOUDLY at boot so the
    # operator finds the cause before the submission queue piles up.
    try:
        from app.instance_config import (
            get_guardrails_enabled,
            get_guardrails_llm_provider_ready,
            warn_retired_sharepoint_flags,
        )

        # One line per retired SharePoint switch still set in this instance's
        # config. Nothing reads those keys since they collapsed into
        # `sharepoint.enabled`, so without this an upgrade turns the connector
        # off silently — see warn_retired_sharepoint_flags.
        warn_retired_sharepoint_flags()

        if get_guardrails_enabled() and not get_guardrails_llm_provider_ready():
            logger.warning("=" * 60)
            logger.warning(
                "GUARDRAILS ENABLED BUT NO LLM PROVIDER CREDENTIALS FOUND.",
            )
            logger.warning(
                "Set ANTHROPIC_API_KEY (or LLM_API_KEY) in the environment, or disable guardrails in instance.yaml.",
            )
            logger.warning(
                "Until then, every flea-market upload will sit at "
                "status='pending_llm' awaiting admin retry — the LLM "
                "review step cannot run.",
            )
            logger.warning("=" * 60)
    except Exception:
        logger.exception("guardrails readiness probe failed at boot")

    # Static files. VersionedStaticFiles (app/web/cover_files.py) stamps a
    # 1-year immutable Cache-Control only when the request carries the ?v=
    # cache-buster. Most references get it from _static_url; the handful
    # that can't run Jinja (external <script src>, a JS-side fetch/import)
    # get it from a window._ag* URL stamped once in _app_scripts.html
    # instead (see app/web/templates/_app_scripts.html).
    from app.web.cover_files import VersionedStaticFiles

    static_dir = Path(__file__).parent / "web" / "static"
    if static_dir.exists():
        app.mount("/static", VersionedStaticFiles(directory=str(static_dir)), name="static")

    # v50 admin-uploaded cover images. Lives under ${DATA_DIR}/uploads so
    # it survives across deploys (the app/web/static dir gets bundled into
    # the container image and is treated as read-only). The directory is
    # lazily created by app/api/uploads.py — we mkdir here too so the
    # StaticFiles mount has a real directory on boot even before the first
    # upload (avoids the "directory does not exist" 500 on cold systems).
    from app.web.cover_files import CoverFiles
    from src.db import _get_data_dir as _ddir_uploads

    uploads_dir = _ddir_uploads() / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    app.mount(
        "/uploads",
        CoverFiles(directory=str(uploads_dir)),
        name="uploads",
    )

    # Auth providers (conditional registration)
    from app.auth.providers.email import router as email_auth_router
    from app.auth.providers.google import router as google_auth_router
    from app.auth.providers.keboola import router as keboola_auth_router
    from app.auth.providers.microsoft import router as microsoft_auth_router
    from app.auth.providers.password import router as password_auth_router
    from app.auth.providers.sso import router as sso_auth_router

    # API routers
    app.include_router(auth_router)
    app.include_router(google_auth_router)
    app.include_router(password_auth_router)
    app.include_router(email_auth_router)  # Always register, check availability per-request
    app.include_router(keboola_auth_router)  # Always register, availability + allowlist per-request
    app.include_router(microsoft_auth_router)  # Always register, availability + allowlist per-request
    app.include_router(sso_auth_router)  # Always register; inline per-route gating (test mode must stay reachable)
    from app.api.keboola_login_projects import router as keboola_login_projects_router

    app.include_router(keboola_login_projects_router)  # select-mode project import (same allowlist gate)
    app.include_router(health_router)

    from app.api import health_probes

    app.include_router(health_probes.router)  # /healthz + /readyz, unauthenticated LB probes

    from app.observability.metrics import router as prometheus_metrics_router

    app.include_router(prometheus_metrics_router)  # /metrics, unauthenticated Prometheus scrape endpoint
    app.include_router(sync_router)
    app.include_router(jobs_router)
    app.include_router(data_router)
    app.include_router(query_router)
    app.include_router(users_router)
    app.include_router(memory_signals_router)
    app.include_router(memory_open_questions_router)
    app.include_router(memory_improvements_router)
    app.include_router(memory_question_offers_router)
    app.include_router(memory_question_asks_router)
    app.include_router(decision_offers_router)
    app.include_router(memory_source_gaps_router)
    app.include_router(memory_curated_questions_router)
    app.include_router(company_decisions_router)
    app.include_router(decision_requests_router)
    app.include_router(memory_review_router)
    app.include_router(memory_review_admin_router)
    app.include_router(brain_pages_router)
    app.include_router(memory_received_router)
    app.include_router(memory_router)
    app.include_router(upload_router)
    app.include_router(web_telemetry_router)
    app.include_router(scripts_router)
    app.include_router(settings_router)
    app.include_router(catalog_router)
    app.include_router(library_collection_router)
    app.include_router(library_collection_file_router)
    app.include_router(library_router)
    app.include_router(telegram_router)
    app.include_router(admin_router)
    app.include_router(admin_bigquery_test_router)
    app.include_router(admin_artifact_data_approvals_router)
    app.include_router(admin_artifact_guests_router)
    app.include_router(admin_doctor_router)
    app.include_router(admin_keboola_test_router)
    app.include_router(access_router)
    app.include_router(me_access_router)
    app.include_router(me_router)
    app.include_router(me_stats_router)
    app.include_router(me_session_ratings_router)
    app.include_router(attachments_router)
    app.include_router(jira_webhooks_router)
    app.include_router(metrics_router)
    app.include_router(certified_queries_router)
    app.include_router(certified_queries_admin_router)
    app.include_router(certification_requests_router)
    app.include_router(certification_requests_admin_router)
    app.include_router(cant_answer_router)
    app.include_router(help_records_router)
    app.include_router(capability_evidence_router)
    app.include_router(metric_approvals_router)
    app.include_router(metric_approvals_admin_router)
    app.include_router(glossary_router)
    app.include_router(documentation_router)
    app.include_router(setup_advanced_router)
    app.include_router(semantic_annotations_router)
    app.include_router(semantic_dataset_links_router)
    app.include_router(semantic_models_router)
    app.include_router(metadata_router)
    app.include_router(query_hybrid_router)
    app.include_router(cli_artifacts_router)
    app.include_router(desktop_artifacts_router)
    # /llms.txt: root-level, unauthenticated setup doc — must precede web_router's catch-all.
    app.include_router(llms_txt_router)
    app.include_router(cli_auth_router)
    app.include_router(login_options_router)
    app.include_router(setup_install_router)
    app.include_router(home_api_router)
    app.include_router(page_data_router)
    app.include_router(tokens_router)
    app.include_router(tokens_admin_router)
    app.include_router(admin_service_accounts_router)
    app.include_router(own_groups_router)
    app.include_router(service_problems_router)
    app.include_router(access_policies_router)
    app.include_router(issue_connectors_admin_router)
    app.include_router(issue_connector_router)
    app.include_router(agents_admin_router)
    app.include_router(conversational_agents_router)
    app.include_router(agent_settings_changes_router)
    app.include_router(agent_settings_undo_router)
    app.include_router(chat_connections_router)
    app.include_router(agent_builder_page_router)
    app.include_router(agent_templates_router)
    app.include_router(agent_instructions_router)
    app.include_router(chief_of_staff_router)
    app.include_router(agent_instruction_revisions_router)
    app.include_router(agent_voice_router)
    app.include_router(voice_browser_router)
    app.include_router(voice_browser_ws_router)
    app.include_router(voice_twilio_router)
    app.include_router(voice_twilio_ws_router)
    app.include_router(admin_agents_router)
    app.include_router(agent_runtime_router)
    app.include_router(agent_runtime_shared_files_router)
    app.include_router(agent_sessions_router)
    app.include_router(agent_conversations_router)
    app.include_router(agent_panel_router)
    app.include_router(agent_pause_router)
    app.include_router(agent_tasks_router)
    app.include_router(agent_questions_router)
    app.include_router(agent_topics_router)
    app.include_router(chat_channels_router)
    app.include_router(chat_channels_agent_router)
    app.include_router(chat_channels_admin_router)
    app.include_router(chat_channel_contributions_router)
    app.include_router(collaborative_sessions_router)
    app.include_router(collaborative_artifact_router)
    app.include_router(collaborative_seat_router)
    app.include_router(standing_instructions_router)
    app.include_router(agent_delegation_router)
    app.include_router(agent_webhooks_router)
    app.include_router(agent_memory_router)
    app.include_router(agent_schedules_router)
    app.include_router(agent_schedules_admin_router)
    app.include_router(agent_schedule_proposals_router)
    app.include_router(own_schedules_router)
    app.include_router(own_settings_router)
    app.include_router(agent_tool_approvals_router)
    app.include_router(agent_triggers_router)
    app.include_router(agent_triggers_public_router)
    app.include_router(agent_execution_profile_router)
    app.include_router(agent_credentials_router)
    app.include_router(agent_exchanges_router)
    app.include_router(agent_handoffs_router)
    app.include_router(v2_catalog_router)
    app.include_router(v2_schema_router)
    app.include_router(v2_sample_router)
    app.include_router(v2_scan_router)
    app.include_router(v2_marketplace_router)
    app.include_router(marketplaces_router)
    app.include_router(data_packages_router)
    app.include_router(admin_mcp_router)
    app.include_router(admin_mcp_member_access_router)
    app.include_router(admin_mcp_source_instructions_router)
    app.include_router(admin_datasource_secrets_router)
    app.include_router(admin_slack_secrets_router)
    app.include_router(admin_wallet_secrets_router)
    app.include_router(wallet_mandates_router)
    app.include_router(wallet_finance_router)
    app.include_router(wallet_notice_settings_router)
    app.include_router(wallet_purchases_router)
    app.include_router(wallet_history_router)
    app.include_router(wallet_reports_router)
    app.include_router(wallet_access_router)
    app.include_router(wallet_finance_access_router)
    app.include_router(admin_support_secrets_router)
    app.include_router(admin_issue_triage_router)
    app.include_router(admin_data_app_files_secrets_router)
    app.include_router(admin_data_apps_router)
    app.include_router(admin_ai_key_router)
    app.include_router(package_access_requests_router)
    app.include_router(admin_sensitivity_provider_key_router)
    app.include_router(admin_voice_secrets_router)
    app.include_router(admin_teams_secrets_router)
    app.include_router(admin_google_chat_router)
    app.include_router(admin_search_key_router)
    app.include_router(admin_push_secrets_router)
    app.include_router(me_phone_numbers_router)
    app.include_router(push_devices_router)
    app.include_router(push_opened_router)
    app.include_router(admin_cards_router)
    app.include_router(me_preferences_router)
    app.include_router(me_memory_router)
    app.include_router(me_conversations_router)
    app.include_router(admin_jira_secrets_router)
    app.include_router(admin_sso_router)
    app.include_router(admin_group_sources_router)
    app.include_router(admin_directory_router)
    app.include_router(admin_unit_groups_router)
    app.include_router(admin_directory_imports_router)
    app.include_router(directory_import_job_router)
    app.include_router(admin_directory_sources_router)
    app.include_router(admin_directory_absences_router)
    app.include_router(directory_absences_job_router)
    app.include_router(admin_directory_review_router)
    app.include_router(admin_directory_sync_router)
    app.include_router(admin_people_router)
    app.include_router(directory_router)
    app.include_router(people_router)
    app.include_router(capabilities_router)
    app.include_router(people_corrections_router)
    app.include_router(admin_group_sources_entra_router)
    app.include_router(admin_group_sources_google_router)
    app.include_router(source_connections_admin_router)
    app.include_router(admin_sharepoint_router)
    app.include_router(admin_sharepoint_access_router)
    app.include_router(admin_sharepoint_labels_router)
    app.include_router(admin_sharepoint_server_credentials_router)
    app.include_router(sharepoint_sites_router)
    app.include_router(sharepoint_sites_admin_router)
    app.include_router(sharepoint_webhooks_router)
    app.include_router(scim_router)
    app.include_router(admin_extraction_router)
    app.include_router(admin_processes_router)
    app.include_router(admin_scheduler_router)
    app.include_router(admin_graph_router)
    app.include_router(admin_graph_legacy_router)  # retired /api/admin/facts/* — one release
    app.include_router(source_discovery_admin_router)
    app.include_router(mcp_passthrough_router)
    app.include_router(mcp_user_secrets_router)
    app.include_router(mcp_oauth_connect_router)
    app.include_router(source_credentials_router)
    app.include_router(mcp_per_table_router)
    app.include_router(memory_domains_router)
    app.include_router(knowledge_digests_router)
    app.include_router(recipes_public_router)
    app.include_router(recipes_admin_router)
    app.include_router(memory_domain_suggestions_public_router)
    app.include_router(memory_domain_suggestions_admin_router)
    app.include_router(authoring_suggestions_public_router)
    app.include_router(authoring_suggestions_admin_router)
    app.include_router(admin_uploads_router)
    app.include_router(collections_router)
    app.include_router(collection_folder_reindex_router)
    app.include_router(agent_builder_router)
    app.include_router(entity_builder_router)
    app.include_router(package_builder_router)
    app.include_router(mcp_builder_router)
    app.include_router(semantic_model_builder_router)
    app.include_router(graph_router)
    app.include_router(graph_admin_router)
    app.include_router(graph_legacy_router)  # retired /api/facts/* — one release
    app.include_router(graph_legacy_admin_router)
    app.include_router(ontology_router)
    app.include_router(sharing_router)
    app.include_router(share_requests_admin_router)
    app.include_router(knowledge_search_router)
    app.include_router(knowledge_memory_router)
    app.include_router(knowledge_topics_router)
    app.include_router(knowledge_reports_router)
    app.include_router(stack_router)
    app.include_router(stack_views_router)
    app.include_router(initial_workspace_router)
    app.include_router(config_surface_router)
    app.include_router(store_router)
    app.include_router(store_lint_admin_router)
    app.include_router(my_stack_router)
    app.include_router(marketplace_router)
    app.include_router(welcome_router)
    app.include_router(connectors_router)
    app.include_router(claude_md_router)
    app.include_router(prompts_router)
    app.include_router(news_router)
    app.include_router(news_reader_router)
    app.include_router(whats_new_router)
    app.include_router(agnes_features_router)
    app.include_router(cowork_user_router)
    app.include_router(cowork_auth_router)
    app.include_router(mcp_connect_router)

    # MCP mounts — registration order matters. Starlette matches mounts in
    # order and `/api/mcp` is a path-prefix of both `/api/mcp/http/*` and
    # `/api/mcp/oauth/*`, so the more specific routes MUST be registered first
    # or the SSE mount shadows them. Order: consent bridge → streamable app →
    # SSE app (broadest, last).

    # Streamable-HTTP MCP server with native OAuth 2.1 (remote MCP connectors).
    # Boot-safety boundary: a misconfigured public origin must NEVER crash app
    # startup. The canonical trap is SERVER_URL/AGNES_BASE_URL pinning a plain
    # http:// non-localhost origin (tls_mode=none deployments) — the MCP SDK
    # rejects it as OAuth issuer (RFC 8414 requires HTTPS; only localhost /
    # 127.0.0.1 may be http). Degrade: skip the connector, keep the app up.
    try:
        _streamable_app = _make_mcp_streamable_app()
    except Exception:
        _streamable_app = None
        logger.exception(
            "Streamable MCP connector DISABLED: building its OAuth app failed. "
            "Most common cause: AGNES_BASE_URL/SERVER_URL pins a plain-HTTP, "
            "non-localhost origin, which cannot serve as an OAuth issuer "
            "(RFC 8414 requires HTTPS). Set it to an https:// URL — or unset "
            "it and use AGNES_INTERNAL_URL for the chat-sandbox data rails — "
            "to re-enable /api/mcp/http. Everything else keeps running."
        )

    # Native OAuth 2.1 consent/login bridge (/api/mcp/oauth/*). Plain Starlette
    # routes (not a FastAPI router) so this browser OAuth flow stays off the
    # documented JSON-API surface, like the SDK's authorize/token endpoints.
    # Skipped in degraded mode along with the discovery routes below — all
    # three surfaces exist solely for the streamable connector.
    if _streamable_app is not None:
        for _route in _make_mcp_consent_routes():
            app.router.routes.append(_route)

        # Root-level OAuth discovery metadata (RFC 8414 + RFC 9728). The SDK
        # serves these relative to the streamable sub-app (under /api/mcp/http),
        # but standards-compliant MCP clients probe the ORIGIN ROOT, so we also
        # publish them there. Content is identical — endpoints are derived from
        # the issuer URL, not from where the document is served.
        for _route in _mcp_oauth_discovery_routes():
            app.router.routes.append(_route)

        # The bare mount path is the advertised connector URL; Starlette's
        # Mount alone doesn't match it (no trailing slash), so an exact-path
        # route must catch it before the broader SSE mount below does.
        app.router.routes.append(_mcp_streamable_mount_root_route(_streamable_app))
        app.mount("/api/mcp/http", _streamable_app)
    # Lift the FastMCP instance onto the main app so the lifespan can run its
    # session manager (Starlette doesn't run mounted sub-app lifespans). None
    # in degraded mode — streamable_session_manager_lifespan no-ops on None.
    app.state.mcp_streamable_instance = (
        getattr(_streamable_app.state, "mcp_streamable_instance", None) if _streamable_app is not None else None
    )

    # HTTP MCP (SSE transport) for cowork VM access — broadest prefix, last.
    app.mount("/api/mcp", _make_mcp_sse_app())

    app.include_router(cache_warmup_router)
    app.include_router(bq_metadata_refresh_router)
    # Keboola semantic-layer COVERAGE (+ the login-triggered background sync
    # this module still owns). Its scheduled-refresh endpoint is gone —
    # #1707 Block 3 step 4 moved that trigger onto the generic sweep below.
    app.include_router(keboola_semantic_layer_refresh_router)
    # Cross-source, cross-domain coverage (F4.1). Registered next to — not
    # instead of — the Keboola-only coverage router above: that one is a
    # provider inside this one's report.
    app.include_router(semantic_layer_coverage_router)
    # Feedback (F4.5) — its own router because its RBAC shape differs: submit
    # is open to any signed-in caller, only the queue and resolve are admin.
    app.include_router(semantic_feedback_router)
    app.include_router(metric_owner_waiting_router)
    app.include_router(issues_router)
    app.include_router(ui_previews_router)
    # Artifacts (spec 2026-09-15, plan Task 6) -- PG-only, same
    # registration shape as issues_router just above: unconditional, the
    # PG-only repos answer the typed 501 on a DuckDB-backed instance.
    app.include_router(artifact_spaces_router)
    app.include_router(artifact_content_grants_router)
    app.include_router(artifact_pages_router)
    app.include_router(artifact_assets_router)
    app.include_router(artifacts_access_requests_router)
    app.include_router(artifacts_ownership_router)
    app.include_router(artifact_sheets_router)
    app.include_router(artifact_edits_router)
    app.include_router(render_router)
    app.include_router(artifact_working_copies_router)
    app.include_router(artifact_editor_assistant_router)
    app.include_router(artifact_thumbs_router)
    app.include_router(artifacts_router)
    app.include_router(artifact_comments_router)
    app.include_router(artifact_decisions_router)
    app.include_router(workflow_designer_router)
    app.include_router(workflows_router)
    app.include_router(workflow_approvals_router)
    app.include_router(workflow_tasks_router)
    app.include_router(workflow_runs_router)
    app.include_router(workflow_forms_router)
    app.include_router(workflow_run_card_router)
    app.include_router(workflow_event_webhooks_router)
    app.include_router(workflow_recipients_router)
    app.include_router(workflow_triggers_router)
    app.include_router(workflow_triggers_public_router)
    app.include_router(workflows_authority_router)
    app.include_router(workflows_safety_router)
    app.include_router(workflows_bpmn_router)
    app.include_router(artifact_actions_router)
    app.include_router(artifact_guests_router)
    app.include_router(artifact_watches_router)
    app.include_router(artifact_follows_router)
    app.include_router(artifact_recent_opens_router)
    app.include_router(artifact_viewer_state_router)
    app.include_router(artifact_starters_router)
    app.include_router(design_systems_router)
    app.include_router(design_systems_admin_router)
    app.include_router(content_systems_router)
    app.include_router(content_system_examples_router)
    app.include_router(artifacts_admin_router)
    app.include_router(artifacts_admin_overview_router)
    app.include_router(artifacts_handover_router)
    app.include_router(artifacts_usage_telemetry_admin_router)
    app.include_router(admin_workflow_reply_mailbox_router)
    app.include_router(admin_ops_export_router)
    app.include_router(admin_product_events_router)
    app.include_router(me_product_events_router)
    app.include_router(artifacts_store_credentials_admin_router)
    app.include_router(admin_otlp_headers_router)
    app.include_router(admin_kai_e2b_key_router)
    # Inbound receiver for the external support tracker. Sits beside
    # `issues_router` because it writes the same two tables; gated by the
    # push secret in its own handler, never by a session or PAT.
    app.include_router(support_router)
    # Block 3 of #1707: the ONE scheduled refresh over registered
    # `semantic_sources` (git/upload/connection kinds). The Keboola and
    # Databricks refresh endpoints it replaced are gone; their sources are
    # auto-migrated onto this sweep (src/semantic/legacy_migration.py).
    app.include_router(semantic_sources_refresh_router)
    app.include_router(activity_router)
    app.include_router(observability_router)
    app.include_router(admin_user_memory_router)
    app.include_router(admin_memory_notes_router)
    app.include_router(admin_user_sessions_router)
    app.include_router(admin_daily_budget_router)
    app.include_router(admin_sessions_router)
    app.include_router(otlp_router)
    app.include_router(admin_telemetry_ingest_router)
    app.include_router(admin_telemetry_health_router)
    app.include_router(admin_worker_load_router)
    app.include_router(admin_session_analysis_router)
    app.include_router(admin_session_sensitivity_router)
    app.include_router(admin_session_history_router)
    app.include_router(admin_session_taxonomy_router)
    app.include_router(admin_session_taxonomy_health_router)
    app.include_router(admin_session_taxonomy_findings_router)
    app.include_router(admin_usage_router)
    app.include_router(admin_route_compare_router)
    app.include_router(admin_usage_summary_router)
    app.include_router(conversations_export_router)
    app.include_router(admin_reports_router)
    app.include_router(admin_dashboard_router)
    app.include_router(admin_adoption_router)
    app.include_router(admin_upgrade_freeze_router)
    app.include_router(artifacts_gc_router)
    app.include_router(admin_contributed_skills_router)
    app.include_router(db_state_router)
    app.include_router(admin_analytics_router)
    app.include_router(marketplace_server_router)
    app.include_router(chat_router)
    app.include_router(chat_admin_changes_router)
    app.include_router(chat_uploads_router)
    app.include_router(chat_session_files_router)
    app.include_router(chat_citation_router)
    app.include_router(slack_router)
    app.include_router(teams_router)
    app.include_router(admin_chat_router)
    app.include_router(notifications_ws_router)
    app.include_router(notifications_inbox_router)
    app.include_router(computers_router)
    app.include_router(computer_logins_router)
    app.include_router(computer_teach_router)
    app.include_router(computer_screens_router)
    app.include_router(agent_computer_router)
    app.include_router(computers_view_router)
    app.include_router(home_pins_router)
    app.include_router(nav_pins_router)
    app.include_router(data_apps_signals_router)
    app.include_router(monitoring_router)
    app.include_router(home_layout_router)
    app.include_router(home_day_router)
    app.include_router(home_brief_router)
    app.include_router(broker_router)
    app.include_router(kai_router)

    # Git smart-HTTP endpoint for Claude Code: /marketplace.git/*
    # Native ASGI route that shells out to the real `git http-backend` CLI
    # binary (CGI protocol) — see app/marketplace_server/git_router.py for
    # why this replaced the dulwich/WSGI bridge.
    app.include_router(marketplace_git_router)

    # Git smart-HTTP endpoint for internal-mode data apps:
    # /data-apps.git/{slug}/* — same CGI-subprocess mechanism as
    # marketplace_git_router, gated on per-app owner/Admin/grant RBAC
    # instead of a per-caller filtered repo. See app/api/data_apps_git.py.
    app.include_router(data_apps_git_router)
    app.include_router(knowledge_repository_git_router)
    app.include_router(knowledge_repository_router)
    app.include_router(knowledge_repository_admin_router)
    app.include_router(shared_knowledge_router)
    app.include_router(knowledge_repository_shares_router)

    # Control-plane REST for hosted data apps: CRUD, deploy, stop, delete,
    # secrets, logs, readiness, admin reap-idle. See app/api/data_apps.py.
    app.include_router(data_apps_router)
    app.include_router(data_apps_jobs_router)
    app.include_router(data_apps_tables_router)
    app.include_router(data_apps_views_router)
    app.include_router(data_apps_files_router)
    app.include_router(data_apps_code_router)
    app.include_router(data_apps_secrets_router)
    app.include_router(data_apps_collaborators_router)
    app.include_router(data_apps_deployments_router)
    app.include_router(data_apps_alerts_router)
    app.include_router(data_apps_usage_router)
    app.include_router(data_apps_query_cost_router)

    # Ingress proxy for hosted data apps: /apps/{slug}/... (+ the matching
    # websocket bridge) — auth-gated stream proxy, wake-on-request, and the
    # holding page. See app/api/data_apps_proxy.py.
    app.include_router(data_apps_proxy_router)

    # The artifacts reader host. Registered unconditionally: every route
    # depends on the scope tag ArtifactsHostMiddleware sets, so on the main
    # origin the whole `/_pub` prefix answers 404 (and does so by route
    # dependency rather than by whether the feature happens to be enabled).
    from app.api.artifacts_guest import router as artifacts_guest_router
    from app.api.artifacts_reader import router as artifacts_reader_router

    app.include_router(artifacts_reader_router)
    app.include_router(artifacts_guest_router)

    # Authenticated Swagger / ReDoc / OpenAPI JSON — requires a valid session
    # so the full admin API surface is not visible to unauthenticated callers.
    # Must be registered before web_router (catch-all). /openapi.json is also
    # added to _API_PATH_PREFIXES below so auth failures return JSON 401
    # rather than an HTML redirect.
    from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
    from fastapi.responses import HTMLResponse as _HTMLResponse

    from app.auth.dependencies import get_current_user as _get_current_user

    @app.get("/docs", include_in_schema=False, response_class=_HTMLResponse)
    async def swagger_ui(user: dict = Depends(_get_current_user)):
        return get_swagger_ui_html(openapi_url="/openapi.json", title="Agnes API")

    @app.get("/redoc", include_in_schema=False, response_class=_HTMLResponse)
    async def redoc_ui(user: dict = Depends(_get_current_user)):
        return get_redoc_html(openapi_url="/openapi.json", title="Agnes API — ReDoc")

    from concurrent.futures import Future as _Future

    from fastapi.responses import Response as _Response

    openapi_rendered: tuple[object, bytes] | None = None
    openapi_build: _Future[bytes] | None = None
    openapi_build_lock = threading.Lock()

    def _current_openapi_body() -> bytes | None:
        rendered = openapi_rendered
        if rendered is not None and rendered[0] is app.openapi_schema:
            return rendered[1]
        return None

    def _retire_openapi_build(build: _Future[bytes]) -> None:
        nonlocal openapi_build
        with openapi_build_lock:
            if openapi_build is build:
                openapi_build = None

    def _render_openapi(build: _Future[bytes]) -> None:
        nonlocal openapi_rendered
        try:
            schema = app.openapi()
            body = bytes(AgnesJSONResponse(jsonable_encoder(schema)).body)
        except BaseException as exc:
            _retire_openapi_build(build)
            failure = RuntimeError("OpenAPI schema render failed")
            failure.__cause__ = exc
            build.set_exception(failure)
            if not isinstance(exc, Exception):
                raise
            return
        openapi_rendered = (schema, body)
        _retire_openapi_build(build)
        build.set_result(body)

    def _start_or_join_openapi_build() -> bytes | _Future[bytes]:
        nonlocal openapi_build
        with openapi_build_lock:
            if openapi_build is None:
                body = _current_openapi_body()
                if body is not None:
                    return body
                build: _Future[bytes] = _Future()
                build.set_running_or_notify_cancel()
                threading.Thread(target=_render_openapi, args=(build,), name="openapi-render", daemon=True).start()
                openapi_build = build
            return openapi_build

    @app.get("/openapi.json", include_in_schema=False)
    async def openapi_spec(user: dict = Depends(_get_current_user)) -> _Response:
        body = _current_openapi_body()
        if body is None:
            pending = _start_or_join_openapi_build()
            body = pending if isinstance(pending, bytes) else await asyncio.wrap_future(pending)
        return _Response(content=body, media_type="application/json")

    # Deployment-specific plugin admin routers (generic hook — see app/plugins.py).
    # Mounted before the web_router catch-all so their API paths win. The configured
    # specs come from the operator's instance.yaml; nothing deployment-specific lives here.
    from app.instance_config import get_value as _get_value
    from app.plugins import load_routers as _load_plugin_routers

    for _plugin_router in _load_plugin_routers(_get_value("plugins", "admin_routers", default=[]) or []):
        app.include_router(_plugin_router)

    # /agents is served by the paper-theme redesign builder page in
    # web_router (app/web/router.py), client-rendered against /api/v1/agents.
    # It used to call its own /api/agents adapter router — deleted in the
    # remediation-program's "one agent model" Track C1 (Task C1.2): v1
    # absorbed every builder-shape operation (Task C1.1), so a second
    # registry over the same `agents` table no longer earns its keep.

    # Web UI router (must be last — has catch-all routes)
    app.include_router(web_router)
    install_shell_catch_all(app)

    # Paths served as API responses (JSON / ZIP / git smart-HTTP) — never
    # redirect a 401 here to the HTML login page; clients expect the raw 401.
    #
    # Under ``/marketplace/`` only the two machine-facing routes are listed
    # (``/marketplace/info`` diagnostics, ``/marketplace/cowork/*.zip``
    # bundles); the detail / guide pages beneath the same prefix are HTML and
    # must send a signed-out browser to /login like every other page. A bare
    # ``"/marketplace/"`` entry once covered the whole subtree and turned
    # every shared plugin deep link into a raw JSON 401 for anyone not
    # signed in.
    _API_PATH_PREFIXES = API_PATH_PREFIXES
    _PAGES_UNDER_API_PREFIXES = frozenset({"/cli/auth/start"})

    def _is_api_path(request) -> bool:
        path = request.url.path
        if request.method == "GET" and path in _PAGES_UNDER_API_PREFIXES:
            return False
        return path.startswith(_API_PATH_PREFIXES)

    def _wants_html(request) -> bool:
        """True when the client looks like a browser (non-API path, explicit html).

        We deliberately do NOT treat ``Accept: */*`` (curl's default) or an
        empty Accept header as wanting HTML. curl-using operators were
        getting JSON error bodies for non-API paths before this PR; matching
        ``*/*`` here would silently flip them to HTML and break tooling that
        parses ``{"detail": "..."}``. A real browser sends
        ``Accept: text/html,application/xhtml+xml,...`` so the explicit
        substring check below covers that case.
        Devin ANALYSIS_0003 on PR #136 review.
        """
        if _is_api_path(request):
            return False
        accept = request.headers.get("accept", "")
        return "text/html" in accept

    def _asks_for_json(request) -> bool:
        accept = request.headers.get("accept", "")
        return "application/json" in accept and "text/html" not in accept

    async def _resolve_error_user(request) -> dict | None:
        """Best-effort user resolution for the error page header.

        Mirrors ``app.auth.dependencies.get_optional_user`` precedence
        (LOCAL_DEV_MODE → seeded dev user, else verify JWT from
        Authorization header or ``access_token`` cookie). Returns None on
        any failure — error page still renders, just without the user menu.
        """
        try:
            from fastapi.concurrency import run_in_threadpool

            from app.auth.dependencies import get_current_user
            from src.db import get_system_db
            from src.repositories import use_pg

            # get_current_user is now a plain ``def`` (Tier 1, PR #188) — it must
            # not be ``await``ed as a coroutine. Offload it to the thread pool so
            # its sync RBAC/DB read never runs on the async exception handler's
            # loop. On Postgres no system DuckDB is opened (use_pg() guard); the
            # dependency routes through the repository factory with conn=None.
            conn = None if use_pg() else get_system_db()
            try:
                authorization = request.headers.get("authorization")
                return await run_in_threadpool(
                    get_current_user,
                    request=request,
                    authorization=authorization,
                    conn=conn,
                )
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
        except Exception:
            return None

    async def _render_error(request, code: int, message: str, traceback_str: str | None = None):
        from fastapi.concurrency import run_in_threadpool

        from app.web.error_page import error_page_payload
        from app.web.spa import render_state_shell

        user = await _resolve_error_user(request)
        error_page = await run_in_threadpool(error_page_payload, request.url.path, user, code, message, traceback_str)
        return await run_in_threadpool(
            lambda: render_state_shell(request, user, f"Error {code}", error_page=error_page)
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error_handler(request, exc: RequestValidationError):
        """422 body without the rejected input echoed back.

        FastAPI's default validation error puts the offending value in an
        ``input`` key. On a request body that carries a credential that hands
        the secret straight back to the caller — and into every access log,
        proxy and error tracker on the way. Found live: a ``PUT
        /api/admin/source-connections/{id}/secret`` sent with the wrong field
        name answered 422 with the Keboola master token verbatim in the body.

        Redaction is not field-name-based on purpose. An allowlist of
        "secret-looking" names is a guess that silently misses the next
        endpoint someone adds, and at least five request models already carry a
        credential in a plain ``value`` / ``token`` field
        (``admin_source_connections``, ``admin_datasource_secrets``,
        ``admin_slack_secrets``, ``admin_mcp``, ``cli_auth``).

        So the shape is a keep-list, not a drop-list: only ``loc``, ``msg``,
        ``type`` and ``url`` are echoed. Dropping ``input`` alone was still a
        guess — a Pydantic v2 error also carries ``ctx``, and for a
        ``value_error`` raised by a field validator that mapping holds the
        validator's own exception, whose text routinely embeds the rejected
        value (``got {v!r}`` appears in ~37 validators here). A keep-list also
        covers whatever key a future Pydantic adds. What survives is what a
        client needs to fix the call — the wrong field name in that live case
        is still named. (Devin Review on this PR.)

        The one channel a keep-list cannot close is ``msg`` itself, which is
        author-controlled: a validator that interpolates the value it rejected
        publishes it. That is a rule for validators on credential-carrying
        fields, not something this handler can decide — it cannot tell a
        rejected enum from a rejected token.
        """
        keep = ("loc", "msg", "type", "url")
        redacted = [{k: error[k] for k in keep if k in error} for error in exc.errors()]
        return JSONResponse(status_code=422, content=jsonable_encoder({"detail": redacted}))

    @app.exception_handler(RequiresPostgresBackend)
    async def _requires_postgres_backend_handler(request, exc: RequiresPostgresBackend):
        """A3 PG-first ratchet: a route resolved a Postgres-only repository on
        an instance still running the frozen DuckDB app-state backend. Fail
        clean with a 501 naming the feature — never an unhandled 500 — see
        CLAUDE.md -> "Dual-backend discipline" and docs/migrations.md."""
        return JSONResponse(
            status_code=501,
            content={
                "detail": str(exc),
                "error": "requires_postgres_backend",
                "feature": exc.feature,
            },
        )

    from src.access_policy import PolicyIdentityUnresolvable

    @app.exception_handler(PolicyIdentityUnresolvable)
    async def _policy_identity_unresolvable_handler(request, exc: PolicyIdentityUnresolvable):
        return JSONResponse(status_code=403, content={"detail": exc.detail()})

    from src.agents_managed import ManagedAgentError

    @app.exception_handler(ManagedAgentError)
    async def _managed_agent_handler(request, exc: ManagedAgentError):
        return JSONResponse(
            status_code=403,
            content={"detail": {"code": "agent_managed", "message": str(exc)}},
        )

    from src.source_access.refusals import SourceAccessRefusal

    @app.exception_handler(SourceAccessRefusal)
    async def _source_access_refusal_handler(request, exc: SourceAccessRefusal):
        from src import audit_helpers

        user = getattr(request.state, "user", None)
        uid = user.get("id") if isinstance(user, dict) else None
        params = {"reason": exc.reason, "connection": exc.connection, "path": request.url.path}
        if exc.reason == "protected_in_source":
            params.update({k: exc.extra[k] for k in ("object", "columns") if exc.extra.get(k)})
        audit_helpers.log_safe(
            user_id=uid or exc.user_id,
            action="source_access.refused",
            params=params,
        )
        headers = {"Retry-After": "5"} if exc.status_code == 503 else None
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.to_detail()}, headers=headers)

    from src.wallet.access_classify import PurchasedSourceRequiresExecutor, SourceClassificationUnavailable

    @app.exception_handler(SourceClassificationUnavailable)
    async def _source_classification_unavailable_handler(request, exc: SourceClassificationUnavailable):
        return JSONResponse(
            status_code=503,
            content={"detail": str(exc), "error": "source_classification_unavailable"},
            headers={"Retry-After": "5"},
        )

    @app.exception_handler(PurchasedSourceRequiresExecutor)
    async def _purchased_source_requires_executor_handler(request, exc: PurchasedSourceRequiresExecutor):
        return JSONResponse(
            status_code=409,
            content={"detail": str(exc), "error": "purchased_source_requires_executor"},
        )

    # Local import: `app.chat.manager` is a heavy module the rest of this
    # file only ever reaches lazily, and pulling it at app/main.py import
    # time would invert the dependency.
    from app.chat.manager import ChatShuttingDown

    @app.exception_handler(ChatShuttingDown)
    async def _chat_shutting_down_handler(request, exc: ChatShuttingDown):
        """The lifespan's session drain (#2480) has armed, so the ChatManager
        refuses to make any further session live. Answer 503 + Retry-After
        rather than a generic 500: the condition is transient by definition —
        a replacement process is coming up — so the caller (an agent-API
        client, the in-sandbox relay, a background job) should retry rather
        than treat it as a fault of its own request."""
        return JSONResponse(
            status_code=503,
            content={"detail": str(exc), "error": "chat_shutting_down"},
            headers={"Retry-After": "5"},
        )

    from app.chat.durable_turns import ChatOwnedElsewhere, ChatTurnQuiescing

    @app.exception_handler(ChatTurnQuiescing)
    async def _chat_turn_quiescing_handler(request, exc: ChatTurnQuiescing):
        return JSONResponse(
            status_code=503,
            content={"detail": "the interrupted answer is still being finished", "error": "chat_turn_quiescing"},
            headers={"Retry-After": "3"},
        )

    @app.exception_handler(ChatOwnedElsewhere)
    async def _chat_owned_elsewhere_handler(request, exc: ChatOwnedElsewhere):
        return JSONResponse(
            status_code=503,
            content={"detail": "another server is running this conversation", "error": "chat_owned_elsewhere"},
            headers={"Retry-After": "5"},
        )

    from app.chat.agent_job_turns import JobSessionBusy, TakeoverDeferred

    @app.exception_handler(JobSessionBusy)
    async def _job_session_busy_handler(request, exc: JobSessionBusy):
        return JSONResponse(
            status_code=409,
            content={"detail": str(exc), "error": "agent_job_session_busy", "job_id": exc.job_id},
        )

    @app.exception_handler(TakeoverDeferred)
    async def _takeover_deferred_handler(request, exc: TakeoverDeferred):
        return JSONResponse(
            status_code=503,
            content={"detail": str(exc), "error": "takeover_deferred"},
            headers={"Retry-After": "2"},
        )

    @app.exception_handler(BigQueryRegistryIdTaken)
    async def _bigquery_registry_id_taken_handler(request, exc: BigQueryRegistryIdTaken):
        return JSONResponse(
            status_code=409,
            content={
                "detail": {
                    "reason": "table_id_taken",
                    "table_id": exc.table_id,
                    "hint": "A BigQuery table is registered under this id. Choose another id, or unregister the "
                    "BigQuery table first.",
                }
            },
        )

    @app.exception_handler(PoliciedRowDistributionError)
    async def _policied_row_distribution_handler(request, exc: PoliciedRowDistributionError):
        """A repository-level upsert would have left a table that carries an
        access policy distributable (``docs/table-access-policies.md`` ->
        "Scope: only tables that never leave the server"). Every HTTP path
        that can reach ``table_registry.register()`` — the admin register /
        edit endpoints, a connector's auto-discovery, an ingest re-register —
        gets the SAME typed 422 the admin endpoints raise for the equivalent
        API-level violation, never an unhandled 500."""
        return JSONResponse(
            status_code=422,
            content={
                "detail": str(exc),
                "error": "access_policy_requires_undistributed",
                "table_id": exc.table_id,
            },
        )

    import sqlalchemy.exc as _sa_exc

    from app.middleware.nul_character import NUL_REFUSAL, NulCharacterRefused, is_nul_rejection

    @app.exception_handler(NulCharacterRefused)
    async def _nul_character_refused_handler(request, exc: NulCharacterRefused):
        return JSONResponse(status_code=422, content=NUL_REFUSAL)

    @app.exception_handler(_sa_exc.DataError)
    async def _nul_character_handler(request, exc: _sa_exc.DataError):
        if not is_nul_rejection(exc):
            raise exc
        logger.warning(
            "NUL character refused by Postgres on %s %s (%s)",
            request.method,
            redact_secret_path(request.url.path),
            type(exc.orig).__name__,
        )
        return JSONResponse(status_code=422, content=NUL_REFUSAL)

    @app.exception_handler(ServiceAccountAdminGroupForbidden)
    async def _service_account_admin_group_forbidden_handler(request, exc: ServiceAccountAdminGroupForbidden):
        """Guard 2 (issue #1534): a kind='service' user may never join the
        system Admin group — same translate-a-typed-exception-to-a-clean-
        response pattern as RequiresPostgresBackend -> 501 above."""
        return JSONResponse(
            status_code=409,
            content={
                "detail": str(exc),
                "error": "service_account_admin_forbidden",
            },
        )

    @app.exception_handler(ServiceAccountEveryoneGroupForbidden)
    async def _service_account_everyone_group_forbidden_handler(request, exc: ServiceAccountEveryoneGroupForbidden):
        return JSONResponse(
            status_code=409,
            content={"detail": str(exc), "error": "service_account_everyone_forbidden"},
        )

    @app.exception_handler(ServiceAccountRightForbidden)
    def _service_account_right_forbidden_handler(request, exc: ServiceAccountRightForbidden):
        return JSONResponse(
            status_code=409,
            content={
                **describe_right_refusal(exc),
                "error": "service_account_right_forbidden",
                "user_id": exc.user_id,
                "resource_type": exc.resource_type,
                "group_id": exc.group_id,
            },
        )

    @app.exception_handler(ServiceAccountInteractiveLoginError)
    async def _service_account_interactive_login_handler(request, exc: ServiceAccountInteractiveLoginError):
        """Guard 1 (issue #1534): a kind='service' user may never hold an
        interactive (typ="session") credential — refused once, at the
        single JWT-mint choke point every login provider shares
        (app.auth.jwt.create_access_token)."""
        return JSONResponse(
            status_code=403,
            content={
                "detail": str(exc),
                "error": "service_account_no_interactive_session",
            },
        )

    def _main_host_base_url(request) -> str:
        """Absolute ``scheme://host`` of the MAIN Agnes origin, for redirecting
        a caller off a data-app subdomain.

        ``SERVER_URL`` is what the customer-instance module actually writes;
        ``get_public_url()`` covers the ``PUBLIC_URL`` / ``server.public_url``
        configurations. When neither is set, fall back to the parent domain the
        session cookie is scoped to — not a guess: the cookie is scoped there
        precisely so a login on the main host is valid on the app subdomains,
        which only holds when the main host sits under that parent.
        """
        from app.instance_config import get_public_url, session_cookie_domain

        url = get_public_url() or (os.environ.get("SERVER_URL") or "").strip().rstrip("/")
        if url:
            return url
        parent = (session_cookie_domain() or "").lstrip(".")
        return f"{request.url.scheme}://{parent}" if parent else ""

    @app.exception_handler(StarletteHTTPException)
    async def _html_auth_redirect_handler(request, exc: StarletteHTTPException):
        """Browser-friendly error rendering for HTML routes; JSON for API routes.

        - 401 GET on a non-API path → redirect to ``/login`` (existing contract).
        - Any other status code on a non-API path with HTML-accepting client →
          render ``error.html`` (toolbar middleware injects panels because the
          ``_catch_all_404`` route at the end of ``app.web.router`` provides a
          matched route for unrouted paths).
        - API prefixes (``/api/``, ``/auth/``, ``/marketplace.zip``,
          ``/marketplace.git``, ``/marketplace/info``, ``/marketplace/cowork/``)
          and non-HTML clients → JSON ``{"detail": "..."}`` per the existing
          contract.
        """
        path_is_api = _is_api_path(request) or (request.url.path == "/admin/chat" and _asks_for_json(request))
        if request.url.path.startswith("/api/broker/") and 400 <= exc.status_code < 500 and exc.status_code != 404:
            logger.warning(
                "broker_refused %s",
                json.dumps(
                    {
                        "method": request.method,
                        "path": request.url.path[:200],
                        "status": exc.status_code,
                        "detail": exc.detail,
                    },
                    default=str,
                )[:1000],
            )

        if request.scope.get("agnes_artifacts_host") and _wants_html(request):
            # The artifacts reader host serves none of the main origin's
            # `/static`, has no `/login`, and must not show main-origin chrome:
            # `error.html` there rendered as an unstyled page (the unlock
            # form's refusal was the one readers hit). Its own page instead.
            from app.api.artifacts_reader import reader_error_response

            return reader_error_response(request, exc.status_code)

        if exc.status_code == 401 and request.method == "GET" and not path_is_api:
            # A request that arrived on a data-app subdomain cannot be sent to a
            # RELATIVE `/login`: `DataAppSubdomainMiddleware` rewrites EVERY path
            # on `<slug>.<base>` to `/apps/<slug>/…` with no carve-out, so the
            # browser would resolve `/login` against the app's own host, land back
            # on the proxy as `/apps/<slug>/login`, 401 again — an infinite
            # redirect loop for anyone not already signed in. Send them to the
            # main host, whose login sets a cookie scoped to cover both.
            #
            # The return URL rides along in `next`. That is only safe because
            # `safe_next_path` (`app/auth/_common.py`) was taught, in this same
            # change and deliberately as its own reviewed edit to that guard,
            # to accept exactly one cross-host shape: an absolute http(s) URL on
            # THIS deployment's own `<slug>.<data_apps.subdomain_base>`. Every
            # other cross-host target is still discarded at the far end.
            if request.scope.get("agnes_data_app_subdomain"):
                main_host = _main_host_base_url(request)
                if main_host:
                    # Absolute return URL in the VISITOR's terms — the app
                    # origin plus the path they actually asked for, not the
                    # `/apps/<slug>/…` form the middleware rewrote it into.
                    # `safe_next_path` accepts exactly this shape (see
                    # `app/auth/_common.py`); anything else login discards.
                    original = request.scope.get("agnes_data_app_original_path") or "/"
                    back = quote(str(request.url.replace(path=original)), safe="")
                    return RedirectResponse(url=f"{main_host}/login?next={back}", status_code=302)
            # Path AND query: a page reached by link carries its state there
            # (`/me/issues?report=42` from a notification, `/chat?session=…`
            # from a bookmark), and dropping it here returned the reader to a
            # page missing the one thing the link was for. `safe_next_path`
            # has always accepted `/foo?bar=baz`; the truncation was only ever
            # on this side. Still a path on this origin, so the open-redirect
            # guard at the far end is unaffected.
            target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
            next_param = quote(target, safe="")
            return RedirectResponse(url=f"/login?next={next_param}", status_code=302)

        if not path_is_api and _wants_html(request):
            return await _render_error(request, exc.status_code, exc.detail or "")

        from fastapi.exception_handlers import http_exception_handler

        return await http_exception_handler(request, exc)

    @app.exception_handler(Exception)
    async def _unhandled_exception_handler(request, exc: Exception):
        """Catch-all 500 handler — HTML for browsers, JSON for API clients."""
        import os as _os
        import traceback as _tb

        from app.logging_config import request_id_var

        request_id = request_id_var.get() or request.scope.get("agnes_request_id")
        request_id_var.set(request_id)
        headers = {"x-request-id": request_id} if request_id else None

        logger.error("Unhandled exception on %s %s", request.method, redact_secret_path(request.url.path), exc_info=exc)

        path_is_api = _is_api_path(request)
        debug_on = _os.environ.get("DEBUG", "").lower() in ("1", "true", "yes")
        tb_str = _tb.format_exc() if debug_on else None

        if not path_is_api and _wants_html(request):
            # In production (DEBUG unset), never leak str(exc) to the
            # rendered page — exception messages routinely contain DB paths,
            # SQL fragments, internal hostnames, or credentials embedded in
            # connection strings. Match the JSON branch's debug_on guard.
            # Devin BUG_0001 on PR #136 (b1c6ee9 review).
            visible_message = str(exc) if debug_on else "Internal server error"
            page = await _render_error(request, 500, visible_message, tb_str)
            if headers:
                page.headers.update(headers)
            return page

        from fastapi.responses import JSONResponse

        body: dict[str, str | None] = {
            "detail": "Internal server error",
            "request_id": request_id,
        }
        if debug_on:
            body["error"] = str(exc)
        return JSONResponse(body, status_code=500, headers=headers)

    _patch_openapi_auth_errors(app)

    return app


# ---------------------------------------------------------------------------
# OpenAPI schema post-processing
# ---------------------------------------------------------------------------

#: Paths that are intentionally unauthenticated. Every other /api/* route
#: gets 401 and 403 injected into its declared responses so the spec truthfully
#: reflects that auth errors are possible. FastAPI cannot derive these from
#: Depends() chains automatically.
_PUBLIC_API_PATHS = frozenset(
    {
        "/api/health",
        "/api/health/detailed",
        "/api/version",
        # Microsoft Graph change-notification receiver — Graph is the only
        # caller, gated by the sharepoint switch (404 when off), never
        # a session/PAT (see app/api/sharepoint_webhooks.py). It can never
        # answer 401/403.
        "/api/webhooks/sharepoint/{connection_id}",
        # Inbound agent-trigger receiver — an external system is the caller,
        # admitted by the trigger's own HMAC signature and gated by
        # agents.inbound_triggers.enabled (404 when off), never a session/PAT
        # (see app/api/agent_triggers.py). It can never answer 403.
        "/api/v1/triggers/{trigger_id}/fire",
        "/api/v1/workflow-triggers/{artifact_id}/fire",
        "/api/issue-file-links/{issue_id}/{upload_id}/{expires}/{signature}",
        "/api/issue-screenshot-links/{issue_id}/{expires}/{signature}",
    }
)

_HTTP_METHODS = frozenset({"get", "post", "put", "delete", "patch"})


def _add_auth_error_responses(schema: dict) -> dict:
    """Inject 401/403 into every protected /api/* operation."""
    _401 = {"description": "Not authenticated"}
    _403 = {"description": "Insufficient permissions"}
    for path, methods in schema.get("paths", {}).items():
        if not path.startswith("/api/") or path in _PUBLIC_API_PATHS:
            continue
        for method, op in methods.items():
            if method not in _HTTP_METHODS:
                continue
            responses = op.setdefault("responses", {})
            responses.setdefault("401", _401)
            responses.setdefault("403", _403)
    return schema


def _patch_openapi_auth_errors(app: "FastAPI") -> None:
    """Wrap app.openapi() to call _add_auth_error_responses on every generation."""
    original = app.openapi

    def patched() -> dict:
        schema = original()
        return _add_auth_error_responses(schema)

    app.openapi = patched  # type: ignore[method-assign]


app = create_app()
