"""Admin endpoints — table discovery, registry management, instance configuration.

Every gate on this router uses ``require_admin`` from ``app.auth.access``,
which checks Admin user_group membership for both OAuth session and PAT
callers via the same ``_user_group_ids`` lookup. The server-configuration
writes use ``require_super_admin`` from ``app.auth.super_admin``, which
behaves as ``require_admin`` until super admin mode is on.
"""

import contextlib
import glob
import json
import logging
import math
import os
import re
import threading
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple

import duckdb
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app import support_config
from app.api.admin_registry_models import RegistryListResponse
from app.api.server_config_overview import (
    ConnectionTestRecord,
    ConnectionTestResult,
    ConnectionTestsResponse,
    ServerConfigHistoryResponse,
    ServerConfigOverviewResponse,
)
from app.api.server_config_settings import ServerConfigSettingsResponse, ServerConfigUpdateResponse
from app.api.tokens import MAX_PAT_TTL_DAYS
from app.auth.access import require_admin, require_admin_all_surface
from app.auth.dependencies import _get_db
from app.auth.super_admin import require_super_admin
from app.config_env_refs import SECRET_KEY_PATTERNS, refused_env_refs
from app.coordination import CoordinationUnavailable
from app.cursor import MAX_INT4, MAX_OFFSET, MIN_INT4
from app.instance_overlay import deep_merge as _deep_merge
from app.instance_overlay import load_raw_overlay as _load_raw_overlay
from app.instance_overlay import overlay_write_lock as _overlay_write_lock
from app.instance_overlay import write_overlay_sections as _write_overlay_sections
from app.marketplace_server.git_backend import GIT_CACHE_DEFAULT_MAX_MB
from app.services.admin_queue_notify import refreshes_admin_queue
from app.services.admin_tables_overview import AdminTablesOverview, build_admin_tables_overview
from app.services.sharepoint_crawl_watch import OVERDUE_HOURS_MAX, OVERDUE_HOURS_MIN
from app.switches import SWITCHES
from app.utils import resolve_local_parquet_glob
from connectors.bigquery.access import BqAccess, get_bq_access
from connectors.databricks.client import validate_workspace_host
from connectors.jira import config as jira_config
from connectors.snowflake.settings import (
    SF_PRIVATE_KEY_ENV,
    SF_PRIVATE_KEY_PASSPHRASE_ENV,
    SF_TOKEN_ENV,
)
from src.audit_helpers import client_kind_from_user, log_safe
from src.graph_read_bounds import (
    LIBRARY_READ_TIMEOUT_S_DEFAULT,
    LibraryReadTimeoutMisconfigured,
    check_library_read_timeout_s,
)
from src.identifier_validation import (
    is_safe_identifier as _is_safe_identifier,
)
from src.identifier_validation import (
    is_safe_quoted_identifier as _is_safe_quoted_identifier,
)
from src.orchestrator_security import (
    get_allowed_config_overlay_env_refs,
    is_anonymization_llm_key_env_allowed,
    is_config_secret_env_allowed,
    is_producer_key_env_allowed,
)
from src.registry_view_name import display_name_for_registry_row, view_name_for_registry_row
from src.repositories import (
    RequiresPostgresBackend,
    access_policy_revisions_repo,
    audit_repo,
    profile_repo,
    store_entities_repo,
    store_submissions_repo,
    sync_state_repo,
    table_registry_repo,
    usage_repo,
    user_group_members_repo,
    user_store_installs_repo,
    users_repo,
)
from src.scheduler import (
    effective_sync_schedule,
    is_valid_schedule,
    parse_duration_minutes,
    refresh_mode_for_row,
)
from src.source_access.refusals import refuse_unsupported_bigquery_path
from src.sql_safe import is_safe_project_id as _is_safe_project_id
from src.store_guardrails import review_marker
from src.store_versions import review_quarantined, safe_to_remove_whole_item
from src.wallet.networks import NETWORK_KEYS as WALLET_NETWORK_KEYS
from src.wallet.settings import AUTHORIZATION_CEILING_ERROR, valid_authorization_ceiling

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin", tags=["admin"])


_processor_run_locks: dict[str, threading.Lock] = {}
_processor_run_locks_mutex = threading.Lock()


def _get_processor_run_lock(name: str) -> threading.Lock:
    """Per-name lock factory; the registry mutex guards dict insertion so
    two threads simultaneously asking for a never-seen processor don't
    each install their own lock instance."""
    with _processor_run_locks_mutex:
        if name not in _processor_run_locks:
            _processor_run_locks[name] = threading.Lock()
        return _processor_run_locks[name]


def _session_processor_max_per_run() -> int | None:
    """Cap on sessions processed per `/run-session-processor` invocation.

    A burst of session closures landing in the same scheduler tick would
    otherwise run unboundedly in one request — each candidate can trigger
    multiple synchronous, blocking LLM calls (verification), holding the
    handling thread and competing for CPU with request-serving for the
    whole batch duration. Configurable via SESSION_PROCESSOR_MAX_PER_RUN;
    "" or an invalid value disables the cap (returns None) rather than
    failing the request — this is a protective default, not a hard
    contract, so a misconfigured env var shouldn't 500 every scheduler tick.
    Default 50: comfortably above a normal tick's session count, low enough
    to bound worst-case tick duration under a burst or backlog.
    """
    raw = os.environ.get("SESSION_PROCESSOR_MAX_PER_RUN", "50")
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        logger.warning("SESSION_PROCESSOR_MAX_PER_RUN=%r is not an integer; cap disabled", raw)
        return None
    if value <= 0:
        return None
    return value


# SSRF protection: reject private/internal URLs for keboola_url
import ipaddress as _ipaddress
import socket as _socket
from urllib.parse import urlparse as _urlparse
from urllib.parse import urlsplit as _urlsplit


def _validate_url_not_private(url: str, field_name: str = "url") -> None:
    """Raise 400 if the URL host points to a private/reserved network.

    Uses DNS resolution + ipaddress checks instead of hostname regex,
    which correctly handles all IPv4/IPv6 addresses including abbreviated
    forms (fe80::1, ::1, etc.) and DNS rebinding (resolves at check time).
    """
    try:
        parsed = _urlparse(url)
    except Exception:
        raise HTTPException(status_code=400, detail=f"Invalid {field_name}: not a valid URL")
    host = parsed.hostname or ""
    if not host:
        raise HTTPException(status_code=400, detail=f"Invalid {field_name}: missing hostname")

    # Deployer-trusted internal hosts (e.g. an on-prem GitHub Enterprise on a
    # private network) opt out of the private/reserved-network rejection. This
    # is the shared validator, so a listed host is exempt on EVERY SSRF-guarded
    # admin URL that reaches here — clone URLs (marketplace + initial-workspace),
    # the Keboola stack_url, and the _validate_urls_in_patch config fields — not
    # just marketplace clones. The allowlist is operator-set and empty by
    # default, so the OSS ships fail-closed. See
    # app.instance_config.get_ssrf_allowed_hosts.
    from app.instance_config import get_ssrf_allowed_hosts

    if host.lower() in get_ssrf_allowed_hosts():
        return

    # Reject well-known dangerous hostnames before DNS resolution
    if host.lower() in ("localhost", "localhost.localdomain"):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {field_name}: must not point to a private or reserved network",
        )

    # Resolve hostname to IP addresses and check each one
    try:
        addrinfos = _socket.getaddrinfo(host, None, proto=_socket.IPPROTO_TCP)
    except Exception:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {field_name}: could not resolve hostname",
        )

    for family, _type, _proto, _canonname, sockaddr in addrinfos:
        ip_str = sockaddr[0]
        try:
            ip = _ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid {field_name}: must not point to a private or reserved network",
            )


def _unescape_shell_quoting(s: str | None) -> str | None:
    """Defensive normalization for descriptions arriving via shell-quoting tooling.

    Some operators register tables with bash/curl invocations whose quoting
    injects literal backslash escapes into the payload (e.g. ``Don\\'t`` or
    embedded ``\\n`` instead of real newlines). The backend would otherwise
    persist those bytes verbatim and the UI would render them verbatim too.
    Mirrored in JS as ``unescapeShellQuoting`` in
    ``app/web/templates/admin_tables.html`` for already-stored rows.
    """
    if not s:
        return s
    # Order matters: protect real backslashes first.
    SENTINEL = "\x00"
    return (
        s.replace("\\\\", SENTINEL)
        .replace("\\n", "\n")
        .replace("\\r", "\r")
        .replace("\\t", "\t")
        .replace("\\'", "'")
        .replace('\\"', '"')
        .replace(SENTINEL, "\\")
    )


def _normalize_primary_key(v):
    """Coerce a string primary_key to ``[v]`` for backward compatibility.

    The 0.14.0 contract is ``Optional[List[str]]`` so composite primary keys
    (e.g. session-grain tables keyed on ``(session_id, event_date)``) round-
    trip cleanly. Pre-0.14.0 callers sent a single string; Pydantic v2
    refuses to coerce, so without this validator a CLI script posting
    ``"primary_key": "session_id"`` would now hit a 422. Wrap a bare string
    in a one-element list so old and new callers both work.
    """
    if v is None:
        return v
    if isinstance(v, str):
        return [v]
    return v


def _changed_patch_value(before: dict, sections: dict[str, dict[str, Any]], section: str, key: str) -> Any:
    patch = sections.get(section)
    if not isinstance(patch, dict) or key not in patch:
        return None
    value = patch[key]
    stored_section = before.get(section)
    stored = stored_section.get(key) if isinstance(stored_section, dict) else None
    if value is None or value == "" or value == stored:
        return None
    return value


def _validate_logo_mark_in_patch(before: dict, sections: dict[str, dict[str, Any]]) -> None:
    from app.instance_config import is_logo_mark_markup

    value = _changed_patch_value(before, sections, "instance", "logo_mark_svg")
    if value is not None and (not isinstance(value, str) or (value.strip() and not is_logo_mark_markup(value))):
        raise HTTPException(
            status_code=422,
            detail="Square logo mark takes SVG code or an <img> tag with an embedded image, not a web address. "
            "Upload the file in Instance settings.",
        )


# Values that reach a page, or a shell command the page tells someone to paste, in a way HTML autoescape
# cannot make safe: an `href` (autoescape leaves the SCHEME alone), a `<style>` declaration (a `<style>`
# element does not decode entities, so the `;` of an escaped quote ends the declaration) and a folder
# name spliced into `mkdir -p ~/<name>` (autoescape is not shell quoting). Each is held to the predicate
# its resolver applies at render time, so what the editor accepts is what the page will actually use.
#
# Only a value the patch CHANGES is checked. The editor resends every leaf it holds, and a stored value
# that predates the check (an old privacy link, a font stack with quotes) must not turn every unrelated
# save into a 422; the resolvers already refuse to render it. Not danger fields: an ordinary value is
# nothing to confirm, an unusable one is something to refuse.
def _validate_sink_values_in_patch(before: dict, sections: dict[str, dict[str, Any]]) -> None:
    from app.instance_config import (
        FAVICON_MAX_BYTES,
        THEME_CSS_VAR_MAP,
        clean_css_value,
        is_safe_link_href,
        is_safe_workspace_dir_name,
        is_usable_favicon_data_uri,
    )

    value = _changed_patch_value(before, sections, "instance", "favicon")
    if value is not None and (
        not isinstance(value, str)
        or (value.strip().lower().startswith("data:") and not is_usable_favicon_data_uri(value))
    ):
        raise HTTPException(
            status_code=422,
            detail=f"Browser tab icon takes an image up to {FAVICON_MAX_BYTES // 1024} KB, a web address or a path.",
        )

    value = _changed_patch_value(before, sections, "instance", "privacy_policy_url")
    if value is not None:
        if not isinstance(value, str):
            raise HTTPException(status_code=422, detail="instance.privacy_policy_url must be a string")
        if value.strip() and not is_safe_link_href(value.strip()):
            raise HTTPException(
                status_code=422,
                detail="instance.privacy_policy_url must be an http(s) URL or a relative path",
            )

    value = _changed_patch_value(before, sections, "instance", "workspace_dir")
    folder = value.strip() if isinstance(value, str) else value
    if value is not None and (not isinstance(folder, str) or (folder and not is_safe_workspace_dir_name(folder))):
        raise HTTPException(
            status_code=422,
            detail="instance.workspace_dir must be a plain folder name: ASCII letters, digits, '.', '_' and '-'",
        )

    for key in THEME_CSS_VAR_MAP:
        value = _changed_patch_value(before, sections, "theme", key)
        if value is not None and clean_css_value(value) is None:
            raise HTTPException(
                status_code=422,
                detail=f"theme.{key} holds characters that could end its CSS declaration "
                "(a semicolon, quote, ampersand, brace, angle bracket, @, backslash, comment, url( or expression()",
            )


# Patches to these section paths must pass _validate_url_not_private. The
# tuple is `(section, *intermediate_keys, leaf_key)` — same SSRF gate the
# /configure wizard applies to keboola_url, so an admin can't sneak
# http://169.254.169.254/ in via the server-config editor's data_source patch.
#
# Intentionally NOT included: ``("ai", "base_url")``. The openai_compat
# provider legitimately points at internal services (LiteLLM proxy on a
# private network, on-cluster vLLM endpoint, etc.) — see
# config/instance.yaml.example "LiteLLM proxy" example. SSRF blocking
# would break those valid setups. Devin ANALYSIS_0001 on PR #141 5f649a4
# review.
#
# That leaf is not unguarded, though — it is guarded by the control that fits
# it. ``ai.base_url`` receives the resolved ``ai.api_key`` as a bearer token,
# and "is this address private?" is the wrong question for a credential
# destination (a private LiteLLM host is the legitimate case; a public
# attacker host passes the SSRF check). ``_validate_ai_section`` below holds
# it to ``AGNES_LLM_BASE_URL_HOST_ALLOWLIST`` instead — WHERE the credential
# may go rather than whether the address is routable (#2515).
_URL_BEARING_FIELDS: tuple[tuple[str, ...], ...] = (
    ("data_source", "keboola", "stack_url"),
    ("data_source", "databricks", "host"),
    ("marketplace", "curators_url"),
    ("auth", "keboola", "stack_url"),
    ("auth", "keboola", "oauth_host"),
    # Deliberately NOT ("support", "intake_url"). Its save-time check is the
    # structural `support_config.intake_url_is_usable` (https + host, no DNS,
    # in `_validate_support_section`), and the private-address refusal stays
    # where it already is, at send time in `src/net/ssrf_safe_client`. This
    # gate would resolve the host on every save of the section (the panel
    # posts every leaf, so even a retry_interval change), and it honors the
    # SSRF allowlist, which the send path does not: a host it let through
    # would then be refused on every send, silently.
)


def _validate_urls_in_patch(sections: dict[str, dict[str, Any]]) -> None:
    """Apply SSRF protection to every URL-bearing field present in the patch.

    Walks each registered ``(section, *path, leaf)`` against the incoming
    patch and runs ``_validate_url_not_private`` on any string value found.
    Missing intermediate keys / non-dict nodes are silently skipped — the
    patch hasn't touched that field, no validation needed.
    """
    for path in _URL_BEARING_FIELDS:
        section = path[0]
        if section not in sections:
            continue
        node: Any = sections[section]
        for key in path[1:-1]:
            if not isinstance(node, dict) or key not in node:
                node = None
                break
            node = node[key]
        if isinstance(node, dict):
            value = node.get(path[-1])
            if isinstance(value, str) and value:
                field_name = ".".join(path)
                # The auth-provider URLs carry credentials at use time (the
                # Storage token on verify, the OAuth token exchange) and are
                # held to the same bar as the source-connection sibling
                # (_validate_stack_url: "Rejects non-https") — scheme checked
                # at store time, host at store AND use time (Devin Review on
                # PR #1288).
                if path[:2] == ("auth", "keboola") and not value.lower().startswith("https://"):
                    raise HTTPException(status_code=422, detail=f"{field_name} must be https")
                if path == ("data_source", "databricks", "host"):
                    try:
                        value = validate_workspace_host(value)
                    except ValueError as exc:
                        raise HTTPException(status_code=422, detail=f"Invalid {field_name}: {exc}") from exc
                    node[path[-1]] = value
                _validate_url_not_private(value, field_name=field_name)


def _validate_ai_section(sections: dict[str, dict[str, Any]]) -> None:
    """Refuse an ``ai.base_url`` whose host is outside the operator's
    credential-egress allowlist (#2515).

    ``ai.api_key`` — in the shipped configuration a ``${ANTHROPIC_API_KEY}``
    reference this endpoint never renders in clear — is sent to this host as a
    bearer token when ``ai.provider`` is ``openai_compat``. The allowlist is
    DEFAULT-CLOSED, which costs a default-configured instance nothing: the
    shipped provider is ``anthropic``, where ``base_url`` is ignored.

    Refused even when the patch does not also set ``provider``: the value is
    persisted either way, and an instance that is already (or later becomes)
    ``openai_compat`` would then be pointed at the host by a config edit this
    endpoint accepted. The 422 names the env var so the operator can act
    without reading the source.

    Clearing the field is always allowed — an empty ``base_url`` sends
    nothing, and refusing it would trap an instance on a host the operator has
    just removed from the allowlist.
    """
    patch = sections.get("ai")
    if not isinstance(patch, dict) or "base_url" not in patch:
        return
    base_url = patch.get("base_url")
    if not isinstance(base_url, str) or not base_url.strip():
        return
    from src.orchestrator_security import is_llm_base_url_host_allowed

    if is_llm_base_url_host_allowed(base_url):
        return
    raise HTTPException(
        status_code=422,
        detail={
            "error": "llm_base_url_host_not_allowed",
            "field": "ai.base_url",
            "env_var": "AGNES_LLM_BASE_URL_HOST_ALLOWLIST",
            "message": (
                "ai.base_url names a host that is not allowlisted. The resolved ai.api_key is sent "
                "there as a bearer token, so the host must be listed in "
                "AGNES_LLM_BASE_URL_HOST_ALLOWLIST (comma-separated host[:port]) on the deployment. "
                "This allowlist is default-closed: unset allows nothing."
            ),
        },
    )


def _validate_server_section(sections: dict[str, dict[str, Any]]) -> None:
    server = sections.get("server")
    if not isinstance(server, dict) or "public_url" not in server:
        return
    value = server.get("public_url")
    if not isinstance(value, str) or not value.strip():
        return
    if not _is_public_origin(value.strip()):
        raise HTTPException(
            status_code=422,
            detail="server.public_url must be this instance's origin: http:// or https://, a host and an "
            "optional port, with no path, query, fragment or user info (e.g. https://data.acme.com), "
            "or empty to unset",
        )


def _is_public_origin(value: str) -> bool:
    if any(ch in value for ch in "?#\\") or any(ch.isspace() or ord(ch) < 0x20 for ch in value):
        return False
    try:
        parsed = _urlparse(value)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme in ("http", "https")
        and bool(host)
        and port != 0
        and parsed.username is None
        and parsed.password is None
        and parsed.path in ("", "/")
        and not parsed.params
        and not parsed.query
        and not parsed.fragment
    )


def _refuse_ambiguous_model_regions(before: dict, sections: dict[str, dict[str, Any]]) -> None:
    patch_ai = sections.get("ai")
    patch_vertex = patch_ai.get("vertex") if isinstance(patch_ai, dict) else None
    patch = patch_vertex.get("model_regions") if isinstance(patch_vertex, dict) else None
    if not isinstance(patch, dict):
        return
    from connectors.llm.vertex_provider import base_model_id

    current_ai = before.get("ai")
    current_vertex = current_ai.get("vertex") if isinstance(current_ai, dict) else None
    current = current_vertex.get("model_regions") if isinstance(current_vertex, dict) else None
    merged = dict(current) if isinstance(current, dict) else {}
    for model, region in patch.items():
        if region is None:
            merged.pop(model, None)
        else:
            merged[model] = region
    seen: dict[str, str] = {}
    for model in merged:
        base = base_model_id(str(model))
        if base in seen:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"ai.vertex.model_regions would hold both {seen[base]!r} and {model!r}, which name the same "
                    f"model; remove one of them (send null for it)"
                ),
            )
        seen[base] = str(model)


def _validate_ai_vertex_model_regions(sections: dict[str, dict[str, Any]]) -> None:
    patch = sections.get("ai")
    vertex = patch.get("vertex") if isinstance(patch, dict) else None
    if not isinstance(vertex, dict) or vertex.get("model_regions") is None:
        return
    model_regions = vertex["model_regions"]
    if not isinstance(model_regions, dict):
        raise HTTPException(
            status_code=422, detail="ai.vertex.model_regions must be a mapping of a Claude model id to a Vertex region"
        )
    from connectors.llm.vertex_provider import base_model_id, is_valid_vertex_region

    for model, region in model_regions.items():
        if region is None:
            continue
        if not isinstance(model, str) or not base_model_id(model).startswith("claude-"):
            raise HTTPException(
                status_code=422,
                detail=f"ai.vertex.model_regions key {model!r} must be a Claude model id, e.g. claude-sonnet-4-6",
            )
        if not isinstance(region, str) or not is_valid_vertex_region(region):
            raise HTTPException(
                status_code=422,
                detail=(
                    f"ai.vertex.model_regions[{model!r}] must be a Vertex region: lowercase letters, digits and "
                    f"dash, e.g. europe-west1 (got {region!r})"
                ),
            )


def _pinned_endpoint(path: tuple[str, ...]) -> str | None:
    """The value the deployment pins ``path`` to, or ``None`` when it is not
    pinned (#2515).

    The single-leaf form, for a write path that knows which leaf it is about
    to set (the ``/configure`` wizard's ``keboola_url``). The server-config
    editor asks :func:`get_config_endpoint_locks` for the whole map instead,
    because it has to check every pinned leaf against an arbitrary patch.
    """
    from src.orchestrator_security import get_config_endpoint_locks

    return get_config_endpoint_locks().get(path)


def normalize_endpoint(url: str) -> str:
    """Re-export of the canonical endpoint form both pin comparisons use."""
    from src.orchestrator_security import normalize_endpoint as _normalize

    return _normalize(url)


def _validate_endpoint_locks_in_patch(sections: dict[str, dict[str, Any]]) -> None:
    """Refuse (409 ``field_locked_by_deployment``) a patch touching a
    credential endpoint the deployment pins (#2515).

    Same refusal shape and error code as ``_validate_extraction_section``'s
    env-lock check, generalized across sections: these leaves live in ``auth``
    and ``data_source``, not in ``extraction``. The pinned value is what every
    reader sees (``app.instance_config._apply_config_endpoint_locks``), so
    accepting the write would store a value that does nothing and leave the
    panel disagreeing with the runtime.

    A patch that sets the leaf to exactly the pinned value is refused too, and
    deliberately: ``collectSection`` posts every rendered leaf, so silently
    accepting the matching value would make "was this field writable?"
    depend on what the admin happened to type, and the panel already renders
    a pinned leaf read-only.
    """
    from src.orchestrator_security import get_config_endpoint_locks

    for path, value in get_config_endpoint_locks().items():
        section = path[0]
        patch = sections.get(section)
        if not isinstance(patch, dict):
            continue
        if not _leaf_touched(patch, path[1:]):
            continue
        field = ".".join(path)
        raise HTTPException(
            status_code=409,
            detail={
                "error": "field_locked_by_deployment",
                "section": section,
                "field": field,
                "env_var": "AGNES_CONFIG_ENDPOINT_LOCKS",
                "value": value,
                "message": (
                    f"{field} is pinned to {value} by the deployment (Terraform) via "
                    "AGNES_CONFIG_ENDPOINT_LOCKS and cannot be changed here — it is where a "
                    "server-held credential is sent. Remove the lock on the deployment side first."
                ),
            },
        )


def _validate_env_refs_in_patch(sections: dict[str, dict[str, Any]]) -> None:
    """Refuse (422) every ``${VAR}`` in the patch that the overlay loader would
    keep verbatim — see ``app.config_env_refs``."""
    refused = refused_env_refs(sections)
    if not refused:
        return
    listed = "; ".join(f"{path} (${{{name}}}): {reason}" for path, name, reason in refused)
    bindings = get_allowed_config_overlay_env_refs()
    allowed = ", ".join(sorted(f"{'.'.join(path)}={name}" for path, names in bindings.items() for name in names))
    raise HTTPException(
        status_code=422,
        detail=(
            f"env reference not allowed — {listed}. A ${{VAR}} reference in this editor is resolved only in a "
            f"credential field outside `connectors`, for an env var bound to that field ({allowed or 'none'}; "
            "the operator sets AGNES_CONFIG_OVERLAY_ENV_REFS). Enter any other value literally."
        ),
    )


#: Sections whose ``*_env`` leaves are NOT secret-ref names Agnes resolves.
#: ``connectors`` is the free-form, admin-typed block `/api/connectors/params`
#: serves verbatim to every authenticated principal — no field name in it is
#: enumerated by any registry and nothing in it is read as an env-var
#: reference by the server, so an admin key that happens to end in ``_env``
#: must not be held to a server-side secret allowlist. The same carve-out
#: ``app.config_env_refs.DISTRIBUTED_SECTIONS`` makes for `${VAR}` and
#: ``_FREE_FORM_EXPORT_SECTIONS`` below makes for the overlay export — kept as
#: three names because they answer three questions about this section, not one.
_FREE_FORM_ENV_NAME_SECTIONS: frozenset[str] = frozenset({"connectors"})


def _verbatim(value: str) -> str:
    """Identity — for a field whose reader resolves the stored string as-is."""
    return value


def _stripped(value: str) -> str:
    """For a field whose reader trims before it checks the allowlist."""
    return value.strip()


class _SecretEnvNameRule(NamedTuple):
    """How to judge one ``*_env`` leaf, mirroring its own use-time reader.

    ``normalize`` is not cosmetic: the validator must apply the SAME transform
    the reader applies, or it answers a different question. Verbatim where the
    reader resolves the stored string as-is (a padded name saved there would
    resolve nowhere — a silently dead config); ``_stripped`` where the reader
    trims first (refusing a padded name there would reject a config that
    works).
    """

    is_allowed: Callable[[str], bool]
    remedy: str
    normalize: Callable[[str], str]


#: Per-path override for a ``*_env`` leaf whose value is gated by a NARROWER
#: allowlist than the config-secret one — the whole point of the per-consumer
#: split in ``src/orchestrator_security.py`` is that a name legal for one
#: consumer must not become legal for another, so this validator asks the same
#: question the field's own use-time reader asks, never a single merged one.
_SECRET_ENV_NAME_RULES: dict[tuple[str, ...], _SecretEnvNameRule] = {
    # src/anonymization_key.py::_hmac_key_env_name — _PRODUCER_KEY_ENVS, and it
    # `.strip()`s the configured value before the allowlist check.
    ("extraction", "anonymization", "hmac_key_env"): _SecretEnvNameRule(
        is_producer_key_env_allowed,
        "use AGNES_ANONYMIZATION_HMAC_KEY, or leave the field empty for that default",
        _stripped,
    ),
    # src/anonymization_ner.py::self_hosted_endpoint — the AGNES_ANONYMIZATION_LLM_
    # prefix; its `_cfg` helper `.strip()`s every leaf it reads.
    ("extraction", "anonymization", "llm", "api_key_env"): _SecretEnvNameRule(
        is_anonymization_llm_key_env_allowed,
        (
            "use a name under the AGNES_ANONYMIZATION_LLM_ prefix, or leave the field empty for "
            "AGNES_ANONYMIZATION_LLM_API_KEY"
        ),
        _stripped,
    ),
}

#: Every other ``*_env`` leaf: the settings-resolver class (a data-source
#: credential handed to that source's own client). Verbatim — those readers
#: hand the stored string straight to `os.environ.get`
#: (``app.datasource_secrets.keboola_instance_token``,
#: ``connectors.databricks.semantic_layer``, ``connectors.snowflake.settings``).
_DEFAULT_SECRET_ENV_NAME_RULE = _SecretEnvNameRule(
    is_config_secret_env_allowed,
    (
        "use a data-source credential env var, add the name to AGNES_CONFIG_SECRET_ENVS "
        "(or AGNES_REMOTE_ATTACH_TOKEN_ENVS if it must also serve as a remote-attach token_env), "
        "or store the credential in the vault instead"
    ),
    _verbatim,
)


def _collect_secret_env_name_refusals(
    sections: dict[str, dict[str, Any]],
) -> list[tuple[str, str, str]]:
    """``(dotted path, name, remedy)`` for every ``*_env`` leaf in the patch
    whose value names a variable the reader of that field would refuse.

    A ``*_env`` field holds the NAME of a server environment variable whose
    VALUE is then sent somewhere the same admin also chooses (``token_env`` +
    ``stack_url``, ``api_key_env`` + ``base_url``). Left ungated, two
    admin-editable strings decide which server secret leaves the process and
    to which host — the credential-egress shape in the security playbook, and
    the reason the per-connection ``token_env`` is refused at create/update by
    ``app/api/admin_source_connections.py::_reject_disallowed_token_env``.
    This is the same refusal for the instance-level fields on this save path
    (#2514). Every reader ALSO re-checks at use time; refusing here is what
    turns a silently-dead config into a save-time error.
    """
    refusals: list[tuple[str, str, str]] = []

    def walk(value: Any, path: tuple[str, ...]) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                walk(child, (*path, str(key)))
            return
        if isinstance(value, list):
            for item in value:
                walk(item, path)
            return
        if not path or not _is_env_name_key(path[-1]):
            return
        # Not a string, or blank: "unset / use the default" — every reader
        # treats a blank name that way. Malformed types are the shape
        # validators' problem, not a credential-egress one.
        if not isinstance(value, str) or not value.strip():
            return
        # Judge the value the way this field's own reader will — see
        # `_SecretEnvNameRule.normalize`. The refusal quotes what was TYPED, so
        # padding the reader would not tolerate is visible in the message.
        rule = _SECRET_ENV_NAME_RULES.get(path, _DEFAULT_SECRET_ENV_NAME_RULE)
        if rule.is_allowed(rule.normalize(value)):
            return
        refusals.append((".".join(path), value, rule.remedy))

    for section, patch in sections.items():
        if section in _FREE_FORM_ENV_NAME_SECTIONS:
            continue
        walk(patch, (section,))
    return refusals


def _validate_secret_env_names_in_patch(sections: dict[str, dict[str, Any]]) -> None:
    """Refuse (422) a ``*_env`` leaf naming a variable outside its reader's
    allowlist — see :func:`_collect_secret_env_name_refusals`."""
    refusals = _collect_secret_env_name_refusals(sections)
    if not refusals:
        return
    listed = "; ".join(f"{path} = {name!r}: {remedy}" for path, name, remedy in refusals)
    raise HTTPException(
        status_code=422,
        detail=(
            f"environment variable name not allowed — {listed}. A `*_env` field holds the NAME of a "
            "server environment variable whose value Agnes sends to the host configured beside it, so "
            "only allowlisted names are read."
        ),
    )


def _normalize_provider_names(value: Any) -> "list[str] | None":
    """Provider names from the list or the comma-separated string form (matching
    the runtime resolver `configured_allowlist`). ``None`` when the value is
    null/unset. Raises 422 for a scalar the runtime couldn't parse either."""
    if value is None:
        return None
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    raise HTTPException(
        status_code=422,
        detail="auth.providers must be a list or comma-separated string of provider names (or omitted entirely)",
    )


def _validate_auth_providers_in_patch(sections: dict[str, dict[str, Any]]) -> None:
    """Refuse an auth-section overlay write that would name no usable sign-in
    method (Devin review on #1288): an empty or all-unknown ``auth.providers``,
    and — whenever the auth section is patched at all — an effective allowlist
    whose named providers are none of them actually available (e.g.
    ``[keboola]`` after its stack config was cleared in a separate save).

    This is NOT the lockout backstop. The runtime fails open on exactly this
    shape: ``provider_registry._rescue_if_unusable`` treats an allowlist with
    zero usable providers as unset (all sign-in methods) with a loud error
    log, so a config that slips past this validator does not lock anyone out
    — it silently means "all providers", the opposite of what the operator
    wrote. The 422 exists so the operator learns that at save time instead of
    shipping it. Known blind spot, caught by that runtime rescue rather than
    here: a patch that never touches ``auth`` (e.g. clearing
    ``data_source.keboola.stack_url``, which ``auth.keboola.stack_url`` falls
    back to) skips this validator entirely, as does the env /
    static-instance.yaml path."""
    auth = sections.get("auth")
    if not isinstance(auth, dict):
        return

    # A non-dict keboola block would crash the availability merge below; reject
    # it with a clear message rather than a 500.
    kb = auth.get("keboola")
    if kb is not None and not isinstance(kb, dict):
        raise HTTPException(status_code=422, detail="auth.keboola must be an object (a map of settings)")

    from app.auth.provider_registry import KNOWN_PROVIDERS

    if "providers" in auth:
        names = _normalize_provider_names(auth["providers"])
        if names is None:
            return  # explicit null clears the override → no allowlist, can't lock out
        if not names:
            raise HTTPException(
                status_code=422,
                detail="auth.providers must not be empty — omit it entirely to keep all sign-in methods",
            )
        if not any(n in KNOWN_PROVIDERS for n in names):
            raise HTTPException(
                status_code=422,
                detail=(
                    f"auth.providers names no known provider (valid: {sorted(KNOWN_PROVIDERS)}); "
                    "only unknown names would silently re-enable all sign-in methods"
                ),
            )
        effective = names
    else:
        # providers isn't in THIS patch. Only a change to auth.keboola config
        # can newly break a currently-available provider via server-config —
        # google/email availability is env-only and no config save can change
        # it. So re-check the EXISTING allowlist ONLY when the patch touches
        # keboola: that catches "clear auth.keboola while providers=[keboola]",
        # without 422-ing an unrelated auth save (e.g. allowed_domain) against a
        # pre-existing env-provider allowlist that has no server-config field to
        # fix (Devin review on #1288).
        if "keboola" not in auth:
            return
        from app.instance_config import get_value

        current_raw = get_value("auth", "providers")
        if not isinstance(current_raw, (str, list)):
            return
        effective = _normalize_provider_names(current_raw) or []
        if not effective:
            return

    # The login page offers a provider only when it is BOTH allowlisted and
    # actually available (configured). `password` is always available, so any
    # list including it passes.
    known = [n for n in effective if n in KNOWN_PROVIDERS]
    if not known:
        # An all-unknown EXISTING value (not being edited here) fails open to
        # all providers at runtime — not a lockout — so don't block this save.
        return
    if not any(_provider_available_after_save(n, auth, sections) for n in known):
        detail = (
            "auth.providers would leave no usable sign-in method: none of the named "
            "providers is configured/available on this instance. Saved anyway it would "
            "not lock anyone out — the runtime treats such a list as unset (ALL sign-in "
            "methods) with a loud error — but that silently means the opposite of what "
            "was written, so it is refused here instead. Configure one of the named "
            "providers (e.g. add the Google or Keboola OAuth credentials), or include a "
            "method that is."
        )
        if "google" in known:
            # Google's availability probe reads env vars captured at process
            # start (see _provider_available_after_save) — without this note,
            # an operator who just filled Google settings into instance.yaml
            # has no way to understand the refusal (Devin Review on PR #1288).
            detail += (
                " Note: Google availability is read from the GOOGLE_CLIENT_ID / "
                "GOOGLE_CLIENT_SECRET environment variables at process start — a Google "
                "OAuth client configured only in instance.yaml is not detected."
            )
        if "sso" in known:
            # SSO is configured on its own admin panel, not in instance.yaml —
            # without this note a refused [sso] allowlist gives the operator
            # no pointer to where the provider actually gets configured.
            detail += (
                " Note: the external SSO provider is configured at runtime on the SSO admin "
                "panel (/api/admin/sso/config) — it reads available only once its config is "
                "saved with a stored client secret and enabled=true."
            )
        if "microsoft" in known:
            # Same env-capture property as Google, and the base detail names
            # neither Microsoft nor its variables — so a Microsoft-only save
            # refused for missing env would otherwise read as a message about
            # some other provider. The tenant clause is not padding: an
            # invalid/multi-tenant MICROSOFT_TENANT_ID makes the provider
            # unavailable too (see app/auth/providers/microsoft.py), which is
            # indistinguishable from "unset" without saying so.
            detail += (
                " Note: Microsoft availability is read from the MICROSOFT_TENANT_ID / "
                "MICROSOFT_CLIENT_ID / MICROSOFT_CLIENT_SECRET environment variables at process "
                "start — Microsoft sign-in cannot be configured from instance.yaml. It also reads "
                "unavailable when MICROSOFT_TENANT_ID is not a single tenant (a directory GUID or a "
                "verified domain); the boot log says which."
            )
        raise HTTPException(status_code=422, detail=detail)


def _provider_available_after_save(name: str, auth_patch: dict[str, Any], sections: dict[str, dict[str, Any]]) -> bool:
    """Whether ``name`` would be an offerable login method once this
    server-config save lands. ``password`` is always available; ``google`` /
    ``email`` are env-configured (untouched by an auth.providers patch), so
    their live ``is_available()`` is authoritative; ``keboola`` is configured
    under ``auth.keboola`` and can be set in the SAME patch, so it is evaluated
    against the current config merged with the patch — including its stack_url
    fallback to ``data_source.keboola.stack_url``, which the admin may also be
    supplying in this same save (or enabling + configuring in one step would be
    wrongly rejected)."""
    if name == "password":
        return True
    if name == "google":
        from app.auth.providers.google import is_available as google_available

        # Env-only, captured at module import (GOOGLE_CLIENT_ID/SECRET) — a
        # yaml-only Google config reads unavailable here; the 422 detail in
        # _validate_auth_providers_in_patch explains that to the operator.
        return google_available()
    if name == "email":
        from app.auth.providers.email import is_available as email_available

        return email_available()
    if name == "keboola":
        from app.instance_config import get_value

        merged = {**(get_value("auth", "keboola") or {}), **(auth_patch.get("keboola") or {})}
        # stack_url falls back to data_source.keboola.stack_url — merge the
        # current value with this patch's data_source block so a one-save
        # "configure login + data-source address" isn't wrongly refused.
        ds_merged = {
            **(get_value("data_source", "keboola") or {}),
            **((sections.get("data_source") or {}).get("keboola") or {}),
        }
        stack = merged.get("stack_url") or ds_merged.get("stack_url")
        return bool(merged.get("client_id") and merged.get("client_secret") and merged.get("project_id") and stack)
    if name == "microsoft":
        # Env-only, like google: the patch cannot make it available or
        # unavailable, so the current runtime answer is the answer after save.
        # Without this branch the name is known (KNOWN_PROVIDERS) but never
        # available, so narrowing an instance to Microsoft-only is refused as
        # "no usable sign-in method" even with all three env vars set.
        from app.auth.providers.microsoft import is_available as microsoft_available

        return microsoft_available()
    if name == "sso":
        # DB-configured (the /api/admin/sso panel), not instance.yaml — this
        # patch cannot change it, so current availability == availability
        # after save (the same argument the env-var branches make). Without
        # this branch an `auth.providers: [sso]` allowlist would always be
        # refused as "no usable sign-in method".
        from app.auth.providers.sso import is_available as sso_available

        return sso_available()
    return False


_LOCK_TTL_MIN = 60
_LOCK_TTL_MAX = 7 * 24 * 3600  # 604800 — one week


def _validate_materialize_section(sections: dict[str, dict[str, Any]]) -> None:
    """Validate the materialize section patch when present.

    Checks field-level constraints that the Pydantic envelope can't enforce
    (it only validates the outer shape, not nested leaf values).
    """
    mat = sections.get("materialize")
    if not isinstance(mat, dict):
        return
    ttl = mat.get("lock_ttl_seconds")
    if ttl is None:
        return
    if not isinstance(ttl, int) or isinstance(ttl, bool):
        raise HTTPException(
            status_code=422,
            detail="materialize.lock_ttl_seconds must be an integer",
        )
    if ttl < _LOCK_TTL_MIN or ttl > _LOCK_TTL_MAX:
        raise HTTPException(
            status_code=422,
            detail=(f"materialize.lock_ttl_seconds must be between {_LOCK_TTL_MIN} and {_LOCK_TTL_MAX} (got {ttl})"),
        )


#: ``chat.concurrency_per_user`` is a live-resolved cap
#: (``app/chat/config.py::concurrency_cap``) that IGNORES a value below 1 —
#: refusing every conversation on the instance is what ``chat.enabled: false``
#: is for. A save the runtime would then ignore is worse than a refusal: the
#: panel would show the stored 0 while the enforcement kept the old number and
#: nothing on screen would explain the difference, so the write is rejected
#: here instead of being silently dropped at read time.
_CHAT_CONCURRENCY_MIN = 1

_DAILY_BACKUPS_DAYS_MIN = 1
_DAILY_BACKUPS_DAYS_MAX = 99999


def _validate_retention_section(sections: dict[str, dict[str, Any]]) -> None:
    retention = sections.get("retention")
    if not isinstance(retention, dict):
        return
    days = retention.get("daily_backups_days")
    if days is None:
        return
    if not isinstance(days, int) or isinstance(days, bool):
        raise HTTPException(
            status_code=422,
            detail="retention.daily_backups_days must be an integer",
        )
    if days < _DAILY_BACKUPS_DAYS_MIN or days > _DAILY_BACKUPS_DAYS_MAX:
        raise HTTPException(
            status_code=422,
            detail=(
                f"retention.daily_backups_days must be between {_DAILY_BACKUPS_DAYS_MIN} and "
                f"{_DAILY_BACKUPS_DAYS_MAX} (got {days}) — the newest daily backup is always kept"
            ),
        )


def _validate_graph_section(sections: dict[str, dict[str, Any]]) -> None:
    graph = sections.get("graph")
    if not isinstance(graph, dict) or graph.get("library_read_timeout_s") is None:
        return
    try:
        check_library_read_timeout_s(graph["library_read_timeout_s"])
    except LibraryReadTimeoutMisconfigured as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


def _validate_certified_queries_section(sections: dict[str, dict[str, Any]]) -> None:
    section = sections.get("certified_queries")
    if not isinstance(section, dict) or section.get("check_time") is None:
        return
    from src.semantic.certified_query_checks import normalize_check_time

    try:
        normalize_check_time(section["check_time"])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


def _validate_session_analysis_section(sections: dict[str, dict[str, Any]]) -> None:
    """Reject a cadence the resolver would not be able to read.

    `get_session_analysis_config` is deliberately forgiving — it runs on a
    scheduler tick, where a typo must degrade the cadence rather than take
    the tick down, so an unreadable `interval` silently becomes the default.
    That makes the save the only moment a typo can be caught while the
    operator is still looking at it. Same split as `extraction.schedule`
    above: loud here, forgiving at read time.
    """
    patch = sections.get("session_analysis")
    if not isinstance(patch, dict):
        return

    interval = patch.get("interval")
    if interval is None or interval == "":
        return
    if parse_duration_minutes(interval) is None:
        raise HTTPException(
            status_code=422,
            detail=(
                "session_analysis.interval must be a duration like '1 day', "
                f"'1 week', '12h' or '90m' (a bare number means minutes), got {interval!r}"
            ),
        )


def _bounded_number_rules() -> dict[tuple[str, ...], tuple[type, float, float | None]]:
    from app.instance_config import (
        COMPANY_DECISIONS_BOUNDS,
        SESSION_ANALYSIS_CLUSTERING_BOUNDS,
        SESSION_ANALYSIS_DRIFT_THRESHOLD_BOUNDS,
        SESSION_ANALYSIS_TAXONOMY_FLOAT_BOUNDS,
        SESSION_ANALYSIS_TAXONOMY_INT_BOUNDS,
    )

    from app.api.cli_auth import MAX_RESCOPE_ANCESTORS_CEILING

    rules: dict[tuple[str, ...], tuple[type, float, float | None]] = {}
    rules[("auth", "max_rescope_ancestors")] = (int, 0, MAX_RESCOPE_ANCESTORS_CEILING)
    rules[("issue_triage", "confidence_threshold")] = (float, 0.0, 1.0)
    rules[("agent_review", "shadow", "sample_rate")] = (float, 0.0, 1.0)
    rules[("agent_review", "shadow", "daily_budget_usd")] = (float, 0.0, None)
    for key, (_default, lo, hi) in COMPANY_DECISIONS_BOUNDS.items():
        rules[("company_decisions", key)] = (int, lo, hi)
    for key in ("max_open_topics_per_agent", "max_posts_per_run"):
        rules[("agent_conversations", key)] = (int, 1, None)
    for key in (
        "task_max_attempts",
        "task_retry_after_minutes",
        "question_reminder_working_days",
        "question_expiry_working_days",
        "max_questions_per_task",
    ):
        rules[("autonomous_agent", key)] = (int, 1, None)
    for key, (_default, lo, hi) in SESSION_ANALYSIS_CLUSTERING_BOUNDS.items():
        rules[("session_analysis", "clustering", key)] = (int, lo, hi)
    rules[("session_analysis", "clustering", "refit_drift_threshold")] = (
        float,
        *SESSION_ANALYSIS_DRIFT_THRESHOLD_BOUNDS,
    )
    for key, (lo, hi) in SESSION_ANALYSIS_TAXONOMY_INT_BOUNDS.items():
        rules[("session_analysis", "taxonomy", key)] = (int, lo, hi)
    for key, (flo, fhi) in SESSION_ANALYSIS_TAXONOMY_FLOAT_BOUNDS.items():
        rules[("session_analysis", "taxonomy", key)] = (float, flo, fhi)
    for key in (
        "max_wakes_per_day",
        "batch_window_minutes",
        "max_model_calls",
        "max_tool_calls",
        "max_input_tokens",
        "max_output_tokens",
        "wake_deadline_seconds",
        "instance_concurrency",
        "rules_max_chars",
    ):
        rules[("personal_agent", key)] = (int, 1, None)
    return rules


def _validate_bounded_numbers_in_patch(sections: dict[str, dict[str, Any]]) -> None:
    for path, (kind, lo, hi) in _bounded_number_rules().items():
        node: Any = sections
        for part in path:
            node = node.get(part) if isinstance(node, dict) else None
        if node is None:
            continue
        name = ".".join(path)
        if kind is int:
            ok = isinstance(node, int) and not isinstance(node, bool)
            noun = "a whole number"
        else:
            ok = isinstance(node, int | float) and not isinstance(node, bool) and math.isfinite(node)
            noun = "a number"
        if ok and node >= lo and (hi is None or node <= hi):
            continue
        span = f"from {lo} to {hi}" if hi is not None else f"{lo} or more"
        raise HTTPException(status_code=422, detail=f"{name} must be {noun} {span}, got {node!r}")


def _validate_agent_review_section(sections: dict[str, dict[str, Any]]) -> None:
    patch = sections.get("agent_review")
    if not isinstance(patch, dict):
        return
    from app.chat.run_shadow import is_claude_model, parse_arm

    raw_shadow = patch.get("shadow")
    shadow: dict[str, Any] = raw_shadow if isinstance(raw_shadow, dict) else {}
    for key, value in (
        ("reviewer_model", patch.get("reviewer_model")),
        ("shadow.judge_model", shadow.get("judge_model")),
    ):
        if value not in (None, "") and not (isinstance(value, str) and is_claude_model(value)):
            raise HTTPException(status_code=422, detail=f"agent_review.{key} must be a Claude model id, got {value!r}")
    arms = shadow.get("arms")
    if arms is None:
        return
    bad = [arm for arm in arms if parse_arm(arm) is None] if isinstance(arms, list) else [arms]
    if bad:
        raise HTTPException(
            status_code=422,
            detail=(
                "agent_review.shadow.arms entries must be a Claude model id, optionally followed by +review or "
                f"+review@<Claude model id>, got {bad[0]!r}"
            ),
        )


def _validate_personal_agent_section(sections: dict[str, dict[str, Any]]) -> None:
    patch = sections.get("personal_agent")
    if not isinstance(patch, dict):
        return
    from src.personal_agent.settings import valid_digest_time, valid_timezone

    budget = patch.get("autonomous_budget_usd")
    if budget is not None and (
        isinstance(budget, bool) or not isinstance(budget, int | float) or not math.isfinite(budget) or budget <= 0
    ):
        raise HTTPException(
            status_code=422, detail=f"personal_agent.autonomous_budget_usd must be a number above 0, got {budget!r}"
        )
    digest_time = patch.get("default_digest_time")
    if digest_time not in (None, "") and not valid_digest_time(digest_time):
        raise HTTPException(
            status_code=422,
            detail=f"personal_agent.default_digest_time must be a time HH:MM from 00:00 to 23:59, got {digest_time!r}",
        )
    timezone = patch.get("default_timezone")
    if timezone not in (None, "") and not valid_timezone(timezone):
        raise HTTPException(
            status_code=422,
            detail=f"personal_agent.default_timezone must be an IANA time zone such as Europe/Prague, got {timezone!r}",
        )


#: ``support.<key>`` -> the ``AGNES_SUPPORT_*`` variable that overrides it,
#: owned by ``support_config`` (a non-blank env value wins there). Also the
#: closed set of keys the editor may write under ``support``.
_SUPPORT_ENV_LOCKS: dict[str, str] = support_config.SETTING_ENV_NAMES

#: The two secret keys an older recipe may have left under ``support:``.
#: Never written by the editor; see ``_validate_support_section``.
_SUPPORT_SECRET_KEYS = frozenset({"intake_secret", "push_secret"})

#: Floor and step for ``support.retry_interval``: the scheduler's minute
#: resolution, so a value below a minute, or between two, would be stored and
#: never honored.
_SUPPORT_RETRY_INTERVAL_MIN = support_config.RETRY_INTERVAL_STEP_SECONDS

_JIRA_SETTING_KEYS = frozenset(jira_config.SETTING_ENV_NAMES)
_JIRA_SECRET_KEYS = frozenset(jira_config.SECRET_NAMES)
_JIRA_VALUE_SHAPES: dict[str, tuple[re.Pattern[str], str]] = {
    "domain": (
        re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?$"),
        "a bare host name such as your-org.atlassian.net",
    ),
    "cloud_id": (re.compile(r"^[A-Za-z0-9-]+$"), "a cloud id such as 1a2b3c4d-..."),
    "project": (jira_config.PROJECT_KEY_PATTERN, "a Jira project key such as SUPPORT"),
}


#: The only `artifacts` leaves this editor writes: the model the security check
#: for per-reader live data uses. The rest of the section is startup-owned —
#: `enabled` is the `artifacts` switch, deliberately not runtime-editable
#: (turning the feature on needs a reader host, a bucket and a restart), and
#: `host` / `object_store` come from the deployment's `.env` on a
#: Terraform-managed VM.
_ARTIFACTS_EDITABLE_CODE_REVIEW_KEYS: frozenset[str] = frozenset({"model"})

#: The reader-host status bars (design 2026-09-25 §2): how long before
#: `expires_at` the "Expires on {date}" warning starts showing, and whether
#: the draft state renders as a small persistent badge (default) or the
#: always-expanded full bar. Read per request in `app/api/artifacts_reader.py`
#: (`_status_tail`) — no restart needed for either.
_ARTIFACTS_EDITABLE_STATUS_BARS_KEYS: frozenset[str] = frozenset({"expiry_warning_days", "draft"})

#: The expiry-reminder settings (migration 0168, spec §1 Settings): the
#: instance-wide default lead time and whether it overrides every artifact's
#: own reminder days. Read per call in `ArtifactsService.effective_reminder_days`
#: via `artifacts_config()` — no restart needed for either.
_ARTIFACTS_EDITABLE_EXPIRY_REMINDERS_KEYS: frozenset[str] = frozenset({"default_days", "enforce"})

#: Workspace usage telemetry (design 2026-09-26 §2). Read per send —
#: `src/artifacts/usage_telemetry.py::_resolve_send_target()` — so a save
#: applies to the next send without a restart. The auth headers are a
#: vault secret (`PUT/DELETE /api/admin/artifacts/usage-telemetry/headers`),
#: never a key here.
_ARTIFACTS_EDITABLE_USAGE_TELEMETRY_KEYS: frozenset[str] = frozenset(
    {"enabled", "endpoint", "scope", "include_identity", "events"}
)

#: "Ask Agnes" in artifacts (spec 2026-09-27 §5.2): the instance switch that
#: gates the whole feature. Read per call in
#: `app/instance_config.py::artifact_chat_enabled()` — no restart needed.
#: Not a `Switch` row: the `artifacts` section is locked, so its on/off knobs
#: are plain sub-keys here, like `usage_telemetry.enabled`.
_ARTIFACTS_EDITABLE_CHAT_KEYS: frozenset[str] = frozenset({"enabled", "selection_images"})

_ARTIFACTS_EDITABLE_OBJECT_STORE_KEYS: frozenset[str] = frozenset({"endpoint_url", "region"})

_ARTIFACTS_EDITABLE_LIMITS_KEYS: frozenset[str] = frozenset(
    {
        "viewer_query_concurrency_per_reader",
        "viewer_query_concurrency_total",
        "form_response_max_bytes",
        "max_refreshes_per_day",
        "max_filtered_runs_per_hour",
        "max_filtered_runs_per_identity_per_hour",
        "max_filtered_cache_bytes_per_artifact",
        "viewer_results_per_query",
        "max_rows_per_query",
        "max_result_bytes",
        "action_approval_ttl_seconds",
        "action_call_max_bytes",
        "max_working_copies_per_user",
        "max_working_copy_bytes",
    }
)

_ARTIFACTS_ACTION_LIMIT_RANGES: dict[str, tuple[int, int]] = {
    "action_approval_ttl_seconds": (30, 3600),
    "action_call_max_bytes": (1024, 262144),
}

_ARTIFACTS_WORKING_COPY_LIMIT_RANGES: dict[str, tuple[int, int]] = {
    "max_working_copies_per_user": (1, 10000),
    "max_working_copy_bytes": (1024, 104857600),
}

_ARTIFACTS_VIEWER_QUERY_CONCURRENCY_RANGES: dict[str, tuple[int, int]] = {
    "viewer_query_concurrency_per_reader": (1, 16),
    "viewer_query_concurrency_total": (1, 64),
}

_ARTIFACTS_MAX_RESULT_BYTES_RANGE: tuple[int, int] = (65536, 33554432)

#: The top-level keys `_validate_artifacts_section` allows under `artifacts`.
_ARTIFACTS_EDITABLE_TOP_KEYS: frozenset[str] = frozenset(
    {
        "code_review",
        "editor_assistant",
        "status_bars",
        "expiry_reminders",
        "usage_telemetry",
        "chat",
        "download_mode",
        "external_access",
        "object_store",
        "limits",
        "reports",
        "follows",
    }
)

_ARTIFACTS_EDITABLE_EDITOR_ASSISTANT_KEYS: frozenset[str] = frozenset({"model", "daily_limit_usd"})

_ARTIFACTS_EDITABLE_FOLLOWS_KEYS: dict[str, tuple[int, int]] = {
    "max_per_user": (1, 100000),
    "open_expiry_days": (1, 3650),
    "backfill_days": (1, 3650),
    "events_retention_days": (1, 3650),
    "feed_scan_limit": (1, 100000),
}

_ARTIFACTS_EDITABLE_REPORTS_KEYS: frozenset[str] = frozenset(
    {"recommended_design_system", "recommended_content_system"}
)


def _validate_artifacts_section(sections: dict[str, dict[str, Any]]) -> None:
    """Allow ``artifacts.code_review.model`` and ``artifacts.status_bars.*``
    and nothing else.

    The generic editor deep-merges whatever a section patch holds, so opening
    ``artifacts`` would otherwise let a save flip ``artifacts.enabled`` (a
    switch that must not change at runtime) or repoint the object store. The
    model id is read on every review job (``src/artifacts/code_review.py::
    review_config``), so a save reaches the next check without a restart; an
    empty value clears it and the check falls back to the ``ai:`` model.
    ``status_bars.expiry_warning_days``/``status_bars.draft`` are read on
    every reader-host request (``app/api/artifacts_reader.py::_status_tail``),
    so a save applies to the next request without a restart too.
    """
    patch = sections.get("artifacts")
    if patch is None:
        return
    if not isinstance(patch, dict):
        raise HTTPException(status_code=422, detail="artifacts must be an object")
    unknown = sorted(k for k in patch if k not in _ARTIFACTS_EDITABLE_TOP_KEYS)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=(
                f"artifacts.{unknown[0]} cannot be changed here; only artifacts.code_review.model, "
                "artifacts.editor_assistant.*, artifacts.status_bars.*, artifacts.expiry_reminders.*, artifacts.usage_telemetry.* and "
                "artifacts.chat.enabled, artifacts.chat.selection_images, the live-data and form artifacts.limits.*, "
                "artifacts.external_access, artifacts.reports.* "
                "and artifacts.object_store.endpoint_url and region are editable at runtime. The rest of artifacts is set in "
                "instance.yaml or by the deployment."
            ),
        )
    if "code_review" in patch:
        code_review = patch["code_review"]
        # A null (or any non-object) would REPLACE the whole code_review subtree
        # in the deep merge, silently resetting its other settings to defaults.
        if not isinstance(code_review, dict):
            raise HTTPException(status_code=422, detail="artifacts.code_review must be an object")
        extra = sorted(k for k in code_review if k not in _ARTIFACTS_EDITABLE_CODE_REVIEW_KEYS)
        if extra:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"artifacts.code_review.{extra[0]} cannot be changed here; only artifacts.code_review.model is."
                ),
            )
        model = code_review.get("model")
        if model is not None and not isinstance(model, str):
            raise HTTPException(status_code=422, detail="artifacts.code_review.model must be a string (a model id)")
        if isinstance(model, str) and model and not model.strip():
            # The resolver strips it to "unset", so the panel would show spaces
            # while the check silently used the `ai:` model.
            raise HTTPException(
                status_code=422,
                detail=(
                    "artifacts.code_review.model is blank; send an empty value to use the model in the AI settings"
                ),
            )
    if "editor_assistant" in patch:
        _validate_artifacts_editor_assistant(patch["editor_assistant"])
    if "status_bars" in patch:
        status_bars = patch["status_bars"]
        # Same null-replaces-the-subtree hazard as code_review above.
        if not isinstance(status_bars, dict):
            raise HTTPException(status_code=422, detail="artifacts.status_bars must be an object")
        extra = sorted(k for k in status_bars if k not in _ARTIFACTS_EDITABLE_STATUS_BARS_KEYS)
        if extra:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"artifacts.status_bars.{extra[0]} cannot be changed here; only expiry_warning_days and draft are."
                ),
            )
        days = status_bars.get("expiry_warning_days")
        if days is not None and (isinstance(days, bool) or not isinstance(days, int) or days < 0):
            raise HTTPException(
                status_code=422,
                detail="artifacts.status_bars.expiry_warning_days must be a non-negative integer",
            )
        draft = status_bars.get("draft")
        if draft is not None and draft not in ("badge", "full"):
            raise HTTPException(
                status_code=422,
                detail='artifacts.status_bars.draft must be "badge" or "full"',
            )
    if "expiry_reminders" in patch:
        expiry_reminders = patch["expiry_reminders"]
        # Same null-replaces-the-subtree hazard as code_review/status_bars above.
        if not isinstance(expiry_reminders, dict):
            raise HTTPException(status_code=422, detail="artifacts.expiry_reminders must be an object")
        extra = sorted(k for k in expiry_reminders if k not in _ARTIFACTS_EDITABLE_EXPIRY_REMINDERS_KEYS)
        if extra:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"artifacts.expiry_reminders.{extra[0]} cannot be changed here; only default_days and enforce are."
                ),
            )
        default_days = expiry_reminders.get("default_days")
        if default_days is not None and (
            isinstance(default_days, bool) or not isinstance(default_days, int) or not (1 <= default_days <= 365)
        ):
            raise HTTPException(
                status_code=422,
                detail="artifacts.expiry_reminders.default_days must be an integer between 1 and 365",
            )
        enforce = expiry_reminders.get("enforce")
        if enforce is not None and not isinstance(enforce, bool):
            raise HTTPException(status_code=422, detail="artifacts.expiry_reminders.enforce must be a boolean")
    if "usage_telemetry" in patch:
        telemetry = patch["usage_telemetry"]
        # Same null-replaces-the-subtree hazard as code_review/status_bars above.
        if not isinstance(telemetry, dict):
            raise HTTPException(status_code=422, detail="artifacts.usage_telemetry must be an object")
        extra = sorted(k for k in telemetry if k not in _ARTIFACTS_EDITABLE_USAGE_TELEMETRY_KEYS)
        if extra:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"artifacts.usage_telemetry.{extra[0]} cannot be changed here; only enabled, endpoint, "
                    "scope, include_identity and events are. The auth headers are set separately via "
                    "PUT /api/admin/artifacts/usage-telemetry/headers."
                ),
            )
        if telemetry.get("enabled") is not None and not isinstance(telemetry["enabled"], bool):
            raise HTTPException(status_code=422, detail="artifacts.usage_telemetry.enabled must be a boolean")
        endpoint = telemetry.get("endpoint")
        if endpoint is not None:
            if not isinstance(endpoint, str):
                raise HTTPException(status_code=422, detail="artifacts.usage_telemetry.endpoint must be a string")
            if endpoint and not endpoint.strip().lower().startswith("https://"):
                raise HTTPException(
                    status_code=422,
                    detail="artifacts.usage_telemetry.endpoint must be an https:// URL (or empty to unset)",
                )
        if telemetry.get("scope") is not None and telemetry["scope"] not in ("all", "live", "static"):
            raise HTTPException(
                status_code=422,
                detail='artifacts.usage_telemetry.scope must be "all", "live" or "static"',
            )
        if telemetry.get("include_identity") is not None and not isinstance(telemetry["include_identity"], bool):
            raise HTTPException(status_code=422, detail="artifacts.usage_telemetry.include_identity must be a boolean")
        if telemetry.get("events") is not None and not isinstance(telemetry["events"], bool):
            raise HTTPException(status_code=422, detail="artifacts.usage_telemetry.events must be a boolean")
    if "download_mode" in patch and patch["download_mode"] not in ("redirect", "stream"):
        raise HTTPException(status_code=422, detail='artifacts.download_mode must be "redirect" or "stream"')
    if "external_access" in patch:
        if patch["external_access"] not in ("allow", "deny"):
            raise HTTPException(status_code=422, detail='artifacts.external_access must be "allow" or "deny"')
        from app.instance_config import ARTIFACTS_EXTERNAL_ACCESS_ENV, artifacts_external_access_pin

        if artifacts_external_access_pin() is not None:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "field_locked_by_deployment",
                    "section": "artifacts",
                    "field": "external_access",
                    "env_var": ARTIFACTS_EXTERNAL_ACCESS_ENV,
                    "message": (
                        "artifacts.external_access is set by deployment (Terraform) via "
                        f"{ARTIFACTS_EXTERNAL_ACCESS_ENV} and cannot be changed here; remove the env var "
                        "on the deployment side first."
                    ),
                },
            )
    if "chat" in patch:
        chat = patch["chat"]
        # Same null-replaces-the-subtree hazard as code_review/status_bars above.
        if not isinstance(chat, dict):
            raise HTTPException(status_code=422, detail="artifacts.chat must be an object")
        extra = sorted(k for k in chat if k not in _ARTIFACTS_EDITABLE_CHAT_KEYS)
        if extra:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"artifacts.chat.{extra[0]} cannot be changed here; only artifacts.chat.enabled and "
                    "artifacts.chat.selection_images are."
                ),
            )
        if chat.get("enabled") is not None and not isinstance(chat["enabled"], bool):
            raise HTTPException(status_code=422, detail="artifacts.chat.enabled must be a boolean")
        limit = chat.get("selection_images")
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 3):
            raise HTTPException(
                status_code=422, detail="artifacts.chat.selection_images must be an integer from 1 to 3"
            )
    if "limits" in patch:
        limits = patch["limits"]
        if not isinstance(limits, dict):
            raise HTTPException(status_code=422, detail="artifacts.limits must be an object")
        extra = sorted(k for k in limits if k not in _ARTIFACTS_EDITABLE_LIMITS_KEYS)
        if extra:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"artifacts.limits.{extra[0]} cannot be changed here; only "
                    f"{', '.join(sorted(_ARTIFACTS_EDITABLE_LIMITS_KEYS))} are."
                ),
            )
        from src.artifacts.queries import HARD_MAX_ROWS

        rows = limits.get("max_rows_per_query")
        if rows is not None and (isinstance(rows, bool) or not isinstance(rows, int) or not 1 <= rows <= HARD_MAX_ROWS):
            raise HTTPException(
                status_code=422,
                detail=f"artifacts.limits.max_rows_per_query must be an integer from 1 to {HARD_MAX_ROWS}",
            )
        low, high = _ARTIFACTS_MAX_RESULT_BYTES_RANGE
        result_bytes = limits.get("max_result_bytes")
        if result_bytes is not None and (
            isinstance(result_bytes, bool) or not isinstance(result_bytes, int) or not low <= result_bytes <= high
        ):
            raise HTTPException(
                status_code=422,
                detail=f"artifacts.limits.max_result_bytes must be an integer from {low} to {high}",
            )
        kept = limits.get("viewer_results_per_query")
        if kept is not None and (isinstance(kept, bool) or not isinstance(kept, int) or not 1 <= kept <= 50):
            raise HTTPException(
                status_code=422, detail="artifacts.limits.viewer_results_per_query must be an integer from 1 to 50"
            )
        for field in (
            "max_refreshes_per_day",
            "max_filtered_runs_per_hour",
            "max_filtered_runs_per_identity_per_hour",
            "max_filtered_cache_bytes_per_artifact",
        ):
            value = limits.get(field)
            if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
                raise HTTPException(
                    status_code=422, detail=f"artifacts.limits.{field} must be a non-negative integer (0 disables)"
                )
        for field, (low, high) in {
            **_ARTIFACTS_VIEWER_QUERY_CONCURRENCY_RANGES,
            **_ARTIFACTS_ACTION_LIMIT_RANGES,
            **_ARTIFACTS_WORKING_COPY_LIMIT_RANGES,
        }.items():
            value = limits.get(field)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high
            ):
                raise HTTPException(
                    status_code=422, detail=f"artifacts.limits.{field} must be an integer from {low} to {high}"
                )
        from src.artifacts.service import MAX_DOCUMENT_COMMENT_BYTES

        cap = limits.get("form_response_max_bytes")
        if cap is not None and (
            isinstance(cap, bool) or not isinstance(cap, int) or not 1024 <= cap <= MAX_DOCUMENT_COMMENT_BYTES
        ):
            raise HTTPException(
                status_code=422,
                detail=f"artifacts.limits.form_response_max_bytes must be an integer from 1024 to {MAX_DOCUMENT_COMMENT_BYTES}",
            )
    if "reports" in patch:
        _validate_artifacts_reports(patch["reports"])
    if "follows" in patch:
        _validate_artifacts_follows(patch["follows"])
    if "object_store" in patch:
        _validate_artifacts_object_store(patch["object_store"])


def _validate_artifacts_editor_assistant(editor_assistant: Any) -> None:
    if not isinstance(editor_assistant, dict):
        raise HTTPException(status_code=422, detail="artifacts.editor_assistant must be an object")
    extra = sorted(k for k in editor_assistant if k not in _ARTIFACTS_EDITABLE_EDITOR_ASSISTANT_KEYS)
    if extra:
        raise HTTPException(
            status_code=422,
            detail=(
                f"artifacts.editor_assistant.{extra[0]} cannot be changed here; only model and daily_limit_usd are."
            ),
        )
    model = editor_assistant.get("model")
    if model is not None and (not isinstance(model, str) or (model and not model.strip())):
        raise HTTPException(
            status_code=422,
            detail="artifacts.editor_assistant.model must be a model id, or empty to use the AI settings model",
        )
    limit = editor_assistant.get("daily_limit_usd")
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, (int, float)) or not 0 < limit <= 10000):
        raise HTTPException(
            status_code=422,
            detail="artifacts.editor_assistant.daily_limit_usd must be a number above 0 and at most 10000",
        )


def _validate_artifacts_follows(follows: Any) -> None:
    if not isinstance(follows, dict):
        raise HTTPException(status_code=422, detail="artifacts.follows must be an object")
    extra = sorted(k for k in follows if k not in _ARTIFACTS_EDITABLE_FOLLOWS_KEYS)
    if extra:
        raise HTTPException(
            status_code=422,
            detail=(
                f"artifacts.follows.{extra[0]} cannot be changed here; only "
                f"{', '.join(_ARTIFACTS_EDITABLE_FOLLOWS_KEYS)} are."
            ),
        )
    for key, value in follows.items():
        low, high = _ARTIFACTS_EDITABLE_FOLLOWS_KEYS[key]
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high):
            raise HTTPException(
                status_code=422, detail=f"artifacts.follows.{key} must be an integer from {low} to {high}"
            )


def _validate_artifacts_reports(reports: Any) -> None:
    if not isinstance(reports, dict):
        raise HTTPException(status_code=422, detail="artifacts.reports must be an object")
    extra = sorted(k for k in reports if k not in _ARTIFACTS_EDITABLE_REPORTS_KEYS)
    if extra:
        raise HTTPException(
            status_code=422,
            detail=(
                f"artifacts.reports.{extra[0]} cannot be changed here; only recommended_design_system "
                "and recommended_content_system are."
            ),
        )
    for key, value in reports.items():
        if value is not None and not isinstance(value, str):
            raise HTTPException(status_code=422, detail=f"artifacts.reports.{key} must be a string")


def _validate_artifacts_reports_refs(sections: dict[str, dict[str, Any]], user: dict) -> None:
    patch = sections.get("artifacts")
    reports = patch.get("reports") if isinstance(patch, dict) else None
    if not isinstance(reports, dict):
        return
    design_ref = (reports.get("recommended_design_system") or "").strip()
    if design_ref:
        from src.artifacts.errors import ArtifactError
        from src.artifacts.service import ArtifactsService
        from src.repositories import RequiresPostgresBackend, design_systems_repo

        try:
            ArtifactsService._check_design_system_ref(design_ref, design_systems_repo())
        except RequiresPostgresBackend:
            pass
        except ArtifactError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"artifacts.reports.recommended_design_system {design_ref!r} is not usable: {exc}",
            ) from exc
    content_ref = (reports.get("recommended_content_system") or "").strip()
    if content_ref:
        from src.content_systems import resolve

        try:
            found = resolve.resolve(content_ref, str(user.get("id") or ""))
        except resolve.ContentSystemError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"artifacts.reports.recommended_content_system {content_ref!r} is not usable: {exc}",
            ) from exc
        if found.content_kind != "structure":
            raise HTTPException(
                status_code=422,
                detail=(
                    f"artifacts.reports.recommended_content_system {content_ref!r} is a writing style; "
                    "a report follows a document type"
                ),
            )


def _validate_artifacts_object_store(object_store: Any) -> None:
    if not isinstance(object_store, dict):
        raise HTTPException(status_code=422, detail="artifacts.object_store must be an object")
    extra = sorted(k for k in object_store if k not in _ARTIFACTS_EDITABLE_OBJECT_STORE_KEYS)
    if extra:
        raise HTTPException(
            status_code=422,
            detail=(
                f"artifacts.object_store.{extra[0]} cannot be changed here; only endpoint_url and region are. "
                "Moving the bucket or prefix strands every stored blob, so it is a migration set in "
                "instance.yaml; the access key and secret key are set via PUT /api/admin/artifacts/store-credentials."
            ),
        )
    for key, value in object_store.items():
        if value is not None and not isinstance(value, str):
            raise HTTPException(status_code=422, detail=f"artifacts.object_store.{key} must be a string")
    endpoint_url = (object_store.get("endpoint_url") or "").strip().lower()
    if endpoint_url and not endpoint_url.startswith(("https://", "http://")):
        raise HTTPException(
            status_code=422,
            detail="artifacts.object_store.endpoint_url must be an http(s):// URL (or empty for the S3 default)",
        )
    if endpoint_url:
        reason = _object_store_endpoint_refusal(endpoint_url)
        if reason:
            raise HTTPException(status_code=422, detail=f"artifacts.object_store.endpoint_url {reason}")


_ARTIFACTS_METADATA_HOSTS = frozenset({"metadata.google.internal", "metadata"})
_ARTIFACTS_LINK_LOCAL_NETWORKS = (
    _ipaddress.ip_network("169.254.0.0/16"),
    _ipaddress.ip_network("fe80::/10"),
    _ipaddress.ip_network("fd00:ec2::254/128"),
)


def _literal_ip(host: str) -> _ipaddress.IPv4Address | _ipaddress.IPv6Address | None:
    try:
        address = _ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        try:
            address = _ipaddress.IPv4Address(_socket.inet_aton(host))
        except OSError:
            return None
    if isinstance(address, _ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _object_store_endpoint_refusal(endpoint_url: str) -> str | None:
    try:
        parts = _urlsplit(endpoint_url)
        host = (parts.hostname or "").rstrip(".")
    except ValueError:
        return "is not a valid URL"
    if "@" in parts.netloc:
        return "must not carry credentials; set them via PUT /api/admin/artifacts/store-credentials"
    if not host:
        return "must name a host"
    if host in _ARTIFACTS_METADATA_HOSTS:
        return "must not point at a cloud metadata service"
    address = _literal_ip(host)
    if address is not None and any(address in network for network in _ARTIFACTS_LINK_LOCAL_NETWORKS):
        return "must not point at a link-local or cloud metadata address"
    return None


def _probe_artifacts_code_review_model(sections: dict[str, dict[str, Any]], user: dict) -> None:
    """Refuse a new ``artifacts.code_review.model`` the provider cannot serve.

    A model the configured provider does not offer breaks every security
    check silently (each review errors and per-reader live data stays held),
    so a CHANGED, non-empty model must first answer one tiny call through
    the review's own client path (``src.artifacts.code_review.probe_model``,
    the same probe the panel's "Test model" button runs). Empty always saves
    (it means "the model in the AI settings"); the stored value is not
    re-probed, so re-saving the section never fails on a transient outage.
    Runs after ``_validate_artifacts_section`` and before the overlay lock —
    the probe is a network call.
    """
    patch = sections.get("artifacts")
    code_review_patch = patch.get("code_review") if isinstance(patch, dict) else None
    model = code_review_patch.get("model") if isinstance(code_review_patch, dict) else None
    if not isinstance(model, str) or not model.strip():
        return
    from src.artifacts import code_review

    if model.strip() == (code_review.review_config().get("model") or ""):
        return
    if sections.get("ai"):
        # The probe runs against the STORED AI settings; tested alongside an
        # unsaved `ai` change it would vouch for a provider the next review
        # does not use (or refuse a model only the new one serves).
        raise HTTPException(
            status_code=422,
            detail=(
                "artifacts.code_review.model was not saved: the AI settings change in the same save. "
                "Save the AI settings first, then pick and test the model."
            ),
        )
    result = code_review.probe_model(model.strip())
    log_safe(
        user_id=user.get("id"),
        action="artifact.code_review.model_probe",
        resource="artifacts.code_review.model",
        params={
            "trigger": "save",
            "model": result.get("model"),
            "provider": result.get("provider"),
            "ok": bool(result.get("ok")),
            "reason": result.get("reason"),
            "latency_ms": result.get("latency_ms"),
        },
    )
    if not result.get("ok"):
        raise HTTPException(
            status_code=422,
            detail=(
                f"artifacts.code_review.model was not saved: the model '{model.strip()}' failed a test call. "
                f"{result.get('detail') or ''}".strip()
            ),
        )


def _validate_observability_section(sections: dict[str, dict[str, Any]]) -> None:
    patch = sections.get("observability")
    if patch is None:
        return
    if not isinstance(patch, dict):
        raise HTTPException(status_code=422, detail="observability must be an object")
    unknown = sorted(k for k in patch if k != "otlp")
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=(
                f"observability.{unknown[0]} cannot be changed here; only observability.otlp.endpoint is. "
                "The rest of observability is set in instance.yaml."
            ),
        )
    otlp = patch.get("otlp")
    if not isinstance(otlp, dict):
        raise HTTPException(status_code=422, detail="observability.otlp must be an object")
    extra = sorted(k for k in otlp if k != "endpoint")
    if extra:
        raise HTTPException(
            status_code=422,
            detail=(
                f"observability.otlp.{extra[0]} cannot be changed here; only observability.otlp.endpoint is. "
                "The collector's auth headers are a vault secret: PUT /api/admin/observability/otlp-headers "
                "(`agnes admin telemetry otlp-headers set`)."
            ),
        )
    if "endpoint" not in otlp:
        return
    endpoint = otlp["endpoint"]
    if endpoint is None or (isinstance(endpoint, str) and not endpoint.strip()):
        return
    if not isinstance(endpoint, str):
        raise HTTPException(status_code=422, detail="observability.otlp.endpoint must be a string (a URL)")
    from src.observability.otel import endpoint_refusal

    refusal = endpoint_refusal(endpoint.strip().rstrip("/"))
    if refusal is not None:
        raise HTTPException(
            status_code=422,
            detail=f"observability.otlp.endpoint {refusal}, e.g. https://collector.example.com",
        )


_DATA_APPS_OBJECT_STORE_KEYS: tuple[str, ...] = ("backend", "bucket", "prefix", "endpoint_url", "region", "root")
_DATA_APPS_FILE_LIMIT_KEYS: tuple[str, ...] = (
    "files_max_file_bytes",
    "files_max_files_per_app",
    "files_max_total_bytes_per_app",
    "deployments_keep",
)


def _inherit_default_mcp_redirect_allowlist(sections: dict[str, dict[str, Any]]) -> None:
    from app.instance_config import MCP_OAUTH_REDIRECT_URI_DEFAULTS

    patch = sections.get("mcp")
    if not isinstance(patch, dict):
        return
    value = patch.get("oauth_redirect_uri_allowlist")
    if not isinstance(value, list) or [item.strip() for item in value if isinstance(item, str)] != list(
        MCP_OAUTH_REDIRECT_URI_DEFAULTS
    ):
        return
    if _static_mcp_redirect_allowlist_is_set():
        return
    patch["oauth_redirect_uri_allowlist"] = None


def _static_mcp_redirect_allowlist_is_set() -> bool:
    try:
        from config.loader import load_instance_config as load_static_instance_config

        static_mcp = (load_static_instance_config() or {}).get("mcp")
    except FileNotFoundError:
        return False
    except Exception as exc:
        logger.warning(
            "could not read the static instance.yaml (%s); keeping the explicit redirect allowlist",
            type(exc).__name__,
        )
        return True
    return isinstance(static_mcp, dict) and static_mcp.get("oauth_redirect_uri_allowlist") is not None


def _normalized_data_apps_store_value(key: str, value: Any, default_root: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if key == "backend":
        return text.lower() or "s3"
    if key == "root":
        return text or default_root
    return text


def _reject_data_apps_object_store_relocation(store: dict[str, Any]) -> None:
    relevant = [k for k in _DATA_APPS_OBJECT_STORE_KEYS if k in store]
    if not relevant:
        return
    from app.instance_config import data_apps_files_object_store_settings
    from src.repositories import RequiresPostgresBackend, data_app_files_repo, use_pg

    current = data_apps_files_object_store_settings()
    relocates = any(
        _normalized_data_apps_store_value(key, store.get(key), current["root"]) != current[key] for key in relevant
    )
    if not relocates or not use_pg():
        return
    try:
        has_files = bool(data_app_files_repo().list_app_ids())
    except RequiresPostgresBackend:
        has_files = False
    if has_files:
        raise HTTPException(
            status_code=409,
            detail=(
                "data_apps.object_store.* cannot be changed while any data app has files stored: the files "
                "would be stranded in the old backend, bucket, prefix, endpoint or folder. "
                "Delete or export those files first."
            ),
        )


def _validate_data_apps_object_store(store: dict[str, Any]) -> None:
    from app.instance_config import DATA_APPS_FILES_BACKENDS, data_apps_files_object_store_settings
    from src.data_apps.files_store import LocalRootInvalid, resolve_local_root

    extra = sorted(k for k in store if k not in _DATA_APPS_OBJECT_STORE_KEYS)
    if extra:
        raise HTTPException(
            status_code=422,
            detail=(
                f"data_apps.object_store.{extra[0]} cannot be changed here; only "
                f"{', '.join(_DATA_APPS_OBJECT_STORE_KEYS)} are. The access and secret keys are a vault "
                "secret: PUT /api/admin/data-app-files-secrets/{name} (`agnes admin data-app-files-secret set`)."
            ),
        )
    for key in _DATA_APPS_OBJECT_STORE_KEYS:
        if key in store and store[key] is not None and not isinstance(store[key], str):
            raise HTTPException(status_code=422, detail=f"data_apps.object_store.{key} must be a string")
    current = data_apps_files_object_store_settings()
    effective = {
        key: _normalized_data_apps_store_value(key, store[key], current["root"]) if key in store else current[key]
        for key in _DATA_APPS_OBJECT_STORE_KEYS
    }
    backend = effective["backend"]
    if backend not in DATA_APPS_FILES_BACKENDS:
        raise HTTPException(
            status_code=422,
            detail=f"data_apps.object_store.backend must be one of {', '.join(DATA_APPS_FILES_BACKENDS)}",
        )
    if backend != "s3":
        supplied = [name for name in ("endpoint_url", "region") if (store.get(name) or "").strip()]
        if supplied:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"data_apps.object_store.{supplied[0]} only applies to backend 's3'; "
                    f"clear it for backend '{backend}'"
                ),
            )
    if backend == "s3":
        endpoint = effective["endpoint_url"]
        if endpoint and not endpoint.lower().startswith(("http://", "https://")):
            raise HTTPException(status_code=422, detail="data_apps.object_store.endpoint_url must be an http(s) URL")
        if endpoint:
            reason = _object_store_endpoint_refusal(endpoint)
            if reason:
                raise HTTPException(status_code=422, detail=f"data_apps.object_store.endpoint_url {reason}")
    if backend in ("s3", "gcs") and not effective["bucket"] and backend != current["backend"]:
        raise HTTPException(
            status_code=422, detail=f"data_apps.object_store.bucket is required for backend '{backend}'"
        )
    if backend == "local" or (store.get("root") or "").strip():
        try:
            resolve_local_root(effective["root"])
        except LocalRootInvalid as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


def _validate_data_apps_section(sections: dict[str, dict[str, Any]]) -> None:
    patch = sections.get("data_apps")
    if patch is None:
        return
    if not isinstance(patch, dict):
        raise HTTPException(status_code=422, detail="data_apps must be an object")
    bounds = {
        "deploy_wait_seconds": (0, 120),
        "query_cache_seconds": (0, 3600),
        "host_memory_reserve_bytes": (0, 2**63 - 1),
        "credential_refresh_days": (1, MAX_PAT_TTL_DAYS - 1),
        "credential_expiry_warning_days": (1, MAX_PAT_TTL_DAYS - 1),
    }
    allowed_top = {"object_store", *bounds, *_DATA_APPS_FILE_LIMIT_KEYS}
    unknown = sorted(k for k in patch if k not in allowed_top)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=(
                f"data_apps.{unknown[0]} cannot be changed here; only data_apps.object_store.*, "
                "data_apps.deploy_wait_seconds, data_apps.query_cache_seconds, data_apps.credential_refresh_days, "
                "data_apps.credential_expiry_warning_days, data_apps.files_max_*, data_apps.deployments_keep and "
                "data_apps.host_memory_reserve_bytes are. "
                "The rest of data_apps is set in instance.yaml or by the deployment."
            ),
        )
    for key, (lower, upper) in bounds.items():
        value = patch.get(key)
        if value is None:
            continue
        numeric = isinstance(value, (int, float)) if key == "deploy_wait_seconds" else isinstance(value, int)
        if isinstance(value, bool) or not numeric or not lower <= value <= upper:
            raise HTTPException(status_code=422, detail=f"data_apps.{key} must be a number from {lower} to {upper}")
    for key in _DATA_APPS_FILE_LIMIT_KEYS:
        if key in patch:
            value = patch[key]
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise HTTPException(status_code=422, detail=f"data_apps.{key} must be a positive integer")
    if "object_store" not in patch:
        return
    store = patch["object_store"]
    if not isinstance(store, dict):
        raise HTTPException(status_code=422, detail="data_apps.object_store must be an object")
    _validate_data_apps_object_store(store)
    _reject_data_apps_object_store_relocation(store)


def _validate_voice_switchboard_number(sections: dict[str, dict[str, Any]]) -> None:
    patch = sections.get("voice")
    if not isinstance(patch, dict) or not patch.get("switchboard_number"):
        return
    from src.repositories import RequiresPostgresBackend, agent_voice_settings_repo
    from src.voice.enrolment import normalize_e164

    try:
        number = normalize_e164(str(patch["switchboard_number"]))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="voice.switchboard_number must be an E.164 phone number") from exc
    try:
        owner = agent_voice_settings_repo().by_twilio_number(number)
    except RequiresPostgresBackend:
        return
    if owner is not None:
        raise HTTPException(
            status_code=409,
            detail=(
                "voice.switchboard_number is already an agent's own phone number; "
                "clear that agent's number first or pick another switchboard number"
            ),
        )


def _validate_agents_section(sections: dict[str, dict[str, Any]]) -> None:
    patch = sections.get("agents")
    if patch is None:
        return
    if not isinstance(patch, dict):
        raise HTTPException(status_code=422, detail="agents must be an object")
    editable = (
        "run_start_deadline_seconds",
        "agent_run_cancel_lock_timeout_ms",
        "agent_run_cancel_teardown_deadline_seconds",
    )
    unknown = sorted(k for k in patch if k not in editable)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=(
                f"agents.{unknown[0]} cannot be changed here; only {', '.join('agents.' + k for k in editable)} "
                "can. The rest of agents is set in instance.yaml."
            ),
        )
    for key in editable[1:]:
        cancel_value = patch.get(key)
        if cancel_value is not None and (
            isinstance(cancel_value, bool) or not isinstance(cancel_value, int) or cancel_value < 1
        ):
            raise HTTPException(status_code=422, detail=f"agents.{key} must be a whole number, 1 or more")
    value = patch.get("run_start_deadline_seconds")
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise HTTPException(
            status_code=422, detail="agents.run_start_deadline_seconds must be a whole number of seconds, 0 or more"
        )


def _validate_wallet_section(sections: dict[str, dict[str, Any]]) -> None:
    patch = sections.get("wallet")
    if not isinstance(patch, dict):
        return
    ceiling = patch.get("authorization_validity_seconds")
    if ceiling not in (None, "") and not valid_authorization_ceiling(ceiling):
        raise HTTPException(status_code=422, detail=AUTHORIZATION_CEILING_ERROR)
    if "network" not in patch:
        return
    value = patch["network"]
    if value is None or value == "":
        return
    if value not in WALLET_NETWORK_KEYS:
        raise HTTPException(
            status_code=422,
            detail=f"wallet.network must be one of {', '.join(WALLET_NETWORK_KEYS)}",
        )


def _validate_support_section(sections: dict[str, dict[str, Any]]) -> None:
    """Refuse what ``support_config`` would ignore or refuse at read time.

    * **Only the three non-secret keys.** The two shared secrets are read
      from the environment or the vault and never from ``instance.yaml``,
      so a secret typed here would be stored in cleartext and then ignored.
      The 422 points at where they do go. Any other key is refused too:
      nothing reads it.
    * **Env-lock honesty** (409 ``field_locked_by_deployment``, the
      ``extraction`` shape): a leaf a non-blank ``AGNES_SUPPORT_*`` variable
      overrides would be saved and never read.
    * **Values the resolver would silently drop**: an intake URL the sender
      refuses (not https, or no host), a cutover that does not parse, a
      retry interval that is not a whole number of seconds >= 60. Each of
      those reads as "unset" at runtime, so the save is the only moment the
      admin who made the typo is still looking. A retry interval that is
      not a multiple of 60 is refused too: the scheduler rounds it up to
      whole minutes, so it would be stored and never honored. An empty value clears the
      key and is always accepted.
    """
    patch = sections.get("support")
    if not isinstance(patch, dict):
        return

    def _blank(value: Any) -> bool:
        return value is None or (isinstance(value, str) and not value.strip())

    # A blank value is let through: it stores nothing usable, and refusing it
    # would leave an admin no way to blank a legacy key an older
    # `${AGNES_SUPPORT_*}` recipe put in the overlay.
    secrets = sorted(k for k in patch if k in _SUPPORT_SECRET_KEYS and not _blank(patch[k]))
    if secrets:
        raise HTTPException(
            status_code=422,
            detail=(
                f"support.{secrets[0]} is not stored in instance.yaml. Set "
                f"{', '.join(support_config.SECRET_NAMES)} in the server environment or in the "
                "vault (PUT /api/admin/support-secrets/{name}, `agnes admin support-secret set`)."
            ),
        )
    unknown = sorted(k for k in patch if k not in _SUPPORT_ENV_LOCKS.keys() | _SUPPORT_SECRET_KEYS)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"unknown support key(s): {', '.join(unknown)}. Editable: {', '.join(_SUPPORT_ENV_LOCKS)}",
        )

    for key, env_var in _SUPPORT_ENV_LOCKS.items():
        if key in patch and support_config.env_override(env_var) is not None:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "field_locked_by_deployment",
                    "section": "support",
                    "field": key,
                    "env_var": env_var,
                    "message": (
                        f"support.{key} is set by deployment (Terraform) via {env_var} and cannot "
                        "be changed here; remove the env var on the deployment side first."
                    ),
                },
            )

    url = patch.get("intake_url")
    if not _blank(url) and (not isinstance(url, str) or not support_config.intake_url_is_usable(url.strip())):
        raise HTTPException(
            status_code=422,
            detail=(
                f"support.intake_url must be an https URL with a host (the intake secret travels on it), got {url!r}"
            ),
        )

    cutover = patch.get("cutover_at")
    if not _blank(cutover):
        try:
            support_config.parse_cutover(cutover)
        except (AttributeError, TypeError, ValueError):
            raise HTTPException(
                status_code=422,
                detail=(
                    "support.cutover_at must be an ISO-8601 date or timestamp "
                    f"(e.g. 2026-10-01 or 2026-10-01T00:00:00Z), got {cutover!r}"
                ),
            ) from None

    interval = patch.get("retry_interval")
    if not _blank(interval) and (
        not isinstance(interval, int)
        or isinstance(interval, bool)
        or interval < _SUPPORT_RETRY_INTERVAL_MIN
        or interval % _SUPPORT_RETRY_INTERVAL_MIN
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                f"support.retry_interval must be a whole number of minutes in seconds (a multiple "
                f"of {_SUPPORT_RETRY_INTERVAL_MIN}, at least {_SUPPORT_RETRY_INTERVAL_MIN}): the "
                f"scheduler runs on whole minutes, got {interval!r}"
            ),
        )


def _validate_sharepoint_access(patch: dict[str, Any]) -> None:
    access_patch = patch.get("access")
    if not isinstance(access_patch, dict):
        return
    from app.instance_config import get_value
    from src.sharepoint_access.settings import validate_access_patch

    current = get_value("sharepoint", "access", default={})
    merged = {**(current if isinstance(current, dict) else {}), **access_patch}
    messages = validate_access_patch({"access": merged})
    if messages:
        raise HTTPException(status_code=422, detail={"error": "sharepoint_access_invalid", "messages": messages})


def _validate_sharepoint_section(sections: dict[str, dict[str, Any]]) -> None:
    patch = sections.get("sharepoint")
    if not isinstance(patch, dict):
        return
    _validate_sharepoint_access(patch)
    if patch.get("read_model") != "document":
        return
    from app.switches import switch_value
    from src.repositories import use_pg

    if switch_value("sharepoint_read_model") == "document":
        return
    if not use_pg():
        raise HTTPException(status_code=422, detail="requires_postgres_backend")
    from src.sharepoint_access.origin import classification_pending

    if classification_pending() > 0:
        from src.repositories import jobs_repo

        jobs_repo().enqueue(
            "sharepoint-origin-classify", {"requested": True}, idempotency_key="sharepoint-origin-classify"
        )
        raise HTTPException(
            status_code=422,
            detail={
                "error": "sharepoint_origin_classification_pending",
                "message": ("Classifying SharePoint documents by origin has started. Retry the save in a few minutes."),
            },
        )


_PRODUCT_EVENTS_KEYS = (
    "enabled",
    "endpoint",
    "instance_slug",
    "crm_account_id",
    "domain_accounts",
    "include_person",
    "batch_size",
    "flush_interval_s",
    "retention_days",
)


def _validate_product_events_section(sections: dict[str, dict[str, Any]]) -> None:
    if "product_events" not in sections:
        return
    from app.chat.webhook_delivery import validate_and_resolve
    from src.product_events import sink

    patch = sections["product_events"]
    if not isinstance(patch, dict):
        raise HTTPException(status_code=422, detail="product_events must be an object")
    unknown = sorted(key for key in patch if key not in _PRODUCT_EVENTS_KEYS)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"unknown product_events key(s): {', '.join(unknown)}. Editable: {', '.join(_PRODUCT_EVENTS_KEYS)}",
        )
    for key in ("enabled", "include_person"):
        if patch.get(key) is not None and not isinstance(patch[key], bool):
            raise HTTPException(status_code=422, detail=f"product_events.{key} must be a boolean")
    for key in ("endpoint", "instance_slug", "crm_account_id"):
        if patch.get(key) is not None and not isinstance(patch[key], str):
            raise HTTPException(status_code=422, detail=f"product_events.{key} must be a string")
    endpoint = (patch.get("endpoint") or "").strip()
    if endpoint:
        try:
            validate_and_resolve(endpoint)
            parts = _urlsplit(endpoint)
            if parts.username or parts.password or parts.query or parts.fragment:
                raise ValueError(
                    "no credentials, query or fragment in the URL; a receiver secret goes to the vault "
                    "(PUT /api/admin/product-events/endpoint-secret)"
                )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"product_events.endpoint is not acceptable: {exc}") from exc
    slug = (patch.get("instance_slug") or "").strip()
    if slug and not sink.INSTANCE_SLUG_RE.fullmatch(slug):
        raise HTTPException(
            status_code=422,
            detail=(
                "product_events.instance_slug must be lower-case letters, digits and hyphens, starting with a "
                f"letter or digit, at most 63 characters, got {slug!r}"
            ),
        )
    accounts = patch.get("domain_accounts")
    if accounts is not None:
        if not isinstance(accounts, dict):
            raise HTTPException(
                status_code=422,
                detail="product_events.domain_accounts must be a mapping of an e-mail domain to a CRM account id",
            )
        normalised: dict[str, str] = {}
        for domain, account in accounts.items():
            key = domain.strip().lower() if isinstance(domain, str) else ""
            if not key or "@" in key or any(ch.isspace() for ch in key) or not isinstance(account, str):
                raise HTTPException(
                    status_code=422,
                    detail=f"product_events.domain_accounts entry {domain!r} must map a bare e-mail domain to a string",
                )
            normalised[key] = account
        patch["domain_accounts"] = normalised
    for key, (_default, low, high) in sink.INT_SETTINGS.items():
        value = patch.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise HTTPException(
                status_code=422, detail=f"product_events.{key} must be an integer between {low} and {high}"
            )


def _refuse_locked_ops_export_destination(patch: dict[str, Any], ops_settings: Any) -> None:
    from src.repositories import ops_export_repo, use_pg

    touched = [key for key in ops_settings.LOCKED_KEYS if key in patch]
    if not touched or not use_pg():
        return
    if ops_export_repo().state().get("provisioned_at") is None:
        return
    current = ops_settings.settings()
    for key in touched:
        proposed = str(patch[key] or "").strip()
        if key == "instance_slug":
            proposed = proposed.lower()
        if proposed != current[key]:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "ops_export_destination_locked",
                    "field": f"ops_export.{key}",
                    "message": (
                        f"ops_export.{key} is fixed once the export is provisioned; the operator's "
                        "provisioning call is the only way to change it"
                    ),
                },
            )


def _validate_ops_export_section(sections: dict[str, dict[str, Any]]) -> None:
    if "ops_export" not in sections:
        return
    from src.ops_export import provision as ops_provision
    from src.ops_export import settings as ops_settings

    patch = sections["ops_export"]
    if not isinstance(patch, dict):
        raise HTTPException(status_code=422, detail="ops_export must be an object")
    unknown = sorted(key for key in patch if key not in ops_settings.EDITABLE_KEYS)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"unknown ops_export key(s): {', '.join(unknown)}. Editable: {', '.join(ops_settings.EDITABLE_KEYS)}",
        )
    for key in ("enabled", "include_recent"):
        if patch.get(key) is not None and not isinstance(patch[key], bool):
            raise HTTPException(status_code=422, detail=f"ops_export.{key} must be a boolean")
    for key in ops_settings.LOCKED_KEYS:
        if patch.get(key) is not None and not isinstance(patch[key], str):
            raise HTTPException(status_code=422, detail=f"ops_export.{key} must be a string")
    _refuse_locked_ops_export_destination(patch, ops_settings)
    destination = {key: (patch.get(key) or "").strip() or None for key in ops_settings.LOCKED_KEYS}
    try:
        ops_provision.validate_destination(**destination)
    except ops_provision.Refused as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    for key, (_default, low, high) in ops_settings.INT_SETTINGS.items():
        value = patch.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise HTTPException(status_code=422, detail=f"ops_export.{key} must be an integer between {low} and {high}")


def _validate_jira_section(sections: dict[str, dict[str, Any]]) -> None:
    patch = sections.get("jira")
    if not isinstance(patch, dict):
        return
    secrets = sorted(
        k for k in patch if k in _JIRA_SECRET_KEYS and not (patch[k] is None or str(patch[k]).strip() == "")
    )
    if secrets:
        raise HTTPException(
            status_code=422,
            detail=(
                f"jira.{secrets[0]} is not stored in instance.yaml. Store it in the vault "
                "(PUT /api/admin/jira-secrets/{name}, `agnes admin jira-secret set`)."
            ),
        )
    unknown = sorted(k for k in patch if k not in _JIRA_SETTING_KEYS | _JIRA_SECRET_KEYS)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"unknown jira key(s): {', '.join(unknown)}. Editable: {', '.join(sorted(_JIRA_SETTING_KEYS))}",
        )
    for key in sorted(_JIRA_SETTING_KEYS & patch.keys()):
        value = patch[key]
        if value is None:
            continue
        if not isinstance(value, str):
            raise HTTPException(status_code=422, detail=f"jira.{key} must be a string")
        shape = _JIRA_VALUE_SHAPES.get(key)
        if shape and value.strip() and not shape[0].match(value.strip()):
            raise HTTPException(status_code=422, detail=f"jira.{key} must be {shape[1]}")


_GROUP_SOURCES_OKTA_KEYS = frozenset(
    {"enabled", "domain", "client_id", "group_prefix", "groups", "membership_mode", "admin_group"}
)
_GROUP_SOURCES_ENTRA_KEYS = frozenset({"enabled", "tenant_id", "client_id", "group_prefix", "admin_group"})
_GROUP_SOURCES_KEYS = {"okta": _GROUP_SOURCES_OKTA_KEYS, "entra": _GROUP_SOURCES_ENTRA_KEYS}
_GROUP_SOURCES_SECRET_HINT = {
    "okta": "the signing key is managed with `agnes admin group-source okta new-key`",
    "entra": "the client secret is managed with `agnes admin group-source entra set-secret`",
}


def _group_source_expected(source: str) -> dict[str, Any]:
    if source == "okta":
        from app.auth.group_sources import okta_config

        stored = okta_config.load()
        return {
            "enabled": stored.enabled,
            "domain": stored.domain,
            "client_id": stored.client_id,
            "group_prefix": stored.group_prefix,
            "groups": stored.groups,
            "membership_mode": stored.membership_mode,
            "admin_group": stored.admin_group,
        }
    from app.auth.group_sources import entra_config

    stored = entra_config.load()
    return {
        "enabled": stored.enabled,
        "tenant_id": stored.tenant_id,
        "client_id": stored.client_id,
        "group_prefix": stored.group_prefix,
        "admin_group": stored.admin_group,
    }


def _group_source_value_matches(source: str, key: str, value: Any, expected: Any) -> bool:
    if key == "enabled":
        return isinstance(value, bool) and value == expected
    if key == "groups":
        from app.auth.group_sources import okta_config

        return isinstance(value, list | str) and okta_config.parse_groups(value) == expected
    if value is None or isinstance(value, str):
        text_value = (value or "").strip()
        lowered = key in ("domain", "tenant_id") or (source == "entra" and key in ("client_id", "admin_group"))
        return (text_value.lower() if lowered else text_value) == expected
    return False


def _validate_group_sources_section(sections: dict[str, dict[str, Any]]) -> None:
    if "group_sources" not in sections:
        return
    section = sections["group_sources"]
    if not isinstance(section, dict):
        raise HTTPException(status_code=422, detail="group_sources must be a mapping")
    unknown_sources = sorted(set(section) - set(_GROUP_SOURCES_KEYS))
    if unknown_sources:
        raise HTTPException(status_code=422, detail=f"group_sources: unknown source {unknown_sources[0]!r}")
    for source, allowed in _GROUP_SOURCES_KEYS.items():
        if source not in section:
            continue
        values = section[source]
        if not isinstance(values, dict):
            raise HTTPException(status_code=422, detail=f"group_sources.{source} must be a mapping")
        unknown = sorted(set(values) - allowed)
        if unknown:
            raise HTTPException(
                status_code=422,
                detail=f"group_sources.{source}: unknown key {unknown[0]!r}; {_GROUP_SOURCES_SECRET_HINT[source]}",
            )
        expected = _group_source_expected(source)
        for key in sorted(values):
            if not _group_source_value_matches(source, key, values[key], expected[key]):
                raise HTTPException(
                    status_code=422,
                    detail=f"group_sources.{source}.{key}: change the group source in the Group sources panel "
                    f"or with `agnes admin group-source {source} set`, `agnes admin group-source {source} enable` "
                    f"or `agnes admin group-source {source} disable`, which test the connection before turning "
                    "the source on and remove its memberships when it is turned off",
                )


def _apply_jira_in_force(sections: dict[str, Any]) -> None:
    jira = sections.get("jira")
    if not isinstance(jira, dict):
        return
    for key in _JIRA_SETTING_KEYS:
        if key in jira and not str(jira[key] or "").strip():
            jira[key] = jira_config.setting(key)


def _resolve_jira_defaults(fields: dict[str, Any]) -> None:
    jira = fields["jira"]
    for key in _JIRA_SETTING_KEYS:
        jira[key]["default"] = jira_config.setting(key)


def _resolve_support_defaults(fields: dict[str, Any]) -> None:
    """Render each ``support`` leaf's in-force value as its default.

    ``collectSection`` posts every rendered leaf, so the registry literal
    would overwrite a static-only value on the next save of any sibling: a
    blank ``intake_url`` would switch the mirror off, and a 900 would replace
    the operator's retry cadence. Each value is read with the parser the
    runtime uses, and one the runtime cannot use renders blank, so posting it
    back never fails the save validator.
    """
    from app.instance_config import get_value

    support = fields["support"]
    url = str(get_value("support", "intake_url", default="") or "").strip()
    support["intake_url"]["default"] = url if support_config.intake_url_is_usable(url) else ""
    cutover = str(get_value("support", "cutover_at", default="") or "").strip()
    try:
        support_config.parse_cutover(cutover)
    except ValueError:
        cutover = ""
    support["cutover_at"]["default"] = cutover
    support["retry_interval"]["default"] = support_config.retry_interval_seconds()


def _apply_support_env_overrides(sections: dict[str, Any]) -> None:
    """Show the value an ``AGNES_SUPPORT_*`` variable pins, not the
    ``instance.yaml`` value under it, for GET /server-config.

    The panel's locked branch renders the SECTION value, so without this a
    pinned intake URL would render the stale file value under a "locked"
    badge: the admin told the instance mirrors to a host it does not use.
    None of the three is a secret.
    """
    support = sections.get("support")
    if not isinstance(support, dict):
        return
    for key, env_var in _SUPPORT_ENV_LOCKS.items():
        pinned = support_config.env_override(env_var)
        if key == "intake_url" and support_config.pinned_intake_url():
            pinned = support_config.pinned_intake_url()
        if pinned is not None:
            support[key] = pinned


def _apply_artifacts_env_overrides(sections: dict[str, Any]) -> None:
    from app.instance_config import artifacts_external_access_pin

    artifacts = sections.get("artifacts")
    pinned = artifacts_external_access_pin()
    if isinstance(artifacts, dict) and pinned is not None:
        artifacts["external_access"] = pinned


def _apply_artifacts_env_locks(fields: dict[str, Any]) -> None:
    from app.instance_config import ARTIFACTS_EXTERNAL_ACCESS_ENV, artifacts_external_access_pin

    artifacts = fields.get("artifacts")
    spec = artifacts.get("external_access") if isinstance(artifacts, dict) else None
    if not isinstance(spec, dict):
        return
    pinned = artifacts_external_access_pin()
    spec["env_var"] = ARTIFACTS_EXTERNAL_ACCESS_ENV
    spec["env_locked"] = pinned is not None
    if pinned is not None:
        spec["default"] = pinned


def _apply_support_env_locks(fields: dict[str, Any]) -> None:
    """Mark the ``support`` leaves an ``AGNES_SUPPORT_*`` variable pins, so the
    panel renders them read-only with the value actually in force.

    Same ``env_var``/``env_locked`` contract as
    :func:`_apply_extraction_env_locks`, computed per request to match what
    :func:`_validate_support_section` checks on write. The rendered
    ``default`` becomes the env value: none of the three is a secret, and
    showing the stale ``instance.yaml`` value under a read-only label would
    tell the admin the instance mirrors somewhere it does not.
    """
    support = fields.get("support")
    if not isinstance(support, dict):
        return
    for key, env_var in _SUPPORT_ENV_LOCKS.items():
        spec = support.get(key)
        if not isinstance(spec, dict):
            continue
        if key == "intake_url" and support_config.pinned_intake_url():
            continue
        spec["env_var"] = env_var
        pinned = support_config.env_override(env_var)
        spec["env_locked"] = pinned is not None
        if pinned is not None:
            spec["default"] = pinned


def _validate_upload_section(sections: dict[str, dict[str, Any]]) -> None:
    upload = sections.get("upload")
    if not isinstance(upload, dict):
        return
    limit = upload.get("local_md_max_bytes")
    if limit is None:
        return
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        raise HTTPException(status_code=422, detail="upload.local_md_max_bytes must be a positive integer")


def _validate_chat_section(sections: dict[str, dict[str, Any]]) -> None:
    chat = sections.get("chat")
    if not isinstance(chat, dict):
        return
    message_cap = chat.get("max_message_chars")
    if "max_message_chars" in chat and (
        not isinstance(message_cap, int) or isinstance(message_cap, bool) or message_cap <= 0
    ):
        raise HTTPException(status_code=422, detail="chat.max_message_chars must be a positive integer")
    replay_ttl = chat.get("replay_stream_ttl_hours")
    if replay_ttl is not None and (not isinstance(replay_ttl, int) or isinstance(replay_ttl, bool) or replay_ttl <= 0):
        raise HTTPException(status_code=422, detail="chat.replay_stream_ttl_hours must be a positive integer (hours)")
    from app.instance_config import SLACK_RECHECK_MAX_SECONDS

    recheck = chat.get("slack_recheck_seconds")
    if recheck is not None and (
        not isinstance(recheck, int) or isinstance(recheck, bool) or not 0 < recheck <= SLACK_RECHECK_MAX_SECONDS
    ):
        raise HTTPException(
            status_code=422,
            detail=f"chat.slack_recheck_seconds must be an integer from 1 to {SLACK_RECHECK_MAX_SECONDS}",
        )
    cap = chat.get("concurrency_per_user")
    if cap is None:
        return
    if not isinstance(cap, int) or isinstance(cap, bool):
        raise HTTPException(
            status_code=422,
            detail="chat.concurrency_per_user must be an integer",
        )
    if cap < _CHAT_CONCURRENCY_MIN:
        raise HTTPException(
            status_code=422,
            detail=(
                f"chat.concurrency_per_user must be at least {_CHAT_CONCURRENCY_MIN} (got {cap}) — "
                "set chat.enabled to false to turn chat off instead"
            ),
        )


# --- extraction.* admin-editable config ------------------------------------
#
# The connector's on/off state lives on the `sharepoint` switch; the external
# producer's keys were removed with external mode. No extraction leaf carries
# a deploy-time env lock any more — the tuple below stays as the (empty)
# mechanism so a future locked leaf slots back in.
# `_path` is relative to the `extraction` section's OWN patch dict (i.e.
# excludes the leading "extraction" segment), matching how
# `_validate_extraction_section` and `_known_fields_resolved` both walk it.
#
# There is no `enabled` leaf here anymore: the whole SharePoint connector
# (extraction included) is gated by the single `sharepoint` switch
# (`app/switches.py`, section `sharepoint`, not `extraction`) — see
# `docs/superpowers/specs/` for the flag-consolidation note. `extraction`
# itself carries no switch of its own; it stays a `_STATIC_EDITABLE_SECTIONS`
# entry purely for its remaining schedule/timeout_s/crawler/anonymization config.
#: Leaves of the `extraction` section whose EFFECTIVE value is decided by an
#: environment variable rather than by `instance.yaml` + this endpoint's
#: writable overlay. A save that touches one is refused (409
#: `field_locked_by_deployment`) instead of being stored and then silently
#: ignored at runtime — see `_validate_extraction_section` below.
#:
#: `extraction.facts.cache_user_turn` resolves through
#: `app.instance_config.feature_enabled`, whose order is env > overlay >
#: default, so a deployment setting AGNES_EXTRACTION_FACTS_CACHE_USER_TURN
#: wins over anything saved here. It is the first entry because it is the
#: first knob to be BOTH env-readable and editable here; its siblings are
#: one or the other.
_EXTRACTION_ENV_LOCKS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("facts", "cache_user_turn"), "AGNES_EXTRACTION_FACTS_CACHE_USER_TURN"),
)

_EXTRACTION_TIMEOUT_MIN = 60
_EXTRACTION_TIMEOUT_MAX = 86400  # 24h
# `extraction.stall_after_s` — how stale a `running` run's checkpoint may
# get before `app/api/admin_extraction.py`'s `_derived_outcome` reports
# `stalled` instead of `running`. Same range as `timeout_s` above (a stall
# threshold shorter than a minute would flag a run that is merely between
# checkpoints; longer than 24h defeats the point of the signal).
_EXTRACTION_STALL_AFTER_MIN = 60
_EXTRACTION_STALL_AFTER_MAX = 86400  # 24h
_EXTRACTION_WEBHOOK_MIN_INTERVAL_MIN = 0
_EXTRACTION_WEBHOOK_MIN_INTERVAL_MAX = 86400
# `extraction.crawler.concurrency` bounds — the SAME clamp the crawler applies
# (`connectors.sharepoint.crawler._MAX_CONCURRENCY`), pinned by
# `tests/test_admin_server_config_extraction_section.py` rather than imported:
# this module must not carry an import-time dependency on the crawler stack.
_CRAWLER_CONCURRENCY_MIN = 1
# Same posture for the worker's extraction LANE slots and the facts stage's
# per-pass document concurrency — the cap each stage clamps to itself, pinned
# by tests rather than imported (no import-time dependency on the worker/
# connector stacks from this module).
# `_LANE_CONCURRENCY_MAX` MUST equal `app.worker.runtime._MAX_EXTRACTION_
# CONCURRENCY` (currently 24) — a live run posted `extraction.concurrency=12`
# through this endpoint (which accepted it, the cap here was 64), and the
# worker runtime silently re-clamped it back down to the then-8 on its own,
# logging a warning nobody saw until after the fact. Pinned equal by
# `tests/test_admin_server_config_extraction_section.py::
# test_caps_match_the_stages_own_clamps` rather than imported here.
_LANE_CONCURRENCY_MAX = 24
_FACTS_CONCURRENCY_MAX = 64
_CRAWLER_CONCURRENCY_MAX = 64
# `extraction.crawler.convert_child_memory_limit_mb` — the RLIMIT_AS
# HEADROOM a conversion child gets above this worker's own memory
# footprint at fork time (`connectors.sharepoint.crawler
# ._DEFAULT_CONVERT_CHILD_MEMORY_LIMIT_MB`/`_install_memory_limit`), 0 =
# off. 65536 (64 GiB) is a sanity ceiling, not a tuned number — an
# operator sizing for more should raise the container's own memory limit
# well before approaching it. Min is 0 (not 1): unlike the concurrency
# knobs above, 0 is a legitimate, meaningful value here.
_CONVERT_CHILD_MEMORY_LIMIT_MIN_MB = 0
_CONVERT_CHILD_MEMORY_LIMIT_MAX_MB = 65536
# `extraction.crawler.convert_child_max_rss_mb` — the ABSOLUTE per-child RSS
# ceiling the PARENT itself polls for (`connectors.sharepoint.crawler
# ._DEFAULT_CONVERT_CHILD_MAX_RSS_MB`/`_ConvertProcessPool._await_reply`),
# 0 = off. A SEPARATE knob from `convert_child_memory_limit_mb` above (which
# is HEADROOM above the worker's own VmSize at fork time, not an absolute
# number) — see that knob's own live-deployment follow-up finding for why
# an absolute, parent-polled ceiling was still needed on top of it. Same
# sanity ceiling and same "0 is legitimate" reasoning as its sibling.
_CONVERT_CHILD_MAX_RSS_MIN_MB = 0
_CONVERT_CHILD_MAX_RSS_MAX_MB = 65536
# `extraction.crawler.convert_spares_per_slot` — how many pre-forked standby
# conversion children `_ConvertProcessPool` keeps ready per slot
# (`connectors.sharepoint.crawler._DEFAULT_CONVERT_SPARES_PER_SLOT`). 0 = no
# spares (the pre-spares behaviour). 8 is a cost ceiling (one idle process
# per spare per slot), not a tuned number.
_CONVERT_SPARES_PER_SLOT_MIN = 0
_CONVERT_SPARES_PER_SLOT_MAX = 8


def _leaf_touched(patch: Any, path: tuple[str, ...]) -> bool:
    """True if `path` (relative to `patch`) names a leaf this SAME patch sets.

    Same walk as `_switch_touched_by_patch` above, generalized to an
    arbitrary path instead of a `Switch`'s `config_keys` — used for the
    `extraction` leaves above, which are plain `_KNOWN_FIELDS` entries, not
    registry switches.
    """
    node: Any = patch
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return False
        node = node[key]
    return True


def _validate_vertex_region_model_matrix(region: str, model_in_patch: Any) -> None:
    """Refuse a ``vertex_region`` this save would pair with a model that has
    NO documented Claude-on-Vertex quota bucket for it (live finding (b),
    TCRD-296 synthesis F.25) — a project running Sonnet outside ``global``
    answers 429 on every call, even a 5-token one, because it has no
    regional bucket at all; a saturated Haiku region-bucket at peak is the
    OTHER shape (a real, if temporary, capacity limit — not this guard's
    job to refuse). Better a ``422`` naming the mismatch here than an
    operator discovering it one paused pass at a time.

    ``model_in_patch`` is the SAME save's own ``extraction.facts.model``
    leaf when set (resolved through the same tier table a pass itself
    would use); otherwise this instance's CURRENTLY configured model
    (:func:`connectors.sharepoint.facts_extraction._model`) — the model
    ``vertex_region`` would actually be paired with if this save touches
    only the region.
    """
    from connectors.sharepoint.facts_extraction import VERTEX_REGION_MODEL_MATRIX, vertex_region_supports_model

    if isinstance(model_in_patch, str) and model_in_patch.strip():
        from connectors.llm.factory import resolve_model_tier

        try:
            model = resolve_model_tier(model_in_patch.strip())
        except ValueError:
            return  # an invalid model tier is a different validator's job
    else:
        from connectors.sharepoint.facts_extraction import _model

        model = _model()

    if vertex_region_supports_model(region, model):
        return
    matrix_hint = "; ".join(f"{tier}: {', '.join(regions)}" for tier, regions in VERTEX_REGION_MODEL_MATRIX.items())
    raise HTTPException(
        status_code=422,
        detail=(
            f"extraction.facts.vertex_region={region!r} has no documented Claude-on-Vertex quota bucket for "
            f"model {model!r} — every call would answer 429. Supported region×model matrix: {matrix_hint}."
        ),
    )


def _validate_extraction_section(sections: dict[str, dict[str, Any]]) -> None:
    """Field-level constraints + the env-lock refusal for `extraction.*`.

    Two independent checks, both BEFORE the deep-merge, mirroring
    `_validate_materialize_section`'s shape:

      1. Env-lock honesty — refuse (409 `field_locked_by_deployment`) a
         patch that touches a leaf a deploy-time env var currently pins
         ahead of `instance.yaml` (see `_EXTRACTION_ENV_LOCKS` above).
      2. Ordinary field-level shape/range constraints the Pydantic envelope
         can't enforce on nested leaves.
    """
    patch = sections.get("extraction")
    if not isinstance(patch, dict):
        return

    for path, env_var in _EXTRACTION_ENV_LOCKS:
        if _leaf_touched(patch, path) and os.environ.get(env_var) is not None:
            field = ".".join(path)
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "field_locked_by_deployment",
                    "section": "extraction",
                    "field": field,
                    "env_var": env_var,
                    "message": (
                        f"extraction.{field} is set by deployment (Terraform) via {env_var} "
                        "and cannot be changed here — remove the env var on the deployment "
                        "side first."
                    ),
                },
            )

    schedule = patch.get("schedule")
    if schedule is not None:
        if not isinstance(schedule, str):
            raise HTTPException(status_code=422, detail="extraction.schedule must be a string")
        if schedule != "" and not is_valid_schedule(schedule):
            raise HTTPException(
                status_code=422,
                detail=(
                    "extraction.schedule must be 'every Nm' / 'every Nh' / "
                    "'daily HH:MM[,HH:MM,...]' / 'cron <min hour dom month dow>' "
                    f"(e.g. 'cron 0 5 7 * *'), got {schedule!r}"
                ),
            )

    timeout_s = patch.get("timeout_s")
    if timeout_s is not None:
        if not isinstance(timeout_s, int) or isinstance(timeout_s, bool):
            raise HTTPException(status_code=422, detail="extraction.timeout_s must be an integer")
        if timeout_s < _EXTRACTION_TIMEOUT_MIN or timeout_s > _EXTRACTION_TIMEOUT_MAX:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"extraction.timeout_s must be between {_EXTRACTION_TIMEOUT_MIN} and "
                    f"{_EXTRACTION_TIMEOUT_MAX} (got {timeout_s})"
                ),
            )

    stall_after_s = patch.get("stall_after_s")
    if stall_after_s is not None:
        if not isinstance(stall_after_s, int) or isinstance(stall_after_s, bool):
            raise HTTPException(status_code=422, detail="extraction.stall_after_s must be an integer")
        if stall_after_s < _EXTRACTION_STALL_AFTER_MIN or stall_after_s > _EXTRACTION_STALL_AFTER_MAX:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"extraction.stall_after_s must be between {_EXTRACTION_STALL_AFTER_MIN} and "
                    f"{_EXTRACTION_STALL_AFTER_MAX} (got {stall_after_s})"
                ),
            )

    overdue_hours = patch.get("crawl_overdue_alert_hours")
    if overdue_hours is not None:
        if not isinstance(overdue_hours, int) or isinstance(overdue_hours, bool):
            raise HTTPException(status_code=422, detail="extraction.crawl_overdue_alert_hours must be an integer")
        if not (OVERDUE_HOURS_MIN <= overdue_hours <= OVERDUE_HOURS_MAX):
            raise HTTPException(
                status_code=422,
                detail=(
                    f"extraction.crawl_overdue_alert_hours must be between {OVERDUE_HOURS_MIN} and "
                    f"{OVERDUE_HOURS_MAX} (got {overdue_hours})"
                ),
            )

    webhook_min_interval_s = patch.get("webhook_min_interval_s")
    if webhook_min_interval_s is not None:
        if not isinstance(webhook_min_interval_s, int) or isinstance(webhook_min_interval_s, bool):
            raise HTTPException(status_code=422, detail="extraction.webhook_min_interval_s must be an integer")
        if not (_EXTRACTION_WEBHOOK_MIN_INTERVAL_MIN <= webhook_min_interval_s <= _EXTRACTION_WEBHOOK_MIN_INTERVAL_MAX):
            raise HTTPException(
                status_code=422,
                detail=(
                    f"extraction.webhook_min_interval_s must be between {_EXTRACTION_WEBHOOK_MIN_INTERVAL_MIN} and "
                    f"{_EXTRACTION_WEBHOOK_MIN_INTERVAL_MAX} (got {webhook_min_interval_s})"
                ),
            )

    lane = patch.get("concurrency")
    if lane is not None:
        if not isinstance(lane, int) or isinstance(lane, bool):
            raise HTTPException(status_code=422, detail="extraction.concurrency must be an integer")
        if lane < 1 or lane > _LANE_CONCURRENCY_MAX:
            raise HTTPException(
                status_code=422,
                detail=f"extraction.concurrency must be between 1 and {_LANE_CONCURRENCY_MAX} (got {lane})",
            )

    facts = patch.get("facts")
    if facts is not None:
        if not isinstance(facts, dict):
            raise HTTPException(status_code=422, detail="extraction.facts must be a mapping")
        for key, lo, hi in (
            ("concurrency", 1, _FACTS_CONCURRENCY_MAX),
            ("stream_every", 0, 1_000_000),
            ("run_timeout_s", _EXTRACTION_TIMEOUT_MIN, _EXTRACTION_TIMEOUT_MAX),
            # TCRD-296 gap #67 — the ceiling on how many partitions a facts
            # fan-out (connectors.sharepoint.facts_extraction
            # .enqueue_facts_extraction_passes) ever enqueues at once; same
            # clamp as `concurrency` above.
            ("concurrency_passes", 1, _FACTS_CONCURRENCY_MAX),
        ):
            value = facts.get(key)
            if value is None:
                continue
            if not isinstance(value, int) or isinstance(value, bool):
                raise HTTPException(status_code=422, detail=f"extraction.facts.{key} must be an integer")
            if value < lo or value > hi:
                raise HTTPException(
                    status_code=422, detail=f"extraction.facts.{key} must be between {lo} and {hi} (got {value})"
                )
        for key, allowed in (
            ("transport", ("sync", "batch")),
            ("retry_mode", ("off", "on_gate_fail", "always")),
            ("provider", ("inherit", "anthropic", "vertex")),
        ):
            value = facts.get(key)
            if value is not None and value not in allowed:
                raise HTTPException(
                    status_code=422,
                    detail=f"extraction.facts.{key} must be one of {list(allowed)} (got {value!r})",
                )
        cache_user_turn = facts.get("cache_user_turn")
        if cache_user_turn is not None and not isinstance(cache_user_turn, bool):
            raise HTTPException(status_code=422, detail="extraction.facts.cache_user_turn must be a boolean")
        vertex_region = facts.get("vertex_region")
        if vertex_region is not None:
            if not isinstance(vertex_region, str):
                raise HTTPException(status_code=422, detail="extraction.facts.vertex_region must be a string")
            if vertex_region.strip():
                from connectors.sharepoint.facts_extraction import _region_looks_valid

                region_norm = vertex_region.strip().lower()
                if not _region_looks_valid(region_norm):
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            "extraction.facts.vertex_region must be lowercase letters, digits and dash "
                            f"('global' allowed), or empty (got {vertex_region!r})"
                        ),
                    )
                _validate_vertex_region_model_matrix(region_norm, facts.get("model"))

    crawler = patch.get("crawler")
    if crawler is not None:
        if not isinstance(crawler, dict):
            raise HTTPException(status_code=422, detail="extraction.crawler must be a mapping")
        concurrency = crawler.get("concurrency")
        if concurrency is not None:
            if not isinstance(concurrency, int) or isinstance(concurrency, bool):
                raise HTTPException(status_code=422, detail="extraction.crawler.concurrency must be an integer")
            if concurrency < _CRAWLER_CONCURRENCY_MIN or concurrency > _CRAWLER_CONCURRENCY_MAX:
                # The crawler would clamp this silently; refuse it here,
                # where the admin can see why the run is not what they set.
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"extraction.crawler.concurrency must be between {_CRAWLER_CONCURRENCY_MIN} and "
                        f"{_CRAWLER_CONCURRENCY_MAX} (got {concurrency})"
                    ),
                )
        mem_limit_mb = crawler.get("convert_child_memory_limit_mb")
        if mem_limit_mb is not None:
            if not isinstance(mem_limit_mb, int) or isinstance(mem_limit_mb, bool):
                raise HTTPException(
                    status_code=422, detail="extraction.crawler.convert_child_memory_limit_mb must be an integer"
                )
            if mem_limit_mb < _CONVERT_CHILD_MEMORY_LIMIT_MIN_MB or mem_limit_mb > _CONVERT_CHILD_MEMORY_LIMIT_MAX_MB:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "extraction.crawler.convert_child_memory_limit_mb must be between "
                        f"{_CONVERT_CHILD_MEMORY_LIMIT_MIN_MB} and {_CONVERT_CHILD_MEMORY_LIMIT_MAX_MB} "
                        f"(got {mem_limit_mb}); 0 disables the cap"
                    ),
                )
        max_rss_mb = crawler.get("convert_child_max_rss_mb")
        if max_rss_mb is not None:
            if not isinstance(max_rss_mb, int) or isinstance(max_rss_mb, bool):
                raise HTTPException(
                    status_code=422, detail="extraction.crawler.convert_child_max_rss_mb must be an integer"
                )
            if max_rss_mb < _CONVERT_CHILD_MAX_RSS_MIN_MB or max_rss_mb > _CONVERT_CHILD_MAX_RSS_MAX_MB:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "extraction.crawler.convert_child_max_rss_mb must be between "
                        f"{_CONVERT_CHILD_MAX_RSS_MIN_MB} and {_CONVERT_CHILD_MAX_RSS_MAX_MB} "
                        f"(got {max_rss_mb}); 0 disables the watchdog"
                    ),
                )
        spares_per_slot = crawler.get("convert_spares_per_slot")
        if spares_per_slot is not None:
            if not isinstance(spares_per_slot, int) or isinstance(spares_per_slot, bool):
                raise HTTPException(
                    status_code=422, detail="extraction.crawler.convert_spares_per_slot must be an integer"
                )
            if spares_per_slot < _CONVERT_SPARES_PER_SLOT_MIN or spares_per_slot > _CONVERT_SPARES_PER_SLOT_MAX:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "extraction.crawler.convert_spares_per_slot must be between "
                        f"{_CONVERT_SPARES_PER_SLOT_MIN} and {_CONVERT_SPARES_PER_SLOT_MAX} "
                        f"(got {spares_per_slot}); 0 disables spares"
                    ),
                )


def _apply_extraction_env_overrides(sections: dict[str, Any]) -> None:
    """Show the ACTUALLY-resolved value for a leaf a deploy-time env var
    pins (env-lock honesty) rather than whatever `instance.yaml` happens to
    hold underneath it.

    Currently a no-op body: `_EXTRACTION_ENV_LOCKS` above is empty, since
    the external-producer leaves it used to cover were removed along with
    external-producer mode (the connector's `enabled` state lives on the
    separate `sharepoint` switch — see `app.switches.switch_value`). Kept
    as the mechanism a future locked `extraction.*` leaf slots back into.
    """
    extraction = sections.setdefault("extraction", {})
    if not isinstance(extraction, dict):
        return


def _apply_endpoint_env_locks(fields: dict[str, Any]) -> None:
    """Mark every credential endpoint the deployment pins so the panel renders
    it read-only with "set by deployment (Terraform)" (#2515).

    Cross-section sibling of :func:`_apply_extraction_env_locks` — the same
    ``env_var``/``env_locked`` contract the panel already understands, walked
    from the registry root because these leaves live in ``auth`` and
    ``data_source``. Also rewrites the leaf's rendered ``default`` to the
    pinned value: ``collectSection`` posts every rendered leaf, and showing
    the stale ``instance.yaml`` value under a read-only label would tell the
    admin the instance talks to a host it does not.

    Computed per REQUEST rather than baked into the registry, because
    ``env_locked`` reflects whether the pin is in force right now — exactly
    what :func:`_validate_endpoint_locks_in_patch` checks on write.
    """
    from src.orchestrator_security import get_config_endpoint_locks

    for path, value in get_config_endpoint_locks().items():
        node: Any = fields.get(path[0])
        for key in path[1:-1]:
            if not isinstance(node, dict):
                node = None
                break
            node = (node.get(key) or {}).get("fields")
        if not isinstance(node, dict):
            continue
        spec = node.get(path[-1])
        if not isinstance(spec, dict):
            continue
        spec["env_var"] = "AGNES_CONFIG_ENDPOINT_LOCKS"
        spec["env_locked"] = True
        spec["default"] = value


def _apply_extraction_env_locks(fields: dict[str, Any]) -> None:
    """Patch `_KNOWN_FIELDS['extraction']`'s leaf specs (already deep-copied
    by `_known_fields_resolved`) with `env_var`/`env_locked` so the panel
    knows to render a pinned field read-only with "set by deployment
    (Terraform)" instead of a normal editable input. `env_locked` is
    computed per REQUEST (not a static registry fact) — it reflects whether
    the env var is present RIGHT NOW, exactly what `_validate_extraction_
    section` checks on write.
    """
    extraction = fields.get("extraction")
    if not isinstance(extraction, dict):
        return
    for path, env_var in _EXTRACTION_ENV_LOCKS:
        node = extraction
        for key in path[:-1]:
            node = (node.get(key) or {}).get("fields") or {}
        spec = node.get(path[-1])
        if not isinstance(spec, dict):
            continue
        spec["env_var"] = env_var
        spec["env_locked"] = os.environ.get(env_var) is not None


# --- Server-config (instance.yaml) editor -----------------------------------
#
# The /admin/server-config UI POSTs a partial dict here keyed by section
# (instance, data_source, email, telegram, theme, server, auth) with
# the field values to merge into instance.yaml. Each save:
#   1. Loads the current instance.yaml (writable overlay first, then static).
#   2. Deep-merges the patch on top.
#   3. Writes to DATA_DIR/state/instance.yaml (the writable overlay).
#   4. Writes one audit_log entry tagged `instance_config.update` containing
#      a sanitized diff (secret-looking keys are masked).
# Most sections hot-reload on their own (`reset_cache()` below drops the
# in-process instance.yaml cache, and most consumers read it fresh per
# call) — the response's `restart_required`/`sections_effect` say honestly
# which of the sections just saved still need a restart. See
# `_SECTION_BASELINE_EFFECT` / `_effect_for_section` below.

# Sections an admin can mutate.
#
# Two halves. `_STATIC_EDITABLE_SECTIONS` are the sections that carry ordinary
# configuration — hosts, credentials, limits — and own no switch. The rest is
# DERIVED from the switch registry, so adding an editable switch cannot leave
# its section unwritable; that omission shipped twice before this was
# mechanical (`mcp`, then `chat`).
#
# A typo'd section in the request body is still rejected loudly rather than
# being merged into the YAML root.
_STATIC_EDITABLE_SECTIONS: tuple[str, ...] = (
    "instance",
    "session_telemetry",
    "data_source",
    "email",
    "telegram",
    "theme",
    "server",
    "auth",
    "ai",
    "materialize",
    "memory",
    "marketplace",
    "connectors",
    # `extraction` carries no switch of its own since the SharePoint feature
    # flags consolidated onto the single `sharepoint` switch (2026-09-01) —
    # the connector's on/off state moved to `sharepoint.enabled`. This
    # section still holds genuinely editable config with nothing else to
    # derive it from: `producer.command`/`.module`/`.env_passthrough`,
    # `schedule` and `timeout_s` (see `_KNOWN_FIELDS['extraction']`).
    "extraction",
    # `support` carries the outbound issue-report mirror's non-secret
    # settings (`intake_url`, `cutover_at`, `retry_interval`). Its two shared
    # secrets are never written here: `_validate_support_section` refuses
    # them and they live in the vault (`/api/admin/support-secrets`).
    "support",
    "issue_triage",
    "jira",
    "group_sources",
    # `retention` carries the opt-in retention-sweep windows
    # (`retention.<trail>_days`, `src/audit_retention.py`). Only
    # `web_journeys_days` is declared in `_KNOWN_FIELDS` (so the panel
    # renders that one field); the sweep's other trails stay
    # instance.yaml/env-only, unrendered here, same as before this section
    # existed — declaring one field does not require declaring its siblings.
    "retention",
    "certified_queries",
    # `artifacts` is editable for `code_review.model` and `status_bars.*` —
    # see `_PARTIALLY_EDITABLE_LOCKED_SECTIONS` below for why its locked
    # switch stays locked.
    "artifacts",
    "wallet",
    "voice",
    "push",
    # Only `otlp.endpoint` (`_PARTIAL_SECTION_LEAVES`); `_validate_observability_section`
    # refuses the rest, `content_export` included.
    "observability",
    "data_apps",
    "query",
    "upload",
    "agent_runtime",
    "workflows",
    "knowledge",
    "agents",
    "agent_review",
    "personal_agent",
    "agent_conversations",
    "autonomous_agent",
    "chat_channels",
    "standing_instructions",
)

#: Sections that are editable here although their registry switch is locked
#: (`Switch.editable=False` with a `lock_reason`). Allowed only when the
#: locked switch cannot be written through the section: its key is NOT
#: declared in `_KNOWN_FIELDS[section]` (so the section form never renders it
#: — it stays in the feature-flags table with its lock) AND the section's
#: validator refuses it on save. `tests/test_admin_configure_api.py` holds
#: every entry to both conditions.
_PARTIALLY_EDITABLE_LOCKED_SECTIONS: dict[str, str] = {
    "data_apps": (
        "only data_apps.object_store.* (where hosted apps store their files), "
        "data_apps.files_max_* (per-app file caps), data_apps.deployments_keep (deployment history length), "
        "data_apps.host_memory_reserve_bytes (shared container admission reserve) "
        "and data_apps.deploy_wait_seconds; the data_apps and data_apps.allow_same_origin "
        "switches stay locked and _validate_data_apps_section refuses everything else"
    ),
    "artifacts": (
        "only artifacts.code_review.model (the security check's model), "
        "artifacts.status_bars.* (the reader-host status bars), "
        "artifacts.expiry_reminders.* (the expiry-reminder default and enforcement) and "
        "artifacts.usage_telemetry.* (workspace usage telemetry config; its auth "
        "headers are a separate vault secret) and artifacts.chat.enabled (the "
        "Ask Agnes instance switch) and artifacts.chat.selection_images (chart pictures "
        "per selection) and artifacts.download_mode (redirect or stream) and "
        "artifacts.object_store.endpoint_url/region (how the artifact "
        "store is reached; its key pair is a separate vault secret) and "
        "artifacts.limits.form_response_max_bytes (form answer size cap), the three "
        "artifacts.limits.max_filtered_* caps on reader-filtered runs, "
        "artifacts.limits.viewer_results_per_query, artifacts.limits.max_rows_per_query "
        "and artifacts.limits.max_result_bytes (live-data query caps) and "
        "artifacts.limits.max_working_copies_per_user and artifacts.limits.max_working_copy_bytes "
        "(web editor working-copy caps) and "
        "artifacts.reports.* (the recommended report design and content system); the artifacts switch "
        "stays locked, artifacts.limits.viewer_query_concurrency_* (parallel reader-refresh queries) are "
        "editable too, and _validate_artifacts_section refuses everything else"
    ),
    "agents": (
        "only agents.run_start_deadline_seconds, agents.agent_run_cancel_lock_timeout_ms and "
        "agents.agent_run_cancel_teardown_deadline_seconds; the agents.inbound_triggers switch stays locked "
        "and _validate_agents_section refuses everything else"
    ),
}

_SECTIONS_REFUSING_LOCKED_SWITCHES: tuple[str, ...] = ("agents",)

#: The leaves of each partially editable section that this editor shows and
#: exports. Everything else in the section stays on disk (a save deep-merges)
#: but is never sent to the form or into an export: the form posts back every
#: key it renders, and an export must be valid `apply` input, so either would
#: otherwise carry a key the section's validator refuses.
_PARTIAL_SECTION_LEAVES: dict[str, tuple[tuple[str, ...], ...]] = {
    "data_apps": (
        ("object_store", "backend"),
        ("object_store", "bucket"),
        ("object_store", "prefix"),
        ("object_store", "endpoint_url"),
        ("object_store", "region"),
        ("object_store", "root"),
        ("files_max_file_bytes",),
        ("files_max_files_per_app",),
        ("files_max_total_bytes_per_app",),
        ("deployments_keep",),
        ("deploy_wait_seconds",),
        ("query_cache_seconds",),
        ("host_memory_reserve_bytes",),
    ),
    "artifacts": (
        ("code_review", "model"),
        ("status_bars", "expiry_warning_days"),
        ("status_bars", "draft"),
        ("expiry_reminders", "default_days"),
        ("expiry_reminders", "enforce"),
        ("usage_telemetry", "enabled"),
        ("usage_telemetry", "endpoint"),
        ("usage_telemetry", "scope"),
        ("usage_telemetry", "include_identity"),
        ("usage_telemetry", "events"),
        ("chat", "enabled"),
        ("chat", "selection_images"),
        ("download_mode",),
        ("external_access",),
        ("object_store", "endpoint_url"),
        ("object_store", "region"),
        ("limits", "viewer_query_concurrency_per_reader"),
        ("limits", "viewer_query_concurrency_total"),
        ("limits", "form_response_max_bytes"),
        ("limits", "max_refreshes_per_day"),
        ("limits", "max_filtered_runs_per_hour"),
        ("limits", "max_filtered_runs_per_identity_per_hour"),
        ("limits", "max_filtered_cache_bytes_per_artifact"),
        ("limits", "viewer_results_per_query"),
        ("limits", "max_rows_per_query"),
        ("limits", "max_result_bytes"),
        ("limits", "max_working_copies_per_user"),
        ("limits", "max_working_copy_bytes"),
        ("editor_assistant", "model"),
        ("editor_assistant", "daily_limit_usd"),
        ("reports", "recommended_design_system"),
        ("reports", "recommended_content_system"),
        ("follows", "max_per_user"),
        ("follows", "open_expiry_days"),
        ("follows", "backfill_days"),
        ("follows", "events_retention_days"),
        ("follows", "feed_scan_limit"),
    ),
    "observability": (("otlp", "endpoint"),),
    "agents": (
        ("run_start_deadline_seconds",),
        ("agent_run_cancel_lock_timeout_ms",),
        ("agent_run_cancel_teardown_deadline_seconds",),
    ),
}


def _project_partial_section(section: str, value: Any) -> Any:
    """``value`` reduced to the section's editable leaves when it is a
    partially editable section; any other section passes through unchanged.
    """
    leaves = _PARTIAL_SECTION_LEAVES.get(section)
    if leaves is None or not isinstance(value, dict):
        return value
    out: dict[str, Any] = {}
    for path in leaves:
        node: Any = value
        for key in path:
            node = node.get(key) if isinstance(node, dict) else None
            if node is None:
                break
        if node is None:
            continue
        target = out
        for key in path[:-1]:
            target = target.setdefault(key, {})
        target[path[-1]] = node
    return out


_EDITABLE_SECTIONS: tuple[str, ...] = tuple(
    sorted(set(_STATIC_EDITABLE_SECTIONS) | {s.config_keys[0] for s in SWITCHES if s.editable and s.config_keys})
)

# "Danger-zone" sections — flipping these can lock operators out (auth.*) or
# break OAuth callbacks (server.hostname/host). The UI shows a confirmation
# dialog before submitting them. The API accepts them; this list exists so
# the audit entry can flag the change as high-risk and the UI can surface
# the right warning copy.
_DANGER_SECTIONS: tuple[str, ...] = ("auth", "server")

# Field-level danger: a section that is mostly harmless branding/config but
# carries a few leaves that are raw markup BY DESIGN — trusted-operator HTML/JS
# rendered unescaped (`| safe`) into pages other people see:
#   logo_svg / logo_mark_svg  the brand slot (`_app_rail.html`, `login.html`,
#                             `chat.html`); logo_svg is on the pre-auth /login
#   support / overview        the /home welcome hero (`_home_hero_intro.html`);
#                             support is also on the /privacy page
#   custom_scripts            `base.html`'s head/body injection points
# All of them apply live, with no restart — the least-friction, widest-reach
# write surface in this whole editor. The rest of `instance` (name, subtitle,
# theme, favicon, ...) is plain text an admin edits routinely, so gating the
# WHOLE section the way auth/server are gated would put a confirmation dialog
# in front of a harmless rename. Keyed off the specific leaves instead, and
# enforced by VALUE CHANGE (see `_danger_fields_touched`), not mere presence
# in the patch — the editor always resends every leaf of the section it's
# saving, so a presence check alone would trip on every future save of an
# instance that has ever had a custom logo.
#
# A leaf that is NOT meant to be markup but reaches a page in a way autoescape
# cannot make safe is a bug in its SINK, not something to confirm:
# `instance.brand` (it was spliced into a hero subtitle) is escaped in the
# templates; `instance.privacy_policy_url` (an `href`), `theme.*` (a CSS
# declaration) and `instance.workspace_dir` (a pasted shell command) are held
# to what their resolvers will render — see `_validate_sink_values_in_patch`.
# `instance.custom_preamble` (text prepended to the install prompt) is
# deliberately outside this gate: it is not markup, and the welcome-template,
# prompts and workspace-prompt endpoints replace the whole prompt with no
# confirmation, so gating one leaf would leave the class open.
#
# The confirmation belongs to THIS endpoint (the server-config editor and
# `agnes admin config apply`); other admin endpoints that write rendered
# content, such as the welcome template and the prompt endpoints, are separate
# and are not gated by it.
#
# `tests/test_instance_leaf_escaping.py` renders every text leaf as a markup
# canary and fails when one that is not listed here comes out unescaped.
_DANGER_FIELDS: dict[str, tuple[str, ...]] = {
    "instance": ("logo_svg", "logo_mark_svg", "support", "overview", "custom_scripts"),
}


def _is_meaningfully_set(value: Any) -> bool:
    """False for "nothing here" — ``None``, ``""``, ``[]``, ``{}``.

    The editor resends every leaf of the section it's saving, including an
    unset field's rendered-blank default (an empty string for a text input,
    an empty array for a never-populated `custom_scripts` list) — so
    ``None -> ""`` is not a value change an operator introduced, it's the
    field being sent at all. Only a save that puts a real, non-empty payload
    in one of these leaves is the thing worth a confirmation click; clearing
    one back out removes risk rather than adding it, so that isn't flagged
    either.
    """
    return value not in (None, "", [], {})


def _danger_fields_touched(current: dict, sections: dict[str, dict[str, Any]]) -> list[str]:
    """Dotted ``section.field`` paths from ``_DANGER_FIELDS`` whose patch
    value is a real, non-empty payload that differs from what's currently
    stored.

    A field absent from the patch was never "touched" — its section wasn't
    necessarily even part of this save in a way that reaches this field. A
    field present but unchanged, or resent at its blank default (see
    ``_is_meaningfully_set``), is not "touched" either — only a save that
    actually introduces or changes a non-empty dangerous payload should
    cost the operator a confirmation click.
    """
    touched: list[str] = []
    for section, fields in _DANGER_FIELDS.items():
        patch = sections.get(section)
        if not isinstance(patch, dict):
            continue
        current_section = current.get(section)
        if not isinstance(current_section, dict):
            current_section = {}
        for field in fields:
            if field not in patch:
                continue
            new_value = patch[field]
            if not _is_meaningfully_set(new_value):
                continue
            if new_value != current_section.get(field):
                touched.append(f"{section}.{field}")
    return touched


# --- Honest restart_required ------------------------------------------------
#
# What POST /api/admin/server-config's response tells the operator about a
# save: whether SOMETHING they touched needs a restart before it applies.
# Historically this was a hardcoded `True` for every save, even though most
# sections are re-read per request (`reset_cache()` above drops the
# in-process instance.yaml cache on every save, so any consumer that calls
# `get_value`/`load_instance_config()` fresh sees the new value immediately).
_SECTION_BASELINE_EFFECT: dict[str, str] = {
    # --- live: every consumer found reads the section fresh per call/run;
    # no module-level or app.state object caches the pre-save value past
    # the `reset_cache()` every save triggers.
    "instance": "live",  # get_experience()/get_instance_brand()/get_instance_favicon()/get_home_route() are thin get_value() wrappers, called per render
    "theme": "live",  # get_theme_css_overrides() re-reads per render
    "session_telemetry": "live",
    "ai": "live",
    "materialize": "live",  # connectors/bigquery/extractor.py::_get_lock_ttl_seconds() re-reads get_value("materialize", "lock_ttl_seconds") on every lock acquire/sweep, not just at import
    "marketplace": "live",
    "connectors": "live",  # GET /api/connectors/params reads the overlay fresh per request (its own docstring: "editable at runtime")
    "studio": "live",  # matches its switch — no other known key under this section
    "guardrails": "live",  # matches its switch
    "library": "live",  # matches its switch
    "features": "live",  # matches its switch
    "mcp": "live",  # matches all five switches under it
    "access_policies": "live",  # matches its switch
    "wallet": "live",
    "voice": "live",
    "push": "live",
    "data_apps": "live",
    "agents": "live",
    "agent_review": "live",
    "personal_agent": "live",
    "agent_conversations": "live",
    "autonomous_agent": "live",
    "chat_channels": "live",
    "standing_instructions": "live",
    "graph": "live",  # both switches (enabled/visibility_mode) are read per-call — feature_enabled()/switch_value(), no cached object
    "sharepoint": "live",
    "acl_sync": "live",  # matches both switches under it (guarantee_mode/max_stale_hours)
    "extraction": "live",  # schedule/timeout_s (and the crawler/anonymization keys) are read per call; the on/off state lives on the `sharepoint` switch
    "artifacts": "live",  # its editable leaves, code_review.model (read per review job via review_config() -> artifacts_config() -> get_value()), status_bars.* (read per reader-host request in _status_tail), expiry_reminders.* (read per call via artifacts_config() in ArtifactsService.effective_reminder_days) and usage_telemetry.* (read per send in src/artifacts/usage_telemetry.py's _resolve_send_target()) and chat.enabled (read per call via app/instance_config.py's artifact_chat_enabled()), apply without a restart; _validate_artifacts_section refuses every restart-bound key (enabled/host/object_store)
    "observability": "live",  # its one editable leaf, otlp.endpoint, is read per span and per export batch (src/observability/otel.py::configured_endpoint -> get_value), and the exporter rebuilds itself when it changed
    "jira": "live",
    "group_sources": "live",
    "query": "live",
    "upload": "live",
    "agent_runtime": "live",
    "workflows": "live",
    "knowledge": "live",
    "certified_queries": "live",
    "retention": "live",  # every get_*_retention_days() reader (app/instance_config.py) is a thin get_value() wrapper called fresh by the daily retention-prune sweep and by POST /api/admin/run-retention-prune's on-demand path; no window is cached past a save
    "corporate_memory_v2": "live",
    "company_decisions": "live",
    "memory": "live",
    "semantic_layer": "live",
    # --- restart: something under the section is built once at boot and
    # never rebuilt from a later save.
    "session_analysis": "live",  # every reader resolves it per call (get_session_analysis_config() / get_session_analysis_clustering_config() over get_value: the admin pages, the worker kinds, the analyst processor, and the scheduler, which re-derives its job rows every minute, services/scheduler/__main__.py::reconcile_tick, #2855), so a save that flips `enabled` or changes `interval_minutes` registers or re-times its rows within a minute with no restart. An AGNES_SESSION_ANALYSIS_* or SCHEDULER_SESSION_* environment override still needs a restart, but locks the field read-only in the editor
    "chat": "restart",  # app.state.chat_config is built once in create_app() (matches both switches under it)
    "auth": "restart",  # OAuth provider client objects (app/auth/providers/*) are constructed once at startup and never rebuilt — a minority of this section's keys (the two Keboola switches) ARE read live, but most (client_id/client_secret/allowed_domain/...) are not
    "server": "restart",  # partial and conservative: get_public_url() is read fresh at most call sites, but app.state.public_url is snapshotted ONCE at startup for the Slack Socket-Mode dispatcher (app/main.py — it has no inbound request to derive a host from); no live per-request reader was found for server.host/server.hostname
    "email": "restart",  # conservative: the actual SMTP send path (app/auth/providers/email.py, password.py) reads SMTP_HOST/SMTP_USER/SMTP_PASSWORD straight from os.environ, never from get_value("email", ...) — a save here was not observed to change behavior at all, live or restart; "restart" is the non-overclaiming answer
    "telegram": "restart",  # services/telegram_bot/bot.py reads instance.yaml ONCE at module import, in a separate process — restarting the API alone does not refresh it
    "data_source": "restart",  # cross-process: THIS process reads it live (resolved per call; reset_cache() explicitly clears connectors.bigquery.access.get_bq_access's cache), but reset_cache() drops only the in-process overlay — under a role-split deployment (api/gateway/worker as separate processes, a documented mode) the scheduler and workers keep extracting against the pre-save coordinates until they are bounced, so a connection-settings save must not be reported as fully live; same reasoning as telegram above. NARROWED scope since D2.2/D2.3: this classification covers writes to THIS yaml overlay only — the Add-data wizard's Snowflake/Databricks panes (and every Keboola/BigQuery connection edit) now write the `source_connections` ROW instead (PUT/POST /api/admin/source-connections*), which every process reads live straight off the DB with no cache to bounce, so those saves carry no restart notice at all. A hand-edited `data_source.snowflake.*`/`data_source.databricks.*` yaml block is IGNORED (not merely stale) once a row of that type exists — connections_seed.py's own deprecation-warning pattern, not this restart flag — but still reachable (and still genuinely restart-classified) on an un-migrated instance with no row yet, or for a source this section still owns end-to-end (keboola's stack_url predates the registry too, though its own CRUD long since moved to source_connections as well).
    "issue_triage": "live",
    "support": "live",  # `intake_url` and `cutover_at` are read per send by the API and the worker (app/support_config.py::_setting -> get_value, no cache), and the scheduler re-derives its `support-sync` retry row and cadence (`support.retry_interval`) every minute (services/scheduler/__main__.py::reconcile_tick, #2855), so a save applies within a minute with no restart. An AGNES_SUPPORT_* environment override still needs a restart, but it locks the field read-only in the editor.
    "product_events": "live",
    "ops_export": "live",
    "knowledge_repository": "live",
}

_KEY_EFFECT: dict[tuple[str, ...], str] = {
    ("chat", "concurrency_per_user"): "live",
    ("chat", "max_message_chars"): "live",
    ("chat", "slack_recheck_seconds"): "live",
    ("chat", "companion_copy_stale_after_seconds"): "live",
    ("chat", "sidecar_max_parts"): "live",
    ("chat", "sidecar_continuation_streak_cap"): "live",
    ("chat", "sidecar_progress_ttl_hours"): "live",
    ("chat", "replay_stream_ttl_hours"): "live",
    ("auth", "sso", "group_sync_enabled"): "live",
    ("auth", "max_rescope_ancestors"): "live",
}

#: Rank used to pick the "strongest" effect among a section's baseline and
#: any switch actually touched by a given patch. Higher = more conservative;
#: `deploy` outranks `restart` outranks `live` so a save is never reported
#: as less disruptive than the truth.
_EFFECT_RANK: dict[str, int] = {"live": 0, "restart": 1, "deploy": 2}

#: Which of Agnes's own processes a `restart`-effect section needs bounced
#: before a save applies — the targets POST /api/admin/processes/restart
#: accepts (spec 2026-09-29). The save response lists them as
#: `restart_targets` so /admin/server-config can offer "Restart scheduler
#: now" instead of sending the admin to someone with VM access. A section
#: whose stale reader is not a process that feature can restart (`telegram`:
#: the bot container; `email`: nothing reads it, see above) maps to none and
#: gets no button. Covers every section that can report `restart` — by its
#: baseline or through a restart-effect switch (guarded by
#: tests/test_process_restart.py). Evidence per entry is the matching comment
#: in `_SECTION_BASELINE_EFFECT` above.
_SECTION_RESTART_TARGETS: dict[str, tuple[str, ...]] = {
    "chat": ("api", "gateway"),
    "auth": ("api",),
    "server": ("api", "gateway"),
    "data_source": ("scheduler", "worker"),
    "features": ("api",),
    "email": (),
    "telegram": (),
}


def _restart_targets(sections_effect: dict[str, str]) -> list[str]:
    targets = {
        target
        for section, effect in sections_effect.items()
        if effect == "restart"
        for target in _SECTION_RESTART_TARGETS.get(section, ())
    }
    return [t for t in ("scheduler", "worker", "api", "gateway") if t in targets]


def _switch_touched_by_patch(switch, patch: dict[str, Any]) -> bool:
    """True if `patch` (a single section's patch dict) sets the leaf this
    switch's `config_keys[1:]` path points at.

    Used to narrow "sections whose keys map to switches" down to the
    switches actually in THIS request, so an untouched switch's effect can't
    push (or fail to push) the verdict for a key the operator didn't save.
    """
    node: Any = patch
    for key in switch.config_keys[1:]:
        if not isinstance(node, dict) or key not in node:
            return False
        node = node[key]
    return True


def _strongest_effect(effects: list[str]) -> str:
    return max(effects, key=lambda e: _EFFECT_RANK.get(e, _EFFECT_RANK["restart"]))


def _patch_leaf_paths(node: Any, path: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    if isinstance(node, dict) and node:
        return [leaf for key, value in node.items() for leaf in _patch_leaf_paths(value, (*path, key))]
    return [path]


def _changed_leaf_paths(before: Any, after: Any, path: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    before_is_dict = isinstance(before, dict)
    after_is_dict = isinstance(after, dict)
    if before_is_dict and after_is_dict:
        return [
            leaf
            for key in sorted(set(before) | set(after))
            for leaf in _changed_leaf_paths(before.get(key), after.get(key), (*path, key))
        ]
    if before_is_dict and after is None:
        return _changed_leaf_paths(before, {}, path)
    if after_is_dict and before is None:
        return _changed_leaf_paths({}, after, path)
    return [] if before == after else [path]


def _section_changes(
    merged_before: Any, merged_after: Any, overlay_before: Any, overlay_after: Any
) -> list[tuple[str, ...]]:
    merged = _changed_leaf_paths(merged_before, merged_after)
    overlay = _changed_leaf_paths(overlay_before, overlay_after)
    return list(dict.fromkeys([*merged, *overlay]))


def _paths_overlap(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    shorter = min(len(a), len(b))
    return a[:shorter] == b[:shorter]


def _key_effect(section: str, leaf: tuple[str, ...]) -> str:
    full = (section, *leaf)
    within = [effect for key_path, effect in _KEY_EFFECT.items() if full[: len(key_path)] == key_path]
    if within:
        return _strongest_effect(within)
    above = [effect for key_path, effect in _KEY_EFFECT.items() if _paths_overlap(key_path, full)]
    return _strongest_effect([_SECTION_BASELINE_EFFECT.get(section, "restart"), *above])


def _effect_for_section(section: str, patch: dict[str, Any], changed: list[tuple[str, ...]] | None = None) -> str:
    leaves = _patch_leaf_paths(patch) if changed is None else changed
    if not leaves:
        return "live"
    effects = [_key_effect(section, leaf) for leaf in leaves]
    for switch in SWITCHES:
        if switch.editable and switch.config_keys and switch.config_keys[0] == section:
            switch_path = tuple(switch.config_keys[1:])
            if any(_paths_overlap(switch_path, leaf) for leaf in leaves):
                effects.append(switch.effect)
    return _strongest_effect(effects)


# Every editable section must have an explicit baseline OR full switch
# coverage explaining it — this assertion turns "I added a new editable
# section and forgot to classify it" into a loud import-time error instead
# of a silent fall-through to the conservative default above.
_UNCLASSIFIED_SECTIONS = sorted(section for section in _EDITABLE_SECTIONS if section not in _SECTION_BASELINE_EFFECT)
assert not _UNCLASSIFIED_SECTIONS, (
    f"section(s) {_UNCLASSIFIED_SECTIONS} have no entry in _SECTION_BASELINE_EFFECT — "
    "classify them (see the comment above) before making them admin-editable"
)


# Known-but-optional config fields per section. The /admin/server-config UI
# uses this registry alongside the YAML payload to render fields the operator
# might want to set even though they're not currently in instance.yaml.
#
# Schema per field:
#   {
#     "kind": "string" | "secret" | "bool" | "int" | "select" | "object" | "array",
#     "default": <type-appropriate default>  (optional)
#     "hint": "<one-line operator-facing help>"
#     "options": [...]              (only for kind="select")
#     "fields": {<name>: <fieldspec>}  (only for kind="object", nested fields)
#     "item_kind": "string" | ...   (only for kind="array", element type)
#     "required": bool             (defaults False; UI marks the label)
#   }
#
# Subagents 2-4 will populate the bodies. The registry enables the UI to
# render missing-but-known fields with placeholders + hints rather than
# forcing the operator to discover them via the JSON-patch textarea or
# hitting a runtime error first. The smoke fixture below
# (data_source.bigquery.billing_project) proves the renderer wiring works
# end-to-end.
def _flag_default(section: str, key: str, fallback: bool) -> bool:
    """The default the switch registry declares for a flag-backed field.

    Hand-copying it here is how `chat.approvals_enabled` ended up documented
    as off-by-default while the registry and the runtime had it on. `fallback`
    covers a declared field with no registry entry — a plain config boolean
    rather than a switch.
    """
    return _flag_default_path((section, key), fallback)


def _flag_default_path(config_keys: tuple[str, ...], fallback: bool) -> bool:
    """`_flag_default` for a switch whose config path is deeper than
    `section.key` (e.g. `auth.keboola.allow_token_header`). Same no-second-copy
    rationale; matched on the full path so a nested declaration can't silently
    miss the registry entry and fall back to a hand-typed default."""
    for s in SWITCHES:
        if s.config_keys == config_keys:
            return bool(s.default)
    return fallback


def _renamed_knob_default(config_keys: tuple[str, ...], fallback: Any) -> Any:
    """The value a RENAMED knob currently resolves to, for the editor's
    "unset" display.

    The panel renders the writable overlay where a value exists and this
    declared default where it does not, and SAVING a section materializes
    what it rendered. For a knob whose config key was renamed, those two
    facts combine badly: an instance upgraded with `facts.enabled: true` in
    `instance.yaml` and no `graph.enabled` runs with the graph ON (the
    runtime falls back through `get_value_with_legacy`), while the editor
    shows the registry default — off. Saving the section for any unrelated
    reason then writes `graph.enabled: false` into the overlay, which now
    OUTRANKS the legacy key, and the graph silently goes dark. The same
    shape on `visibility_mode` would silently widen visibility from
    `all_evidence` to `any_evidence`, which is worse: a vocabulary rename
    must not be able to change who sees what.

    So for these knobs the displayed default is the value the runtime would
    resolve right now — env var and YAML, each under both the current and the
    retired spelling — so saving re-materializes what was already in effect
    instead of overwriting it. Falls back to the registry default when
    nothing is set anywhere.

    Retire this with `LEGACY_CONFIG_KEYS` itself.
    """
    from app.instance_config import LEGACY_CONFIG_KEYS
    from app.switches import SWITCHES, switch_value

    if tuple(config_keys) in LEGACY_CONFIG_KEYS:
        # Resolve through `switch_value`, NOT `get_value_with_legacy`. The
        # latter reads YAML only, while the runtime checks the env var first
        # — under both spellings — so an instance enabled solely by
        # `AGNES_FACTS_ENABLED=1` rendered "off" here and a routine section
        # save wrote `graph.enabled: false` into the overlay. The env var
        # masks that until someone removes it, at which point the graph goes
        # dark with no operator having chosen to turn it off (review
        # finding). `switch_value` is the one place the whole precedence
        # lives — env (current, then retired), YAML (current, then retired),
        # then the registry default — so deferring to it cannot drift from
        # what the runtime does.
        switch = next((sw for sw in SWITCHES if tuple(sw.config_keys) == tuple(config_keys)), None)
        if switch is not None:
            return switch_value(switch.name)
    return _switch_default_path(config_keys, fallback)


def _session_analysis_default(key: str) -> int:
    """The default `get_session_analysis_config()` actually applies.

    Same no-second-copy rationale as `_flag_default` above: read from the one
    table the resolver clamps against, so the panel cannot advertise a default
    the runtime does not use.
    """
    from app.instance_config import SESSION_ANALYSIS_BOUNDS

    return SESSION_ANALYSIS_BOUNDS[key][0]


def _switch_default_path(config_keys: tuple[str, ...], fallback: Any) -> Any:
    """`_flag_default_path` without the bool coercion — for `select`-kind
    switches (e.g. `auth.keboola.multi_project_mode`), whose registry default
    is a string the panel must render verbatim, not a truthiness."""
    for s in SWITCHES:
        if s.config_keys == config_keys:
            return s.default
    return fallback


def _chat_config_default(name: str):
    """The runtime default of a ``ChatConfig`` field, for the panel's chat
    section — the dataclass default IS what ``load_chat_config`` applies to
    an unset key, so declaring it here keeps one copy, the same way the
    boolean flags derive from FEATURE_FLAGS."""
    import dataclasses

    from app.chat.config import ChatConfig

    for f in dataclasses.fields(ChatConfig):
        if f.name == name:
            return f.default
    raise KeyError(name)


_KNOWN_FIELDS: dict[str, dict[str, dict]] = {
    "session_telemetry": {
        "required_for_groups": {
            "kind": "array",
            "item_kind": "string",
            "default": None,
            "hint": (
                "Groups whose members must send their Claude Code and Codex sessions. For a member, "
                "`agnes onboard` and `agnes update` turn session telemetry on with a personal token and "
                "turn it back on when it was switched off; `GET /api/me` reports `telemetry.required`. "
                "Group names, case-insensitive; empty or absent means nobody. Read on every call."
            ),
        },
        "purge_lock_timeout_seconds": {
            "kind": "int",
            "default": 5,
            "hint": (
                "Limit (1-600 s) for erasing a private session's raw telemetry: how long it waits for a row "
                "another operation holds, after which the background job runs again a minute later, and how "
                "long each delete statement of the final step may run, after which the job uses up one of its "
                "attempts (that statement limit is twice this value). Read on every purge."
            ),
        },
        "quiet_after_hours": {
            "kind": "int",
            "default": 24,
            "hint": (
                "Window (1-720 hours) for quiet telemetry: a person whose telemetry token is older than this, "
                "who had a Claude Code or Codex session uploaded within it and from whom no "
                "session telemetry arrived within it is listed as gone quiet. Needs the quiet_telemetry switch. "
                "Read on every call."
            ),
        },
    },
    "knowledge": {
        "retrieval": {
            "kind": "object",
            "hint": "How strictly search keeps only results that match the query.",
            "fields": {
                "min_lexical": {
                    "kind": "float",
                    "default": 0.3,
                    "hint": (
                        "Smallest match score (0 to 1) a passage must reach to be kept. Each content word of the "
                        "query counts by how rare it is, and a word found once counts for half its weight "
                        "(twice: two thirds), so a passage with every word once scores 0.5: keep this below 0.5. "
                        "A value outside 0 to 1 is ignored and the default is used. Only used while "
                        "knowledge_search_relevance_floor is on. Read on every search."
                    ),
                },
                "min_cosine": {
                    "kind": "float",
                    "default": 0.58,
                    "hint": (
                        "Smallest meaning similarity (0 to 1) that keeps a passage that matches few of the "
                        "query's words. A value outside 0 to 1 is ignored and the default is used. Only used "
                        "while knowledge_search_relevance_floor is on. Read on every search."
                    ),
                },
            },
        },
        "packaging": {
            "kind": "object",
            "hint": "Per-collection knowledge.duckdb artifacts that agnes pull downloads.",
            "fields": {
                "max_chunks": {
                    "kind": "int",
                    "default": 300000,
                    "hint": (
                        "Largest collection, in chunks, that is packaged into a downloadable artifact "
                        "(about 3.5 kB per chunk). A bigger collection is skipped, its artifact withdrawn, "
                        "and the reason recorded in the packaging state. Read on every pass."
                    ),
                },
            },
        },
    },
    # Both sections became editable alongside `mcp`; declaring their booleans
    # here is what makes the panel render a switch instead of a free-text field,
    # and what keeps them out of the secret redactor via
    # `_declared_boolean_fields()`.
    "chat": {
        "max_message_chars": {
            "kind": "int",
            "default": 100000,
            "hint": "Maximum characters in one chat message. Positive integer; applies without a restart. Upload longer documents as files.",
        },
        "durable_turn_lease_seconds": {
            "kind": "int",
            "default": 120,
            "hint": (
                "Seconds a gateway's claim on a chat lasts when durable chat turns are on "
                "(chat_durable_turns). Another server can take the chat only after the claim "
                "lapses or is released. Read on every call, so a save applies without a restart."
            ),
        },
        "slack_recheck_seconds": {
            "kind": "int",
            "default": 15,
            "hint": (
                "Seconds between the gateway's checks of the Slack tokens in the vault. A saved token "
                "is picked up at once; this check catches a missed change and retries the bot identity "
                "lookup. Socket Mode connect, disconnect and recovery deadlines stay at the fixed 15 s "
                "lease ttl. Whole seconds from 1 to 86400; read on every check, so a save applies without a restart."
            ),
        },
        "durable_turn_retention_days": {
            "kind": "int",
            "default": 30,
            "hint": (
                "Days finished chat turn records are kept when durable chat turns are on. "
                "Older ones are deleted by the hourly sweep. Read on every call."
            ),
        },
        "enabled": {
            "kind": "bool",
            "default": _flag_default("chat", "enabled", False),
            "hint": (
                "Expose the cloud chat surface. app/main.py boots chat from the "
                "writable server-config overlay alone, so this editor (or "
                "AGNES_CHAT_ENABLED) is the effective way to turn it on — a value "
                "set only in the static config/instance.yaml never reaches the "
                "chat runtime."
            ),
        },
        "approvals_enabled": {
            "kind": "bool",
            "default": _flag_default("chat", "approvals_enabled", True),
            "hint": (
                "ON by default: a tool call the agent asks about is routed to an "
                "approval card. Turning it OFF denies those calls instead — the agent cannot run them. "
                "Resolved from the same overlay-only source as chat.enabled."
            ),
        },
        "bootstrap_marketplace": {
            "kind": "bool",
            "default": _flag_default("chat", "bootstrap_marketplace", True),
            "hint": (
                "ON by default: the skills in a user's stack are materialized into "
                "their chat session, so the composer's /<skill-name> menu entries "
                "actually resolve. Turning it OFF removes marketplace skills from "
                "that menu too — the menu never offers what nothing delivers. "
                "Resolved from the same overlay-only source as chat.enabled."
            ),
        },
        "broker_admin_reads": {
            "kind": "bool",
            "default": _flag_default("chat", "broker_admin_reads", True),
            "hint": (
                "ON by default: read-only (GET/HEAD) admin API routes are replayed "
                "through the chat secret broker under the session user's own "
                "identity, so `agnes admin list-users`/`list-tables` work for an "
                "actual admin inside a chat sandbox — the route's live "
                "require_admin still refuses everyone else, and admin MUTATIONS "
                "are always refused from sandboxes regardless of this switch. "
                "Read live per request by the broker; no restart needed."
            ),
        },
        "foundation_mcp_enabled": {
            "kind": "bool",
            "default": _flag_default("chat", "foundation_mcp_enabled", True),
            "hint": (
                "ON by default: the docker chat sandbox reaches the HTTP foundation "
                "MCP tools as server `agnes-foundation`. Turning it OFF stops new "
                "sessions from getting the server or its ticket and makes the "
                "broker route answer 404 for running ones. Read live; no restart "
                "needed."
            ),
        },
        # The three per-sender limits `enforce_sender_limits`
        # (app/chat/manager.py) applies before a message is accepted. They
        # were the section's documented "configurable in /admin/server-config"
        # knobs, yet the panel never declared them, so an instance that had
        # not hand-edited its overlay showed no field at all — the only way
        # to raise the spend cap was a YAML edit on the data disk. Defaults
        # derive from ChatConfig (the runtime's own dataclass defaults), never
        # a second literal, for the same reason the flag defaults above come
        # from FEATURE_FLAGS. All three are read into app.state.chat_config
        # ONCE at boot — the section's `restart` baseline in
        # _SECTION_BASELINE_EFFECT — so a save applies after the app process
        # restarts, never live.
        "daily_anthropic_spend_usd": {
            "kind": "float",
            "default": _chat_config_default("daily_anthropic_spend_usd"),
            "hint": (
                "Per-person, per-day (UTC) LLM spend cap in USD across every chat "
                "surface — priced from the day's tokens at the most expensive "
                "general-purpose tier, so it stops sooner rather than later. One "
                "value for everyone on the instance (no per-user override). The "
                "counter is keyed on the sender's email and clears at midnight "
                "UTC; recreating the account does not reset it. 0 disables the "
                "cap. Read once at startup — restart the app process after saving."
            ),
        },
        "max_session_tokens": {
            "kind": "int",
            "default": _chat_config_default("max_session_tokens"),
            "hint": (
                "Cumulative token budget per conversation — input, output and "
                "cache writes of every LLM call, summed over the conversation's "
                "whole life (cache reads excluded). A budget, not a context "
                "window: an agentic turn re-sends the conversation on every tool "
                "call, so a value near one context window trips a few turns in. "
                "When reached, the user is told to start a new conversation. "
                "0 disables. Read once at startup — restart the app process "
                "after saving."
            ),
        },
        "rate_messages_per_hour": {
            "kind": "int",
            "default": _chat_config_default("rate_messages_per_hour"),
            "hint": (
                "Messages one sender may submit per fixed one-hour window, "
                "across all of their conversations; an attempt made while over "
                "the cap still counts against the window. Read once at startup "
                "— restart the app process after saving."
            ),
        },
        "sidecar_max_parts": {
            "kind": "int",
            "default": _chat_config_default("sidecar_max_parts"),
            "hint": (
                "Chunked delivery of an oversized document's extracted text to a "
                "running kai-agent sandbox: parts per document before the "
                "remainder is reported undeliverable. Trades completeness "
                "against the LLM-billed turns a pathological upload can drive."
            ),
        },
        "sidecar_continuation_streak_cap": {
            "kind": "int",
            "default": _chat_config_default("sidecar_continuation_streak_cap"),
            "hint": (
                "Consecutive automatic chunked-delivery continuation turns that "
                "made no delivery progress (a stuck extraction, a coordination "
                "outage) before the chain gives up and waits for the next real "
                "message. A turn that DOES advance a cursor resets this counter, "
                "so it never limits a document's own part count — see "
                "sidecar_max_parts."
            ),
        },
        "sidecar_progress_ttl_hours": {
            "kind": "int",
            "default": _chat_config_default("sidecar_progress_ttl_hours"),
            "hint": (
                "How long an in-flight chunked-delivery cursor survives with no "
                "further progress before it is treated as abandoned."
            ),
        },
        "replay_stream_ttl_hours": {
            "kind": "int",
            "default": _chat_config_default("replay_stream_ttl_hours"),
            "hint": (
                "Hours (at least 1) a chat's reconnect buffer is kept after its last message. "
                "A client that reconnects later reloads the conversation instead."
            ),
        },
        "pdf_conversion": {
            "kind": "object",
            "hint": (
                "Fallback for an upload the chat agent cannot read: Word, PowerPoint, OpenDocument and RTF "
                "files are rendered to a PDF next to the original, whose text then reaches the agent. "
                "The original is never changed. Read per call; a save applies without a restart."
            ),
            "fields": {
                "max_input_bytes": {
                    "kind": "int",
                    "default": 48 * 1024 * 1024,
                    "hint": "Largest upload, in bytes, that is converted. Larger files are refused.",
                },
                "timeout_s": {
                    "kind": "int",
                    "default": 120,
                    "hint": "Seconds one conversion may run before it is stopped and reported as failed.",
                },
                "max_output_bytes": {
                    "kind": "int",
                    "default": 64 * 1024 * 1024,
                    "hint": "Largest generated PDF, in bytes, that is kept.",
                },
                "max_pending_per_user": {
                    "kind": "int",
                    "default": 3,
                    "hint": "Conversions one person may have waiting or running at once; further files wait for a later message.",
                },
            },
        },
        "companion_copy_stale_after_seconds": {
            "kind": "int",
            "default": 1800,
            "hint": (
                "Ask Agnes in artifacts: when a companion conversation is copied into "
                "a full chat and no session status was ever published for it, an "
                "unanswered question younger than this many seconds counts as an "
                "answer still being written (the copy is refused with companion_busy); "
                "older, it is taken as abandoned and copied. Read per call."
            ),
        },
        "concurrency_per_user": {
            "kind": "int",
            "default": _chat_config_default("concurrency_per_user"),
            "hint": (
                "How many chat conversations ONE person may have live at the "
                "same time, across every surface (web, Slack, agent API). "
                "Reaching it refuses the NEXT new conversation with a 429 "
                "(code concurrency_cap, with open/cap counts) until one of them "
                "finishes its turn or is deleted; conversations already running "
                "are never cut short. People see their own count on GET /api/me "
                "and in `agnes status`. Live "
                "sessions of one person share one workspace directory, so "
                "raising this also raises the chance two agents write the same "
                "files. Takes effect on the next new conversation — no restart "
                "— and a value below 1 is refused here (turning chat off is "
                "chat.enabled). On the docker provider the host-wide "
                "chat.docker_max_total_sandboxes ceiling still applies on top."
            ),
        },
        "kai_max_total_sandboxes": {
            "kind": "int",
            "default": _chat_config_default("kai_max_total_sandboxes"),
            "hint": (
                "Instance-wide ceiling on the sandboxes the local sandbox gateway "
                "(chat.provider kai-agent on the docker sandbox backend) keeps on "
                "this host, running and paused together; each can hold up to its "
                "memory limit (1 GB by default) even while paused. Creating one "
                "past the ceiling removes the least-recently-paused sandbox "
                "first, and its files with it; a running sandbox is never "
                "removed, so when all of them are running the new chat is "
                "refused. Lowering it trims the surplus within seconds. 0 "
                "disables the ceiling. Read by the apps-runner sidecar on every "
                "pass, so a save applies without a restart. Has no effect on the "
                "E2B backend or the docker provider "
                "(chat.docker_max_total_sandboxes)."
            ),
        },
        "kai_stop_paused_after_s": {
            "kind": "int",
            "default": _chat_config_default("kai_stop_paused_after_s"),
            "hint": (
                "Seconds a paused sandbox of the local sandbox gateway stays "
                "paused before it is stopped. A paused sandbox keeps its memory; "
                "a stopped one releases it and keeps its files, and the chat's "
                "next turn starts it again (a container start, about a second, "
                "instead of an unpause). Default 3600. 0 keeps sandboxes paused "
                "until they are removed. Read by the apps-runner sidecar on every "
                "pass, so a save applies without a restart. Has no effect on the "
                "E2B backend or the docker provider."
            ),
        },
    },
    "studio": {
        "enabled": {
            "kind": "bool",
            "default": _flag_default("studio", "enabled", True),
            "hint": (
                "Expose the authoring Studio (/admin/studio* including the "
                "moderation queue, plus the public suggestion API). Read per "
                "request, so turning it off hides the nav entries, redirects the "
                "routes home and 403s the suggestion API immediately."
            ),
        },
    },
    "sharepoint": {
        "enabled": {
            "kind": "bool",
            "default": _flag_default("sharepoint", "enabled", False),
            "hint": (
                "The whole SharePoint connector: connect wizard and admin routes "
                "(409 when off), document crawling/extraction (schedule, jobs, "
                "the Microsoft Graph change-notification receiver at POST "
                "/api/webhooks/sharepoint/{connection_id}, 404 when off), and "
                "source-ACL mirroring including permission zones and the ingest "
                "gate. One flag; per-scope choices (mirrored access, anonymize) "
                "stay in the wizard. New feature — off by default."
            ),
        },
        "read_model": {
            "kind": "select",
            "options": ["collection", "document"],
            "default": _switch_default_path(("sharepoint", "read_model"), "collection"),
            "hint": (
                "Which access model decides who sees SharePoint content. collection "
                "(default): a document is visible through the collection it was "
                "ingested into. document: each document is visible according to its "
                "own SharePoint permissions. Switching to document is refused until "
                "every ingested SharePoint item has been classified by origin, and "
                "needs the Postgres app-state backend. Restricted site access and "
                "restricted content discovery are not enforced: confirm with the "
                "tenant's IT that neither is used before you switch to document. "
                "A custom permission level without Open Items may be reported as "
                "read, and its holders may then read the content in Agnes."
            ),
        },
        "access": {
            "kind": "object",
            "hint": "Limits for reading SharePoint document permissions. Read on every pass.",
            "fields": {
                "rate_limit_ru_per_minute": {
                    "kind": "int",
                    "default": 1000,
                    "hint": (
                        "Microsoft Graph resource units per minute Agnes may spend per app registration "
                        "(60 to 100000). Halved for a minute after Microsoft answers 429, then recovers."
                    ),
                },
                "refresh_interval_hours": {
                    "kind": "int",
                    "default": 2,
                    "hint": "Hours between permission refreshes (1 to 24). With 20% jitter it must stay below max_age_hours.",
                },
                "membership_refresh_interval_hours": {
                    "kind": "int",
                    "default": 2,
                    "hint": (
                        "Hours between scheduled refreshes of each person's group memberships (1 to 24). "
                        "With 20% jitter it must stay below max_age_hours."
                    ),
                },
                "reconcile_interval_hours": {
                    "kind": "int",
                    "default": 3,
                    "hint": "Hours between full SharePoint permission reconciliations (1 to 24).",
                },
                "max_age_hours": {
                    "kind": "int",
                    "default": 24,
                    "hint": "Hours after which stored permissions count as stale (1 to 72).",
                },
                "drive_lock_wait_ms": {
                    "kind": "int",
                    "default": 2000,
                    "hint": (
                        "Milliseconds a change request waits for a library a permission walk is writing "
                        "before it is skipped (100 to 10000)."
                    ),
                },
            },
        },
    },
    "access_policies": {
        "enabled": {
            "kind": "bool",
            "default": _flag_default("access_policies", "enabled", False),
            "hint": (
                "Table access policies — lets an admin attach one row-filtering "
                "and column-masking SQL policy per non-distributed table "
                "(query_mode='remote' or server_only=true), substituted for it "
                "on every server-side read with the caller's identity bound in. "
                "Gates ATTACHING a policy only (PUT /api/admin/registry/{id}); "
                "a table that already carries one stays protected — and the "
                "distribution interlock stays enforced — regardless of this "
                "flag's later state. New feature — off by default."
            ),
        },
        "native_preview_enabled": {
            "kind": "bool",
            "default": _flag_default("access_policies", "native_preview_enabled", False),
            "hint": (
                "Run the policy previews of a query_mode='remote' BigQuery table on BigQuery "
                "itself (transpiled body, identity bound as query parameters, dry-run cost "
                "check first) instead of pulling the table through the local BigQuery "
                "extension. OFF by default. Takes effect on the next preview."
            ),
        },
        "native_preview_max_personas": {
            "kind": "int",
            "default": 10,
            "hint": (
                "Most personas one native preview call may run (one BigQuery count job per "
                "persona; the matrix and the per-group sweep are refused above it with "
                "policy_preview_too_many_personas). Read on every call. Default 10."
            ),
        },
        "native_preview_max_bytes": {
            "kind": "int",
            "default": 10737418240,
            "hint": (
                "Cost guardrail (bytes) for one native preview call. The dry-run estimate of the "
                "row counts above it refuses the call with policy_preview_too_expensive before any "
                "job runs; a sample window that does not fit in what is left is skipped and the "
                "counts are returned without sample rows. Each job carries the cap as its maximum "
                "bytes billed, except a block sample, which carries the table's unsampled size as "
                "BigQuery requires. 0 disables the gate. Read on every call. "
                "Default 10737418240 = 10 GiB."
            ),
        },
    },
    # The outbound issue-report mirror (app/support_config.py). Non-secret
    # keys only: the two shared secrets resolve env > vault and are managed
    # through /api/admin/support-secrets, never through this editor.
    "support": {
        "intake_url": {
            "kind": "string",
            "default": "",
            "hint": (
                "The support tracker's https intake endpoint this instance POSTs reports and "
                "replies to. Empty = nothing is sent. Read on every send, so a save reaches the "
                "next report without a restart. Overridden by AGNES_SUPPORT_INTAKE_URL."
            ),
        },
        "cutover_at": {
            "kind": "string",
            "default": "",
            "hint": (
                "ISO-8601 date or timestamp (naive = UTC). Reports filed before it are never "
                "mirrored; empty = no report is mirrored at all. Overridden by "
                "AGNES_SUPPORT_CUTOVER_AT."
            ),
        },
        "retry_interval": {
            "kind": "int",
            "default": 900,
            "hint": (
                "Seconds between retries of sends that did not complete, minutes-granular: a "
                "multiple of 60, min 60, default 900. "
                "The scheduler re-reads this every minute, so a change here, or turning the "
                "mirror on for the first time, is retried on the new footing within about a "
                "minute, without a restart. Overridden by AGNES_SUPPORT_RETRY_INTERVAL."
            ),
        },
    },
    "issue_triage": {
        "model": {
            "kind": "string",
            "default": "",
            "hint": (
                "Model that assigns each new issue report a responder from the rubric. Blank: claude-sonnet-5-5 "
                "when the AI provider is Anthropic or Vertex, falling back to the `ai:` block's model when the "
                "provider lacks it; any other provider uses the `ai:` block's model. Read per report."
            ),
        },
        "confidence_threshold": {
            "kind": "float",
            "default": 0.6,
            "hint": (
                "Between 0 and 1, default 0.6. A report whose triage confidence is below it goes to the default "
                "responder, with the responder the model picked recorded in its history. Read per report."
            ),
        },
    },
    "product_events": {
        "enabled": {
            "kind": "bool",
            "default": _flag_default("product_events", "enabled", False),
            "hint": (
                "Off by default. Turning this on starts recording product events and sending them to "
                "`endpoint`. Off: nothing is recorded and nothing leaves the instance. Needs the Postgres "
                "app-state backend."
            ),
        },
        "endpoint": {
            "kind": "string",
            "default": "",
            "hint": (
                "The https address that receives product events as JSON batches. Empty = nothing is sent. "
                "https only, SSRF-guarded like webhooks, re-validated on every send. A secret path segment "
                "and an auth header go in the vault (`agnes admin product-events endpoint-secret` and "
                "`auth-header`), never in a field here."
            ),
        },
        "instance_slug": {
            "kind": "string",
            "default": "",
            "hint": (
                "Short name this instance reports under: lower-case letters, digits and hyphens. Empty = "
                "the host of the instance's public URL; with neither, nothing is sent."
            ),
        },
        "crm_account_id": {
            "kind": "string",
            "default": "",
            "hint": "The CRM account every event of this instance is attributed to. Empty = none.",
        },
        "domain_accounts": {
            "kind": "map",
            "key_kind": "string",
            "value_kind": "string",
            "default": {},
            "hint": (
                "CRM account per e-mail domain, for an instance shared by several accounts. A person whose "
                "domain is listed is attributed to that account instead of the one above."
            ),
        },
        "include_person": {
            "kind": "bool",
            "default": True,
            "hint": (
                "On by default. When off, hashed person ids, e-mail domains and who a user event is about are "
                "left out of what is sent and exported. Read right before each send."
            ),
        },
        "batch_size": {
            "kind": "int",
            "default": 200,
            "hint": "Events per request, 1 to 1000. A request is also split before it passes 1 MiB.",
        },
        "flush_interval_s": {
            "kind": "int",
            "default": 300,
            "hint": (
                "Seconds between sends, 60 to 3600. The scheduler re-reads this every minute, so a change "
                "applies without a restart."
            ),
        },
        "retention_days": {
            "kind": "int",
            "default": 90,
            "hint": "Days events are kept before the daily prune deletes them, sent or not. 7 to 365.",
        },
    },
    "group_sources": {
        "okta": {
            "kind": "object",
            "hint": (
                "Reads each user's groups from the Okta API. Set it up in the Group sources panel or with "
                "`agnes admin group-source okta`; the signing key lives in the vault and is never a field here."
            ),
            "fields": {
                "enabled": {"kind": "bool", "default": False, "hint": "Turned on by the panel after a passing test."},
                "domain": {"kind": "string", "default": "", "hint": "Okta host name, e.g. acme.okta.com."},
                "client_id": {"kind": "string", "default": "", "hint": "Client ID of the Okta API Services app."},
                "group_prefix": {
                    "kind": "string",
                    "default": "",
                    "hint": "Only Okta groups whose name starts with this are mirrored. Empty mirrors all.",
                },
            },
        },
        "entra": {
            "kind": "object",
            "hint": (
                "Reads each user's groups from Microsoft Graph with an app registration. Set it up in the Group "
                "sources panel or with `agnes admin group-source entra`; the client secret lives in the vault and "
                "is never a field here."
            ),
            "fields": {
                "enabled": {"kind": "bool", "default": False, "hint": "Turned on by the panel after a passing test."},
                "tenant_id": {"kind": "string", "default": "", "hint": "Directory (tenant) ID of the Entra tenant."},
                "client_id": {
                    "kind": "string",
                    "default": "",
                    "hint": "Application (client) ID of the app registration.",
                },
                "group_prefix": {
                    "kind": "string",
                    "default": "",
                    "hint": "Only Entra groups whose mail (or display name, for a group without mail) starts with this are mirrored. Empty mirrors all.",
                },
            },
        },
    },
    "jira": {
        "domain": {
            "kind": "string",
            "default": "",
            "hint": (
                "Atlassian site host, e.g. your-org.atlassian.net. The API token and the webhook "
                "secret are vault secrets (`agnes admin jira-secret set`), never fields here. "
                "Falls back to JIRA_DOMAIN while this is empty."
            ),
        },
        "email": {
            "kind": "string",
            "default": "",
            "hint": "Account the API token belongs to. Falls back to JIRA_EMAIL while this is empty.",
        },
        "cloud_id": {
            "kind": "string",
            "default": "",
            "hint": (
                "Only for a scoped API token: routes calls through the api.atlassian.com gateway. "
                "Empty = the site domain, with the cloud id looked up when needed. Falls back to "
                "JIRA_CLOUD_ID while this is empty."
            ),
        },
        "refresh_fields": {
            "kind": "string",
            "default": "",
            "hint": (
                "Custom fields refreshed onto tickets: comma-separated field_id or field_id:column, "
                "e.g. customfield_10328:first_response. Discover ids with "
                "`python -m connectors.jira.scripts.verify_sla_access --list-fields`. Falls back to "
                "JIRA_REFRESH_FIELDS while this is empty."
            ),
        },
        "org_detail_fields": {
            "kind": "string",
            "default": "",
            "hint": (
                "JSM organization details copied onto the organizations table: comma-separated "
                "detail_key or detail_key:column. Falls back to JIRA_ORG_DETAIL_FIELDS while this "
                "is empty."
            ),
        },
        "project": {
            "kind": "string",
            "default": "",
            "hint": (
                "Project key the consistency check limits its Jira search to, e.g. SUPPORT. "
                "Empty = every project the API token can read. Falls back to JIRA_PROJECT while "
                "this is empty."
            ),
        },
    },
    "data_apps": {
        "host_memory_reserve_bytes": {
            "kind": "int",
            "default": 0,
            "hint": "Host memory reserved outside bounded containers; positive values enable shared allocation admission.",
        },
        "object_store": {
            "kind": "object",
            "hint": (
                "Where hosted data apps store their uploaded files (images, PDFs, text). Separate from "
                "the artifacts and distribution stores - nothing falls back to them. backend s3 is any "
                "S3-compatible bucket whose access and secret keys are a vault secret "
                "(PUT /api/admin/data-app-files-secrets/{name}, `agnes admin data-app-files-secret set`), "
                "never a field here; gcs is a Google Cloud Storage bucket reached with the instance's "
                "service account, no key; local keeps the files on the instance's data disk. Read on "
                "every request, so a save applies without a restart; s3 or gcs with no bucket turns app "
                "files off."
            ),
            "fields": {
                "backend": {
                    "kind": "select",
                    "default": "s3",
                    "options": ["s3", "gcs", "local"],
                    "hint": (
                        "s3 (default): any S3-compatible bucket, keys in the vault. gcs: a Google Cloud "
                        "Storage bucket through the instance's service account, no key. local: a folder "
                        "on the data disk."
                    ),
                },
                "bucket": {
                    "kind": "string",
                    "default": "",
                    "hint": "Bucket name (s3 and gcs). Empty turns app files off.",
                },
                "prefix": {
                    "kind": "string",
                    "default": "",
                    "hint": "Optional key prefix inside the bucket or folder; objects land under <prefix>/data-apps/<app id>/files/.",
                },
                "endpoint_url": {
                    "kind": "string",
                    "default": "",
                    "hint": "s3 only: S3-compatible endpoint (MinIO, SeaweedFS). Empty = AWS S3.",
                },
                "region": {
                    "kind": "string",
                    "default": "",
                    "hint": "s3 only: bucket region, if the endpoint needs one.",
                },
                "root": {
                    "kind": "string",
                    "default": "",
                    "hint": (
                        "local only: folder for the files, inside the instance's data directory. "
                        "Empty = data-apps-files under it."
                    ),
                },
            },
        },
        "files_max_file_bytes": {
            "kind": "int",
            "default": 10485760,
            "hint": "Largest single file an app may upload, in bytes.",
        },
        "files_max_files_per_app": {
            "kind": "int",
            "default": 1000,
            "hint": "Most files one app may hold.",
        },
        "files_max_total_bytes_per_app": {
            "kind": "int",
            "default": 1073741824,
            "hint": "Total bytes one app may hold across all its files.",
        },
        "credential_refresh_days": {
            "kind": "int",
            "default": 30,
            "hint": "Days before expiry to renew internal non-draft app credentials by redeploy (1-364). Read on every call.",
        },
        "credential_expiry_warning_days": {
            "kind": "int",
            "default": 14,
            "hint": "Days before expiry to audit credentials that were not rotated (1-364). Read on every call.",
        },
        "deploy_wait_seconds": {
            "kind": "int",
            "default": 30,
            "hint": (
                "Seconds a hosted-app deploy waits for the new container's health check before "
                "answering (0-120; 0 = do not wait). Serving in time answers running; still "
                "starting answers 202 deploying; a container that exits answers 502. Read fresh "
                "on every deploy, so a save applies without a restart."
            ),
        },
        "query_cache_seconds": {
            "kind": "int",
            "default": 60,
            "hint": (
                "Seconds an app's query result is reused while the data it read is unchanged "
                "(0-3600; 0 = off). Applies to queries an app makes, per reader, and merges identical "
                "queries running at the same time. A change to a reader's access can take this long to "
                "apply to a reused result. Read on every query, so a save applies without a restart."
            ),
        },
        "deployments_keep": {
            "kind": "int",
            "default": 50,
            "hint": "Deployments kept per app in its history (newest first); older ones are pruned on each new deploy.",
        },
    },
    "observability": {
        "otlp": {
            "kind": "object",
            "hint": (
                "OTLP/HTTP trace export: LLM completions, generations and agent turns as spans "
                "(docs/observability.md). The collector's auth headers are a separate vault "
                "secret, set in the Trace export panel on this page (PUT/DELETE "
                "/api/admin/observability/otlp-headers, `agnes admin telemetry otlp-headers set`), "
                "never a field here."
            ),
            "fields": {
                "endpoint": {
                    "kind": "string",
                    "default": "",
                    "hint": (
                        "The collector's base URL, e.g. https://collector.example.com; /v1/traces is "
                        "appended. https to a public address only (the vault headers are sent there). "
                        "Read per span and per batch, so a save takes effect without a "
                        "restart. Empty = no trace export."
                    ),
                },
            },
        },
    },
    "agent_conversations": {
        "max_open_topics_per_agent": {
            "kind": "int",
            "default": 20,
            "hint": (
                "Most open topics one person can have with one agent, counting topics the person and the agent "
                "opened; closing a topic frees a place and reopening one needs a free place. Read on every call."
            ),
        },
        "max_posts_per_run": {
            "kind": "int",
            "default": 20,
            "hint": (
                "Most messages one agent run, or one interactive turn, may post into a person's conversations "
                "with its post_to_conversation tool. Read on every call."
            ),
        },
    },
    "autonomous_agent": {
        "task_max_attempts": {
            "kind": "int",
            "default": 3,
            "hint": (
                "How many times an agent task may fail with a confirmed outcome before it is marked failed and "
                "its owner is told. A run whose outcome is unknown is never retried. Read on every call."
            ),
        },
        "task_retry_after_minutes": {
            "kind": "int",
            "default": 30,
            "hint": "Minutes to wait before a task whose run failed with a confirmed outcome starts again. Read on every call.",
        },
        "question_reminder_working_days": {
            "kind": "int",
            "default": 1,
            "hint": (
                "Working days (Monday to Friday in the addressee's time zone, no holidays) after which a person "
                "who has not answered an agent's question gets one reminder. Read on every call."
            ),
        },
        "question_expiry_working_days": {
            "kind": "int",
            "default": 3,
            "hint": (
                "Working days after which an unanswered agent question expires: the agent's owner is told and the "
                "task continues without the answer. Read on every call."
            ),
        },
        "max_questions_per_task": {
            "kind": "int",
            "default": 3,
            "hint": "Most questions an agent may ask about one task. Read on every call.",
        },
    },
    "chat_channels": {
        "max_members": {
            "kind": "int",
            "default": 50,
            "hint": "Most people one channel can have at once. Read on every call.",
        },
        "max_open_threads": {
            "kind": "int",
            "default": 30,
            "hint": "Most open threads one channel can hold; closing a thread frees a place. Read on every call.",
        },
        "turn_lease_seconds": {
            "kind": "int",
            "default": 900,
            "hint": (
                "How long one agent answer in a channel may take. A turn that runs past it is marked failed, "
                "its answer is never published and the thread is free again. Read on every call."
            ),
        },
        "message_max_chars": {
            "kind": "int",
            "default": 8000,
            "hint": "Longest message a person can post into a channel thread. Read on every call.",
        },
        "max_scope_items": {
            "kind": "int",
            "default": 500,
            "hint": "Most concrete data items (tables and collections) one channel scope may hold. Read on every call.",
        },
    },
    "standing_instructions": {
        "max_count": {
            "kind": "int",
            "default": 30,
            "hint": (
                "Most active standing instructions one person can keep for one agent. A person above the limit "
                "can still edit and remove, not add. Read on every call."
            ),
        },
        "max_chars": {
            "kind": "int",
            "default": 4000,
            "hint": (
                "Most characters all active standing instructions of one person for one agent may hold. Empty "
                "means the personal agent rules limit (personal_agent.rules_max_chars). A person above the "
                "limit can still shorten and remove, not add. Read on every call."
            ),
        },
        "model": {
            "kind": "string",
            "default": "claude-haiku-5-5",
            "hint": (
                "The model that reads a person's own message and picks out the standing instruction in it. It "
                "sees that message and the person's current instructions only, with no tools. Read on every call."
            ),
        },
    },
    "ops_export": {
        "enabled": {
            "kind": "bool",
            "default": _flag_default("ops_export", "enabled", False),
            "hint": (
                "Off by default. On: once a day Agnes writes the operating aggregates (the `agnes_ops_*` "
                "numbers) to the Storage bucket below. Off, or a cleared token, stops the export and is never "
                "turned back on by provisioning. Needs the Postgres app-state backend."
            ),
        },
        "endpoint": {
            "kind": "string",
            "default": "",
            "hint": (
                "The https address of the Storage API's connection host, `https://connection.<stack>`; only "
                "Keboola stack hosts are accepted. Set by provisioning and fixed afterwards. The Storage token "
                "goes in the vault (`agnes admin ops-export token`), never in a field here."
            ),
        },
        "bucket": {
            "kind": "string",
            "default": "",
            "hint": "The Storage bucket id the tables live in, for example `in.c-<name>`. Set by provisioning and fixed afterwards.",
        },
        "instance_slug": {
            "kind": "string",
            "default": "",
            "hint": (
                "The name every exported row carries: lower-case letters, digits and hyphens. Set by "
                "provisioning and fixed afterwards; the export refuses to run when it no longer matches."
            ),
        },
        "interval_hours": {
            "kind": "int",
            "default": 24,
            "hint": "Hours between runs, 1 to 168. Read on every scheduler tick.",
        },
        "window_days": {
            "kind": "int",
            "default": 7,
            "hint": (
                "Days of the daily tables re-sent on every run, 1 to 90. After a longer gap the window grows "
                "on its own, up to 90."
            ),
        },
        "include_recent": {
            "kind": "bool",
            "default": True,
            "hint": (
                "On by default. The most recent rows (recent LLM calls, sessions, audit errors, signals, "
                "proposals, memory items and checks) go along with the aggregates; off sends aggregates only."
            ),
        },
    },
    "knowledge_repository": {
        "enabled": {
            "kind": "bool",
            "default": _flag_default("knowledge_repository", "enabled", False),
            "hint": (
                "Off by default. On: members of the groups below may create a Personal Knowledge Repository, a "
                "private git copy of their Scout vault that only they fetch and push. Admins see counts and can "
                "erase one, never read it. Needs the Postgres app-state backend."
            ),
        },
        "include_groups": {
            "kind": "array",
            "item_kind": "string",
            "default": None,
            "hint": (
                "Group names whose members may create a Personal Knowledge Repository. Empty means nobody. Names "
                "are case-insensitive; a name with no matching group is ignored. Read on every call."
            ),
        },
        "max_repository_mb": {
            "kind": "int",
            "default": 500,
            "hint": "Largest a repository may grow, in MB. A push past it is refused. Read on every push.",
        },
        "max_blob_mb": {
            "kind": "int",
            "default": 20,
            "hint": "Largest single file a push may carry, in MB. Read on every push.",
        },
        "default_local_only_paths": {
            "kind": "array",
            "item_kind": "string",
            "default": None,
            "hint": (
                "Extra Local-Only Paths a new repository starts with, on top of the machine plumbing that never "
                "reaches Agnes (.scout-logs/, .scout-cache/, .scout-state/, .claude/, .venv/, .obsidian/, "
                ".pytest_cache/, .mcp.json, .env*). Folders end in /. Empty by default: notes, including private "
                "ones, sync. Each person can add paths afterwards. Read when a repository is created."
            ),
        },
        "lease_ttl_minutes": {
            "kind": "int",
            "default": 20,
            "hint": (
                "How long a Repository Writer Lease lasts without a renewal, in minutes; at most 1440. A lease "
                "past it can be taken by another place. Read on every acquire and renew."
            ),
        },
    },
    "agent_review": {
        "reviewer_model": {
            "kind": "string",
            "default": "claude-opus-5-5",
            "hint": (
                "The model that reviews an agent run's answer before it is delivered (a run review). It is set "
                "here for the whole instance and never taken from the agent's own model setting. A Claude model "
                "id. Used by the shadow runs' reviews while the llm_model_routing switch is on. Read on every review."
            ),
        },
        "shadow": {
            "kind": "object",
            "hint": (
                "Shadow runs: a sample of finished agent runs on the tools runtime that only read data is repeated in "
                "the background on other models and compared with the real answer by a judge model. Nothing is "
                "delivered or shown to the run's user. Runs only while the llm_model_routing switch is on and both "
                "the sample rate and the daily budget are above 0."
            ),
            "fields": {
                "sample_rate": {
                    "kind": "float",
                    "default": 0.0,
                    "hint": (
                        "Share of eligible agent runs (0 to 1) that get a shadow run. 0 = none. Read on every run, "
                        "and a shadow run in progress stops at its next model call when it is set to 0."
                    ),
                },
                "daily_budget_usd": {
                    "kind": "float",
                    "default": 0.0,
                    "hint": (
                        "Most USD all shadow runs, their reviews and judges may spend in a UTC day, counted from "
                        "the llm_calls ledger. 0 = none. Shadow runs already in progress may go over it by their "
                        "own spend. Read before every model call."
                    ),
                },
                "arms": {
                    "kind": "array",
                    "item_kind": "string",
                    "default": ["claude-haiku-5-5+review", "claude-sonnet-5-5"],
                    "hint": (
                        "The model setups each sampled run is repeated with, one shadow run per entry: a Claude "
                        "model id, optionally followed by +review (reviewed by reviewer_model) or "
                        "+review@<model id> (reviewed by that model). An entry with the agent's own model and no "
                        "review is skipped. Read on every run."
                    ),
                },
                "judge_model": {
                    "kind": "string",
                    "default": "claude-opus-5-5",
                    "hint": (
                        "The Claude model that compares a shadow run's answer with the real one: first whether they "
                        "give the same result, and when they differ, which one the evidence supports. Read on every "
                        "comparison."
                    ),
                },
            },
        },
    },
    "personal_agent": {
        "model": {
            "kind": "string",
            "default": "claude-haiku-5-5",
            "hint": (
                "The model every personal artifact agent uses for its background wakes; chat with the agent uses the instance default model. Read on every wake, so a save applies without a restart."
            ),
        },
        "autonomous_budget_usd": {
            "kind": "float",
            "default": 2.0,
            "hint": (
                "Most a person's personal agent may spend in USD per calendar month on its own wakes. Spend is reserved before each model call; when the cap is reached wakes are deferred to the next month. Read on every call."
            ),
        },
        "max_wakes_per_day": {
            "kind": "int",
            "default": 24,
            "hint": (
                "Most wakes one person's personal agent starts in a UTC day. Mentions and shares are still delivered when the limit is reached. Read on every sweep."
            ),
        },
        "batch_window_minutes": {
            "kind": "int",
            "default": 10,
            "hint": (
                "How many minutes events for one person are collected before a wake handles them together. Read on every sweep."
            ),
        },
        "max_model_calls": {
            "kind": "int",
            "default": 3,
            "hint": ("Most model calls in one wake. Read on every wake."),
        },
        "max_tool_calls": {
            "kind": "int",
            "default": 6,
            "hint": ("Most tool calls in one wake. Read on every wake."),
        },
        "max_input_tokens": {
            "kind": "int",
            "default": 10000,
            "hint": (
                "Upper bound on the input tokens of one model call in a wake; also used to reserve spend. Read on every wake."
            ),
        },
        "max_output_tokens": {
            "kind": "int",
            "default": 1000,
            "hint": (
                "Upper bound on the output tokens of one model call in a wake; also used to reserve spend. Read on every wake."
            ),
        },
        "wake_deadline_seconds": {
            "kind": "int",
            "default": 60,
            "hint": ("Seconds one wake may run before its unfinished events are deferred. Read on every wake."),
        },
        "instance_concurrency": {
            "kind": "int",
            "default": 4,
            "hint": ("Most wakes running at the same time on the instance. Read on every sweep."),
        },
        "rules_max_chars": {
            "kind": "int",
            "default": 4000,
            "hint": (
                "Most characters of standing rules one person may keep for their personal agent. Read on every rule change."
            ),
        },
        "default_digest_time": {
            "kind": "string",
            "default": "08:00",
            "hint": (
                "Local time, HH:MM, of the daily digest for everyone who has not chosen their own. An invalid value falls back to 08:00. Read on every digest sweep, so a save applies without a restart."
            ),
        },
        "default_timezone": {
            "kind": "string",
            "default": "UTC",
            "hint": (
                "IANA time zone, e.g. Europe/Prague, of the daily digest for everyone who has not chosen their own. An invalid value falls back to UTC. Read on every digest sweep, so a save applies without a restart."
            ),
        },
        "include_groups": {
            "kind": "array",
            "item_kind": "string",
            "default": None,
            "hint": (
                "Group names whose members get the personal artifact agent. Empty means everyone. Names are case-insensitive; a name with no matching group is ignored. Read on every call."
            ),
        },
        "exclude_groups": {
            "kind": "array",
            "item_kind": "string",
            "default": None,
            "hint": (
                "Group names whose members do not get the personal artifact agent. Empty means nobody is excluded. Read on every call."
            ),
        },
        "group_precedence": {
            "kind": "select",
            "options": ["exclude", "include"],
            "default": _switch_default_path(("personal_agent", "group_precedence"), "exclude"),
            "hint": (
                "Which list wins for a person in both: exclude (default) keeps them out; include lets membership of an include group override the exclusion. With an empty include list exclusions always apply. Read on every call."
            ),
        },
    },
    "agents": {
        "run_start_deadline_seconds": {
            "kind": "int",
            "default": 900,
            "hint": (
                "Seconds a queued agent run may wait to start. A fresh run still queued after "
                "this long, counted from when it was accepted, is not started: its job fails "
                "with start_deadline_passed and the run closes failed. 0 = no deadline. Read on "
                "every run, so a save applies without a restart."
            ),
        },
        "agent_run_cancel_lock_timeout_ms": {
            "kind": "int",
            "default": 5000,
            "hint": (
                "Milliseconds a cancel escalation or a stop confirmation waits for an agent run's "
                "database row before giving up. The cancellation then stays requested and the sweep "
                "retries it. Read on every call, so a save applies without a restart."
            ),
        },
        "execution": {
            "kind": "object",
            "hint": "Bounds on what an agent's owner may set in its execution profile.",
            "fields": {
                "max_run_minutes_ceiling": {
                    "kind": "int",
                    "default": 30,
                    "hint": (
                        "Most minutes an agent's execution profile may set as max_run_minutes, how long one "
                        "agent API, schedule or trigger run may take (scout_runtime). Default 30, the instance's "
                        "existing run wait; 60 suits Scout Runs. A lower value clamps saved profiles at their "
                        "next run. Read on every run, so a save applies without a restart."
                    ),
                },
            },
        },
        "agent_run_cancel_teardown_deadline_seconds": {
            "kind": "int",
            "default": 20,
            "hint": (
                "Seconds a cancel escalation may spend destroying and verifying a sandbox while it "
                "holds the run's database row. Past it the escalation is abandoned, the run stays "
                "requested with its sandbox reference kept, and the sweep retries. Read on every "
                "call, so a save applies without a restart."
            ),
        },
    },
    "upload": {
        "local_md_max_bytes": {
            "kind": "int",
            "default": 1_048_576,
            "hint": (
                "Maximum UTF-8 bytes accepted for personal CLAUDE.local.md notes. Default "
                "1048576 (1 MiB). Larger files are skipped by agnes push with a warning. "
                "Read on every request; a save applies without a restart."
            ),
        },
    },
    "query": {
        "timeout_s": {
            "kind": "float",
            "default": 600,
            "hint": (
                "Seconds a query sent to /api/query may execute. Default 600; a non-positive "
                "or invalid value uses the default. Read on every request; a save applies "
                "without a restart. Remote engine limits can be shorter."
            ),
        },
        "max_sql_bytes": {
            "kind": "int",
            "default": 1_048_576,
            "hint": (
                "Largest SQL text, in bytes, that /api/query, /api/query/hybrid, /api/v2/scan "
                "(where and from_query) and an access-policy body accept. Longer text is refused "
                "with 413 sql_too_long before any parsing, so one oversized statement cannot tie up "
                "the server. Default 1048576 (1 MiB). Read on every request; a save applies without "
                "a restart."
            ),
        },
        "max_inspected_sql_bytes": {
            "kind": "int",
            "default": 262_144,
            "hint": (
                "Largest SQL text, in bytes, that is checked against access rules by parsing it. "
                "A longer statement is refused with 413 sql_too_long_to_inspect. Default 262144 "
                "(256 KiB); parsing 1 MiB costs about half a second and 50 MB of memory per request. "
                "Read on every request; a save applies without a restart."
            ),
        },
        "max_result_bytes": {
            "kind": "int",
            "default": 268_435_456,
            "hint": (
                "Approximate size, in bytes, of the rows one /api/query or /api/query/hybrid answer may "
                "carry. Agnes stops taking rows once the next one would pass it; the answer holds the rows "
                "that fit and says truncated: true, as when the row limit is reached. This bounds the copies "
                "Agnes builds and the response, not the engine's own result, which the row limit and "
                "query.timeout_s bound. Default 268435456 (256 MiB); a non-positive or invalid value uses "
                "the default. Read on every request; a save applies without a restart."
            ),
        },
    },
    "agent_runtime": {
        "file_link_ttl_s": {
            "kind": "int",
            "default": 600,
            "hint": (
                "Seconds a signed link to an agent-produced file stays valid "
                "(POST /api/v1/sessions/{session_id}/files/link and the agent_session_file_download "
                "MCP tool). Clamped to 60-86400; default 600. Read on every mint, so a save applies "
                "to the next link without a restart."
            ),
        },
    },
    "workflows": {
        "approval_ttl_hours": {
            "kind": "int",
            "default": 72,
            "hint": (
                "Hours a workflow approval stays open before it expires. An expired approval never approves. "
                "Clamped to 1-720; default 72. Read each time an approval is opened."
            ),
        },
        "email_reply_address_template": {
            "kind": "string",
            "default": "",
            "hint": (
                "Where replies to workflow emails are received: an address that contains {token}, for example "
                "agnes-replies+{token}@example.com, delivered to the reply mailbox. Empty means workflow emails "
                "carry no reply address and replies cannot be read. Read on every send."
            ),
        },
        "email_trusted_authserv_id": {
            "kind": "string",
            "default": "",
            "hint": (
                "The authserv-id your reply mailbox's mail server writes in Authentication-Results. A reply is "
                "accepted only when the topmost header with this id reports dmarc=pass. Empty means no reply is "
                "accepted. Read on every read of replies."
            ),
        },
        "approver_budget_usd": {
            "kind": "float",
            "default": 0.05,
            "hint": (
                "The most one approver-agent check of a workflow action may cost, in US dollars. An action whose "
                "text would cost more to check is denied without asking the approver. Default 0.05. Read on every check."
            ),
        },
    },
    "certified_queries": {
        "check_time": {
            "kind": "string",
            "default": "02:30",
            "hint": (
                "Time of day (HH:MM, UTC) when the daily sweep re-runs every certified query that an "
                "artifact uses. Only a daily time is accepted. A check counts as overdue after 26 hours, "
                "so moving the time later can leave a check overdue until the sweep next runs. Read on "
                "every scheduler reconcile (about a minute), no restart."
            ),
        },
    },
    "retention": {
        "web_journeys_days": {
            "kind": "int",
            "default": 90,
            "hint": (
                "How many days to keep web_journey_samples rows (client-measured "
                "web-chat journey timings) before the daily retention-prune "
                "sweep deletes them. 0 = keep forever. Read fresh by the sweep, so a "
                "save applies at the next run without a restart."
            ),
        },
        "session_transcripts_days": {
            "kind": "int",
            "default": 0,
            "hint": (
                "How many days to keep session transcripts (uploaded Claude Code sessions and "
                "the exported copies of chat conversations) after their last activity. The daily "
                "retention-prune sweep then deletes the file together with the usage, review and "
                "analysis rows derived from it; the chat conversation itself stays in its owner's "
                "history. 0 = keep forever. Read fresh by the sweep, so a save applies at the next "
                "run without a restart."
            ),
        },
        "daily_backups_days": {
            "kind": "int",
            "default": 8,
            "hint": (
                "How many daily state backups (the system.duckdb copy and, on a Postgres "
                "side-car, the pg_dump) the VM's agnes-db-backup job keeps under "
                "/data/backups/system-duckdb, the one it is about to take included: 1 keeps only "
                "the newest. The default of 8 matches the retention before this setting existed. "
                "Backups beyond the limit are removed BEFORE the new dump (always keeping the "
                "newest earlier one), and the limit is applied to the new one only once its "
                "restore canary passes, so lowering it frees space without ever leaving the "
                "instance with no verified backup. At least 1. Read by the job on "
                "every nightly run, so a save applies at the next run without a restart. Applies "
                "to instances deployed with the Terraform customer-instance module; other "
                "deployments run their own backups."
            ),
        },
    },
    # Only `code_review.model` and `status_bars.*`: `_validate_artifacts_section`
    # refuses every other `artifacts` key on save, and `enabled` (a locked
    # switch) is deliberately not declared, so the form never renders it.
    "artifacts": {
        "code_review": {
            "kind": "object",
            "hint": (
                "The security check a version must pass before per-reader live data "
                '("Each reader sees their own") reaches its script.'
            ),
            "fields": {
                "model": {
                    "kind": "string",
                    "default": "",
                    "hint": (
                        "Which AI model reviews a version's code before live data reaches "
                        "it. Pick one your AI provider offers, or keep Default to use the "
                        "model in the AI settings. Use Test model to check it answers; a "
                        "model that fails the test is not saved. Applies to the next check, "
                        "no restart."
                    ),
                },
            },
        },
        "editor_assistant": {
            "kind": "object",
            "hint": "The assistant in the browser editor: which model answers and how much one person may spend a day.",
            "fields": {
                "model": {
                    "kind": "string",
                    "default": "",
                    "hint": (
                        "Which AI model the editor assistant uses. Empty uses the model in the AI settings. "
                        "Read on every request, so a save applies immediately."
                    ),
                },
                "daily_limit_usd": {
                    "kind": "float",
                    "default": 2.0,
                    "hint": (
                        "The most one person can spend on the editor assistant per UTC day, in USD. A request "
                        "is held at its worst-case cost until it settles. Read on every request, so a save "
                        "applies immediately."
                    ),
                },
            },
        },
        "status_bars": {
            "kind": "object",
            "hint": ("The reader-host status bars shown on a published artifact (design 2026-09-25 §2)."),
            "fields": {
                "expiry_warning_days": {
                    "kind": "int",
                    "default": 14,
                    "hint": (
                        "How many calendar days (UTC) before an artifact's expiry date the "
                        '"Expires on {date}" bar starts showing. 0 disables the pre-expiry '
                        "warning only; the Expired bar still shows once the deadline is reached. "
                        "Read per request, so a save applies immediately."
                    ),
                },
                "draft": {
                    "kind": "string",
                    "default": "badge",
                    "hint": (
                        '"badge" (default): a draft artifact shows a small persistent "Draft" '
                        'badge that expands on click/Enter/Space. "full": the always-expanded '
                        "bar (the earlier look). Read per request, so a save applies immediately."
                    ),
                },
            },
        },
        "expiry_reminders": {
            "kind": "object",
            "hint": ("The scheduler's expiry-reminder pass (spec §1 Settings): default lead time and enforcement."),
            "fields": {
                "default_days": {
                    "kind": "int",
                    "default": 14,
                    "hint": (
                        "How many days before expires_at a final artifact's owner (and, if opted "
                        "in, its Editors) are reminded, when the artifact itself has no explicit "
                        "expiry_reminder_days. 1-365. Read per call, so a save applies immediately."
                    ),
                },
                "enforce": {
                    "kind": "bool",
                    "default": False,
                    "hint": (
                        "When on, every artifact uses this default regardless of its own "
                        "expiry_reminder_days; a settings write that changes the day count then "
                        "answers 409 expiry_reminder_enforced (the editor checkbox and agent stay "
                        "editable). Read per call, so a save applies immediately."
                    ),
                },
            },
        },
        "usage_telemetry": {
            "kind": "object",
            "hint": (
                "Workspace usage telemetry (OTLP/HTTP logs, design 2026-09-26 §2): how artifacts "
                "are used, sent to one collector endpoint for the whole workspace. The auth "
                "headers are a separate vault secret (PUT/DELETE "
                "/api/admin/artifacts/usage-telemetry/headers), never a field here."
            ),
            "fields": {
                "enabled": {
                    "kind": "bool",
                    "default": False,
                    "hint": "Off by default. Turning this on starts sending usage records to `endpoint`.",
                },
                "endpoint": {
                    "kind": "string",
                    "default": "",
                    "hint": (
                        "The full OTLP/HTTP logs URL, e.g. https://collector.example.com/v1/logs. "
                        "https only, SSRF-guarded like webhooks, re-validated on every send."
                    ),
                },
                "scope": {
                    "kind": "string",
                    "default": "all",
                    "hint": '"all" (default), "live" (only artifacts with live data) or "static".',
                },
                "include_identity": {
                    "kind": "bool",
                    "default": False,
                    "hint": (
                        "Off by default. When on, records carry the signed-in user's id/email/name. "
                        "Anonymous public-link reads never carry identity."
                    ),
                },
                "events": {
                    "kind": "bool",
                    "default": True,
                    "hint": (
                        "The live event stream (read/version/comment/sharing/lifecycle/refresh). "
                        "The daily summary is always sent while `enabled` is on, independent of this."
                    ),
                },
            },
        },
        "download_mode": {
            "kind": "select",
            "default": "redirect",
            "options": ["redirect", "stream"],
            "hint": (
                "How ?download=1 on a raw artifact is served. redirect sends the reader to a "
                "short-lived link on the object store; stream serves the file through Agnes, "
                "for stores readers cannot reach. Applies to the next download, no restart."
            ),
        },
        "external_access": {
            "kind": "select",
            "default": "allow",
            "options": ["allow", "deny"],
            "hint": (
                "deny turns off public links for every artifact on this instance: nobody can make "
                "an artifact public, and artifacts that already had a public link open only for "
                "signed-in people they are shared with. Switching back to allow restores those "
                "links. Applies to the next request, no restart."
            ),
        },
        "chat": {
            "kind": "object",
            "hint": (
                "Ask Agnes in artifacts: a companion chat a reader opens from the reader "
                "menu, grounded in the artifact. The instance switch for the whole feature; "
                "each artifact is then opted in by its Editors."
            ),
            "fields": {
                "enabled": {
                    "kind": "bool",
                    "default": False,
                    "hint": (
                        "Off by default. Turning this on lets Editors enable the chat per "
                        "artifact; with it off every per-artifact chat setting is refused. "
                        "Read per call, so a save applies immediately."
                    ),
                },
                "selection_images": {
                    "kind": "int",
                    "default": 3,
                    "hint": (
                        "How many canvas chart pictures one Region selection may send with the "
                        "reader's question, 1 to 3 (a Pick sends at most one). Pictures beyond "
                        "the limit are left out and the selection says so. Read per call, so a "
                        "save applies immediately."
                    ),
                },
            },
        },
        "reports": {
            "kind": "object",
            "hint": (
                "What a new report starts from: the design system and the document type that are "
                "recommended, applied when someone starts a report from the Artifact starter."
            ),
            "fields": {
                "recommended_design_system": {
                    "kind": "string",
                    "default": "",
                    "hint": (
                        "A design system as <slug or id>@<version>, for example brand@3. Empty means none. "
                        "Pinned to that version when a report is created, so changing it never restyles "
                        "existing reports. Read per call, so a save applies immediately."
                    ),
                },
                "recommended_content_system": {
                    "kind": "string",
                    "default": "",
                    "hint": (
                        "A document type as agnes/<slug>@<n> or <store item id>@<version>. Empty uses "
                        "agnes/decision-report@1. A writing style is refused. Pinned when a report is "
                        "created. Read per call, so a save applies immediately."
                    ),
                },
            },
        },
        "follows": {
            "kind": "object",
            "hint": "Artifact follows and the event feed behind the personal artifact agent.",
            "fields": {
                "max_per_user": {
                    "kind": "int",
                    "default": 500,
                    "hint": (
                        "Most active follows one person keeps. An automatic follow past the cap is skipped, "
                        "never an older one dropped. Read per call."
                    ),
                },
                "open_expiry_days": {
                    "kind": "int",
                    "default": 14,
                    "hint": "Days a follow created only by opening an artifact lasts. Read per call.",
                },
                "backfill_days": {
                    "kind": "int",
                    "default": 30,
                    "hint": (
                        "How far back a person's first follow looks for comments, replies, mentions and "
                        "shares to follow. Read per call."
                    ),
                },
                "events_retention_days": {
                    "kind": "int",
                    "default": 90,
                    "hint": "Days an artifact event is kept before the daily purge removes it. Read per call.",
                },
                "feed_scan_limit": {
                    "kind": "int",
                    "default": 1000,
                    "hint": "Most events one feed read scans before it returns. Read per call.",
                },
            },
        },
        "object_store": {
            "kind": "object",
            "hint": (
                "How an S3-compatible artifact store is reached; the gcs and local backends "
                "ignore the endpoint and region. The bucket and prefix are set in "
                "instance.yaml, because moving them strands every stored blob. The access key "
                "and secret key are a separate vault secret (PUT/DELETE "
                "/api/admin/artifacts/store-credentials), never a field here. An "
                "AGNES_ARTIFACTS_OBJECT_STORE_* environment variable, where a deployment still "
                "sets one, overrides the value saved here. Read per call; the store client "
                "rebuilds on the next request after a save."
            ),
            "fields": {
                "endpoint_url": {
                    "kind": "string",
                    "default": "",
                    "hint": (
                        "The S3 endpoint, e.g. https://storage.example.com for an on-prem "
                        "S3-compatible store. Empty uses the provider's default endpoint."
                    ),
                },
                "region": {
                    "kind": "string",
                    "default": "",
                    "hint": "The bucket's region. Empty when the store does not need one.",
                },
            },
        },
        "limits": {
            "kind": "object",
            "hint": "Size caps for artifacts.",
            "fields": {
                "form_response_max_bytes": {
                    "kind": "int",
                    "default": 32768,
                    "hint": (
                        "Largest answer, in bytes, a reader may send through an artifact's form "
                        "(1024 to 204800, the document-comment size cap). Read per call, so a save applies to the next answer."
                    ),
                },
                "viewer_query_concurrency_per_reader": {
                    "kind": "int",
                    "default": 4,
                    "hint": (
                        "Live-data queries one reader's refresh runs at once (1 to 16, and at most one fewer "
                        "than api.scan.max_concurrent_per_user). Read per refresh."
                    ),
                },
                "viewer_query_concurrency_total": {
                    "kind": "int",
                    "default": 8,
                    "hint": (
                        "Live-data queries all readers' refreshes run at once on this server process (1 to 64). "
                        "Higher loads reports faster and uses more memory and CPU. Read per refresh."
                    ),
                },
                "viewer_results_per_query": {
                    "kind": "int",
                    "default": 5,
                    "hint": (
                        "Recent per-reader results of each query that stay inspectable by id (1 to 50). Read per call."
                    ),
                },
                "max_working_copies_per_user": {
                    "kind": "int",
                    "default": 100,
                    "hint": (
                        "Most web-editor working copies one person may hold at once (1 to 10000). A person at the "
                        "cap deletes one before starting another. Read per call."
                    ),
                },
                "max_working_copy_bytes": {
                    "kind": "int",
                    "default": 31457280,
                    "hint": (
                        "Largest Markdown text of one working copy, in bytes (1024 to 104857600). A save over it "
                        "is refused; the built page is still held to max_html_bytes. Read per call."
                    ),
                },
                "max_rows_per_query": {
                    "kind": "int",
                    "default": 5000,
                    "hint": (
                        "Most rows one live-data query of an artifact returns (1 to 50000). A query without "
                        "its own max_rows gets this many; a declared max_rows is clamped to it. Read per call."
                    ),
                },
                "max_result_bytes": {
                    "kind": "int",
                    "default": 5242880,
                    "hint": (
                        "Largest stored live-data result, in bytes (65536 to 33554432). A larger result is "
                        "refused as result_too_large. Read per call."
                    ),
                },
                "max_refreshes_per_day": {
                    "kind": "int",
                    "default": 500,
                    "hint": (
                        "Refreshes one artifact may run per day, all readers and both data modes combined; "
                        "every filtered run counts as one. 0 disables the cap. Read per call."
                    ),
                },
                "max_filtered_runs_per_hour": {
                    "kind": "int",
                    "default": 60,
                    "hint": (
                        "Filtered runs of verified-metric entries one artifact may start per hour, "
                        "cache hits not counted. 0 disables the cap. Read per call."
                    ),
                },
                "max_filtered_runs_per_identity_per_hour": {
                    "kind": "int",
                    "default": 300,
                    "hint": (
                        "Filtered runs one data identity (the artifact's backing account, or a viewer) may start "
                        "per hour across all artifacts. 0 disables the cap. Read per call."
                    ),
                },
                "max_filtered_cache_bytes_per_artifact": {
                    "kind": "int",
                    "default": 33554432,
                    "hint": (
                        "Bytes of filtered results one artifact may hold in the cache at a time; past it new "
                        "filtered runs wait. 0 disables the cap. Read per call."
                    ),
                },
                "action_approval_ttl_seconds": {
                    "kind": "int",
                    "default": 300,
                    "hint": (
                        "How long the reader has to allow the one external change a report action asks to make "
                        "(30 to 3600 seconds). After that the approval is void and the change is not made. "
                        "Read per call."
                    ),
                },
                "action_call_max_bytes": {
                    "kind": "int",
                    "default": 16384,
                    "hint": (
                        "Largest external change, in bytes of arguments, a report action may ask the reader to "
                        "approve (1024 to 262144). A larger call is refused, never shortened. Read per call."
                    ),
                },
            },
        },
    },
    "session_analysis": {
        "enabled": {
            "kind": "bool",
            "default": _flag_default("session_analysis", "enabled", False),
            "hint": (
                "Conversation facet extraction — distills every conversation, chat "
                "and uploaded analyst session alike, into PII-free facets (task "
                "category, outcome, success verdict) aggregated at "
                "/admin/session-analysis. OFF by default because it COSTS ONE LLM "
                "CALL PER CONVERSATION: turning it on starts a pass over existing "
                "history, so price it first at POST "
                "/api/admin/session-analysis/backfill/estimate. Postgres-only. "
                "The scheduler picks up a change within about a minute, "
                'and the page\'s "Run now" button processes a batch immediately.'
            ),
        },
        # The four knobs below are declared for a reason beyond completeness:
        # registering ANY known field for a section suppresses the generic
        # JSON-bootstrap textarea the panel offers an all-unset section. With
        # `enabled` alone declared, the toggle would have been the only thing
        # an admin could reach — so the one field the help text calls the cost
        # control would have had no UI at all, on exactly the fresh instance
        # where pinning it before the first (charged) pass matters most.
        "model": {
            "kind": "string",
            "default": "",
            "hint": (
                "Model for facet extraction. BLANK INHERITS `ai.model` above, "
                "which may be a frontier model — it is not a cheap default. "
                "This feature makes one call per conversation, so pinning a "
                "small structured-extraction model here is the cost control. "
                "Only applies when an `ai:` block exists; built from env "
                "credentials alone the extractor keeps its own default and "
                "logs that the pin could not be applied. "
                "/admin/session-analysis shows the model that actually "
                "resolved."
            ),
        },
        "corpora": {
            "kind": "array",
            "item_kind": "string",
            "hint": (
                "Which conversation corpora to analyse: `chat` (web chat, "
                "Slack, Telegram, the agent API) and/or `analyst` (uploaded "
                "Claude Code session JSONL). Empty or absent means BOTH. Each "
                "enabled corpus registers its own scheduler row."
            ),
        },
        "interval": {
            "kind": "string",
            "hint": (
                "How often each enabled corpus is swept, as a duration: "
                "`1 day`, `1 week`, `12h`, `90m`. A bare number means "
                "minutes. Clamped 5 minutes to 1 week; the default is "
                "hourly. Wins over `interval_minutes` when both are set. "
                "The scheduler re-reads it every minute, so a change "
                "applies within about a minute."
            ),
        },
        "interval_minutes": {
            "kind": "int",
            "default": _session_analysis_default("interval_minutes"),
            "hint": (
                "The same cadence as `interval`, in minutes — kept working "
                "for configs that predate the duration vocabulary. Prefer "
                "`interval`, which can say `1 week`. Clamped 5-10080."
            ),
        },
        "max_conversations_per_run": {
            "kind": "int",
            "default": _session_analysis_default("max_conversations_per_run"),
            "hint": (
                "Ceiling on conversations processed in ONE pass, per corpus — "
                "the spend limit on a single tick, since each conversation is "
                "one LLM call. Clamped 1-10000. The platform-wide "
                "SESSION_PROCESSOR_MAX_PER_RUN still applies to the analyst "
                "corpus; the tighter of the two wins."
            ),
        },
        "quiet_window_enabled": {
            "kind": "bool",
            "default": _flag_default("session_analysis", "quiet_window_enabled", False),
            "hint": (
                "Honour `quiet_minutes`. Off: chat conversations are analysed after the 5-minute wait, "
                "whatever `quiet_minutes` says."
            ),
        },
        "quiet_minutes": {
            "kind": "int",
            "default": _session_analysis_default("quiet_minutes"),
            "hint": (
                "How long a chat conversation must have had no new message before it is analysed. A "
                "conversation that goes quiet and then continues is analysed again, one AI call each "
                "time, so a longer wait merges bursts of one conversation into one call. Clamped "
                "5-1440 minutes; the default is the 5-minute floor."
            ),
        },
        "max_concurrent": {
            "kind": "int",
            "default": _session_analysis_default("max_concurrent"),
            "hint": (
                "Extractions in flight at once within a pass. Clamped 1-32. "
                "Raising it shortens a tick but concentrates load on the LLM "
                "provider, where the rate limit is shared with every other "
                "workload on this instance."
            ),
        },
        "clustering": {
            "kind": "object",
            "hint": (
                "Leaf-topic clustering over the facets above — the Topics section of "
                "/admin/session-analysis. Makes NO LLM calls of its own (the embedding "
                "model is self-hosted and KMeans is local), but it REQUIRES the "
                "`agnes[embeddings]` extra (in the standard image) for bge-small and "
                "scikit-learn, and it does nothing until `enabled` above is on too. "
                "The scheduler registers its row within about a minute of turning this on."
            ),
            "fields": {
                "enabled": {
                    "kind": "bool",
                    "default": _flag_default_path(("session_analysis", "clustering", "enabled"), True),
                    "hint": (
                        "Leaf-topic clustering. On by default: without the "
                        "`agnes[embeddings]` extra the page reports exactly that and no "
                        "job does any work. Turn it off to keep facets without topics."
                    ),
                },
                "cold_refit_interval_days": {
                    "kind": "int",
                    "default": 30,
                    "hint": (
                        "Days between cold refits. Routine refits start from the current "
                        "topics so they stay stable; a cold refit starts from scratch so early "
                        "topics cannot lock in. Clamped 1-3650. Read on every fit, no restart."
                    ),
                },
            },
        },
        "taxonomy": {
            "kind": "object",
            "hint": (
                "Conversation taxonomy: how each fit's clusters are matched to the durable "
                "Conversation Topics, so Topics keep their identity across refits. "
                "Runs whenever clustering runs; no LLM calls."
            ),
            "fields": {
                "match_threshold": {
                    "kind": "float",
                    "default": 0.95,
                    "hint": (
                        "Lowest centroid cosine at which a new cluster keeps an existing "
                        "Conversation Topic. Neighbouring Topics sit at 0.88-0.91, so lowering "
                        "this merges different work. Clamped 0.5-1.0. Read on every fit."
                    ),
                },
                "retire_after_cold_refits": {
                    "kind": "int",
                    "default": 2,
                    "hint": (
                        "Consecutive cold refits a Conversation Topic may go unmatched before it "
                        "is retired. Until then it is dormant and can come back. Clamped 1-100."
                    ),
                },
                "model": {
                    "kind": "string",
                    "default": "",
                    "hint": (
                        "Model that names Conversation Topics and groups them into Conversation Categories "
                        "and Themes. Blank uses session_analysis.model, then the ai: block's model. "
                        "Read on every naming run."
                    ),
                },
                "rename_check_below": {
                    "kind": "float",
                    "default": 0.92,
                    "hint": (
                        "When a named Conversation Topic's centroid has moved below this cosine from where it "
                        "was named, the next naming run asks whether the name still fits. Clamped 0.5-1.0."
                    ),
                },
                "max_naming_calls_per_run": {
                    "kind": "int",
                    "default": 200,
                    "hint": (
                        "Most LLM calls one naming run makes. Conversation Topics over the cap wait for the "
                        "next run. 0 names nothing. Clamped 0-10000."
                    ),
                },
                "max_new_categories_per_run": {
                    "kind": "int",
                    "default": 3,
                    "hint": (
                        "Most new Conversation Categories one naming run may add. A proposal over the cap goes "
                        "to the closest existing Category. Clamped 0-100. Does not limit the first grouping."
                    ),
                },
                "max_new_themes_per_run": {
                    "kind": "int",
                    "default": 1,
                    "hint": (
                        "Most new Conversation Themes one naming run may add. A proposal over the cap goes to "
                        "the closest existing Theme. Clamped 0-50. Does not limit the first grouping."
                    ),
                },
                "induction_max_topics": {
                    "kind": "int",
                    "default": 400,
                    "hint": (
                        "Most Conversation Topics sent in one grouping call. Above it, Topics are grouped in "
                        "batches of similar Topics, then the batches' Categories are reconciled. Clamped 20-5000."
                    ),
                },
                "naming_backfill_threshold": {
                    "kind": "float",
                    "default": 0.10,
                    "hint": (
                        "While more than this share of analysed conversations still lack a current embedding, "
                        "naming waits and the previous names stay. Clamped 0.0-1.0."
                    ),
                },
            },
        },
        "hierarchy": {
            "kind": "object",
            "hint": (
                "The Conversation Theme, Category and Topic hierarchy on /admin/session-analysis, "
                "with each node's health, what changed, the drill-through and its admin edits, and "
                "the Theme, Topic and text search filters on the Conversations tab."
            ),
            "fields": {
                "enabled": {
                    "kind": "bool",
                    "default": _flag_default_path(("session_analysis", "hierarchy", "enabled"), False),
                    "hint": "Off by default. Applies on the next page load, no restart.",
                },
            },
        },
        "failure_issues": {
            "kind": "object",
            "hint": (
                "Files recurring tool failures and capability gaps as issue reports in "
                "/admin/issues, mirrored to the support tracker when one is configured. A daily "
                "job, no LLM calls. Nothing happens until `enabled` above is on too."
            ),
            "fields": {
                "enabled": {
                    "kind": "bool",
                    "default": _flag_default_path(("session_analysis", "failure_issues", "enabled"), False),
                    "hint": "Off by default. The scheduler registers the daily job within about a minute of turning this on.",
                },
                "min_conversations": {
                    "kind": "int",
                    "default": 3,
                    "hint": "Failing conversations about one tool or gap, within the window, before an issue is filed. Clamped 1-10000.",
                },
                "min_users": {
                    "kind": "int",
                    "default": 2,
                    "hint": "Distinct users among those conversations before an issue is filed. Clamped 1-1000.",
                },
                "window_days": {
                    "kind": "int",
                    "default": 14,
                    "hint": "How many days back a run looks for failing conversations. Clamped 1-365.",
                },
                "max_sessions_per_update": {
                    "kind": "int",
                    "default": 25,
                    "hint": "Most conversation links one issue or comment lists; the rest are counted. Clamped 1-200.",
                },
            },
        },
        "findings": {
            "kind": "object",
            "hint": (
                "Topic Findings: a daily job that flags Conversation Topics and Categories where work keeps "
                "failing, knowledge keeps being missed or people keep teaching the assistant. No LLM calls. "
                "Needs Conversation Topics. Nothing happens until `enabled` above is on too."
            ),
            "fields": {
                "enabled": {
                    "kind": "bool",
                    "default": _flag_default_path(("session_analysis", "findings", "enabled"), False),
                    "hint": "Off by default. The scheduler registers the daily job within about a minute of turning this on.",
                },
                "window_days": {
                    "kind": "int",
                    "default": 30,
                    "hint": "How many days of conversations each run evaluates; a finding resolves itself once its condition has stayed clear this long. Clamped 1-365.",
                },
                "low_success_gap_points": {
                    "kind": "float",
                    "default": 15.0,
                    "hint": "Low success: how many percentage points a Topic's success rate must sit below the instance's. Clamped 1-100.",
                },
                "low_success_min_conversations": {
                    "kind": "int",
                    "default": 20,
                    "hint": "Low success: conversations in the Topic within the window. Clamped 1-100000.",
                },
                "low_success_min_users": {
                    "kind": "int",
                    "default": 3,
                    "hint": "Low success: distinct people among those conversations. Clamped 1-10000.",
                },
                "low_success_min_behavioral_share": {
                    "kind": "float",
                    "default": 0.6,
                    "hint": "Low success: the share of failures that are behavioural rather than technical. Clamped 0-1.",
                },
                "missing_knowledge_min_signals": {
                    "kind": "int",
                    "default": 3,
                    "hint": "Recurring missing knowledge: knowledge_missing signals in the Topic within the window. Clamped 1-100000.",
                },
                "missing_knowledge_min_users": {
                    "kind": "int",
                    "default": 2,
                    "hint": "Recurring missing knowledge: distinct people those signals come from. Clamped 1-10000.",
                },
                "teaching_rate_multiple": {
                    "kind": "float",
                    "default": 2.0,
                    "hint": "Repeated teaching: how many times the instance's taught-or-corrected signals per conversation a Topic must reach. Clamped 1-100.",
                },
                "teaching_min_users": {
                    "kind": "int",
                    "default": 3,
                    "hint": "Repeated teaching: distinct people teaching or correcting in the Topic. Clamped 1-10000.",
                },
                "agent": {
                    "kind": "object",
                    "hint": (
                        "Agent findings: the same daily job also flags a named agent whose conversations succeed "
                        "well below the rest of the instance on the same Topics. Needs "
                        "`features.agent_instruction_proposals` on. The floors on people, Topics and one person's "
                        "share can be made stricter, never looser."
                    ),
                    "fields": {
                        "gap_points": {
                            "kind": "float",
                            "default": 15.0,
                            "hint": "Percentage points below the rest of the instance on the same Topics. Clamped 1-100.",
                        },
                        "min_conversations": {
                            "kind": "int",
                            "default": 20,
                            "hint": "The agent's conversations within the window. Clamped 1-100000.",
                        },
                        "min_users": {
                            "kind": "int",
                            "default": 3,
                            "hint": "Distinct people among them, and behind the failures. Clamped 3-10000.",
                        },
                        "min_behavioral_share": {
                            "kind": "float",
                            "default": 0.6,
                            "hint": "Share of failures that are misunderstanding, incomplete or poor answers. Clamped 0-1.",
                        },
                        "min_topics": {
                            "kind": "int",
                            "default": 2,
                            "hint": "Topics the failures must span before an Instruction Proposal. Clamped 2-1000.",
                        },
                        "min_failures_per_topic": {
                            "kind": "int",
                            "default": 2,
                            "hint": "Behavioural failures a Topic needs to count towards that span. Clamped 1-100000.",
                        },
                        "max_person_share": {
                            "kind": "float",
                            "default": 0.333,
                            "hint": "Largest share of the failures one person may hold. Clamped 0.05-0.333.",
                        },
                    },
                },
            },
        },
        "skill_proposals": {
            "kind": "object",
            "hint": (
                "Skill proposals: a daily job that reads each open low-success Topic Finding, decides whether its "
                "failures are procedural and, when they are, drafts a skill for an admin to review on the "
                "Improvement page. One LLM call per finding. Nothing is applied. Needs Topic Findings on."
            ),
            "fields": {
                "enabled": {
                    "kind": "bool",
                    "default": _flag_default_path(("session_analysis", "skill_proposals", "enabled"), False),
                    "hint": "Off by default. Drafting runs after each Topic Findings run.",
                },
            },
        },
    },
    "semantic_layer": {
        "annotations_enabled": {
            "kind": "bool",
            "default": _flag_default("semantic_layer", "annotations_enabled", False),
            "hint": "Merge approved semantic annotations into every reader of a source-owned semantic model.",
        },
    },
    "memory": {
        "rules_budget_tokens": {
            "kind": "int",
            "default": 15000,
            "hint": (
                "Total size, in tokens (about four characters each), of the memory delivered to one chat "
                "session: the organisation's items, the person's notes and the agent's notes together. "
                "Between 0 and 200000. Applies to the next chat session, no restart."
            ),
        },
        "rules_share_organisation": {
            "kind": "float",
            "default": 0.4,
            "hint": "Part of the memory budget kept for the organisation's items, from 0 to 1. Unused room goes to the others.",
        },
        "rules_share_personal": {
            "kind": "float",
            "default": 0.4,
            "hint": "Part of the memory budget kept for the person's own notes, from 0 to 1. Unused room goes to the others.",
        },
        "rules_share_agent": {
            "kind": "float",
            "default": 0.2,
            "hint": "Part of the memory budget kept for the agent's notes, from 0 to 1. Unused room goes to the others.",
        },
        "rules_share_repository": {
            "kind": "float",
            "default": 0.5,
            "hint": (
                "Part of the personal share kept for notes drawn from the person's Personal Knowledge Repository, "
                "from 0 to 1. The rest stays for the notes the person saved themselves; room either part leaves "
                "unused goes to the other. Read on every conversation start."
            ),
        },
        "promotion_enabled": {
            "kind": "bool",
            "default": _flag_default("memory", "promotion_enabled", False),
            "hint": (
                "Let a note's owner suggest it for everyone: a drafted, generalised statement goes to the "
                "organisation's reviewers and the note stays theirs. Needs corporate memory and session "
                "analysis. Off: suggesting and drafting answer 404; a suggestion already sent can still be "
                "withdrawn. Applies at once, no restart."
            ),
        },
    },
    "company_decisions": {
        "enabled": {
            "kind": "bool",
            "default": _flag_default("company_decisions", "enabled", False),
            "hint": "Turn on the company decision log. Postgres-only.",
        },
        "bundle_token_budget": {
            "kind": "int",
            "default": 4000,
            "hint": (
                "Largest size, in tokens (about four characters each), of the decisions file delivered "
                "to an agent. Between 500 and 50000. Decisions that do not fit are listed by title, then "
                "counted. Applies to the next sync or chat session, no restart."
            ),
        },
        "request_file_per_minute": {
            "kind": "int",
            "default": 6,
            "hint": (
                "How many decision requests one person (or their agents) may file a minute. "
                "Between 1 and 120. Applies at once, no restart."
            ),
        },
    },
    "corporate_memory_v2": {
        "enabled": {
            "kind": "bool",
            "default": _flag_default("corporate_memory_v2", "enabled", False),
            "hint": (
                "The rebuilt corporate memory. When on, session analysis records what users "
                "teach, correct or find missing as memory signals, listed at "
                "GET /api/memory/signals. Costs one LLM call per lesson found. Needs session "
                "analysis on. Postgres-only. Takes effect on the next extraction, no restart. "
                "Turning it on runs session analysis over existing history once more (facet "
                "prompt version 2), which is how signals are captured from past conversations; "
                "turning it off again triggers no new analysis. While off, no corporate memory "
                "is delivered."
            ),
        },
        "model": {
            "kind": "string",
            "default": "",
            "hint": (
                "Model for the memory signal pass, the improvement agent and memory-check drafting. "
                "Blank: claude-haiku-5-5 when the AI provider is Anthropic or Vertex, falling back to the "
                "session analysis model for the run when the provider reports Haiku 5.5 unavailable; with an "
                "OpenAI-compatible provider, the session analysis model. A model set here is used as is, "
                "with no fallback. Read on every run, no restart."
            ),
        },
        "approval_policy": {
            "kind": "select",
            "options": ["review", "auto"],
            "default": "review",
            "hint": (
                "Who applies a memory proposal. review (default): a person decides every one. "
                "Under auto, a create or update proposal is applied without a person only when "
                "its memory check verified it, at least min_distinct_users people support it, it "
                "names one domain and its audience is not narrower than everyone. A conflict applies without "
                "a reviewer only when a decision owner of every domain it touches wrote and confirmed the "
                "newer statement themselves, its memory check verified it, it names one domain and it reaches "
                "everyone; every other conflict and every retirement waits for a person."
            ),
        },
        "min_distinct_users": {
            "kind": "int",
            "default": 2,
            "hint": "Under auto: how many different users' conversations must support a proposal. Clamped 1-50.",
        },
        "check_daily_budget_usd": {
            "kind": "float",
            "default": 5.0,
            "hint": "USD per UTC day for memory checks (drafting and check runs). 0 runs no checks, so every proposal waits for a person. Clamped 0-1000.",
        },
        "check_runs_per_arm": {
            "kind": "int",
            "default": 3,
            "hint": "How many times each memory check runs without and with the proposal. Clamped 1-10.",
        },
        "check_margin": {
            "kind": "float",
            "default": 0.5,
            "hint": "How much higher the pass rate with the proposal must be than without it for the proposal to count as verified. Clamped 0.1-1.0.",
        },
        "check_parallel_attempts": {
            "kind": "int",
            "default": 4,
            "hint": "How many memory-check attempts of one proposal run at the same time. The check runner may hold this many chat sessions at once, above chat.concurrency_per_user. Clamped 1-16.",
        },
        "recheck_interval_days": {
            "kind": "int",
            "default": 14,
            "hint": "Re-run each memory item's checks this often, within the daily check budget. 0 runs re-checks only when one is requested (an edited approval, a withdrawn Kai note). Clamped 0-365.",
        },
        "stale_after_days": {
            "kind": "int",
            "default": 90,
            "hint": "Propose retiring a memory item nobody used and no re-check verified for this many days. A person decides each proposal. 0 never proposes it. Clamped 0-3650.",
        },
        "trust_upstream_approval": {
            "kind": "bool",
            "default": False,
            "hint": (
                "Apply a note a Keboola Kai project already approved without a person. Only a create or "
                "update of a verified memory that names exactly one domain (the memory domain tagged to "
                "the connection) and conflicts with nothing is applied; distinct-user support and "
                "approval_policy are not consulted. Everything else still waits for a person."
            ),
        },
        "check_early_stop": {
            "kind": "bool",
            "default": False,
            "hint": (
                "Stop a memory check once the proposal can no longer be verified, instead of running every "
                "remaining attempt and the neighbouring-item checks."
            ),
        },
        "settle_unproven": {
            "kind": "bool",
            "default": False,
            "hint": (
                "Under approval_policy: auto, settle proposals whose checks show no gain: a new item the "
                "assistant already answers right without closes as already known, and checks that fail with "
                "and without it are drafted again once before the proposal waits for a person."
            ),
        },
        "proposal_merge": {
            "kind": "bool",
            "default": False,
            "hint": (
                "Keep one piece of knowledge in one proposal: combine knowledge about the same task into the "
                "open proposal of the same domain and scope, and let reviewers merge two waiting proposals."
            ),
        },
    },
    "wallet": {
        "enabled": {
            "kind": "bool",
            "default": False,
            "hint": "Agent Wallet: let agents pay x402 services within a Spending Mandate. Gates new spending authority only. Experimental - off by default.",
        },
        "network": {
            "kind": "select",
            "options": list(WALLET_NETWORK_KEYS),
            "default": "base-sepolia",
            "hint": "Network of the next wallet: base-sepolia (test USDC) or base (mainnet, real USDC). Applies at the next key set; the live wallet keeps its network.",
        },
        "intent_check_enabled": {
            "kind": "bool",
            "default": True,
            "hint": "Compare each purchase with the Spending Mandate's task before signing; refuse a mismatch.",
        },
        "authorization_validity_seconds": {
            "kind": "int",
            "default": 900,
            "hint": "Longest time a merchant can collect a payment the wallet signs. The wallet uses the merchant's maxTimeoutSeconds (60 if unset), up to this value. Applies to payments signed after the change. A whole number of seconds above 0.",
        },
        "reserved_lease_seconds": {
            "kind": "int",
            "default": 60,
            "hint": "How long a reserved Wallet Purchase holds its amount before it is released.",
        },
        "duplicate_window_seconds": {
            "kind": "int",
            "default": 600,
            "hint": "Window in which an identical request to the same Merchant counts as a duplicate.",
        },
        "max_purchase_usd": {
            "kind": "string",
            "default": "5",
            "hint": "Instance-wide cap for one Wallet Purchase, in USD as a decimal string.",
        },
        "request_timeout_seconds": {
            "kind": "int",
            "default": 30,
            "hint": "Timeout for the outbound purchase request.",
        },
        "manifest_refetch_seconds": {
            "kind": "int",
            "default": 60,
            "hint": "When a price is above a Merchant's published maximum read earlier, its manifest is read again before the purchase is refused, at most once per this many seconds per Merchant. 0 turns the re-read off.",
        },
        "low_balance_usd": {
            "kind": "string",
            "default": "10",
            "hint": "Balance in USD below which the wallet is flagged as low.",
        },
        "unresolved_alert_minutes": {
            "kind": "int",
            "default": 15,
            "hint": "Minutes a signed Wallet Purchase may stay unresolved before an alert.",
        },
        "reconciliation_stale_minutes": {
            "kind": "int",
            "default": 30,
            "hint": "Minutes since the last chain check, or since the last block it checked, after which reconciliation shows as delayed.",
        },
        "reconciliation_urgent_minutes": {
            "kind": "int",
            "default": 240,
            "hint": "Minutes reconciliation may lag behind the chain before the delay is flagged as urgent.",
        },
        "attention_window_days": {
            "kind": "int",
            "default": 7,
            "hint": "Days of unexplained outflows the wallet overview keeps flagging for attention.",
        },
        "intent_check_timeout_seconds": {
            "kind": "int",
            "default": 15,
            "hint": "Timeout for the intent-check model call.",
        },
        "discovery_url": {
            "kind": "string",
            "default": "https://api.cdp.coinbase.com/platform/v2/x402/discovery/resources",
            "hint": "x402 discovery catalog copied hourly by the wallet-catalog-sync job while the wallet is on, and searched by `agnes wallet discover` and the wallet_discover tool (public, no credentials). Must be a public https host; private and internal addresses are refused. To keep discovery traffic off the internet, block the host (searches then answer from the last copy) or leave the wallet off.",
        },
        "access_call_timeout_seconds": {
            "kind": "int",
            "default": 60,
            "hint": "Timeout for one tool call through a Purchased Access.",
        },
        "access_provision_timeout_seconds": {
            "kind": "int",
            "default": 30,
            "hint": "Timeout for checking a newly bought Purchased Access before it is activated.",
        },
        "access_max_result_bytes": {
            "kind": "int",
            "default": 1048576,
            "hint": "Largest tool result, in bytes, a Purchased Access call returns to the caller.",
        },
        "access_max_receive_bytes": {
            "kind": "int",
            "default": 4194304,
            "hint": "Most bytes received from the Merchant per response stream of a Purchased Access call.",
        },
        "access_rate_limit_per_minute": {
            "kind": "int",
            "default": 30,
            "hint": "Calls per minute one person (and their agents) may make through one Purchased Access.",
        },
        "access_expiry_notice_hours": {
            "kind": "int",
            "default": 48,
            "hint": "Hours before a Purchased Access expires that its managers are told.",
        },
        "access_low_balance_usd": {
            "kind": "string",
            "default": "0.5",
            "hint": "Merchant-reported balance in USD below which a Purchased Access is flagged as low.",
        },
        "access_balance_poll_minutes": {
            "kind": "int",
            "default": 60,
            "hint": "Minutes between balance checks of each active Purchased Access.",
        },
        "access_recovery_retention_days": {
            "kind": "int",
            "default": 15,
            "hint": "Days the encrypted recovery copy of a purchase response is kept when provisioning did not finish.",
        },
        "access_usage_unknown_after_seconds": {
            "kind": "int",
            "default": 300,
            "hint": "Seconds after which a dispatched call without a recorded outcome counts as unknown in Access Usage.",
        },
        "access_operation_lease_seconds": {
            "kind": "int",
            "default": 120,
            "hint": "How long a purchase, renewal or reprovision holds the single provisioning slot of a Purchased Access.",
        },
        "export_max_concurrent": {
            "kind": "int",
            "default": 4,
            "hint": "How many wallet CSV exports (purchases, ledger) one server process streams at once; more are refused with 429 export_busy.",
        },
        "export_timeout_seconds": {
            "kind": "int",
            "default": 120,
            "hint": "Longest a wallet CSV export may wait on one database read or on a stalled download before it is cut off.",
        },
    },
    "push": {
        "apns": {
            "kind": "object",
            "hint": "Push notifications to the Agnes iPhone app through Apple's push service.",
            "fields": {
                "enabled": {
                    "kind": "bool",
                    "default": False,
                    "hint": (
                        "Send a push notification to a person's registered iPhone when an answer is ready or an approval or question is "
                        "waiting for them. Needs the team ID, the key IDs and the signing keys below. Off by default."
                    ),
                },
                "team_id": {
                    "kind": "string",
                    "hint": "Apple Developer team ID that owns the signing keys. Read on every send.",
                },
                "topic": {
                    "kind": "string",
                    "default": "com.keboola.agnes.ios",
                    "hint": (
                        "Bundle ID of the iPhone app build your devices run. A push is delivered only to a build "
                        "signed with this bundle ID."
                    ),
                },
                "sandbox_key_id": {
                    "kind": "string",
                    "hint": "Key ID of the APNs signing key used for development builds. Its .p8 key goes in the vault.",
                },
                "production_key_id": {
                    "kind": "string",
                    "hint": "Key ID of the APNs signing key used for App Store and TestFlight builds. Its .p8 key goes in the vault.",
                },
            },
        },
        "max_devices_per_user": {
            "kind": "int",
            "default": 10,
            "hint": "Most iPhones one person can have registered for push notifications at once.",
        },
        "registrations_per_hour": {
            "kind": "int",
            "default": 30,
            "hint": "Most device registrations one person can make per hour.",
        },
    },
    "voice": {
        "enabled": {
            "kind": "bool",
            "default": False,
            "hint": "Voice calls to agents from the /agents page and by phone. Needs the voice secrets below. Experimental - off by default.",
        },
        "provider": {
            "kind": "select",
            "options": ["gemini"],
            "default": "gemini",
            "hint": "Speech-to-speech provider. Only gemini is supported.",
        },
        "model": {
            "kind": "string",
            "default": "gemini-3.1-flash-live-preview",
            "hint": "Gemini Live model used for calls.",
        },
        "api_version": {
            "kind": "string",
            "default": "v1beta",
            "hint": "Gemini Live API version the model is served on.",
        },
        "max_concurrent_calls": {
            "kind": "int",
            "default": 20,
            "hint": "Most calls running at once on this instance.",
        },
        "agent_max_concurrent_calls": {
            "kind": "int",
            "default": 10,
            "hint": "Most calls running at once with one agent.",
        },
        "max_call_minutes": {
            "kind": "int",
            "default": 20,
            "hint": "Longest one call may last; the call ends when it is reached.",
        },
        "agent_monthly_minutes": {
            "kind": "int",
            "default": 600,
            "hint": "Call minutes one agent may use per calendar month.",
        },
        "user_daily_minutes": {
            "kind": "int",
            "default": 60,
            "hint": "Call minutes one user may use per day.",
        },
        "default_voice": {
            "kind": "string",
            "default": "Kore",
            "hint": "Voice an agent speaks with unless its own voice settings name another.",
        },
        "say_voice_follow_agent": {
            "kind": "bool",
            "default": False,
            "hint": "Speak a workflow call's opening lines in the same voice the agent talks with, when Twilio offers it for the call's language (not Czech).",
        },
        "transcription_language_hint": {
            "kind": "bool",
            "default": False,
            "hint": "Tell the speech recogniser which language a phone call is in so Czech is transcribed as Czech. Applies to every phone and browser voice call. Turn off if calls fail to connect.",
        },
        "enrolment_from_number": {
            "kind": "string",
            "default": "",
            "hint": "E.164 number that places the phone-number verification call. Empty turns phone-number enrolment off.",
        },
        "switchboard_number": {
            "kind": "string",
            "default": "",
            "hint": (
                "E.164 Twilio number that answers as the switchboard: callers type an agent's four-digit "
                "extension. Its Twilio webhook is the same incoming URL as an agent's number. Empty turns it off."
            ),
        },
        "connect_timeout_s": {
            "kind": "int",
            "default": 5,
            "hint": "Seconds to wait for the voice provider to accept a call before it is refused.",
        },
        "drain_timeout_s": {
            "kind": "int",
            "default": 120,
            "hint": "Seconds a stopping gateway lets running calls finish before it ends them.",
        },
        "context_turns": {
            "kind": "int",
            "default": 12,
            "hint": "How many of the latest chat messages the voice agent hears about when a call starts from an open chat.",
        },
        "context_max_chars": {
            "kind": "int",
            "default": 6000,
            "hint": "Upper bound on the characters of chat history given to the voice agent when a call starts from an open chat.",
        },
        "outbound": {
            "kind": "object",
            "hint": "Calls a workflow places with the phone.call action. Read on every call.",
            "fields": {
                "max_calls_per_day": {
                    "kind": "int",
                    "default": 20,
                    "hint": "Most calls the instance may start in 24 hours, counting unanswered and uncertain ones.",
                },
                "telephony_usd_per_minute": {
                    "kind": "float",
                    "default": 0.15,
                    "hint": (
                        "Telephony allowance in US dollars per minute that a call reserves in the workflow budget "
                        "before it is placed. The real Twilio price replaces it once Twilio reports it."
                    ),
                },
            },
        },
    },
    "graph": {
        "enabled": {
            "kind": "bool",
            "default": bool(_renamed_knob_default(("graph", "enabled"), False)),
            "hint": (
                "Node graph over Collections — typed subjects (facts/edges) extracted "
                "from Collections documents, each claim carrying its evidencing "
                "document, verbatim quote and date. Gates the whole /api/graph* router "
                "(404 when off). Postgres-only (A3 ratchet) — a DuckDB-backed instance "
                "answers a typed 501 regardless of this flag. Covers both the read "
                "surface (search/neighbors/claims — any authenticated caller, over "
                "REST, `agnes graph` and the MCP foundation tools) and the write "
                "surface (ingest + corrections, scheduler-token-or-admin, REST only "
                "by design). New feature — off by default."
            ),
        },
        "visibility_mode": {
            "kind": "select",
            "options": ["any_evidence", "all_evidence"],
            "default": _renamed_knob_default(("graph", "visibility_mode"), "any_evidence"),
            "hint": (
                "Node-graph subject existence rule. any_evidence (default): a subject "
                "is visible if at least one of its claims is in a readable collection. "
                "all_evidence: visible only if ALL of its claims are readable — hides "
                "strictly more within one grant snapshot. Facts and edges use the same "
                "rule."
            ),
        },
        "library_read_timeout_s": {
            "kind": "int",
            "default": LIBRARY_READ_TIMEOUT_S_DEFAULT,
            "hint": (
                "Seconds each Library graph query (the type map's node count, its edge count, and the "
                "facets query, each separately) may run before the database cancels it and the caller "
                "gets a timeout error. Applies on the next request."
            ),
        },
    },
    "acl_sync": {
        "guarantee_mode": {
            "kind": "select",
            "options": ["must_not", "should_not"],
            "default": _switch_default_path(("acl_sync", "guarantee_mode"), "must_not"),
            "hint": (
                "Cross-audience-leak posture (design Q7). must_not (default): fail "
                "closed — broken-inheritance subtrees always excluded, mirrored "
                "grants suspended past max_stale_hours, untagged claims in an "
                "audience-tiered scope admin-only. should_not: best effort — "
                "advisory overrides allowed, stale grants persist with warnings, "
                "untagged claims stay unrestricted within their collection."
            ),
        },
        "max_stale_hours": {
            "kind": "int",
            "default": _switch_default_path(("acl_sync", "max_stale_hours"), 72),
            "hint": (
                "must_not mode only: hours a failed ACL sync may leave mirrored "
                "grants standing before they are suspended (deleted until the next "
                "successful sync rewrites them)."
            ),
        },
        "interval_hours": {
            "kind": "int",
            "default": _switch_default_path(("acl_sync", "interval_hours"), 4),
            "hint": (
                "Hours between SharePoint ACL sync runs (scope + zone root "
                "permission re-reads). The source-side revocation window is at "
                "most this long. The scheduler re-reads it every minute, so a change "
                "applies within about a minute."
            ),
        },
        "sweep_interval_days": {
            "kind": "int",
            "default": _switch_default_path(("acl_sync", "sweep_interval_days"), 1),
            "hint": (
                "Days between full sharepoint-subtree-sweep passes "
                "(broken-inheritance folder detection) for one connection's "
                "mirrored scopes. The scheduler row itself already fires daily "
                "(native cron); this is a per-connection self-guard against a "
                "restart-refire, not the primary cadence."
            ),
        },
    },
    "extraction": {
        "image_transcription": {
            "kind": "object",
            "hint": "Text extraction for images uploaded to collections.",
            "fields": {
                "enabled": {
                    "kind": "bool",
                    "default": _flag_default_path(("extraction", "image_transcription", "enabled"), True),
                    "hint": (
                        "On by default. Turning this off stops sending collection images to the model provider "
                        "and leaves them pending until transcription is enabled and they are reprocessed. "
                        "Read on every image; no restart required."
                    ),
                },
            },
        },
        "schedule": {
            "kind": "string",
            "default": "",
            "hint": (
                "Instance-wide extraction cadence — 'every Nm'/'every Nh', "
                "'daily HH:MM[,HH:MM,...]' (UTC), or 'cron <min hour dom month dow>' (UTC). "
                "Empty (default) disables the scheduled sweep entirely; an admin can still "
                "trigger a one-off run via POST /api/admin/sharepoint/connections/{id}/extract. "
                "Validated with the same parser the scheduler sweep itself uses "
                "(src.scheduler.is_valid_schedule) — an invalid value is rejected here rather "
                "than accepted and silently disabling the sweep later."
            ),
        },
        "concurrency": {
            "kind": "int",
            "default": 1,
            "hint": (
                "Extraction LANE slots on the worker — how many extraction jobs (crawls and "
                "fact passes, across all connections) run at the same time. 1 serializes "
                "everything; raise it so a streamed facts pass can overlap a crawl still "
                "running, or so several connections crawl in parallel. Clamped to [1, 8] — "
                "same ceiling the worker runtime itself clamps to, so a value accepted here "
                "is never silently re-clamped on the worker."
            ),
        },
        "ooxml_max_uncompressed_mb": {
            "kind": "int",
            "default": 512,
            "hint": (
                "Largest total uncompressed size, in MiB, of every part of an Office package "
                "(.docx/.pptx/.xlsx and their macro and template siblings, media and embeddings "
                "included) that document conversion will open. A larger package is refused before "
                "any parser reads it. 0 disables the check."
            ),
        },
        "chat_extraction_memory_mb": {
            "kind": "int",
            "default": 4096,
            "hint": (
                "Address-space cap, in MiB, for the child process that extracts text from a "
                "document too large to attach to a chat turn. A child that exceeds it fails and "
                "frees its memory instead of taking the server down. 0 disables the cap, and a "
                "negative or non-numeric value falls back to the default. An image that bundles "
                "torch or Docling (the -rich variant) can need a higher value, or 0, because "
                "importing them reserves a lot of address space."
            ),
        },
        "timeout_s": {
            "kind": "int",
            "default": 3600,
            "hint": (
                "Hard ceiling on one built-in crawl run, in seconds — at expiry the crawl "
                "stops between files/pages, persists its state and the job fails; the next "
                "run resumes from the persisted deltaLinks/cTags. Must be "
                "between 60 and 86400 (24h)."
            ),
        },
        "stall_after_s": {
            "kind": "int",
            "default": 900,
            "hint": (
                "How stale a `running` run's last checkpoint may get before the fleet view "
                "(/admin/extraction) and the source card report it as `stalled` instead of "
                "`running` — the SAME rule both surfaces use, so the fleet's 'Stuck?' badge "
                "and the run's own outcome word can never disagree. Being late to say "
                "'stalled' costs an operator a little patience; being early costs them trust "
                "in every other number this dashboard shows. Must be between 60 and 86400 "
                "(24h). A `stalled` run can be force-cancelled from either surface — see "
                "POST /api/admin/sharepoint/extraction/runs/{run_id}/cancel."
            ),
        },
        "crawl_overdue_alert_hours": {
            "kind": "int",
            "default": 24,
            "hint": (
                "Hours a SharePoint connection may stay overdue for its scheduled crawl, with no "
                "crawl completed since, before every admin gets an inbox item (and the alert "
                "webhook, when notifications.alert_webhook_url is set, a message). The item is "
                "resolved by the next completed crawl. Also raised once when SharePoint "
                "connections exist but extraction.schedule is empty or invalid. Checked hourly; "
                "must be between 1 and 720."
            ),
        },
        "webhook_min_interval_s": {
            "kind": "int",
            "default": 300,
            "hint": (
                "Minimum spacing, in seconds, between webhook-triggered crawls of one SharePoint "
                "connection. A Graph change notification that can touch one of the connection's "
                "scopes starts a crawl after a short debounce; while the previous webhook-triggered "
                "crawl is still inside this interval the new one is deferred to the end of it, "
                "never dropped. 0 keeps only the debounce. Must be between 0 and 86400 (24h). "
                "The scheduled sweep (extraction.schedule) is unaffected."
            ),
        },
        "crawler": {
            "kind": "object",
            "hint": (
                "Built-in crawler tuning — how one crawl run behaves inside the extraction "
                "worker (connectors/sharepoint/crawler.py)."
            ),
            "fields": {
                "concurrency": {
                    "kind": "int",
                    "default": 6,
                    "hint": (
                        "How many files of one delta page a crawl holds in flight at once "
                        "(download → convert → anonymize → ingest); clamped to [1, 64]. This is "
                        "the extraction worker's MEMORY lever: every file in flight is a converter "
                        "child process holding that document, so the worker's peak memory scales "
                        "with it — six in flight has exceeded a 12 GiB container on large decks "
                        "and PDFs, two held it under 4 GiB. Lower it when the worker is killed by "
                        "its memory limit; raise it only with container and tenant headroom. "
                        "Multiplies with extraction.concurrency (crawls at once). A per-run "
                        "override lives in the source card's Run-now options. Read by the worker "
                        "at the start of each run — effective on the next run, no restart."
                    ),
                },
                "convert_child_memory_limit_mb": {
                    "kind": "int",
                    "default": 1536,
                    "hint": (
                        "Per-document HEADROOM above this worker process's own memory footprint "
                        "at fork time (RLIMIT_AS on the conversion child), NOT an absolute ceiling — "
                        "a live 64-vCPU worker's own footprint alone was already ~2.2 GB, so reading "
                        "this knob as an absolute number capped every child before it converted a "
                        "single document. Raise it for documents that legitimately need more headroom "
                        "(a large spreadsheet openpyxl loads whole into memory, in one observed "
                        "case); lower it to make a runaway document fail faster and more "
                        "attributably. 0 disables the cap outright. Read by the worker at the start "
                        "of each run — effective on the next run, no restart."
                    ),
                },
                "convert_child_max_rss_mb": {
                    "kind": "int",
                    "default": 4096,
                    "hint": (
                        "Absolute per-child RSS ceiling the PARENT itself polls for every ~0.5s while a "
                        "conversion is in flight — SEPARATE from convert_child_memory_limit_mb above, "
                        "which is HEADROOM above the worker's own memory footprint at fork time and "
                        "does not bound RSS once the crawl parent itself has grown over a long run "
                        "(observed reaching 10-17 GB RSS on one child before that headroom-based cap "
                        "ever fired). Crossing this ceiling kills the child directly and counts THAT "
                        "file convert_failed, attributably — never the vaguer wording a kernel- or "
                        "host-level OOM kill gets. 0 disables the watchdog outright. Linux only (reads "
                        "/proc/<pid>/status) — a no-op on any other platform. Read by the worker at the "
                        "start of each run — effective on the next run, no restart."
                    ),
                },
                "convert_spares_per_slot": {
                    "kind": "int",
                    "default": 2,
                    "hint": (
                        "How many pre-forked standby conversion children each concurrency slot keeps "
                        "ready, so a slot that recycles or crashes mid-page has somewhere to fail over "
                        "to WITHOUT waiting for the next page's repair() — a single spare (the original "
                        "design) could be exhausted by two recycles/crashes on the same slot inside one "
                        "delta page, leaving it down (or over its RSS budget) for the rest of that page. "
                        "Costs one idle, import-only process per spare per slot. 0 disables spares "
                        "outright. Read by the worker at the start of each run — effective on the next "
                        "run, no restart."
                    ),
                },
            },
        },
        "facts": {
            "kind": "object",
            "hint": (
                "The LLM stage of the extraction pipeline — turn ingested documents into "
                "knowledge-graph facts (connectors/sharepoint/facts_extraction.py). Runs "
                "after a successful crawl, over the documents that crawl just indexed."
            ),
            "fields": {
                "enabled": {
                    "kind": "bool",
                    "default": _flag_default_path(("extraction", "facts", "enabled"), False),
                    "hint": (
                        "OFF by default, and this is a COST decision: this is the only stage "
                        "that spends model tokens per document — a live 187-document pass "
                        "measured $0.0542/document on the default Haiku-class model, roughly "
                        "3x on Sonnet; re-measure rather than trust either figure blindly. Needs "
                        "graph.enabled too: with the fact-graph surface off the pass is skipped "
                        "rather than writing claims no endpoint would serve. Spreadsheets and "
                        "CSVs are never sent to the model, and a re-run re-extracts only "
                        "documents whose content, model, or effective prompt changed."
                    ),
                },
                "concurrency": {
                    "kind": "int",
                    "default": 3,
                    "hint": (
                        "How many documents are extracted in parallel; clamped to [1, 64]. "
                        "1 is exactly sequential — the knob buys wall clock, never a different "
                        "result. Raise it to spend a large corpus's time budget on more "
                        "concurrent calls; lower it when the model account's rate limit is the "
                        "binding constraint."
                    ),
                },
                "model": {
                    "kind": "string",
                    "default": "",
                    "hint": (
                        "Optional model override for this stage only — a tier name "
                        "(haiku/sonnet/opus) or a concrete model id. Empty falls back to "
                        "extraction.model, then Haiku."
                    ),
                },
                "stream_every": {
                    "kind": "int",
                    "default": 0,
                    "hint": (
                        "Run a facts pass WHILE a crawl is still going: after every N "
                        "successfully ingested files the crawler enqueues a standalone pass "
                        "for the connection (and one more when it finishes). 0 = off, only "
                        "the tail pass after the crawl. Needs extraction.concurrency ≥ 2 to "
                        "actually overlap."
                    ),
                },
                "run_timeout_s": {
                    "kind": "int",
                    "default": 3600,
                    "hint": (
                        "Time budget of ONE standalone facts pass, seconds. A pass that hits "
                        "it stops between documents, keeps everything already shipped, and "
                        "the next pass resumes — a small budget just means more passes."
                    ),
                },
                "concurrency_passes": {
                    "kind": "int",
                    "default": 4,
                    "hint": (
                        "Ceiling on how many PARTITIONS one facts-extraction trigger fans out "
                        "into at most — each partition is its own worker-lane job over a "
                        "disjoint slice of the connection's pending documents, run in "
                        "parallel. Also capped by the backlog itself (never more than "
                        "ceil(pending / 2000) partitions). A live finding measured 7 "
                        "connections running facts extraction in parallel at ~11,800 "
                        "documents/hour, versus ~1,400/hour once merged into one connection "
                        "(one lock, one job) — throughput scales with concurrent passes, not "
                        "corpus size. 1 disables fan-out entirely."
                    ),
                },
                "transport": {
                    "kind": "string",
                    "default": "sync",
                    "hint": (
                        "Instance default for which API carries the extraction calls: 'sync' "
                        "(immediate, bound by the model account's per-minute token limit) or "
                        "'batch' (Anthropic Batches API: no per-minute ceiling, half the price, "
                        "hours of latency — the right choice for a bulk pass over a large "
                        "corpus). A connection can override it on its source card."
                    ),
                },
                "retry_mode": {
                    "kind": "string",
                    "default": "on_gate_fail",
                    "hint": (
                        "Instance default for the ONE corrective retry after the verbatim gate: "
                        "'on_gate_fail' (retry only when a quote still fails after the free "
                        "deterministic repair), 'off' (never retry — cheapest, lowest recall), "
                        "'always' (retry whenever the first pass had any failure). A connection "
                        "can override it on its source card."
                    ),
                },
                "cache_user_turn": {
                    "kind": "bool",
                    "default": False,
                    "hint": (
                        "Put a second prompt-cache breakpoint at the end of each document's "
                        "user turn, so the corrective retry's re-send of the same document is "
                        "billed as a cache read (0.1x) instead of fresh input (1.0x). OFF by "
                        "default because it is not free either way: the 1.25x cache WRITE is "
                        "paid on every document while the read is only collected on a RETRIED "
                        "one, so break-even is a 27.8% retry rate and below that it costs money "
                        "on every document. Decide from this connection's own run report — "
                        "facts_retries / docs_extracted — not on principle. Forced off under "
                        "retry_mode 'off', where no retry can ever read the cached prefix."
                    ),
                },
                "provider": {
                    "kind": "string",
                    "default": "inherit",
                    "hint": (
                        "Instance default for which LLM provider carries this stage's calls: "
                        "'inherit' (default) follows this instance's ai.provider (vertex when "
                        "chat/LLM traffic already runs through Google Vertex AI, anthropic "
                        "otherwise); 'anthropic'/'vertex' pin this stage regardless of ai.provider "
                        "— e.g. keep facts extraction on a still-working Anthropic key while chat "
                        "has moved to Vertex, or the reverse. The Anthropic Batches API has no "
                        "Vertex equivalent: a vertex-resolved provider always runs the sync "
                        "transport, regardless of extraction.facts.transport. A connection can "
                        "override it on its source card."
                    ),
                },
                "vertex_region": {
                    "kind": "string",
                    "default": "",
                    "hint": (
                        "Instance default for WHICH Vertex AI region a provider: vertex pass's client "
                        "talks to, on top of ai.vertex.region. Google enforces Claude-on-Vertex quotas "
                        "PER REGION, so pinning different connections to different regions raises the "
                        "account's effective throughput at the same per-call price. Empty falls back to "
                        "ai.vertex.region. Lowercase letters, digits and dash ('global' allowed). A "
                        "connection can override it on its source card."
                    ),
                },
            },
        },
    },
    "features": {
        "mcp_source_instructions": {
            "kind": "bool",
            "default": _flag_default("features", "mcp_source_instructions", False),
            "hint": (
                "Keep the instructions each MCP Source's server sends when Agnes connects, show them on the "
                "source's admin page, and deliver the ones an admin approved to the model wherever the caller "
                "sees that source's tools (Agnes MCP server, web chat, agent runs). OFF keeps and delivers "
                "nothing. Needs a Postgres-backed instance."
            ),
        },
        "table_retirement": {
            "kind": "bool",
            "default": _flag_default("features", "table_retirement", False),
            "hint": (
                "Retired tables: an admin marks a table retired with an optional successor and note; every read "
                "of it answers that it was retired and names the successor to whoever can read it. OFF ignores "
                "the marks and refuses setting one. Needs a Postgres-backed instance."
            ),
        },
        "cant_answer_reports": {
            "kind": "bool",
            "default": _flag_default("features", "cant_answer_reports", False),
            "hint": (
                "Can't-Answer Reports: agents report questions they could not answer because data or a "
                "definition is missing; missing data becomes a Data Request in the admins' Inbox and on the "
                "Data requests tab. OFF closes the routes and hides the tools and the tab. Needs a "
                "Postgres-backed instance."
            ),
        },
        "access_policy_remote_surfaces": {
            "kind": "bool",
            "default": _flag_default("features", "access_policy_remote_surfaces", False),
            "hint": (
                "Access policies on Preview data and `agnes snapshot create` for live (remote) tables: a "
                "policied BigQuery or Databricks table is read through the same policied execution "
                "`agnes query` uses, and a snapshot estimate with `from_query` prices that statement. OFF refuses "
                "a non-admin's preview or snapshot of a policied live table, as before."
            ),
        },
        "inprocess_llm_runtime_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "inprocess_llm_runtime_enabled", False),
            "hint": (
                "In-process LLM runtime: the server's own LLM calls under ai: and the personal artifact agent's "
                "wakes run on one provider-neutral runtime inside Agnes. ON adds the google and openai AI "
                "providers, Gemini models on vertex and models that are not Claude for the personal agent. OFF "
                "keeps the existing Anthropic, Vertex and OpenAI-compatible clients and refuses google and "
                "openai. Turn on only once every API process and worker runs a release that carries it."
            ),
        },
        "llm_model_routing_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "llm_model_routing_enabled", False),
            "hint": (
                "Per-task model routing. ON lets a sample of agent runs on the tools runtime that only read data be "
                "repeated in the background on other models and compared with the real answer (shadow runs), once "
                "agent_review.shadow sets a sample rate and a daily budget. Nothing is delivered or shown to the "
                "run's user. OFF, or ON with nothing set there, changes nothing. Needs the in-process LLM runtime."
            ),
        },
        "otlp_store_first": {
            "kind": "bool",
            "default": _flag_default("features", "otlp_store_first", False),
            "hint": (
                "Store-first session telemetry ingest: the OTLP receiver stores each batch in the database inbox "
                "with a synchronous commit and answers 200; the worker's ingest lane does the session work. OFF "
                "does the session work in the request, as before. Needs the ingest worker lane and Postgres."
            ),
        },
        "quiet_telemetry": {
            "kind": "bool",
            "default": _flag_default("features", "quiet_telemetry", False),
            "hint": (
                "Quiet telemetry: people with a telemetry token who were active within "
                "session_telemetry.quiet_after_hours but sent no session telemetry in it are listed on the "
                "Telemetry admin page and by the CLI and MCP; each person sees when their telemetry last arrived "
                "in their telemetry status. OFF closes both routes and hides the section and tools. Needs a "
                "Postgres-backed instance."
            ),
        },
        "telemetry_health": {
            "kind": "bool",
            "default": _flag_default("features", "telemetry_health", False),
            "hint": (
                "Session telemetry health: the Telemetry health admin page, CLI command and MCP tool show whether "
                "the OTLP receiver refused requests, how close its slots are to the limit, how far the reports are "
                "behind and who is covered. The receiver counts either way. OFF closes the route and hides the "
                "page, command and tool. Needs a Postgres-backed instance."
            ),
        },
        "activity_skills": {
            "kind": "bool",
            "default": _flag_default("features", "activity_skills", False),
            "hint": (
                "Add a Skills section to the Activity center leaderboard: the most used skills with their "
                "author (only skills at least 3 people used), and new and updated skills per week with the top "
                "contributors. Shown only while "
                "instance.activity_leaderboard is on. OFF renders no Skills section."
            ),
        },
        "directory": {
            "kind": "bool",
            "default": _flag_default("features", "directory", False),
            "hint": (
                "The directory: admins import where people sit in the company and everyone signed in "
                "can read one person's card or one unit, from the API, the CLI and MCP. OFF closes every "
                "directory route and tool and the Activity center leaderboard takes its teams from groups; "
                "rows already imported stay stored. Needs a Postgres-backed instance."
            ),
        },
        "open_counts": {
            "kind": "bool",
            "default": _flag_default("features", "open_counts", False),
            "hint": (
                "Count opens of every artifact and hosted app and show the counts to everyone who can see "
                "the item. Names of readers stay limited to items whose owner turned tracking on. OFF counts "
                "only where the owner turned tracking on. Needs a Postgres-backed instance."
            ),
        },
        "telemetry_session_download": {
            "kind": "bool",
            "default": _flag_default("features", "telemetry_session_download", False),
            "hint": (
                "Offer Download in the Activity center for a session received over telemetry, "
                "which has no uploaded file. The session is rebuilt as JSONL from its stored "
                "events and served only to the person who owns it. OFF lists telemetry sessions "
                "without a Download link. Needs a Postgres-backed instance."
            ),
        },
        "agent_job_durable_runs": {
            "kind": "bool",
            "default": _flag_default("features", "agent_job_durable_runs", False),
            "hint": (
                "Durable agent runs: every agent run — background, scheduled, triggered, "
                "artifact-watch and every sync agent API call, including calls that answer "
                "within their wait — is queued as a job, started by a short worker step and "
                "completed by the turn itself, instead of a worker slot waiting for the answer. "
                "A sync call still answers in-line when the turn finishes in time. OFF keeps the "
                "previous path. Takes effect for runs created after the change; runs already "
                "started finish on the path they began on."
            ),
        },
        "agent_run_cancel": {
            "kind": "bool",
            "default": _flag_default("features", "agent_run_cancel", False),
            "hint": (
                "Agent run cancel: the run's starter, the agent owner for runs under the owner's "
                "permissions, and Admins can request a stop of an agent run from the API, the CLI "
                "and MCP. OFF answers 409 feature_disabled. Turn on only once every gateway, API "
                "process and worker runs a release with the cancellation core."
            ),
        },
        "report_actions_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "report_actions_enabled", False),
            "hint": (
                "Report actions: published reports can declare actions that start a pinned agent with the "
                "reader's own frozen results after the reader confirms them. OFF answers 409 feature_disabled "
                "on every action route and refuses declarations. Turn on only once every gateway, API process "
                "and worker runs a release that carries it."
            ),
        },
        "personal_artifact_agent_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "personal_artifact_agent_enabled", False),
            "hint": (
                "Personal artifact agent: record artifact changes as events and follow artifacts automatically "
                "from what a person creates, publishes, comments on, is mentioned in or is shared. OFF records "
                "nothing and answers 409 personal_artifact_agent_disabled on the follow routes. Turn on only "
                "once every API process and worker runs a release that carries it."
            ),
        },
        "agent_conversations_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "agent_conversations_enabled", False),
            "hint": (
                "Agent conversations: one main conversation per person and agent that keeps its full history "
                "and renews its sandbox between turns. OFF keeps every agent chat a separate session and the "
                "conversation routes answer 409 agent_conversations_disabled. Turn on only once every gateway, "
                "API process and worker runs a release that carries it."
            ),
        },
        "agent_panel_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "agent_panel_enabled", False),
            "hint": (
                "Agent panel: the side panel that shows one agent, opened from the agent's name in a "
                "conversation and from an agent's card on the agents page. Needs agent profiles. OFF by "
                "default. OFF: no opener is shown, the panel is not loaded and "
                "GET /api/v1/agents/{id}/panel answers 404 agent_panel_disabled. Read on every request."
            ),
        },
        "agent_glass_avatars_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "agent_glass_avatars_enabled", False),
            "hint": (
                "Glass-bot avatars for named agents: a body colour and shape that identify the agent, "
                "picked so an owner's agents are easy to tell apart. "
                "Owners can change the look or ask Agnes to choose again. OFF by default. "
                "OFF: the avatar routes answer 404 and agents keep today's single-colour avatar. Choices "
                "are stored only on a Postgres-backed instance. Read on every request."
            ),
        },
        "chat_channels_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "chat_channels_enabled", False),
            "hint": (
                "Chat Channels: a team keeps one conversation with one shared agent that uses only data every "
                "member may read. Needs agent conversations. OFF answers 404 chat_channels_disabled on every "
                "channel route and cancels running channel turns; nothing is deleted. Turn on only once every "
                "gateway, API process and worker runs a release that carries it."
            ),
        },
        "agent_topics_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "agent_topics_enabled", False),
            "hint": (
                "Agent topics: several topics per person and agent next to the main conversation, and the "
                "agent's post_to_conversation tool. Needs agent conversations. OFF hides existing topics, "
                "refuses writes to them and the topic routes answer 409 agent_topics_disabled. Turn on only "
                "once every gateway, API process and worker runs a release that carries it."
            ),
        },
        "autonomous_agent_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "autonomous_agent_enabled", False),
            "hint": (
                "Autonomous agent: an agent's owner can pause an agent, and a paused agent starts "
                "no schedule, run or chat turn; a message an unattended run posts to its owner also sends one "
                "Slack direct message with the conversation title and a link, when Slack is set up and linked. "
                "Needs agent conversations, agent topics and durable agent runs. OFF: pausing answers 409 "
                "autonomous_agent_disabled, an existing pause stays in force and can be resumed, and no Slack "
                "message is sent. Turn on only once every gateway, API process and worker runs a release that "
                "carries it."
            ),
        },
        "standing_instructions_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "standing_instructions_enabled", False),
            "hint": (
                "Standing instructions: lasting preferences a person gives an agent, kept per person and agent "
                "and applied in every run of that agent for that person. OFF records and applies nothing and "
                "personal artifact agent rules work as before. Turn on only once every gateway, API process "
                "and worker runs a release that carries it."
            ),
        },
        "personal_agent_digest_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "personal_agent_digest_enabled", True),
            "hint": (
                "Daily digest of the personal artifact agent: the changes it parked and a count of those it judged "
                "unimportant arrive once a day at each person's local digest time. OFF composes and delivers no "
                "digest and parked items wait. Only has an effect while the personal artifact agent is on."
            ),
        },
        "stack_auto_membership": {
            "kind": "bool",
            "default": _flag_default("features", "stack_auto_membership", False),
            "hint": (
                "Stack membership mode. OFF (classic, the default): membership "
                "is the subscribe model — required plus subscribed grants, all "
                "downloaded by agnes pull. ON: auto-membership — every granted "
                "resource is in the stack immediately; subscribe/unsubscribe "
                "only control the local copy. Read per request; flips instantly, "
                "subscriptions are interpreted, never rewritten."
            ),
        },
        # The three surfaces the admin cleanup retired. Declared here so the
        # panel renders each as a toggle rather than a text box — see
        # `app/switches.py` for why all three live under `features` instead of
        # a top-level section each.
        "news_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "news_enabled", False),
            "hint": (
                "In-product news: the /admin/news editor, the /news reader, the "
                '/home "What\'s new" strip, and their nav + command-palette '
                "entries. OFF by default since the admin cleanup. Hides UI only "
                "— /api/admin/news/* keeps serving and a published version stays "
                "in the table, so turning this back on restores the surface with "
                "its content intact."
            ),
        },
        "agnes_features": {
            "kind": "bool",
            "default": _flag_default("features", "agnes_features", False),
            "hint": (
                "Agnes features: the product pages that explain what Agnes can "
                "do and the timeline of what is new, reached from the Help "
                "menu, plus /api/agnes-features*. OFF by default. OFF: the pages "
                "and the API answer 404 and Help keeps pointing at the "
                "documentation and the changelog. Read on every request."
            ),
        },
        "knowledge_digests_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "knowledge_digests_enabled", False),
            "hint": (
                "The /admin/knowledge-digests admin PAGE and its nav row. OFF by "
                "default since the admin cleanup. Deliberately narrow — it gates "
                "the page, not the feature: /api/admin/knowledge-digests/*, "
                "`agnes admin digest`, the digest scheduler job and `agnes pull`'s "
                "digest delivery all keep working, so an instance already running "
                "digests keeps running them headlessly."
            ),
        },
        "contribute_skill_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "contribute_skill_enabled", False),
            "hint": (
                "The paste-a-SKILL.md publish page (/admin/contribute-skill), the "
                'landing target for an external "Load skill to Agnes" button. '
                "OFF by default since the admin cleanup — the Library's skill "
                "builder is the supported path. A stale external button lands on the "
                "home page rather than a publish form."
            ),
        },
        "metric_governance_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "metric_governance_enabled", False),
            "hint": (
                "Metric governance: metric approvals and owners, the Metrics catalog "
                "(/metric-catalog), and verified numbers from metrics in Artifacts. "
                "OFF by default. Off: the catalog pages and the approval and owner "
                "APIs answer 404, metric responses carry no approval block, and "
                "metric entries in an Artifact are not published or verified."
            ),
        },
        "agnes_features": {
            "kind": "bool",
            "default": _flag_default("features", "agnes_features", False),
            "hint": (
                "Agnes features: the pages that explain what Agnes can do and what is "
                "new, reached from the Help menu, plus their API (/api/agnes-features*). "
                "OFF by default. Off: the pages and the API answer 404."
            ),
        },
        "agent_workflows": {
            "kind": "bool",
            "default": _flag_default("features", "agent_workflows", False),
            "hint": (
                "Agentic workflows: processes written in a declarative language, stored as a workflow "
                "Artifact and validated before they can run, with /api/workflows*, `agnes workflow` and "
                "the workflow_* MCP tools. Needs Artifacts and the Postgres app-state backend. OFF by "
                "default. Off: every workflow surface answers 404. Read on every request."
            ),
        },
        "workflow_rework_loops": {
            "kind": "bool",
            "default": _flag_default("features", "workflow_rework_loops", False),
            "hint": (
                "Workflow rework loops: a rework block returns a workflow to its start when an approval "
                "inside it is rejected, with the reason, up to a declared number of repeats, and an approver "
                "agent may hand an approval to a person. Needs Agentic workflows. OFF by default. Off: "
                "definitions that use them are refused. Read on every request."
            ),
        },
        "workflow_email_send": {
            "kind": "bool",
            "default": _flag_default("features", "workflow_email_send", False),
            "hint": (
                "Workflow email: a workflow sends an email from the instance's mail relay in a named "
                "person's name after that person approves the exact text, and reads direct replies "
                "from the instance's technical reply mailbox. Needs agentic workflows and a "
                "configured mail relay. OFF by default. Off: the email actions do not exist."
            ),
        },
        "workflow_shared_agents": {
            "kind": "bool",
            "default": _flag_default("features", "workflow_shared_agents", False),
            "hint": (
                "Other people's agents in workflows: a person can lend an agent to run or approve named steps "
                "of one workflow; activation copies it into an agent of the workflow's owner. Needs "
                "agent_workflows. OFF by default. Off: such workflows are not ready and their steps and "
                "approvals stop. Read on every call."
            ),
        },
        "workflow_data_reads": {
            "kind": "bool",
            "default": _flag_default("features", "workflow_data_reads", False),
            "hint": (
                "Data for workflow agents: the agnes.query and agnes.search_collection actions, whose "
                "results reach an agent step as input. Needs agentic workflows. OFF by default. Off: "
                "workflows cannot use them. Read on every call."
            ),
        },
        "workflow_web_reads": {
            "kind": "bool",
            "default": _flag_default("features", "workflow_web_reads", False),
            "hint": (
                "Web pages for workflow agents: the web.fetch action reads public https pages from domains a "
                "workflow binds with web_domain bindings, and hands their text to an agent step as input. "
                "Needs agentic workflows. OFF by default. Off: workflows cannot use it. Read on every call."
            ),
        },
        "workflow_jira_actions": {
            "kind": "bool",
            "default": _flag_default("features", "workflow_jira_actions", False),
            "hint": (
                "Workflow Jira action: `jira.create_issue` creates an issue in a Jira project through the "
                "Atlassian connection, with site, project and issue type fixed by a `jira_project` binding. "
                "Needs agent_workflows. OFF by default. Off: the action does not exist. Read on every call."
            ),
        },
        "workflow_phone_calls": {
            "kind": "bool",
            "default": _flag_default("features", "workflow_phone_calls", False),
            "hint": (
                "Workflow phone calls: `phone.call` lets an agent ring a number and ask fixed questions "
                "after a person approves the exact call. Needs agent_workflows and voice calls. OFF by default. Off: the action does not exist and no new call "
                "is placed; calls already placed finish. Read on every call."
            ),
        },
        "desktop_app_download": {
            "kind": "bool",
            "default": _flag_default("features", "desktop_app_download", False),
            "hint": (
                "macOS app download: signed-in people can download the prebuilt Agnes "
                "app for macOS that ships in this image, from How it works, "
                "`agnes desktop download` and /api/desktop/macos/latest. OFF by default. "
                "Off: the section is hidden and the API and the download answer 404. "
                "Read on every request."
            ),
        },
        "marketplace_manifest_dir": {
            "kind": "bool",
            "default": _flag_default("features", "marketplace_manifest_dir", False),
            "hint": (
                "Marketplace manifest folder: a registered marketplace can name manifest_dir, "
                "a folder of its repository whose .claude-plugin/marketplace.json Agnes reads "
                "instead of the root one. OFF by default. Off: the API refuses to set it and "
                "a marketplace with a stored value serves none of its plugins until it syncs "
                "from the root manifest. Read at every sync and request."
            ),
        },
        "chat_stream_block_sealing": {
            "kind": "bool",
            "default": _flag_default("features", "chat_stream_block_sealing", True),
            "hint": (
                "How the web chat paints a streaming answer. ON (default): a "
                "closed markdown block is rendered once and kept; each tick "
                "re-renders only the open tail, so a long answer costs linear "
                "work and the finished part of the bubble is never rebuilt. OFF: "
                "the pre-existing painter, which re-renders the whole answer on "
                "every tick — a kill switch in case a streamed answer renders "
                "wrongly under sealing. Same sanitizing renderer either way, and "
                "the finished bubble is always repainted whole at the end of the "
                "turn. Stamped on the page by the /chat route: a flip reaches "
                "every chat opened after the save without a restart; an open tab "
                "keeps the painter it loaded with until it reloads."
            ),
        },
        "web_journey_metrics": {
            "kind": "bool",
            "default": _flag_default("features", "web_journey_metrics", True),
            "hint": (
                "Whether the web chat measures four client-side journeys "
                "(chat_load, chat_new, chat_open, chat_first_token) and posts "
                "their timings to POST /api/telemetry/web-journeys — no "
                "content, no user id. ON by default. Stamped on the /chat "
                "page gated by BOTH this switch and the app-state backend "
                "being Postgres (the ingest route and its storage are "
                "PG-only), so the JS sends nothing on a DuckDB instance even "
                "with the switch on. Off hides the client-side measurement "
                "only; the admin read (GET /api/admin/telemetry/web-journeys) "
                "keeps serving whatever was already recorded."
            ),
        },
        "onboarding_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "onboarding_enabled", True),
            "hint": (
                "The unattended ANALYST onboarding layer: the four guided "
                "coach-mark tours (the welcome walkthrough on /chat, the /agents "
                "and Connect cards, the skill-builder mark) and the analyst "
                "checklist card in the rail foot, with its popover, its replay "
                'control and the Help menu\'s "Restart getting started" entry. '
                "ON by default — a kill switch for an instance whose users already "
                "know the product, not a new feature. The ADMIN setup chain is a "
                "different card and is not affected. Hides UI only: "
                "/api/chat/journey keeps serving and keeps recording steps, so "
                "turning this back on resumes every user exactly where they were."
            ),
        },
        "store_moderation_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "store_moderation_enabled", False),
            "hint": (
                "The Moderation & Trust hub (/admin/store), its nav row, its "
                "command-palette row and the `g v` shortcut. OFF by default: each "
                "of its three zones has a nearer door — Submissions is its own nav "
                "row, curation is /admin/marketplaces, and verification has its own "
                "store.verification_enabled — so the hub was a landing page for "
                "links the column already carries. Hides UI only: the store APIs "
                "and /api/admin/share-requests* keep serving, and a queued agent "
                "share is decided on /admin/agents either way."
            ),
        },
        "claude_http_mcp": {
            "kind": "bool",
            "default": _flag_default("features", "claude_http_mcp", False),
            "hint": (
                "Register the hosted HTTP MCP server (agnes_server) in Claude Code "
                "next to the local stdio server when the CLI converges the "
                "user-scope layer. OFF by default: Claude Code keeps the local "
                "stdio server only. Codex is unaffected by this switch. The CLI "
                "learns the value from the X-Agnes-Accepts header on its next "
                "agnes update."
            ),
        },
        "facts_exclude_paths": {
            "kind": "bool",
            "default": _flag_default("features", "facts_exclude_paths", False),
            "hint": (
                "Let admins keep SharePoint paths (globs per connection) out of fact extraction and prune "
                "the claims those paths already contributed. OFF by default."
            ),
        },
        "memory_curator_tools": {
            "kind": "bool",
            "default": _flag_default("features", "memory_curator_tools", False),
            "hint": (
                "Give domain curators the review tools admins have: an Inbox item per curated domain, "
                "Improvement in the main navigation, their domains' open questions and co-signing "
                "proposals that name two domains. OFF by default."
            ),
        },
        "connection_agent_tool_grants": {
            "kind": "bool",
            "default": _flag_default("features", "connection_agent_tool_grants", False),
            "hint": (
                "Tell an admin, in the Library and on a connection's page, which tools their agents can use: "
                "agents run under their owner's group grants, so a tool granted to none of the admin's groups "
                "never reaches their chats. OFF by default: an admin sees every tool as usable by their agents."
            ),
        },
        "knowledge_repository_capture": {
            "kind": "bool",
            "default": _flag_default("features", "knowledge_repository_capture", False),
            "hint": (
                "Deliver personal notes drawn from a person's Personal Knowledge Repository, only to their own "
                "private conversations on their default agent or an agent they own. Needs the Personal Knowledge "
                "Repository and chat user memory. OFF by default: no such note is delivered anywhere."
            ),
        },
        "improvement_five_tabs": {
            "kind": "bool",
            "default": _flag_default("features", "improvement_five_tabs", False),
            "hint": (
                "Show Improvement in five tabs: Conflicts becomes a view of Review and Loop "
                "health and Impact become one Health & impact page. OFF by default: the seven tabs."
            ),
        },
        "agnes_private_everywhere": {
            "kind": "bool",
            "default": _flag_default("features", "agnes_private_everywhere", False),
            "hint": (
                "Install /agnes-private in the Claude Code user configuration so a session "
                "can be marked private in any folder. OFF by default: the command stays in "
                "the workspace folder only. The CLI learns the value from the "
                "X-Agnes-Accepts header on its next agnes update."
            ),
        },
        "mcp_fast_start_windows": {
            "kind": "bool",
            "default": _flag_default("features", "mcp_fast_start_windows", False),
            "hint": (
                "Let agnes mcp on Windows start the stdio MCP server before the "
                "rest of the CLI loads, as it always does on macOS and Linux. OFF "
                "by default until verified on Windows: the fast path skips the "
                "console UTF-8 setup the full CLI performs."
            ),
        },
        "issue_reports_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "issue_reports_enabled", False),
            "hint": (
                'The "Report a problem" rail/user-menu entry, its dialog, '
                "/me/issues and /admin/issues. OFF by default: the "
                "feature shipped ahead of an agreed support channel and reached "
                "every instance with no way to withhold it. Also requires a "
                "Postgres-backed instance (issue_reports/issue_comments are a "
                "PG-only table pair, A3 ratchet) — turning this on does nothing "
                "on DuckDB. Hides UI only: /api/issues/* keeps serving, so a "
                "report already filed stays visible to its author and to admins "
                "via the API."
            ),
        },
        "data_app_discuss_chat_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "data_app_discuss_chat_enabled", False),
            "hint": (
                'The "Discuss in Agnes" header menu item on a data app\'s detail '
                "page and the matching data-app-discuss chat profile. OFF by "
                "default: new agent behavior on an existing managed surface."
            ),
        },
        "product_events_unfinished_turns": {
            "kind": "bool",
            "default": _flag_default("features", "product_events_unfinished_turns", False),
            "hint": (
                "Product events record a chat answer that never finished as not answered after 30 minutes. "
                "OFF by default. Needs product events turned on. Takes effect on the next sweep."
            ),
        },
        "admin_queue_skips_linked_reports": {
            "kind": "bool",
            "default": _flag_default("features", "admin_queue_skips_linked_reports", False),
            "hint": (
                "A report that reached the support tracker no longer waits in the admins' Needs you or the "
                "Admin count. OFF by default. Takes effect on the next queue check."
            ),
        },
        "issue_triage": {
            "kind": "bool",
            "default": _flag_default("features", "issue_triage", False),
            "hint": (
                "Issue reports wait for triage and only those assigned to the support tracker are sent there, "
                "once an admin switches a rubric on with `agnes admin issue rubric set`. OFF by default. "
                "Takes effect on the next report."
            ),
        },
        "issue_reply_follow_up": {
            "kind": "bool",
            "default": _flag_default("features", "issue_reply_follow_up", False),
            "hint": (
                "A reply on an issue report whose support ticket was closed opens a follow-up ticket "
                "instead of being refused. OFF by default. Turn it on only once the support intake "
                "answers op rebind. Takes effect on the next reply."
            ),
        },
        "agent_instruction_proposals": {
            "kind": "bool",
            "default": _flag_default("features", "agent_instruction_proposals", False),
            "hint": (
                "Agent findings: the daily Topic Findings job also lists named agents whose conversations keep "
                "failing across Topics, and whether each qualifies for an Instruction Proposal. Needs Topic "
                "Findings on. OFF by default. Takes effect on the next daily run and page load."
            ),
        },
        "review_status_column": {
            "kind": "bool",
            "default": _flag_default("features", "review_status_column", False),
            "hint": (
                "The Review list shows one Status per proposal, worked out for the person viewing, and lists "
                "what they can decide now first. OFF by default: separate Check and Next step columns, newest "
                "first. Takes effect on the next page load."
            ),
        },
        "knowledge_search_relevance_floor": {
            "kind": "bool",
            "default": _flag_default("features", "knowledge_search_relevance_floor", False),
            "hint": (
                "Knowledge and collection search return only results that match the query and show "
                "each hit's own score. OFF by default: every candidate is returned and each source "
                "is rescaled to 0 to 1. Takes effect on the next search."
            ),
        },
        "store_review_gates": {
            "kind": "bool",
            "default": _flag_default("features", "store_review_gates", False),
            "hint": (
                "The Store's AI review reads up to 256 KB, holds a bundle it could not read in full for an admin, "
                "gets a second opinion before a security block, reuses the verdict for unchanged files and accepts "
                "a description that follows its earlier rewrite. OFF by default. Takes effect on the next review."
            ),
        },
        "memory_decision_effects": {
            "kind": "bool",
            "default": _flag_default("features", "memory_decision_effects", False),
            "hint": (
                "Memory review shows what each decision will do (who it reaches, what it retires, "
                "whether checks are skipped) and records what happened (who retired an item and why, "
                "what a proposal produced). OFF by default. Takes effect on the next page load."
            ),
        },
        "mcp_passthrough_cap": {
            "kind": "bool",
            "default": _flag_default("features", "mcp_passthrough_cap", False),
            "hint": (
                "Shorten a tool result from a registered MCP source that is larger than "
                "mcp.passthrough_max_chars before it reaches the chat model. OFF by default: "
                "results reach the model unchanged. Takes effect on the next tool call."
            ),
        },
        "home_dashboard_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "home_dashboard_enabled", False),
            "hint": (
                "The Home page at /dashboard: what needs you, your agents' results, "
                "recent chats and a calendar card, with a Home item in the rail. "
                "OFF by default: /dashboard redirects to Chat (or the Library "
                "without a chat grant). Hides UI only."
            ),
        },
        "library_knowledge_map": {
            "kind": "bool",
            "default": _flag_default("features", "library_knowledge_map", False),
            "hint": (
                "A 'What Agnes knows' map of the Knowledge Graph at the top of the "
                "Library, with a panel per entity and the documents behind it. Needs "
                "the graph on. OFF by default. Hides UI only."
            ),
        },
        "new_look": {
            "kind": "select",
            "options": ["off", "preview", "on"],
            "default": "off",
            "hint": (
                "The new look. off (default): nobody gets it. preview: a person opts in per "
                "browser with ?look=next. on: everyone gets it; ?look=current takes one browser "
                "back. Takes effect on the next page load."
            ),
        },
        "artifacts_apps_merged_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "artifacts_apps_merged_enabled", False),
            "hint": (
                "Apps listed inside Artifacts with Kind and Hosting filters; /apps opens that list "
                "and the Apps sidebar row hides. OFF by default: Apps keeps its own page."
            ),
        },
        "plugins_destination_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "plugins_destination_enabled", False),
            "hint": (
                "A Plugins page for skills, plugins and connections, with the Library keeping data "
                "and knowledge. OFF by default: the Library keeps all of them and /plugins is not "
                "reachable."
            ),
        },
        "agents_inbox_next_enabled": {
            "kind": "bool",
            "default": _flag_default("features", "agents_inbox_next_enabled", False),
            "hint": (
                "Inbox items resolved in place with Undo and keyboard keys, a Today digest of agent "
                "runs, and one-click fixes on failed runs. OFF by default."
            ),
        },
        "agent_instruction_history": {
            "kind": "bool",
            "default": _flag_default("features", "agent_instruction_history", False),
            "hint": (
                "Show each agent's owner every earlier version of its instructions in the builder, the CLI and "
                "the API, and let them restore one. Versions are recorded whether this is on or off. OFF by "
                "default. Takes effect on the next request."
            ),
        },
        "agent_artifact_reach": {
            "kind": "bool",
            "default": _flag_default("features", "agent_artifact_reach", False),
            "hint": (
                "Let an agent profile read and comment on every artifact its owner can reach, not only the "
                "ones it published. OFF by default. Takes effect on the next request."
            ),
        },
        "artifact_web_editor": {
            "kind": "bool",
            "default": _flag_default("features", "artifact_web_editor", False),
            "hint": (
                "Write and edit Markdown artifacts in the browser, with private working copies, a preview, "
                "slides from front matter and page settings (fonts, width, Inter by default), plus the Agnes "
                "assistant, diagrams and the message box, which send text to the AI model. OFF by default. "
                "Takes effect on the next request."
            ),
        },
        "session_projection_incremental": {
            "kind": "bool",
            "default": _flag_default("features", "session_projection_incremental", False),
            "hint": (
                "Project live Claude Code and Codex telemetry sessions incrementally: each projection job re-reads "
                "only the last 15 minutes of events instead of the whole session, with the same usage rows, and "
                "falls back to a full projection whenever it cannot prove them equal. Each job result names the "
                "path it took. OFF by default. Takes effect on the next job. Needs a Postgres-backed instance."
            ),
        },
        "usage_visible_to_everyone": {
            "kind": "bool",
            "default": _flag_default("features", "usage_visible_to_everyone", False),
            "hint": (
                "Adds the agnes_sessions_everyone table: every signed-in person who holds the agnes-usage package "
                "reads everyone's sessions there, except sessions their owner marked private. agnes_sessions, "
                "telemetry events, turns, LLM calls, the audit log, issue reports and transcripts stay each "
                "person's own. OFF by default. Takes effect on the next query."
            ),
        },
        "improvement_review_counts": {
            "kind": "bool",
            "default": _flag_default("features", "improvement_review_counts", False),
            "hint": (
                "Review filters and counts cover every proposal, not only the loaded page, and the Review tab, "
                "Overview, Inbox and Improvement badge show one waiting count. OFF by default. Takes effect on "
                "the next request."
            ),
        },
        "admin_pause_covers_reads": {
            "kind": "bool",
            "default": _flag_default("features", "admin_pause_covers_reads", False),
            "hint": (
                "An admin who paused admin mode is filtered by table access policies like an analyst, and "
                "reads the usage tables, hidden data packages and other people's collections only as their "
                "groups allow, and sees only the tables and plugins their groups reach, for as long as the pause "
                "lasts. OFF by default. Takes effect on the next request."
            ),
        },
        "scout_runtime": {
            "kind": "bool",
            "default": _flag_default("features", "scout_runtime", False),
            "hint": (
                "Scout Runs in the native sandbox: a conversation or run of an agent the person owns clones and "
                "pushes their own Personal Knowledge Repository with no credential in the sandbox, the server "
                "holds the writer lease for the run, and an agent's max_run_minutes, up to "
                "agents.execution.max_run_minutes_ceiling. Needs knowledge_repository and chat.provider: docker. "
                "OFF by default. Read on every call."
            ),
        },
        "artifact_static_previews": {
            "kind": "bool",
            "default": _flag_default("features", "artifact_static_previews", False),
            "hint": (
                "Show artifact cards in the list as the cover image or a placeholder, without a live preview. "
                "OFF by default. Takes effect on the next request."
            ),
        },
        "artifact_reader_parameters": {
            "kind": "bool",
            "default": _flag_default("features", "artifact_reader_parameters", False),
            "hint": (
                "Let readers pick values, such as a date range, for artifact SQL entries that declare parameters. "
                "OFF by default. Takes effect on the next request."
            ),
        },
        "artifact_comment_emails": {
            "kind": "bool",
            "default": _flag_default("features", "artifact_comment_emails", False),
            "hint": (
                "Email everyone in an artifact comment thread when someone replies, with a per-person "
                "All / Mentions only / None choice on the profile. OFF by default. Takes effect on the next reply."
            ),
        },
        "artifact_knowledge_spaces": {
            "kind": "bool",
            "default": _flag_default("features", "artifact_knowledge_spaces", False),
            "hint": (
                "Let agents read everything about one artifact in one call: outline, decisions, comments, "
                "links, versions and live data queries, as the caller may see them. OFF by default. "
                "Takes effect on the next request."
            ),
        },
        "data_app_query_cost": {
            "kind": "bool",
            "default": _flag_default("features", "data_app_query_cost", False),
            "hint": (
                "Stamp every query a hosted data app sends with the app's slug on its audit row and "
                "as a data_app job label on BigQuery, and show a Query cost section on the app's "
                "page, `agnes app query-cost` and the data_app_query_cost MCP tool. OFF by default. "
                "Rows written while it is off carry no slug and never appear in the report."
            ),
        },
        "chat_data_overview": {
            "kind": "bool",
            "default": _flag_default("features", "chat_data_overview", False),
            "hint": (
                "Chat on the kai-agent provider starts each conversation with a "
                "data overview in its workspace (.claude/rules/agnes_data.md: the "
                "caller's tables ordered by their own query history, columns for "
                "the ones they use, metric SQL) plus the semantic-model files, and "
                "the agent is told to plan from them instead of calling catalog "
                "and schema first. OFF by default. Takes effect for conversations "
                "started after the change; no effect on the docker provider."
            ),
        },
        "chat_durable_turns": {
            "kind": "bool",
            "default": _flag_default("features", "chat_durable_turns", False),
            "hint": (
                "Record each web chat turn and which server runs each conversation, so a restart "
                "or a lost server ends a running answer as interrupted instead of leaving it "
                "spinning. OFF by default. Needs a Postgres-backed instance. A deploy then ends "
                "running answers instead of pausing them."
            ),
        },
        "chat_user_memory": {
            "kind": "bool",
            "default": _flag_default("features", "chat_user_memory", False),
            "hint": (
                "Web chat on the kai-agent provider remembers its user between "
                "conversations: the agent proposes a note, nothing is saved until "
                "the user approves it, and approved notes load into every later "
                "conversation. OFF by default. Requires a Postgres-backed instance "
                "and agent profiles. Turning it off keeps saved notes and stops "
                "using them."
            ),
        },
        "personal_memory_capture": {
            "kind": "bool",
            "default": _flag_default("features", "personal_memory_capture", False),
            "hint": (
                "Session analysis proposes notes to each person from what they said about "
                "themselves, their work and the people they work with; each waits for them "
                "to save it. OFF by default. Requires corporate memory, session analysis "
                "and chat user memory."
            ),
        },
        "personal_notes_sensitive_screen": {
            "kind": "bool",
            "default": _flag_default("features", "personal_notes_sensitive_screen", False),
            "hint": (
                "Admins can screen the notes saved automatically about people for sensitive topics with "
                "agnes admin memory notes screen, and archive the ones a model labels sensitive; owners can "
                "restore them. OFF by default. Requires a Postgres-backed instance."
            ),
        },
        "agent_memory_capture": {
            "kind": "bool",
            "default": _flag_default("features", "agent_memory_capture", False),
            "hint": (
                "What people teach a named agent in its conversations also waits as a note in that "
                "agent's notebook for its owner. OFF by default. Requires corporate memory and agent profiles."
            ),
        },
        "maintainer_ops": {
            "kind": "bool",
            "default": _flag_default("features", "maintainer_ops", False),
            "hint": (
                "Operating numbers for the people who run the instance: agnes_ops_* "
                "tables in a seeded agnes-ops data package, granted to a seeded "
                "Maintainer group that starts with no members. Mostly daily totals plus lists of recent "
                "calls and failures with opaque ids, with no account, e-mail, prompt or message column; "
                "on a one-person instance they are that person's numbers. OFF by default. Requires a Postgres-backed instance. "
                "Turning it off blocks queries at once but does not stop the ops export, which has its own switch; turning it on needs the API server restarted."
            ),
        },
        "chat_pdf_conversion": {
            "kind": "bool",
            "default": _flag_default("features", "chat_pdf_conversion", True),
            "hint": (
                "Fallback for an upload the chat agent cannot read: Word, PowerPoint, "
                "OpenDocument and RTF files are rendered to a PDF next to the original, "
                "whose text then reaches the agent. ON by default. Turning it off leaves "
                "unreadable uploads with the plain export-as-PDF advice. The limits live "
                "under chat.pdf_conversion."
            ),
        },
    },
    "mcp": {
        "oauth_redirect_uri_allowlist": {
            "kind": "array",
            "item_kind": "string",
            "default": None,
            "hint": (
                "Full list of allowed redirect-URI prefixes. Absent = built-in list; "
                "setting it replaces the built-in list. Loopback (127.0.0.1, ::1, "
                "localhost, any port) is always allowed. Entries ending in / allow "
                "paths with that prefix; other entries match an exact path. Defaults: "
                "https://claude.ai/api/mcp/auth_callback, "
                "https://claude.com/api/mcp/auth_callback, "
                "claude://claude.ai/mcp-auth-callback/, https://vscode.dev/redirect, "
                "https://insiders.vscode.dev/redirect, "
                "https://chatgpt.com/connector_platform_oauth_redirect, "
                "https://chatgpt.com/connector/oauth/, "
                "https://www.cursor.com/agents/mcp/oauth/callback, "
                "cursor://anysphere.cursor-mcp/oauth/, "
                "https://antigravity.google/oauth-callback, "
                "https://oauth.cloud.google.com/callback, "
                "https://vertexaisearch.cloud.google.com/oauth-redirect."
            ),
        },
        "allow_query_param_token": {
            "kind": "bool",
            "default": _flag_default("mcp", "allow_query_param_token", False),
            "hint": (
                "Accept an MCP access token in the `?token=` query string as "
                "well as the Authorization header. OFF by default (audit "
                "follow-up) — a URL travels through proxy logs, browser history "
                "and Referer headers (CWE-598). Turn it on only for a client "
                "that genuinely cannot set the Authorization header; every "
                "connection snippet Agnes hands out is header-based already."
            ),
        },
        "passthrough_max_chars": {
            "kind": "int",
            "default": 100000,
            "hint": (
                "Largest tool result, in characters, that a registered MCP source's tool "
                "may hand to the model. A bigger result is cut to this size and says so. "
                "Used when the MCP result cap switch is on; at least 1000 (a smaller value is raised "
                "to 1000). Read per call, so a change applies to the next one."
            ),
        },
        "session_pool": {
            "kind": "bool",
            "default": _flag_default("mcp", "session_pool", True),
            "hint": (
                "Keep a stdio MCP server's process warm between tool calls "
                "instead of starting one per call — the upstream's own imports "
                "cost about six seconds every time. Read per call, so a change "
                "applies to the next one. Turn it off for a process per call: "
                "the debugging shape, and the answer for an upstream that "
                "cannot survive being reused. http/sse sources are unaffected."
            ),
        },
        "source_url_strict": {
            "kind": "bool",
            "default": _flag_default("mcp", "source_url_strict", False),
            "hint": (
                "Require a registered MCP source's own address to be https to a "
                "public host, the same bar its OAuth endpoints already meet. Off "
                "by default, which is not unguarded: link-local, metadata, "
                "multicast and reserved addresses are always refused, as is "
                "cleartext http to a public one. Leaving it off is what allows a "
                "source on your own intranet. Turn it on if every MCP service you "
                "use is third-party — it makes an internal source unconfigurable."
            ),
        },
        "connector_ui_enabled": {
            "kind": "bool",
            "default": _flag_default("mcp", "connector_ui_enabled", True),
            "hint": (
                "Expose the user-facing MCP connector surface — /me/ai-connector, "
                "/mcp-connect, and the MCP tab of /home#connect, plus their "
                "nav/palette entries. On by default. Turn off on a VPN/intranet-only "
                "instance whose cloud-side MCP clients can never reach the endpoint, "
                "so users are not shown a setup path that cannot work for them. UI "
                "only — the MCP protocol endpoints keep serving in-network clients "
                "regardless."
            ),
        },
        "source_url_runtime_enforce": {
            "kind": "bool",
            "default": _flag_default("mcp", "source_url_runtime_enforce", True),
            "hint": (
                "Enforce the scheme/literal-IP half of the url policy every time an "
                "http/sse MCP source is dialed with a credential, not only when it is "
                "configured. On by default. A source listed as would_refuse in "
                "the url_policy_verdict column of the MCP source list fails at call "
                "time; fix its url. Private, loopback and hostname urls are not "
                "affected. Turning this off restores the unenforced behaviour."
            ),
        },
    },
    "instance": {
        # UI theme — flips `<html data-theme="...">` so the
        # design-system tokens (`--ds-*`) switch palettes via CSS
        # without any markup change. Resolved by
        # `app/instance_config.py::get_instance_theme()`.
        "theme": {
            "kind": "select",
            # Full valid set per get_instance_theme() — a select whose
            # options lag the resolver can only write values that erase an
            # operator's working choice.
            "options": ["blue", "navy", "dark", "auto", "paper"],
            # Static registry default; `_known_fields_resolved()` patches it
            # per request to the preset-implied default so the panel never
            # renders (and a save never persists) a value the runtime
            # doesn't use (Devin Review on #1199).
            "default": "blue",
            "hint": (
                "UI palette. `paper` (default) is the warm light look; "
                "`blue` the brand-blue hero + blue CTAs; `navy` the darker "
                "palette with mint-green CTAs; `dark` the dark scheme; "
                "`auto` follows the OS. An explicit choice always wins."
            ),
        },
        # Navigation chrome — one presentation mode over one template, not a
        # second chrome: `rail` is the left column, `topbar` lays the same
        # navigation across the top. Resolved by
        # `app/instance_config.py::get_nav_style()`. Deliberately NOT the
        # retired `ui_layout`, which stays inert and warns.
        "nav_style": {
            "kind": "select",
            # Full valid set per get_nav_style() — same rule as `theme`: a
            # select whose options lag the resolver can only write a value
            # that erases an operator's working choice.
            "options": ["rail", "topbar"],
            "default": "rail",
            "hint": (
                "Where the navigation sits. `rail` (default) is the left "
                "column; `topbar` lays the same destinations across the top "
                "as a horizontal bar, folding what does not fit: Chats, "
                "Agents and the connect link move behind a \u2026 menu, the setup "
                "progress collapses to its ring. Below 1024px the rail's "
                "mobile behaviour applies either way."
            ),
        },
        "client_navigation": {
            "kind": "bool",
            "default": _flag_default("instance", "client_navigation", False),
            "hint": (
                "Off by default. On: the React app draws the app rail and the admin navigation "
                "instead of the server. Rollout switch for client-side navigation."
            ),
        },
        # Named browse destinations — Marketplace, Data Packages, Memory and
        # Activity center as their own rail rows/pages instead of Library
        # bands / a hidden profile-menu page. Resolved by
        # `app/instance_config.py::get_named_browse_destinations_enabled()`.
        "named_browse_destinations": {
            "kind": "bool",
            "default": _flag_default("instance", "named_browse_destinations", False),
            "hint": (
                "Named browse destinations instead of a single Library. Off "
                "(default): the rail and /library render exactly as they do "
                "today. Wins over library.rail_bands when both are on."
            ),
        },
        # Deployment display name — page titles, email subjects, and the
        # /login <h1> + <title> an install agent reads to verify operator
        # identity before trusting the instance (#2329). Left unset, the app
        # falls back to the generic "AI Harness" default, which the
        # new-instance doctor's `branding` check now flags as an error
        # rather than silently skipping. Resolved by
        # `app/instance_config.py::get_instance_name()`.
        "name": {
            "kind": "string",
            "hint": (
                "Deployment display name (e.g. 'Acme Data Analyst'). Shown in page "
                "titles, email subjects, and the /login heading — an install agent "
                "verifying the login page before trusting it treats an unset name "
                "as unattributed and may refuse to proceed. Distinct from `brand` "
                "below (the product name) — this is the deploying organization."
            ),
        },
        # Product-name brand string (distinct from `name` above — the
        # deploying organization). Resolved by
        # `app/instance_config.py::get_instance_brand()`.
        "brand": {
            "kind": "string",
            "hint": "Product-name brand shown in analyst-facing copy (/home, /setup, /login). Defaults to 'Agnes'.",
        },
        "brand_short": {
            "kind": "string",
            "hint": "Short form of `brand` for mid-sentence use (e.g. brand 'Acme Data Analyst' -> short 'Acme'). Defaults to `brand`.",
        },
        "subtitle": {
            "kind": "string",
            "hint": "Tagline shown under the instance name.",
        },
        # Operator credit — distinct from the "Made by Keboola" OSS-authorship
        # credit, which is fixed template copy. Feeds the shared footer
        # ("Deployed by <this>") and the /login "Operated by <this>" line.
        "copyright": {
            "kind": "string",
            "hint": "Operator/organization credit, e.g. 'Acme Corp'. Renders as 'Deployed by <this>' in the footer and 'Operated by <this>' on /login. Empty omits both lines (vendor-neutral default).",
        },
        "logo_svg": {
            "kind": "string",
            "hint": "Raw inline <svg> markup for the header + /login brand slot. Empty renders no logo.",
        },
        "favicon": {
            "kind": "string",
            "hint": "Favicon href: an uploaded image (a data: URI, up to 50 KB), a static path or an absolute URL.",
        },
        # Operator-injected HTML/JS blocks rendered into base.html.
        # The hint documents the per-item shape so the
        # operator knows what to paste. Resolved by
        # `app/instance_config.py::get_custom_scripts()`.
        "custom_scripts": {
            "kind": "array",
            "hint": (
                "Operator-injected HTML/JS blocks rendered into base.html. "
                "Each entry: {name: str, enabled: bool, placement: "
                "head_start|head_end|body_end, html: str}. Used for feedback "
                "widgets, analytics tags, and error-capture snippets. Rendered with "
                "| safe — admin trust boundary. Review "
                "third-party widget privacy posture before enabling (most "
                "capture session data). Applies on the next page load."
            ),
        },
        # Operator-authored Support HTML rendered inside the welcome
        # hero on /home, below the operator-owned Overview footnotes.
        # Resolved by `app/instance_config.py::get_instance_support()`.
        # Typical content: a one-line invitation pointing at a chat
        # space, mailing list, or internal runbook. Empty value =
        # block hidden (OSS stays vendor-neutral).
        "support": {
            "kind": "string",
            "hint": (
                "HTML body rendered inside the welcome hero's Support "
                "block on /home (mint-accent panel below the Overview "
                "footnotes). Typically a one-line invitation linking to "
                "a chat space, mailing list, or runbook — e.g. "
                "'<p><strong>Need help?</strong> Drop into our "
                '<a href="https://chat.example.com/room/xxx">Support</a> '
                "chat space.</p>'. Rendered with | safe — admin trust "
                "boundary (link target is operator-controlled). Empty "
                "value hides the block."
            ),
        },
        # /me/activity's cross-user leaderboard + team roll-up. Off by
        # default — see the `activity_leaderboard` switch in
        # app/switches.py for why. Resolved via `switch_value()`, not a
        # dedicated get_*() accessor.
        "activity_leaderboard": {
            "kind": "bool",
            "default": False,
            "hint": (
                "Add a top-10 leaderboard and per-team participation panel to the "
                "bottom of /me/activity, ranked by tokens used in the selected "
                "period. Off by default: it names colleagues and their teams."
            ),
        },
        "activity_leaderboard_teams": {
            "kind": "select",
            "options": ["groups", "directory"],
            "default": "groups",
            "hint": (
                "Where the leaderboard's team labels and Teams panel come from: "
                "`groups` (the instance's groups, the default) or `directory` (each "
                "person's unit from the directory an admin imported with "
                "`agnes admin directory import`; people the directory does not know "
                "are shown as 'Not in the directory'). Read on every render."
            ),
        },
    },
    "data_source": {
        "type": {
            "kind": "select",
            "options": ["keboola", "bigquery", "local", "csv"],
            "default": "local",
            "hint": (
                "Active data source connector. "
                "`keboola` — pulls tables from Keboola Storage API (configure stack_url + token below). "
                "`bigquery` — queries BigQuery remotely via the DuckDB BQ extension (configure bigquery block below). "
                "`local` — CSV/parquet files placed directly in the data directory. "
                "`csv` — alias for local."
            ),
        },
        "bigquery": {
            "kind": "object",
            "hint": "BigQuery connection knobs (read more in docs/DEPLOYMENT.md)",
            "fields": {
                "project": {
                    "kind": "string",
                    "hint": (
                        "GCP project holding the data. Every registered BigQuery "
                        "row resolves under it unless the row sets `bq_fqn` "
                        "(`project.dataset.table`), which overrides all three "
                        "parts for that row alone. Register a table living in "
                        "another project that way rather than repointing this "
                        "global. Analyst `--remote` SQL may only name this "
                        "project directly; other projects are reachable only "
                        "through a registered row."
                    ),
                },
                "location": {
                    "kind": "string",
                    "hint": (
                        "BigQuery location/region the datasets live in (e.g. "
                        "`us-central1`, `EU`). Must match the data's actual "
                        "location: a mismatch surfaces as `404 Not found: "
                        "Table ... was not found in location <location>` even "
                        "when the table exists."
                    ),
                },
                "billing_project": {
                    "kind": "string",
                    "hint": (
                        "GCP project to bill BQ jobs against. Set when SA can read "
                        "the data project but cannot bill there (e.g. shared read-only "
                        "data project). Defaults to data_source.bigquery.project. "
                        "Mismatch → 403 USER_PROJECT_DENIED on every BQ call."
                    ),
                    # Issue #160 §4.7.5: when this field is empty in the
                    # admin form, the JS template shows "(defaults to <project>)"
                    # as placeholder text — surfacing the access.py:339-340
                    # fallback rule directly in the UI without the operator
                    # having to read source. Path is walked against the
                    # `original` config payload from GET /api/admin/server-config.
                    "placeholder_from": ["data_source", "bigquery", "project"],
                },
                "max_bytes_per_materialize": {
                    "kind": "int",
                    "default": 10737418240,
                    "hint": (
                        "Cost guardrail for query_mode='materialized' BQ scans (dry-run "
                        "check before running). Bytes processed; exceeds → registration "
                        "or sync rejected. 0 disables the gate. Default 10737418240 = 10 GiB."
                    ),
                },
                "bq_max_scan_bytes": {
                    "kind": "int",
                    "default": 5368709120,
                    "hint": (
                        "Cost guardrail for `agnes query --remote` against query_mode='remote' "
                        "BQ rows (dry-run check on the underlying SELECT before execute). "
                        "Bytes processed; exceeds → 400 remote_scan_too_large with a "
                        "`agnes snapshot create` suggestion. 0 disables the gate. Default 5368709120 = 5 GiB."
                    ),
                },
                "query_timeout_ms": {
                    "kind": "int",
                    "default": 600000,
                    "hint": (
                        "DuckDB BigQuery extension query timeout (milliseconds). Applied "
                        "via `SET bq_query_timeout_ms` after every `LOAD bigquery` on "
                        "every BQ-touching DuckDB session (orchestrator remote-view "
                        "ATTACH, BqAccess factory, standalone extractor). Extension "
                        "default is 90 000 ms = 90 s, which is too tight for analyst "
                        "queries against view-backed datasets — bumped to 600 000 ms = "
                        "10 min by default. Set 0 to fall through to the extension "
                        "default. Note: the underlying BQ jobs.query RPC caps the wait "
                        "at ~200 s per call; the extension polls on top, so the "
                        "effective ceiling is this value but each poll round-trip is "
                        "~200 s. DuckDB itself emits a warning when this is set above "
                        "~200 s — that warning is informational, not an error."
                    ),
                },
            },
        },
        "keboola": {
            "kind": "object",
            "hint": "Keboola Storage API connection",
            "fields": {
                "stack_url": {
                    "kind": "string",
                    "hint": (
                        "e.g. https://connection.keboola.com (instance-specific stack URL). "
                        "Validated against private-IP allowlist on save (SSRF guard)."
                    ),
                },
            },
        },
        "databricks": {
            "kind": "object",
            "hint": (
                "Databricks SQL warehouse connection (query_mode='materialized' rows + "
                "Unity Catalog metric-view sync). Token comes from the DATABRICKS_TOKEN "
                "env var / vault secret, never from YAML."
            ),
            "fields": {
                "host": {
                    "kind": "string",
                    "hint": (
                        "Workspace URL, e.g. https://adb-1234567890123456.7.azuredatabricks.net "
                        "or https://dbc-a1b2c3d4-e5f6.cloud.databricks.com. https-only, no path."
                    ),
                },
                "warehouse_id": {
                    "kind": "string",
                    "hint": (
                        "SQL warehouse ID the Statement Execution API runs on (SQL "
                        "Warehouses → your warehouse → Connection details)."
                    ),
                },
                "catalog": {
                    "kind": "string",
                    "hint": (
                        "Default Unity Catalog catalog. Registered rows resolve "
                        "`bucket` as a schema inside it (a dotted bucket "
                        "'catalog.schema' overrides per row); the semantic-layer "
                        "sync enumerates its metric views."
                    ),
                },
                "max_bytes_per_materialize": {
                    "kind": "int",
                    "default": 10737418240,
                    "hint": (
                        "Cost guardrail for query_mode='materialized' Databricks rows. "
                        "Caps the statement RESULT size via the API's byte_limit (no "
                        "dry-run primitive exists, unlike BigQuery) — a truncated "
                        "result is rejected, never written. 0 disables. Default "
                        "10737418240 = 10 GiB."
                    ),
                },
                "statement_timeout_seconds": {
                    "kind": "int",
                    "default": 900,
                    "hint": (
                        "Client-side deadline on a materialize statement; on expiry "
                        "the statement is cancelled on the warehouse and the row "
                        "errors. 0 disables. Default 900."
                    ),
                },
                "max_bytes_per_remote_query": {
                    "kind": "int",
                    "default": 1073741824,
                    "hint": (
                        "Cost guardrail for interactive `agnes query --remote` against "
                        "query_mode='remote' rows. Caps the bytes the warehouse may "
                        "RETURN (the API's byte_limit) — not the bytes it scanned, "
                        "which Databricks does not expose. A capped result is refused, "
                        "never returned short. 0 disables. Default 1073741824 = 1 GiB."
                    ),
                },
                "remote_query_timeout_seconds": {
                    "kind": "int",
                    "default": 120,
                    "hint": (
                        "Deadline on an interactive remote query. Shorter than the "
                        "materialize timeout because a human is waiting. Default 120."
                    ),
                },
                "scan_timeout_seconds": {
                    "kind": "int",
                    "default": 900,
                    "hint": (
                        "Deadline on a SNAPSHOT statement (`agnes snapshot create`, "
                        "/api/v2/scan) against a query_mode='remote' row. Longer than "
                        "the interactive timeout on purpose: a snapshot is a "
                        "materialize, not an answer someone is waiting on. Its SIZE "
                        "bound is api.scan.max_result_bytes, not "
                        "max_bytes_per_remote_query. 0 disables. Default 900."
                    ),
                },
                "semantic_layer_catalogs": {
                    "kind": "array",
                    "item_kind": "string",
                    "hint": (
                        "Extra Unity Catalog catalogs the metric-view sync should "
                        "enumerate, beyond the configured `catalog`. Empty = just "
                        "`catalog`."
                    ),
                },
                "attach_enabled": {
                    "kind": "bool",
                    "default": False,
                    "hint": (
                        "EXPERIMENTAL. Attach Unity Catalog into DuckDB via the "
                        "uc_catalog + delta community extensions, so remote Databricks "
                        "tables can be JOINed against local parquets. Off by default: "
                        "it installs community extensions and sends the workspace PAT "
                        "to the endpoint (pin it with AGNES_REMOTE_ATTACH_HOST_ALLOWLIST). "
                        "Without it, remote rows still work — every statement runs on "
                        "the SQL warehouse instead."
                    ),
                },
            },
        },
        "snowflake": {
            "kind": "object",
            "hint": (
                "Snowflake connection (query_mode='remote' rows resolved locally by the "
                "DuckDB snowflake extension + query_mode='materialized' rows written to "
                "parquet on the scheduler tick). Use auth_type 'password' (default) with "
                "token_env / SNOWFLAKE_PASSWORD, or 'key_pair' with private_key_env / "
                "SNOWFLAKE_PRIVATE_KEY. Credential values are env/vault-backed, never from YAML."
            ),
            "fields": {
                "account": {
                    "kind": "string",
                    "hint": (
                        "Snowflake account identifier, e.g. xy12345 or "
                        "xy12345.eu-central-1. The `.snowflakecomputing.com` suffix is "
                        "appended when absent; give the bare identifier, no scheme or path. "
                        "The resulting host must pass AGNES_REMOTE_ATTACH_HOST_ALLOWLIST — "
                        "otherwise the credential is never sent and the row errors."
                    ),
                },
                "user": {
                    "kind": "string",
                    "hint": (
                        "Snowflake user the ATTACH authenticates as. Its default role "
                        "applies unless `role` overrides it."
                    ),
                },
                "database": {
                    "kind": "string",
                    "hint": (
                        "Default database registered rows resolve `bucket` against (a "
                        "dotted bucket 'database.schema' overrides it per row)."
                    ),
                },
                "warehouse": {
                    "kind": "string",
                    "hint": (
                        "Warehouse that runs materialize statements and live remote "
                        "queries. Sized and billed on the Snowflake side — Agnes does not "
                        "resume or suspend it."
                    ),
                },
                "role": {
                    "kind": "string",
                    "hint": ("Optional Snowflake role to assume. Empty = the user's default role."),
                },
                "auth_type": {
                    "kind": "select",
                    "options": ["password", "key_pair"],
                    "default": "password",
                    "hint": (
                        "Authentication method: 'password' or 'key_pair'. With key_pair, "
                        "set private_key_env / private_key_passphrase_env instead of token_env."
                    ),
                },
                "token_env": {
                    "kind": "string",
                    "default": SF_TOKEN_ENV,
                    "hint": (
                        "Name of the environment variable holding the Snowflake password "
                        "(the name, never the password itself). Used when auth_type is "
                        "'password'. Falls back to the vault secret of the same name when "
                        "the env var is unset. Default SNOWFLAKE_PASSWORD."
                    ),
                },
                "private_key_env": {
                    "kind": "string",
                    "default": SF_PRIVATE_KEY_ENV,
                    "hint": (
                        "Name of the environment variable holding the Snowflake private key "
                        "for key-pair auth (the name, never the key itself). The value may "
                        "be a PEM string or JSON with {private_key, passphrase?}. Used when "
                        "auth_type is 'key_pair'. Falls back to the vault secret of the same "
                        "name. Default SNOWFLAKE_PRIVATE_KEY."
                    ),
                },
                "private_key_passphrase_env": {
                    "kind": "string",
                    "default": SF_PRIVATE_KEY_PASSPHRASE_ENV,
                    "hint": (
                        "Name of the environment variable holding the optional passphrase "
                        "for the Snowflake private key. Used when auth_type is 'key_pair' "
                        "and the private key is encrypted. Falls back to the vault secret "
                        "of the same name. Default SNOWFLAKE_PRIVATE_KEY_PASSPHRASE."
                    ),
                },
                "max_bytes_per_materialize": {
                    "kind": "int",
                    "default": 10737418240,
                    "hint": (
                        "Cost guardrail for query_mode='materialized' Snowflake rows. "
                        "Caps the written parquet size in bytes (no dry-run primitive "
                        "exists, unlike BigQuery) — an oversized result is rejected, never "
                        "published. 0 disables. Default 10737418240 = 10 GiB."
                    ),
                },
            },
        },
    },
    "email": {
        # SMTP fields render via the populated path (always set when email
        # is enabled); no commonly-missing optional knobs at this layer.
    },
    "telegram": {
        # Rarely missing; leave empty.
    },
    "theme": {
        # Cosmetic only; rarely missing.
    },
    "server": {
        "public_url": {
            "kind": "string",
            "hint": (
                "Absolute base URL of this instance (e.g. https://data.acme.com). "
                "Needed for the MCP catalog's OAuth 'Connect' flow to build a "
                "redirect_uri, Slack deep links, and artifact/data-app links where "
                "there is no inbound request to derive the host from. Empty → those "
                "degrade to a root-relative path or fail with a named 409, per surface."
            ),
        },
    },
    "auth": {
        "max_rescope_ancestors": {
            "kind": "int",
            "default": 8,
            "hint": (
                "How many times in a row (0-32) a token minted by `agnes init --as-admin` can itself be "
                "rescoped before POST /cli/auth/rescope-surface answers 409. Every token in the chain is "
                "checked on each request the newest one makes. Read on every call."
            ),
        },
        "allowed_domain": {
            "kind": "string",
            "hint": (
                "Comma-separated list of allowed sign-in email domains (e.g. "
                "'acme.com,acme-internal.com'). Single domain works too. Empty → no "
                "domain restriction (any verified Google identity can sign in)."
            ),
        },
        # Keboola sign-in + token-header API auth. Declared so the panel
        # renders structured fields with hints — in particular the
        # `allow_token_header` boolean as a toggle rather than a free-text
        # box (Devin Review on PR #1288; same failure shape as `mcp` in
        # #1183). Read by app/auth/providers/keboola_verify.py.
        "keboola": {
            "kind": "object",
            "hint": (
                "Sign in with Keboola (OAuth) + optional X-StorageApi-Token "
                "API auth. Membership in project_id is the trust boundary — "
                "see config/instance.yaml.example for the full notes."
            ),
            "fields": {
                "stack_url": {
                    "kind": "string",
                    "hint": (
                        "Keboola stack URL tokens are verified against, e.g. "
                        "https://connection.keboola.com. https only. Empty → falls "
                        "back to data_source.keboola.stack_url."
                    ),
                },
                "oauth_host": {
                    "kind": "string",
                    "hint": (
                        "Host serving /oauth/authorize + /oauth/token. https only. "
                        "Empty → falls back to stack_url (OAuth lives on the "
                        "connection host)."
                    ),
                },
                "project_id": {
                    "kind": "string",
                    "required": True,
                    "hint": (
                        "Keboola project this instance is bound to — tokens from any "
                        "other project are rejected. Required for both the OAuth "
                        "login and the token-header auth, unless multi_project_mode "
                        "is select/auto — there '*' (or empty) means any project the "
                        "sign-in's introspect lists with an allowed role."
                    ),
                },
                "client_id": {
                    "kind": "string",
                    "hint": (
                        "OAuth client id issued by Keboola for your stack (not "
                        "self-service — ask your Keboola contact). Only the OAuth "
                        "login needs it; token-header auth works without one."
                    ),
                },
                "client_secret": {
                    "kind": "secret",
                    "hint": (
                        "OAuth client secret. Use a ${KEBOOLA_OAUTH_CLIENT_SECRET} "
                        "env-var reference (don't paste the secret directly)."
                    ),
                },
                "allowed_roles": {
                    "kind": "array",
                    "item_kind": "string",
                    "hint": (
                        "Keboola project roles permitted to sign in (e.g. admin, "
                        "share). Empty/unset → any role the project admits, "
                        "guest/readOnly included."
                    ),
                },
                "allow_token_header": {
                    "kind": "bool",
                    "default": _flag_default_path(("auth", "keboola", "allow_token_header"), False),
                    "hint": (
                        "Accept a Keboola Storage API master token in the "
                        "X-StorageApi-Token header as API authentication (existing "
                        "users only, never provisions). Off by default: a plain "
                        "Storage token carries no interactive factor, so this "
                        "bypasses any MFA/SSO enforced on web logins. See "
                        "docs/feature-flags.md."
                    ),
                },
                "multi_project_mode": {
                    "kind": "select",
                    "options": ["disabled", "select", "auto"],
                    "default": _switch_default_path(("auth", "keboola", "multi_project_mode"), "disabled"),
                    "hint": (
                        "What a Keboola sign-in does with the user's OTHER projects. "
                        "disabled = the single-project login only. select = discover "
                        "at login, the user imports chosen projects via "
                        "/api/auth/keboola/projects. auto = every allowed project is "
                        "connected on each login (PAT minted + vaulted, connection + "
                        "chat tools, kbc-<project>-<role> membership sync, semantic "
                        "layer for master tokens). Needs AGNES_VAULT_KEY. See "
                        "docs/feature-flags.md."
                    ),
                },
            },
        },
        # Microsoft Entra ID group sync. Declared so `group_sync_enabled`
        # renders as a toggle rather than a free-text box — same rationale
        # as `keboola.allow_token_header` above (Devin Review on PR #1288).
        # Read by app/auth/microsoft_group_sync.py.
        "microsoft": {
            "kind": "object",
            "hint": (
                "Mirror the signed-in user's Entra ID group memberships into "
                "user_group_members (source='microsoft_sync') on every Microsoft "
                "sign-in. See docs/auth-microsoft-oauth.md before enabling — it "
                "needs its own Entra admin-consent grant."
            ),
            "fields": {
                "group_sync_enabled": {
                    "kind": "bool",
                    "default": _flag_default_path(("auth", "microsoft", "group_sync_enabled"), False),
                    "hint": (
                        "Off by default: enabling it also widens the OAuth consent "
                        "scope requested at /auth/microsoft/login to the delegated "
                        "Graph permission GroupMember.Read.All, which needs admin "
                        "consent in the Entra app registration and a restart to take "
                        "effect. See docs/feature-flags.md."
                    ),
                },
            },
        },
        "sso": {
            "kind": "object",
            "hint": (
                "External SSO sign-in, Microsoft Entra ID preset: mirror the signed-in "
                "user's Entra ID group memberships into the same entra:<object id> "
                "groups on every SSO sign-in. See docs/auth-sso-entra.md."
            ),
            "fields": {
                "group_sync_enabled": {
                    "kind": "bool",
                    "default": _flag_default_path(("auth", "sso", "group_sync_enabled"), False),
                    "hint": (
                        "Off by default. Applies from the next sign-in, no restart: the "
                        "sign-in then asks for the delegated Graph permission "
                        "GroupMember.Read.All, so the customer's Entra admin must add it "
                        "to the app registration and grant admin consent first, or Entra "
                        "refuses the sign-in."
                    ),
                },
            },
        },
    },
    "ai": {
        "vertex": {
            "kind": "object",
            "hint": "Google Vertex AI settings, used when provider='vertex'.",
            "fields": {
                "project_id": {
                    "kind": "string",
                    "hint": "The Google Cloud project the Vertex calls run in and are billed to.",
                },
                "region": {
                    "kind": "string",
                    "hint": (
                        "Where Vertex calls go: global, a multi-region (eu, us) or a region such as "
                        "europe-west1. Empty falls back to CLOUD_ML_REGION, then global."
                    ),
                },
                "model_regions": {
                    "kind": "map",
                    "key_kind": "string",
                    "value_kind": "string",
                    "default": {},
                    "hint": (
                        "Per-model region, for a model the region above does not serve — the EU and US "
                        "multi-regions serve only Claude 4.7 and newer, so map an older model to a region that "
                        "serves it. Keys match any snapshot of the model. Applies to every server-side "
                        "Vertex call (vision, scan OCR, anonymization, fact extraction, auto-title, guardrails); "
                        "an explicit extraction.facts.vertex_region still wins. Chat turns through the broker "
                        "stay on the chat region."
                    ),
                },
            },
        },
        "base_url": {
            "kind": "string",
            "hint": (
                "Required for provider='openai_compat' (LiteLLM, OpenRouter, vLLM, etc.). "
                "Ignored when provider='anthropic'. Examples: https://litellm.example.com, "
                "https://openrouter.ai/api/v1."
            ),
        },
        "structured_output": {
            "kind": "select",
            "options": ["strict", "json", "auto"],
            "default": "auto",
            "hint": (
                "JSON-schema enforcement strategy. strict=Layer 1 only "
                "(Anthropic/OpenAI native, fail otherwise). json=Layer 1 + Layer 2 "
                "fallback. auto=all three layers including prompt-based JSON (most "
                "compatible, least strict)."
            ),
        },
    },
    # materialize — file-lock TTL for the concurrent-materialize safety net.
    # A single field; more knobs may follow as the feature matures.
    "materialize": {
        "lock_ttl_seconds": {
            "kind": "int",
            "default": 86400,
            "hint": (
                "How long (seconds) before a stale materialize lock file is "
                "reclaimed. The lock is a .parquet.lock sibling file; if the "
                "holder process is hard-killed, the next attempt reclaims the "
                "lock once the file's mtime is older than this TTL. "
                "Default 86400 (24 h). Min 60, max 604800 (7 days). "
                "Lower only if you know materializes never exceed the new value "
                "and your host regularly hard-kills processes."
            ),
        },
    },
    "guardrails": {
        "min_description_chars": {
            "kind": "int",
            "default": 60,
            "hint": (
                "Minimum character floor for skill / agent / plugin "
                "descriptions on flea-market uploads (the inline content "
                "guardrail). Real-world Claude skill descriptions cluster "
                "150–220 chars; the default 60 is the bottom of the bar "
                "to catch placeholders. Bump to 100+ to push submitters "
                "closer to the ecosystem norm. Min 1."
            ),
        },
        "min_command_description_chars": {
            "kind": "int",
            "default": 25,
            "hint": (
                "Minimum character floor for slash-command descriptions. "
                "Tighter than skills because commands are one-verb "
                'actions ("run tests", "format code"). Default 25. Min 1.'
            ),
        },
        "min_distinct_words": {
            "kind": "int",
            "default": 5,
            "hint": (
                "Minimum number of DISTINCT words in any description "
                "string. Defends against padding-only descriptions like "
                '"description description description" that hit the '
                "character count but say nothing. Default 5. Min 1."
            ),
        },
        "min_body_chars": {
            "kind": "int",
            "default": 200,
            "hint": (
                "Minimum body-content floor for skill / agent files "
                "(the markdown after the YAML frontmatter). Real skill "
                "bodies run 500–2000 chars; the default 200 is a "
                '"one paragraph" floor that catches stubs. Min 1.'
            ),
        },
        "enabled": {
            "kind": "bool",
            "default": True,
            "hint": (
                "Master kill-switch for the LLM guardrail tier. When "
                "False (or when ANTHROPIC_API_KEY / LLM_API_KEY is "
                "absent), uploads still run the inline mechanical "
                "checks but skip the LLM security + content-quality "
                "review and auto-approve. Default True."
            ),
        },
        "review_model": {
            "kind": "select",
            "default": "haiku",
            "options": ["haiku", "sonnet", "opus"],
            "hint": (
                "Anthropic model tier for the LLM security + content "
                "review. Haiku is the cheapest and fastest; Sonnet / "
                "Opus catch subtler prompt-injection + vague descriptions "
                "at proportionally higher per-upload cost."
            ),
        },
        "blocked_quota_per_day": {
            "kind": "int",
            "default": 50,
            "hint": (
                "Per-submitter cap on `blocked_llm` + `review_error` "
                "rows in the trailing 24h. Bounds the worst case where "
                "a bot loops on bundles that survive inline checks but "
                "trip the async LLM reviewer. Inline failures are "
                "hard-rejected upstream (no row, not counted). 0 "
                "disables the quota. Default 50."
            ),
        },
        "blocked_bundle_ttl_days": {
            "kind": "int",
            "default": 30,
            "hint": (
                "How many days to keep a blocked bundle's bytes on disk. "
                "The submission row + sha256 + size always survive; only "
                "the bytes get removed. 0 disables the purge entirely. "
                "Default 30."
            ),
        },
        "stuck_review_grace_seconds": {
            "kind": "int",
            "default": 1800,
            "hint": (
                "How long a submission may stay at `status='pending_llm'` "
                "before the reaper flips it to `review_error`. Default "
                "1800 (30 min) comfortably exceeds Sonnet / Opus p99 "
                "wall time. 0 disables the reaper."
            ),
        },
    },
    "library": {
        "show_unverified_trust": {
            "kind": "bool",
            "default": True,
            "hint": (
                "Show the 'Community' trust marker beside the name of a "
                "user-authored Store item your organization has not verified. "
                "On by default, so every Library row states its provenance — "
                "Organization, Verified, or Community. Turn it off to restore "
                "the older look, where an unverified item is marked only by the "
                "absence of a marker. Organization and Verified are unaffected."
            ),
        },
        "auto_share_admin_uploads": {
            "kind": "bool",
            "default": False,
            "hint": (
                "Share a collection an admin creates in the Library with the "
                "Everyone group at creation, so admin uploads are visible to "
                "the whole workspace with no manual share step. The grant is "
                "an ordinary Everyone grant — revocable per collection in the "
                "Share dialog. Off by default: turning it on changes only "
                "collections created afterwards. Non-admin uploads and chat "
                "file drops stay private."
            ),
        },
        "rail_bands": {
            "kind": "bool",
            "default": False,
            "hint": (
                "Show Marketplace, Data Packages and Memory as their own rows "
                "beside Library in the rail. Off by default: the three "
                "sections stay reachable at /library?scope=available, "
                "?section=data_package and ?section=memory_domain, and the "
                "Library row highlights for all three while their own rows "
                "are hidden."
            ),
        },
    },
    "marketplace": {
        "curators_url": {
            "kind": "string",
            "hint": (
                "URL the 'See all curators →' link on /marketplace points to "
                "(e.g. an internal wiki page listing curators accountable for "
                "the curated marketplace). Empty → the link is hidden. "
                "Validated against private-IP allowlist on save (SSRF guard)."
            ),
        },
        "git_cache_max_mb": {
            "kind": "int",
            "default": GIT_CACHE_DEFAULT_MAX_MB,
            "hint": (
                "Disk budget in MB for the per-caller bare repos served at "
                "/marketplace.git (DATA_DIR/marketplaces/git-cache). When a new "
                "repo is built, repos idle for 7 days are removed, then the "
                "least recently served ones until the cache fits this budget. "
                "A repo served or built in the last 30 minutes is never removed. "
                "Read on every sweep; no restart needed."
            ),
        },
    },
    # Per-tenant connector params served by GET /api/connectors/params and
    # written into every analyst's `.claude/agnes/.env` by `agnes init`.
    # Only `globals` is registry-known — the sibling keys are per-connector
    # slugs (connector-gws, connector-atlassian, …) whose set comes from the
    # seed manifest at runtime, so they can't be enumerated statically here.
    # Operators add them via the section's JSON editor; unknown slugs are
    # dropped (with a server-side warning) by the manifest allowlist in
    # app/api/connectors.py.
    "connectors": {
        "globals": {
            "kind": "object",
            "hint": (
                "Instance-wide params written to every analyst's .env "
                "(e.g. AGNES_INSTANCE_BRAND). Keep user credentials and "
                "server-side secrets out of globals; connector app "
                "identifiers (e.g. the GWS OAuth client secret) belong "
                "under their per-connector section as plain values."
            ),
        },
    },
}

# Keys whose values must be redacted from the audit diff, GET /server-config
# and the overlay export. Shared with the overlay loader, which resolves a
# `${VAR}` only into a key this list marks as a credential.
_SECRET_KEY_PATTERNS: tuple[str, ...] = SECRET_KEY_PATTERNS


def _declared_boolean_fields() -> frozenset[str]:
    """Field names the registry declares as ``kind: "bool"``.

    A boolean cannot be a credential, so these must never be masked — and the
    consequence of masking one is worse than a cosmetic glitch. ``_mask(False)``
    returns ``"***"``, the UI's bool renderer coerces with ``!!value``, and
    ``!!"***"`` is ``true``: an operator who turned a switch OFF sees it ON and
    the next "Save section" posts ``true``, silently undoing what they did.
    That is exactly what happened to ``mcp.allow_query_param_token``, whose
    name contains the substring "token" (Devin Review on #1183).

    Derived from the registry rather than an allowlist so a future boolean is
    covered without anyone remembering this failure mode. Both registries feed
    it: the ``_KNOWN_FIELDS`` panel declarations AND the ``SWITCHES`` registry
    — a bool switch whose leaf name carries a redactor substring (e.g.
    ``auth.keboola.allow_token_header`` / ``mcp.allow_query_param_token``, both
    matching "token") would otherwise render as ``***`` on the settings screen,
    the same failure mode this guards against.
    """
    from_known = {
        name for section in _KNOWN_FIELDS.values() for name, spec in section.items() if spec.get("kind") == "bool"
    }
    from_switches = {s.config_keys[-1] for s in SWITCHES if s.kind == "bool" and s.config_keys}
    return frozenset(from_known | from_switches)


def _declared_numeric_fields() -> frozenset[str]:
    """Field names the registry declares as ``kind: "int"`` / ``"float"`` —
    the numeric sibling of :func:`_declared_boolean_fields`, for the same
    reason: a number cannot be a credential, and masking one is worse than
    cosmetic. ``chat.max_session_tokens`` carries the substring "token" by
    naming coincidence; redacted, GET /server-config hands the panel ``***``
    for a ``type=number`` input, the browser shows it empty, and the next
    "Save section" posts ``null`` — silently resetting the operator's budget
    to the default. ``agnes admin config export`` would likewise omit it as a
    "secret". Walks nested object declarations too (``auth.keboola.fields``),
    and the SWITCHES registry, so a future numeric knob is covered without
    anyone remembering this failure mode.
    """

    def _walk(fields: dict):
        for name, spec in fields.items():
            kind = spec.get("kind")
            if kind in ("int", "float"):
                yield name
            elif kind == "object" and isinstance(spec.get("fields"), dict):
                yield from _walk(spec["fields"])

    from_known = {name for section in _KNOWN_FIELDS.values() for name in _walk(section)}
    from_switches = {s.config_keys[-1] for s in SWITCHES if s.kind in ("int", "float") and s.config_keys}
    return frozenset(from_known | from_switches)


def _is_secret_key(key: str) -> bool:
    """True if a config key holds a credential and should be masked in audit
    logs, GET /server-config, and the config export — unless the registry
    declares it as a boolean or a number, neither of which can be one."""
    k = key.lower()
    if k in _declared_boolean_fields() or k in _declared_numeric_fields():
        return False
    return any(pat in k for pat in _SECRET_KEY_PATTERNS)


def _mask(value: Any) -> str:
    """Replacement value used in the audit diff for secret fields.

    We deliberately do NOT preserve length or any hint about the secret —
    the diff is read by other admins, and there's no operator value to
    leaking "the new SMTP password is 16 chars". `***` is enough to show
    that the field changed without exposing it.
    """
    if value in (None, ""):
        return "<empty>"
    return "***"


# Sentinel values produced by `_mask`. Any patch leaf that arrives at a
# secret-keyed slot still bearing one of these strings means the caller
# round-tripped the GET payload (which redacts secret-keyed children inside
# nested objects) without changing the value — `_strip_redacted_sentinels`
# drops the leaf so deep-merge preserves whatever the overlay already had,
# rather than persisting the placeholder on top of the real secret.
_REDACTED_SENTINELS: frozenset = frozenset({"***", "<empty>"})


def _strip_redacted_sentinels(value: Any, key_hint: str = "") -> Any:
    """Recursively drop secret-keyed leaves whose value is a redaction sentinel.

    Symmetric with `_redact`: the GET handler masks secret-keyed children
    inside nested objects so the form never shows cleartext, and this
    function is the write-side counterpart that ensures the placeholder
    doesn't make a round-trip back into the overlay, so an API caller
    (CLI / script) that forgets to scrub can't corrupt secrets via this
    endpoint.
    """
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if _is_secret_key(k) and isinstance(v, str) and v in _REDACTED_SENTINELS:
                continue
            out[k] = _strip_redacted_sentinels(v, k)
        return out
    if isinstance(value, list):
        return [_strip_redacted_sentinels(item, key_hint) for item in value]
    return value


def _redact(value: Any, key_hint: str = "") -> Any:
    """Recursively mask secret-looking fields in a config subtree.

    `key_hint` is the parent key — used so a string value like
    ``"${KEBOOLA_TOKEN}"`` under ``token_env`` is masked even though the
    value itself isn't a credential, because the key signals it points at
    one.
    """
    if isinstance(value, dict):
        return {k: (_mask(v) if _is_secret_key(k) else _redact(v, k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(item, key_hint) for item in value]
    if key_hint and _is_secret_key(key_hint):
        return _mask(value)
    return value


def _diff_dicts(before: dict, after: dict, path: str = "") -> list[dict[str, Any]]:
    """Flat list of changed fields between two dicts.

    Output: [{"path": "email.smtp_host", "before": "...", "after": "..."}].
    Diff is computed on RAW values, then each row's `before`/`after` is
    masked via `_mask` when the leaf key matches `_is_secret_key` — pre-
    masking the inputs would collapse a secret rotation (e.g. password A
    → password B) into "no diff" because both sides redact to ``"***"``,
    and the audit log would then silently fail to record one of the most
    security-relevant changes. Compare raw, redact when emitting.

    Recurses into a dict on either side (treating the missing side as
    `{}`) so adding a brand-new section reports per-field paths
    (`email.smtp_host`) rather than a single opaque `email` blob — that
    keeps the audit row useful when an admin populates a section for the
    first time.
    """
    changes: list[dict[str, Any]] = []
    keys = set(before.keys()) | set(after.keys())
    for key in sorted(keys):
        new_path = f"{path}.{key}" if path else key
        b_val = before.get(key)
        a_val = after.get(key)
        b_is_dict = isinstance(b_val, dict)
        a_is_dict = isinstance(a_val, dict)
        # Dict-vs-dict (or dict-vs-None) → recurse for per-field paths.
        if b_is_dict and a_is_dict:
            changes.extend(_diff_dicts(b_val, a_val, new_path))
        elif b_is_dict and a_val is None:
            changes.extend(_diff_dicts(b_val, {}, new_path))
        elif a_is_dict and b_val is None:
            changes.extend(_diff_dicts({}, a_val, new_path))
        # Dict↔scalar shape change is recorded as a single replacement at
        # the parent path. Recursing with `{}` would lose the scalar side
        # entirely (admin sets `keboola: {…}` to `keboola: "disabled"` —
        # auditor would see members removed but never the new value).
        # The dict side may itself contain secret-keyed children (e.g.
        # `keboola: {token_env: ${KEBOOLA_TOKEN}}` resolved to cleartext);
        # `_redact` masks those children even when the parent key isn't
        # secret-named, so the audit log doesn't leak ${ENV_VAR}-resolved
        # values when a section is replaced wholesale.
        elif b_is_dict != a_is_dict:
            if _is_secret_key(key):
                changes.append(
                    {
                        "path": new_path,
                        "before": _mask(b_val),
                        "after": _mask(a_val),
                    }
                )
            else:
                changes.append(
                    {
                        "path": new_path,
                        "before": _redact(b_val, key) if b_is_dict else b_val,
                        "after": _redact(a_val, key) if a_is_dict else a_val,
                    }
                )
        elif b_val != a_val:
            if _is_secret_key(key):
                changes.append(
                    {
                        "path": new_path,
                        "before": _mask(b_val),
                        "after": _mask(a_val),
                    }
                )
            else:
                changes.append({"path": new_path, "before": b_val, "after": a_val})
    return changes


def _load_current_instance_yaml() -> dict:
    """Return the editor's view of instance.yaml — deep-merge of static +
    overlay via ``app.instance_config.load_instance_config``.

    Readers (GET /server-config) hit the cache and trust that writers
    invalidate. Writers must call ``reset_cache()`` explicitly *before*
    the read so they see the latest disk state in the read-modify-write
    sequence. The shared helper is the authoritative source so the editor
    never sees a different view than the rest of the running app.
    """
    from app.instance_config import load_instance_config

    return load_instance_config()


def _public_view(config: dict) -> dict:
    """Return a config dict safe to render in the admin UI form.

    Deep-copies and redacts secret-looking fields so an admin can see
    *which* fields are populated without the cleartext leaking into the
    rendered HTML / browser DevTools.
    """
    import copy

    return _redact(copy.deepcopy(config))


# --- Overlay export/apply (agnes admin config export / apply, Track D3) -----
#
# `_public_view` above (used by GET /server-config) masks EVERY secret-shaped
# key to `***`/`<empty>` for on-screen display — including keys like
# `token_env`/`private_key_env` that hold an env-var NAME, not a credential
# (see the docstring on `_is_secret_key`'s callers). That over-redaction is
# fine for a settings form nobody round-trips, but it is wrong for
# `agnes admin config export`: a NAME reference is not a secret and must
# survive so a fresh instance can be onboarded from the exported YAML.
#
# `_export_scrub` instead OMITS a secret-shaped leaf only when its value is
# a literal (neither an env-var-name key nor an unresolved `${VAR}`
# reference) — the one shape that could actually leak a credential into a
# git-reviewed file.
_ENV_REF_RE = re.compile(r"^\$\{[A-Za-z0-9_]+\}$")


def _is_env_name_key(key: str) -> bool:
    """True for the `*_env` naming convention (`token_env`, `private_key_env`,
    …) that stores an env-var NAME, never the credential itself — see
    `config/instance.yaml.example`'s "never YAML" comments on these fields."""
    return key.lower().endswith("_env")


# Env-var identifiers are `[A-Za-z_][A-Za-z0-9_]*` (POSIX shell rules — the
# same charset every `os.environ` lookup in this codebase assumes). A
# `*_env`-suffixed key is only a safe pass-through when its VALUE actually
# has this shape — an admin who mis-suffixes a pasted literal (a plausible
# mistake in the free-form `connectors` section, where field names are
# admin-chosen) must not get free rein over `_is_env_name_key`'s allowlist.
_ENV_NAME_VALUE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _is_valid_env_name_value(value: Any) -> bool:
    """True if `value` looks like an env-var NAME rather than a pasted
    literal — the shape a `*_env`-suffixed key's value must have to be
    trusted as a name reference instead of scrubbed as an ordinary leaf."""
    return isinstance(value, str) and bool(_ENV_NAME_VALUE_RE.match(value))


def _looks_like_env_ref(value: Any) -> bool:
    """True if `value` is an unresolved `${VAR}` placeholder — a pointer to
    an env var, not a cleartext secret."""
    return isinstance(value, str) and bool(_ENV_REF_RE.match(value))


# Sections whose sub-schema is genuinely free-form — admin-typed keys that
# no static registry enumerates. `connectors` is the one instance today: its
# `_KNOWN_FIELDS` entry above documents that the sibling keys of `globals`
# are per-connector slugs sourced from the runtime seed manifest, and its
# own hint text SANCTIONS storing "connector app identifiers... as plain
# values" there — e.g. `connectors."connector-slack".SLACK_WEBHOOK_URL`.
# `_is_secret_key`'s 8 substring patterns cannot police a key name they've
# never seen, so for these sections export can't use a key-name blocklist
# at all — it flips to a POSITIVE allowlist instead: keep ONLY a `${VAR}`
# reference or an `*_env`-named key; every other literal is omitted,
# INCLUDING one that doesn't look secret-shaped (a plain string, a bool, a
# number) — the section's admin-typed nature makes any finer carve-out
# unreliable by construction. The transparency note the endpoint returns
# alongside `sections` (`omitted_keys`) is what keeps this from silently
# discarding a legitimate non-secret global.
_FREE_FORM_EXPORT_SECTIONS: frozenset = frozenset({"connectors"})

# --- Value-shape backstop ----------------------------------------------
#
# Defense-in-depth for a literal secret pasted into a field whose NAME
# doesn't hint at a credential anywhere in the overlay, in ANY section —
# not just the free-form ones above (e.g. an admin naming a custom BigQuery
# field `webhook` instead of `token`). Deliberately conservative: an
# ordinary hostname, email, or short enum must never be caught, so this
# only fires on shapes that are unambiguously a credential — a PEM block, a
# signed JWT, a URL carrying userinfo or a long opaque path segment (the
# shape of a Slack/Discord/Teams incoming-webhook token, a presigned link,
# an OAuth callback code, …), or a single long opaque alphanumeric run
# typical of an API key/hash. This is a backstop, not a claim of
# completeness — it will not catch every secret shape, which is exactly why
# `_FREE_FORM_EXPORT_SECTIONS` and the `omitted_keys` transparency note
# exist alongside it rather than in place of it.
_JWT_RE = re.compile(r"^eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}$")
_URL_USERINFO_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://[^/\s@]+:[^/\s@]+@")
_ALNUM_ONLY_RE = re.compile(r"^[A-Za-z0-9]+$")
_URL_TOKEN_SEGMENT_MIN_LEN = 20
_OPAQUE_TOKEN_MIN_LEN = 24


def _looks_like_secret_value(value: Any) -> bool:
    """True if `value` is a literal string that is unambiguously
    credential-shaped, independent of what key it is stored under."""
    if not isinstance(value, str) or _looks_like_env_ref(value):
        return False
    v = value.strip()
    if not v:
        return False
    if "-----BEGIN" in v:
        return True
    if _JWT_RE.match(v):
        return True
    if v.lower().startswith(("http://", "https://")):
        if _URL_USERINFO_RE.match(v):
            return True
        path = v.split("?", 1)[0].split("#", 1)[0]
        segments = [s for s in path.split("/") if s]
        last = segments[-1] if segments else ""
        return len(last) >= _URL_TOKEN_SEGMENT_MIN_LEN and bool(_ALNUM_ONLY_RE.match(last))
    return len(v) >= _OPAQUE_TOKEN_MIN_LEN and bool(_ALNUM_ONLY_RE.match(v))


def _export_scrub(
    value: Any,
    *,
    free_form: bool = False,
    path: str = "",
    omitted: list[str] | None = None,
) -> Any:
    """Recursively drop secret-shaped values from an overlay subtree —
    dict VALUES keyed on their key name, list ITEMS on their shape alone
    (a list element has no key to name-match).

    A `${VAR}` reference always wins and is kept verbatim, checked first
    and unconditionally on every leaf regardless of key or position. Next,
    for a dict leaf only, a `*_env`-suffixed key whose value actually looks
    like an env-var NAME (`_is_valid_env_name_value` — not a pasted
    literal) is kept verbatim too. Past those two carve-outs, three
    independent gates, any one omits a leaf:

    1. Key-name gate (`_is_secret_key`) — dict leaves only, as before.
    2. Free-form-section gate (`free_form=True`, set by the caller for every
       section in `_FREE_FORM_EXPORT_SECTIONS`, and propagated to every
       descendant — dict AND list — once set) — a positive allowlist:
       every literal is omitted regardless of key name, list position, or
       shape.
    3. Value-shape gate (`_looks_like_secret_value`) — fires everywhere,
       free-form or not, dict value or list item alike.

    A dict/list value caught by gate 1 or 2 is not blanket-dropped — it is
    recursed into (forcing `free_form=True` for the subtree) so a nested
    `${VAR}` reference or `*_env` key inside it still survives; only an
    actual literal leaf is omitted. `omitted` collects the dotted/indexed
    path (`a.b[2].c`) of every leaf actually dropped, so the caller can
    surface a transparency note instead of a silent drop.
    """
    if omitted is None:
        omitted = []
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            child_path = f"{path}.{k}" if path else k
            if _looks_like_env_ref(v):
                out[k] = v
                continue
            if _is_env_name_key(k) and _is_valid_env_name_value(v):
                out[k] = v
                continue
            if _is_secret_key(k) or free_form or _looks_like_secret_value(v):
                if isinstance(v, (dict, list)):
                    out[k] = _export_scrub(v, free_form=True, path=child_path, omitted=omitted)
                else:
                    omitted.append(child_path)
                continue
            out[k] = _export_scrub(v, free_form=free_form, path=child_path, omitted=omitted)
        return out
    if isinstance(value, list):
        out_list: list[Any] = []
        for i, item in enumerate(value):
            item_path = f"{path}[{i}]"
            if isinstance(item, (dict, list)):
                out_list.append(_export_scrub(item, free_form=free_form, path=item_path, omitted=omitted))
                continue
            if _looks_like_env_ref(item):
                out_list.append(item)
                continue
            if free_form or _looks_like_secret_value(item):
                omitted.append(item_path)
                continue
            out_list.append(item)
        return out_list
    return value


_REPOINT_SAMPLE_SIZE = 5


def _effective_config_after(config_path: Path, sections: dict[str, dict[str, Any]]) -> dict:
    return _effective_config_for_overlay(
        _deep_merge(_read_overlay_leniently(config_path), {s: p for s, p in sections.items() if isinstance(p, dict)})
    )


def _read_overlay_leniently(config_path: Path) -> dict:
    import yaml

    overlay: dict = {}
    if config_path.exists():
        try:
            overlay = yaml.safe_load(config_path.read_text()) or {}
        except Exception:  # noqa: BLE001
            overlay = {}
    return overlay if isinstance(overlay, dict) else {}


def _effective_config_for_overlay(overlay: dict) -> dict:
    import copy

    from app import instance_config as runtime_config
    from app.config_env_refs import resolve_overlay_env_refs

    try:
        from config.loader import load_instance_config as _load_static

        base = _load_static() or {}
    except Exception:  # noqa: BLE001
        base = {}
    effective = runtime_config._deep_merge(base, resolve_overlay_env_refs(overlay))
    return runtime_config._apply_config_endpoint_locks(copy.deepcopy(effective))


def _guard_connection_repoint(
    before: dict,
    sections: dict[str, dict[str, Any]],
    confirmed: bool,
    *,
    prospective: dict | None = None,
) -> None:
    """Refuse an unconfirmed change to *which upstream* a data source points at.

    Registrations resolve their upstream against the instance's one connection
    per source (see `app/connection_identity.py`), and the result is baked into
    the extract's `_remote_attach.url` and each remote view's
    ``sf."SCHEMA"."TABLE"``. Repointing the connection therefore invalidates
    every existing row of that source at once — and the failure is silent from
    the operator's seat: reads fail at bind time deep in a query, materialized
    syncs fail at COPY time, and `last_sync_status` keeps showing the last
    successful run. The save path used to apply such a patch without a word.

    Fires only when the source already HAS registrations: first-time setup has
    nothing to break, and nagging there would train operators to click through.
    """
    if confirmed:
        return
    patch = sections.get("data_source")
    if not isinstance(patch, dict):
        return

    before_ds = before.get("data_source")
    before_ds = before_ds if isinstance(before_ds, dict) else {}
    prospective_ds = (prospective or {}).get("data_source") if prospective is not None else None

    from app.connection_identity import identity_changes
    from src.repositories import table_registry_repo

    for source, source_patch in patch.items():
        if not isinstance(source_patch, dict):
            continue
        before_block = before_ds.get(source)
        before_block = before_block if isinstance(before_block, dict) else {}
        if isinstance(prospective_ds, dict):
            after_block = prospective_ds.get(source)
            after_block = after_block if isinstance(after_block, dict) else {}
            changes = identity_changes(source, before_block, after_block, replace_semantics=True)
        else:
            changes = identity_changes(source, before_block, source_patch)
        if not changes:
            continue

        try:
            affected = table_registry_repo().list_by_source(source)
        except Exception:
            # A registry the guard cannot read is not a reason to block a
            # config save — the operator may be fixing exactly that.
            logger.exception("connection-repoint guard: registry lookup failed for %s", source)
            continue
        if not affected:
            continue

        raise HTTPException(
            status_code=409,
            detail={
                "error": "connection_change_affects_registrations",
                "source": source,
                # Same masking rule as the audit diff — the field name carries
                # the operator-relevant signal, so a credential-pointer leaf
                # does not need its value echoed to be understood.
                "changes": [
                    {
                        "field": c["field"],
                        "before": _mask(c["before"]) if _is_secret_key(c["field"]) else c["before"],
                        "after": _mask(c["after"]) if _is_secret_key(c["field"]) else c["after"],
                    }
                    for c in changes
                ],
                "affected_tables": len(affected),
                "sample_tables": [str(r.get("id")) for r in affected[:_REPOINT_SAMPLE_SIZE]],
                "hint": (
                    f"{len(affected)} registered table(s) resolve against the current "
                    f"{source} connection and will stop resolving after this change; "
                    "they need re-registering (or a matching schema on the new "
                    "upstream). Resend with confirm_connection_change=true to apply."
                ),
            },
        )


class ServerConfigUpdateRequest(BaseModel):
    """Patch payload for POST /api/admin/server-config.

    Only the sections listed in `_EDITABLE_SECTIONS` are accepted; anything
    else is rejected with 400. `confirm_danger` must be true if the patch
    touches a danger-zone section (auth.*, server.*) or changes one of the
    raw-markup fields in `_DANGER_FIELDS` (`instance`: logo_svg, logo_mark_svg,
    support, overview, custom_scripts), and `confirm_connection_change` must
    be true to repoint a data source that already has registrations.
    """

    sections: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description="Per-section patch dict (e.g. {'instance': {'name': 'X'}})",
    )
    confirm_danger: bool = Field(
        default=False,
        strict=True,
        description=(
            "Must be true to apply changes touching auth.* or server.*, or changing one "
            "of the raw-markup instance fields listed as danger_fields on GET"
        ),
    )
    confirm_connection_change: bool = Field(
        default=False,
        description=(
            "Must be true to repoint a data_source connection that registered "
            "tables already resolve against (see 409 "
            "connection_change_affects_registrations)"
        ),
    )
    confirm_widen: bool = Field(
        default=False,
        description=(
            "Must be true to apply a data_source.bigquery.project change that makes BigQuery tables read with "
            "the service identity instead of each person's own access (see 409 enforcement_mode_would_widen)"
        ),
    )


# Optional BQ fields whose runtime defaults are documented but which used to
# be invisible in the editor when YAML omitted them. The data_source.bigquery
# subtree renders as a JSON textarea; a key that's absent from the GET
# payload literally cannot appear in the form for the operator to edit. We
# surface them with their documented defaults so the UI always shows them as
# editable knobs — see Phase J of the admin-tables-cleanup work.
#
#   - billing_project: defaults to data project; explicit value needed when
#     the SA can read the data project but not bill against it.
#   - max_bytes_per_materialize: cost guardrail for `query_mode='materialized'`
#     (default 10 GiB; 0 disables; null falls through to the default).
_BQ_OPTIONAL_FIELD_DEFAULTS: dict[str, Any] = {
    # `billing_project` intentionally NOT seeded here. The empty-string
    # default would inject `billing_project: ""` into every GET payload,
    # which makes the JS `isUnset = (value === undefined)` check evaluate
    # False — and the `(defaults to <project>)` placeholder feature
    # (#160 §4.7.5) would never render. Leaving it absent keeps the
    # field in the unset rendering path so placeholder_from fires.
    # Devin Review iter #3 on PR #168.
    "max_bytes_per_materialize": 10737418240,
    "bq_max_scan_bytes": 5368709120,
}


def _ensure_bq_optional_fields(sections: dict[str, Any]) -> None:
    """In-place: add missing BQ optional fields to data_source.bigquery so the
    UI's JSON-textarea renders them as editable keys. Existing values are
    preserved — only absent keys are populated with their documented default.
    """
    ds = sections.get("data_source")
    if not isinstance(ds, dict):
        return
    bq = ds.get("bigquery")
    if not isinstance(bq, dict):
        # No BQ subsection — leave alone. Non-BQ instances don't need these
        # knobs, and creating an empty bigquery dict would be misleading.
        return
    for key, default in _BQ_OPTIONAL_FIELD_DEFAULTS.items():
        bq.setdefault(key, default)


_UNSET = object()


def _known_fields_resolved() -> dict:
    """Per-request view of ``_KNOWN_FIELDS`` with preset-aware defaults.

    The registry's ``default`` literals are what the panel renders for an
    UNSET field — and what "Save section" then persists verbatim
    (``collectSection`` posts every rendered leaf). For the preset-coupled
    knobs a static literal is therefore a footgun: under the redesign
    preset (the only one) the switch would render OFF
    (runtime: ON) and a routine section save would silently flip the whole
    instance back to the classic model / blue theme (Devin Review on
    #1199 — the same failure mode the #1190 unset-boolean fix addressed).
    Patch the coupled leaves at request time from the same preset helpers
    the runtime getters resolve through.
    """
    import copy

    from app.instance_config import MCP_OAUTH_REDIRECT_URI_DEFAULTS, preset_flag_default, preset_knob_default

    fields = copy.deepcopy(_KNOWN_FIELDS)
    fields["mcp"]["oauth_redirect_uri_allowlist"]["default"] = list(MCP_OAUTH_REDIRECT_URI_DEFAULTS)
    fields["features"]["stack_auto_membership"]["default"] = preset_flag_default("stack_auto_membership")
    fields["instance"]["theme"]["default"] = preset_knob_default("theme")
    # Same one-tier-up failure for the Keboola multi-project mode: the
    # recommended deployment sets it ONLY via env
    # (AGNES_KEBOOLA_MULTI_PROJECT_MODE=auto), so the unset key rendered the
    # registry's static `disabled` and a routine auth-section save persisted
    # that into the overlay — invisible while the env var is present, a
    # silent revert of the whole feature the day the operator drops it
    # (Devin Review on this PR). Render the RESOLVED mode instead, so a save
    # writes what is actually in force.
    from app.switches import switch_value

    fields["auth"]["keboola"]["fields"]["multi_project_mode"]["default"] = switch_value("keboola_multi_project_mode")
    # The project id is required exactly when the single-project gate is in
    # force. Under an active discovery mode (`select`/`auto`) it is optional
    # — unset/`'*'` IS the wildcard — and a static `required: True` rendered
    # a required marker beside a hint telling the operator to leave it
    # blank, nudging them to pin a project and silently disable the
    # wildcard they intended (Devin Review on this PR, sixteenth round).
    fields["auth"]["keboola"]["fields"]["project_id"]["required"] = (
        switch_value("keboola_multi_project_mode") == "disabled"
    )
    # `chat.concurrency_per_user` resolves LIVE from the MERGED config
    # (app/chat/config.py::concurrency_cap), so the runtime honours a value
    # that sits in the static `config/instance.yaml` base — a file this panel
    # never renders, since it only lists the writable overlay's keys. Rendering
    # the dataclass default there would offer 3 for an instance actually
    # enforcing 5, and `collectSection` posts every rendered leaf: one routine
    # chat-section save would silently lower the cap. Same failure mode as the
    # preset-coupled leaves above, so the same fix — render what is in force.
    fields["chat"]["concurrency_per_user"]["default"] = _chat_concurrency_in_force()
    # The two knobs the 2026-09-22 vocabulary alignment renamed resolve
    # LIVE through the legacy fallback (`graph.*`, then the retired
    # `facts.*`), but `_KNOWN_FIELDS` is built once at import — so the
    # registry froze whatever the legacy key held at boot. An operator who
    # changed `facts.enabled` or `facts.visibility_mode` afterwards reached
    # the runtime but not this panel, and `collectSection` posts every
    # rendered leaf, so a routine graph-section save persisted the stale
    # boot-time value under the preferred key and outranked the live one.
    # Exactly the failure mode the preset-coupled leaves above describe, so
    # the same fix: resolve at request time. Retire with LEGACY_CONFIG_KEYS.
    fields["graph"]["enabled"]["default"] = bool(_renamed_knob_default(("graph", "enabled"), False))
    fields["graph"]["visibility_mode"]["default"] = _renamed_knob_default(("graph", "visibility_mode"), "any_evidence")
    # Same rule for the navigation chrome, which now has a layer BELOW the
    # overlay: an operator brand's `shell`. Under a `topnav` brand and no
    # explicit choice the runtime serves topbar while the registry's static
    # literal rendered `rail`, so the first save of any instance setting
    # persisted `rail` and silently retired the brand's own navigation.
    from app.instance_config import get_nav_style

    fields["instance"]["nav_style"]["default"] = get_nav_style()
    _resolve_support_defaults(fields)
    _resolve_jira_defaults(fields)
    # Env-lock honesty (T3): mark the extraction leaves a deploy-time env var
    # currently pins so the panel renders them read-only instead of offering
    # a write path a save would silently never reach.
    _apply_extraction_env_locks(fields)
    # Same honesty for the credential endpoints a deployment pins (#2515) —
    # these live in `auth`/`data_source`, so they get their own cross-section
    # pass rather than riding the `extraction`-scoped one above.
    _apply_endpoint_env_locks(fields)
    # And for the `support` leaves an AGNES_SUPPORT_* variable overrides.
    _apply_support_env_locks(fields)
    _apply_artifacts_env_locks(fields)
    return fields


def _chat_concurrency_in_force() -> int:
    """The per-user session cap the chat runtime would enforce right now.

    Same overlay-only ChatConfig source `_chat_flag_runtime_view` uses for the
    chat flags, handed to the runtime's own resolver so the panel and the
    enforcement can never disagree. Never raises: an unreadable overlay falls
    back to the dataclass default, which is what `load_chat_config` applies to
    an absent file anyway.
    """
    try:
        from app.chat.config import concurrency_cap, load_chat_config
        from app.secrets import _state_dir

        return concurrency_cap(load_chat_config(_state_dir() / "instance.yaml"))
    except Exception:
        logger.exception("could not resolve the chat concurrency cap in force; rendering the built-in default")
        from app.chat.config import ChatConfig

        return ChatConfig().concurrency_per_user


def _feature_flags_inventory() -> list[dict[str, Any]]:
    """Read-only snapshot of every registered feature flag (#1022).

    ``source`` tells the operator where the effective value came from:
    ``"env"`` when the flag's env var is present in the process environment
    (wins regardless of instance.yaml), ``"config"`` when instance.yaml (the
    static base or the admin server-config overlay, deep-merged — see
    ``load_instance_config``) sets the key explicitly, or ``"default"`` when
    neither is set and the flag's hardcoded default applies. The
    ``config``-vs-``default`` distinction is resolved with a sentinel probe
    through ``get_value`` rather than re-deciding truthiness here, so this
    stays a thin read of ``feature_enabled``'s own resolution.

    ``chat`` is the one flag whose runtime does NOT read the merged config:
    ``app/main.py`` loads it via ``load_chat_config(DATA_DIR/state/
    instance.yaml)`` — the writable overlay file alone, never the static
    ``config/instance.yaml`` base. To keep this panel honest (an operator
    setting ``chat.enabled`` only in the static base would otherwise see
    "on" here while the running app has chat off), the chat row resolves
    from the same overlay-only source the runtime uses.
    """
    from app.instance_config import (
        FEATURE_FLAGS,
        LEGACY_CONFIG_KEYS,
        LEGACY_ENV_VARS,
        PRESET_COUPLED_FLAGS,
        feature_enabled_with_legacy,
        get_value,
        preset_flag_default,
    )

    def _flag_source(flag: Any) -> str:
        """Where a flag's effective value actually came from.

        Legacy-aware on BOTH halves, because the runtime is: a knob renamed by
        the 2026-09-22 vocabulary alignment is still honoured under its retired
        spelling for one release, and a probe that checks only the current one
        reports "default" for an instance that has the flag explicitly set.
        That makes this panel say the opposite of what the instance is doing —
        the one thing an operator consults it to rule out. The retired spelling
        is still `env`/`config`; it is the same operator decision, written
        differently.
        """
        if os.environ.get(flag.env_var) is not None:
            return "env"
        if flag.env_var in LEGACY_ENV_VARS and os.environ.get(LEGACY_ENV_VARS[flag.env_var]) is not None:
            return "env"
        if get_value(*flag.config_keys, default=_UNSET) is not _UNSET:
            return "config"
        legacy_keys = LEGACY_CONFIG_KEYS.get(tuple(flag.config_keys))
        if legacy_keys and get_value(*legacy_keys, default=_UNSET) is not _UNSET:
            return "config"
        return ""

    out: list[dict[str, Any]] = []
    for flag in FEATURE_FLAGS:
        if flag.kind != "bool":
            # Every OTHER select switch resolves its STRING through the
            # switch registry. The boolean path below coerces any option to
            # True ("disabled" included — coerce_flag_value only knows
            # 0/false/no/off/empty), so a three-way mode read as a boolean
            # told the operator it was on while it was off (Devin Review on
            # this PR; the experience skip above was keyed by NAME, so the
            # second select switch fell straight into the trap the comment
            # there warns about). Same row shape as the leading experience
            # row: value_label carries the mode, effective mirrors
            # "resolved away from the default".
            if flag.name in _CHAT_RUNTIME_FLAGS:
                # A select that is ALSO chat-runtime-resolved (chat_provider):
                # switch_value() raises for runtime_view switches by design —
                # the runtime reads the overlay file alone, via
                # load_chat_config — so its string comes from the same view
                # the boolean chat flags use below.
                value_raw, source = _chat_flag_runtime_view(flag)
                value = str(value_raw)
            else:
                from app.switches import switch_value

                value = switch_value(flag.name)
                source = _flag_source(flag) or "default"
            out.append(
                {
                    "name": flag.name,
                    "value_label": str(value),
                    "effective": value != flag.default,
                    "source": source,
                    "default": flag.default,
                    "env_var": flag.env_var,
                    "description": flag.description,
                    "effect": flag.effect,
                    "editable": flag.editable,
                    "lock_reason": flag.lock_reason,
                }
            )
            continue
        if flag.name in _CHAT_RUNTIME_FLAGS:
            effective, source = _chat_flag_runtime_view(flag)
        else:
            # Preset-coupled flags resolve against the preset-implied default
            # (what the runtime getters actually use), so this panel never
            # reports "off/default" while the running instance has the flag
            # on via ``experience: redesign``.
            default_val = preset_flag_default(flag.name) if flag.name in PRESET_COUPLED_FLAGS else flag.default
            effective = feature_enabled_with_legacy(*flag.config_keys, env_var=flag.env_var, default=default_val)
            source = _flag_source(flag)
            if not source:
                if flag.name in PRESET_COUPLED_FLAGS and default_val != flag.default:
                    source = "preset"
                else:
                    source = "default"
        out.append(
            {
                "name": flag.name,
                "effective": effective,
                "source": source,
                "default": flag.default,
                "env_var": flag.env_var,
                "description": flag.description,
                "effect": flag.effect,
                "editable": flag.editable,
                "lock_reason": flag.lock_reason,
            }
        )
    return out


#: Registry switches whose runtime value comes from `load_chat_config` rather
#: than the merged config, mapped to the ChatConfig attribute holding it.
#: Derived from `runtime_view` so a third chat-resolved switch cannot be added
#: without the panel following — the previous hand-written dict was the reason
#: this needed a Devin Review note on #1146/#1157.
#:
#: Restricted to `config_keys[0] == "chat"`: `_chat_flag_runtime_view` below
#: reads `raw.get("chat")` and calls `load_chat_config`, so a switch outside
#: the chat section declaring `runtime_view` would silently resolve against
#: the wrong section rather than fail. The assertion turns that into a loud
#: import-time error instead — a non-chat `runtime_view` needs its own
#: resolver, not a bigger map here.
_CHAT_RUNTIME_FLAGS = {
    s.name: s.runtime_view for s in SWITCHES if s.runtime_view and s.config_keys and s.config_keys[0] == "chat"
}
assert len(_CHAT_RUNTIME_FLAGS) == sum(1 for s in SWITCHES if s.runtime_view), (
    "a switch declares runtime_view outside the chat section; _chat_flag_runtime_view "
    "only knows how to resolve chat.* — give it a dedicated resolver instead of widening this map"
)


def _chat_flag_runtime_view(flag) -> tuple:
    """(effective, source) for a flag the chat runtime resolves itself.

    ``load_chat_config`` already applies the flag's env override, so
    ``effective`` matches what a restart would produce; the source label probes
    the overlay file for the explicit key.
    """
    import yaml

    from app.chat.config import load_chat_config
    from app.secrets import _state_dir

    key = _CHAT_RUNTIME_FLAGS[flag.name]
    overlay_path = _state_dir() / "instance.yaml"
    effective = getattr(load_chat_config(overlay_path), key)
    env_raw = os.environ.get(flag.env_var)
    # The "env" label must mirror each flag's own resolver: the boolean chat
    # flags coerce ANY set value (blank included), but the select resolver
    # (`_resolve_chat_provider`) treats a blank env as unset and falls
    # through to yaml/default — labeling that "env" would tell the operator
    # a pin exists where none does.
    env_set = env_raw is not None and (flag.kind != "select" or env_raw.strip() != "")
    if env_set:
        return effective, "env"
    try:
        raw = yaml.safe_load(overlay_path.read_text()) or {}
        has_key = key in ((raw.get("chat") or {}) if isinstance(raw, dict) else {})
    except Exception:
        has_key = False
    return effective, ("config" if has_key else "default")


@router.get("/server-config")
async def get_server_config(
    user: dict = Depends(require_admin),
):
    """Return the current instance.yaml with secrets redacted.

    Used by the /admin/server-config UI to prefill its form. The redacted
    payload mirrors the actual file shape, so the UI doesn't need to know
    the schema — it iterates over the editable sections and renders the
    fields it finds. Empty sections still show in the response so the form
    knows to render their headers.
    """
    config = _load_current_instance_yaml()
    redacted = _public_view(config)
    # Surface every editable section so the UI renders them even when the
    # file omits them — operator can populate from scratch without manual
    # JSON edits.
    visible_sections = list(_EDITABLE_SECTIONS)
    sections = {section: _project_partial_section(section, redacted.get(section, {})) for section in visible_sections}
    # Always surface the optional BQ knobs so the operator sees them in the
    # UI's JSON editor instead of having to know they exist (Phase J).
    _ensure_bq_optional_fields(sections)
    _hide_retired_keys(sections)
    # Env-lock honesty (T3): show the ACTUALLY-resolved value for a leaf a
    # deploy-time env var currently pins, not whatever instance.yaml happens
    # to hold underneath it — see `_apply_extraction_env_overrides`.
    _apply_extraction_env_overrides(sections)
    _apply_support_env_overrides(sections)
    _apply_artifacts_env_overrides(sections)
    _apply_jira_in_force(sections)
    log_safe(
        user_id=user.get("id"),
        action="server_config.read",
        resource="instance.yaml",
        params={"view": "redacted"},
    )
    return {
        "sections": sections,
        "editable_sections": visible_sections,
        "danger_sections": list(_DANGER_SECTIONS),
        "danger_fields": {section: list(fields) for section, fields in _DANGER_FIELDS.items()},
        "secret_key_patterns": list(_SECRET_KEY_PATTERNS),
        # Known-but-optional fields per section so the UI can render
        # placeholders for fields the operator hasn't set yet (Phase J).
        # Subagents 2-4 populate the bodies; the renderer ships now so the
        # mechanism is wired end-to-end and adding entries is purely a
        # data-edit in `_KNOWN_FIELDS` above.
        "known_fields": _known_fields_resolved(),
        # Read-only feature-flag inventory (#1022 canonicalization) — every
        # flag registered in app.instance_config.FEATURE_FLAGS, its effective
        # value, and where it resolved from. Toggling still happens through
        # the per-section editors above (or an env var); this is display-only.
        "feature_flags": _feature_flags_inventory(),
    }


@router.get("/server-config/overlay")
async def get_server_config_overlay(
    user: dict = Depends(require_admin),
):
    """Return the raw, editable-section-only instance.yaml OVERLAY.

    The export projection behind ``agnes admin config export`` /
    ``agnes admin config apply`` — a small, reviewable slice of the config
    an operator can commit to a PR to onboard a new client from a known-good
    baseline (Track D3). Distinct from ``GET /server-config`` above:

    - This reads the overlay file directly — no merge with the static
      config, no ``${VAR}`` resolution — so an unresolved env reference
      round-trips as the reference, never the cleartext value it resolves
      to at runtime.
    - Only sections that actually exist in the overlay are returned (an
      admin who never touched a section shouldn't see it materialize in
      their exported YAML); every returned section is still one of
      ``_EDITABLE_SECTIONS``, so the output is always valid ``apply`` input.
    - Secret-shaped LITERAL values are omitted, not masked — an env-var
      NAME (``token_env``, itself validated to actually look like a name
      rather than a mis-suffixed pasted literal) or a ``${VAR}`` reference
      passes through unchanged, but a real cleartext credential never
      leaves the server (see ``_export_scrub``). This applies two ways:
      (a) any section in ``_FREE_FORM_EXPORT_SECTIONS`` (``connectors``
      today — an admin-typed dict whose key names no registry enumerates,
      e.g. ``connectors."connector-slack".SLACK_WEBHOOK_URL``) has EVERY
      literal leaf omitted, not just secret-*named* ones, because a
      key-name blocklist cannot police a key it has never seen; (b) a
      value that is unambiguously credential-shaped (a PEM block, a JWT, a
      URL with userinfo or a long opaque path segment, a long opaque
      alphanumeric run) is omitted everywhere else too, regardless of its
      key's name. Both apply equally to a LIST item, which has no key to
      name-match at all — a scalar array entry gets the same free-form and
      value-shape checks as a dict value, indexed in ``omitted_keys`` as
      ``a.b[2]``. There is no DB config table — the overlay IS the
      writable state POST /server-config maintains.
    - ``omitted_keys`` lists the dotted path of every leaf this endpoint
      dropped, so the operator knows what to set via env/``${VAR}`` on the
      target instead of silently losing it — `agnes admin config export`
      surfaces this as a YAML comment header and a stderr note.

    Deliberately REST+CLI only, never MCP-exposed — see CONTRIBUTING.md's
    "operator security-posture diagnostics" standing exemption: a one-call
    dump of the instance's entire editable config surface (which upstream
    it points at, what auth is configured) is reconnaissance in a
    prompt-injected chat session, not an agent affordance.
    """
    raw = _load_raw_overlay()
    omitted: list[str] = []
    sections = {
        section: _export_scrub(
            _project_partial_section(section, raw[section]),
            free_form=section in _FREE_FORM_EXPORT_SECTIONS,
            path=section,
            omitted=omitted,
        )
        for section in _EDITABLE_SECTIONS
        if isinstance(raw.get(section), dict) and _project_partial_section(section, raw[section])
    }
    _hide_retired_keys(sections)
    sections = {section: patch for section, patch in sections.items() if patch}
    log_safe(
        user_id=user.get("id"),
        action="server_config.read",
        resource="instance.yaml",
        params={"view": "overlay"},
    )
    return {
        "sections": sections,
        "editable_sections": list(_EDITABLE_SECTIONS),
        "omitted_keys": sorted(omitted),
        "retired_keys": sorted(".".join(path) for path in _RETIRED_CONFIG_KEYS),
    }


@router.get("/server-config/settings", response_model=ServerConfigSettingsResponse)
async def get_server_config_settings(
    user: dict = Depends(require_admin),
) -> ServerConfigSettingsResponse:
    """Every setting of the redesigned server-config page as one typed list.

    Presentation comes from ``app.api.server_config_layout``; value, source,
    env locks, effect and danger come from the same registry and helpers the
    ``GET /server-config`` editor uses. Secret values are never returned.
    """
    from app.api.server_config_settings import build_settings_response

    response = await run_in_threadpool(build_settings_response)
    log_safe(
        user_id=user.get("id"),
        action="server_config.read",
        resource="instance.yaml",
        params={"view": "settings"},
    )
    return response


@router.get("/server-config/overview", response_model=ServerConfigOverviewResponse)
async def get_server_config_overview(
    user: dict = Depends(require_admin),
) -> ServerConfigOverviewResponse:
    """What needs attention, one status line per area, setup progress and
    settings still waiting for a restart: the redesigned page's home view.

    Every item comes from a real check (sign-in domains, AI key, email relay,
    chat key, connected sources) or the audit log; nothing is sampled.
    """
    from app.api.server_config_overview import build_overview_response

    response = await run_in_threadpool(build_overview_response)
    log_safe(
        user_id=user.get("id"),
        action="server_config.read",
        resource="instance.yaml",
        params={"view": "overview"},
    )
    return response


@router.get("/server-config/connection-tests", response_model=ConnectionTestsResponse)
async def get_connection_tests(user: dict = Depends(require_admin)) -> ConnectionTestsResponse:
    """The latest recorded test of each connection on the redesigned page, so a
    card can say "Working, checked 2 days ago" after a reload."""
    from app.api.server_config_overview import build_connection_tests_response

    response = await run_in_threadpool(build_connection_tests_response)
    log_safe(
        user_id=user.get("id"),
        action="server_config.read",
        resource="instance.yaml",
        params={"view": "connection_tests"},
    )
    return response


@router.post("/server-config/connection-tests", response_model=ConnectionTestResult, status_code=201)
async def post_connection_test(
    body: ConnectionTestRecord, user: dict = Depends(require_super_admin)
) -> ConnectionTestResult:
    """Record the result of a connection test run from the page (audited as
    ``connection.test``; the plain result only, never a key)."""
    from app.api.server_config_overview import record_connection_test

    return await run_in_threadpool(record_connection_test, body, user)


@router.get("/server-config/history", response_model=ServerConfigHistoryResponse)
async def get_server_config_history(
    area: str | None = Query(None, description="Only changes that touched this area"),
    limit: int = Query(50, ge=1, le=200),
    user: dict = Depends(require_admin),
) -> ServerConfigHistoryResponse:
    """Plain-language list of recent configuration changes, newest first.

    Read from the audit log: settings saves (with layout labels and readable
    values, secrets only as "updated") and the secret / connection actions of
    the hand-built cards.
    """
    from app.api.server_config_overview import build_history_response

    response = await run_in_threadpool(build_history_response, area, limit)
    log_safe(
        user_id=user.get("id"),
        action="server_config.read",
        resource="instance.yaml",
        params={"view": "history", "area": area},
    )
    return response


_RETIRED_CONFIG_KEYS: dict[tuple[str, ...], str] = {
    ("data_source", "keboola", "skip_unchanged"): (
        "it was retired in 1.4 and is ignored; skipping unchanged Keboola tables is the per-table "
        "`on_change` refresh mode now. Send null to remove a leftover value."
    ),
    ("features", "artifact_editor_assistant"): (
        "it is ignored; the Agnes assistant in the browser editor is covered by features.artifact_web_editor. "
        "Send null to remove a leftover value."
    ),
    ("features", "artifact_editor_diagrams"): (
        "it is ignored; diagrams in the browser editor are covered by features.artifact_web_editor. "
        "Send null to remove a leftover value."
    ),
    ("features", "artifact_editor_message_routing"): (
        "it is ignored; the message box in the browser editor is covered by features.artifact_web_editor. "
        "Send null to remove a leftover value."
    ),
    ("features", "keboola_exact_decimals"): (
        "it is ignored; Keboola numeric columns with a declared precision and scale are always stored as exact "
        "decimals. Send null to remove a leftover value."
    ),
    ("data_source", "bigquery", "enforcement_mode"): (
        "it is ignored; BigQuery enforcement is set on each BigQuery source connection and, per table, "
        "in the table's settings. Send null to remove a leftover value."
    ),
}


def _hide_retired_keys(sections: dict[str, Any]) -> None:
    for path in _RETIRED_CONFIG_KEYS:
        node: Any = sections.get(path[0])
        for key in path[1:-1]:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, dict):
            node.pop(path[-1], None)


def _validate_retired_keys_in_patch(sections: dict[str, dict[str, Any]]) -> None:
    for path, reason in _RETIRED_CONFIG_KEYS.items():
        patch = sections.get(path[0])
        if not isinstance(patch, dict) or not _leaf_touched(patch, path[1:]):
            continue
        node: Any = patch
        for key in path[1:]:
            node = node[key]
        if node is None:
            continue
        field = ".".join(path)
        raise HTTPException(
            status_code=422,
            detail={
                "error": "retired_key",
                "section": path[0],
                "field": field,
                "message": f"{field} cannot be set: {reason}",
            },
        )


def _refuse_locked_switch_sections(
    sections: dict[str, dict[str, Any]], unknown: list[str], *, touched_only: bool = False
) -> None:
    for section in unknown:
        locked = [s for s in SWITCHES if not s.editable and s.config_keys and s.config_keys[0] == section]
        if not locked:
            continue
        patch = sections[section]
        touched = [s for s in locked if isinstance(patch, dict) and _switch_touched_by_patch(s, patch)]
        if touched_only and not touched:
            continue
        switch = (touched or locked)[0]
        field = ".".join(switch.config_keys)
        reason = f": {switch.lock_reason}" if switch.lock_reason else ""
        raise HTTPException(
            status_code=422,
            detail={
                "error": "switch_locked",
                "section": section,
                "switch": switch.name,
                "field": field,
                "lock_reason": switch.lock_reason,
                "message": f"{field} is locked and cannot be changed here{reason}",
            },
        )


def _bigquery_section(config: dict) -> dict:
    bigquery = (config.get("data_source") or {}).get("bigquery")
    return bigquery if isinstance(bigquery, dict) else {}


def _bigquery_data_project_moves(before: dict, after: dict) -> bool:
    from src.source_access.modes import instance_data_project_moves

    return instance_data_project_moves(_bigquery_section(before), _bigquery_section(after))


def _bigquery_project_lease(leased: bool) -> contextlib.AbstractContextManager[None]:
    if not leased:
        return contextlib.nullcontext()
    from src.source_access.modes import enforcement_write_lease

    return enforcement_write_lease()


def _bigquery_project_lease_needed(after_for: Callable[[], dict], *, touches_bigquery: bool = False) -> bool:
    if touches_bigquery:
        return True
    from app.instance_config import reset_cache

    reset_cache()
    return _bigquery_data_project_moves(_load_current_instance_yaml(), after_for())


def _sections_touch_bigquery(sections: Mapping[str, Any]) -> bool:
    data_source = sections.get("data_source")
    return isinstance(data_source, Mapping) and "bigquery" in data_source


def _gate_bigquery_data_project(before: dict, prospective: dict, *, leased: bool, confirm_widen: bool) -> int:
    if not _bigquery_data_project_moves(before, prospective):
        return 0
    from src.source_access.modes import change_in_progress_error, gate_instance_project_change

    if not leased:
        raise change_in_progress_error()
    return gate_instance_project_change(
        _bigquery_section(before), _bigquery_section(prospective), confirm_widen=confirm_widen
    )


_MODEL_ID_FIELDS: tuple[tuple[str, str], ...] = (
    ("ai", "model"),
    ("session_analysis", "model"),
    ("corporate_memory_v2", "model"),
    ("issue_triage", "model"),
)


def _model_id_warnings(sections: dict[str, dict[str, Any]]) -> list[str]:
    from src.llm_pricing import unknown_claude_model_warning

    warnings = []
    for section, key in _MODEL_ID_FIELDS:
        patch = sections.get(section)
        warning = unknown_claude_model_warning(patch.get(key)) if isinstance(patch, dict) else None
        if warning:
            warnings.append(f"{section}.{key}: {warning}")
    return warnings


@router.post("/server-config", response_model=ServerConfigUpdateResponse)
def update_server_config(
    request: ServerConfigUpdateRequest,
    background: BackgroundTasks,
    user: dict = Depends(require_super_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Patch instance.yaml from the /admin/server-config editor.

    Accepts a partial patch keyed by section. Validates sections, refuses
    danger-zone edits without explicit confirmation, deep-merges into the
    current overlay, writes the file, and emits one audit entry per save
    with a sanitized diff. Returns ``restart_required`` computed from the
    sections actually touched (``true`` only when at least one has effect
    ``restart``/``deploy`` — see ``_SECTION_BASELINE_EFFECT``/
    ``_effect_for_section`` above) plus ``sections_effect``, a
    ``{section: "live"|"restart"|"deploy"}`` map so the UI can say which
    section forced it.
    """
    if not request.sections:
        raise HTTPException(status_code=422, detail="sections cannot be empty")

    # Reject unknown sections loudly. Without this, a typo like "thmee"
    # would silently land in the YAML root and the operator wouldn't see
    # their colour change apply.
    unknown = sorted(set(request.sections.keys()) - set(_EDITABLE_SECTIONS))
    if unknown:
        _refuse_locked_switch_sections(request.sections, unknown)
        raise HTTPException(
            status_code=400,
            detail=f"unknown section(s): {', '.join(unknown)}. Editable: {', '.join(_EDITABLE_SECTIONS)}",
        )
    _refuse_locked_switch_sections(
        request.sections,
        sorted(set(request.sections) & set(_SECTIONS_REFUSING_LOCKED_SWITCHES)),
        touched_only=True,
    )

    # Danger-zone gate. The UI shows a confirmation dialog before posting
    # with confirm_danger=true; an API caller (CLI/script) has to pass it
    # explicitly so they can't fat-finger a hostname change.
    danger_touched = sorted(set(request.sections.keys()) & set(_DANGER_SECTIONS))
    if danger_touched and not request.confirm_danger:
        raise HTTPException(
            status_code=400,
            detail=f"section(s) {', '.join(danger_touched)} require confirm_danger=true",
        )

    _validate_retired_keys_in_patch(request.sections)

    # A `${VAR}` the overlay loader would keep verbatim is refused here, so the
    # editor never stores a reference that silently does nothing.
    _validate_env_refs_in_patch(request.sections)

    # Credential-endpoint egress (#2515) — where an admin-editable URL may
    # send a server-held credential, which is a different question from
    # whether the address is private (below). BEFORE the SSRF gate on
    # purpose: on a pinned leaf the honest answer is "the deployment owns
    # this field", not a complaint about the value the admin typed into it —
    # and `_validate_url_not_private` resolves the hostname, work worth
    # skipping for a field this request cannot write anyway.
    _validate_endpoint_locks_in_patch(request.sections)
    _validate_ai_section(request.sections)
    _validate_ai_vertex_model_regions(request.sections)

    _validate_server_section(request.sections)

    # SSRF protection — same gate the /configure wizard applies to
    # keboola_url, but here it covers any URL-bearing field reachable via
    # the per-section patch (e.g. data_source.keboola.stack_url).
    _validate_urls_in_patch(request.sections)

    # Field-level constraints for sections whose values have documented ranges.
    _validate_materialize_section(request.sections)

    # extraction.*: field-level constraints AND the env-lock refusal (409
    # field_locked_by_deployment) for a leaf a deploy-time env var pins.
    _validate_extraction_section(request.sections)

    # chat.concurrency_per_user: floor of 1 — the runtime ignores anything
    # lower, so storing it would leave the panel and the enforcement
    # disagreeing with nothing on screen to explain it.
    _validate_chat_section(request.sections)
    _validate_upload_section(request.sections)

    _validate_retention_section(request.sections)
    _validate_graph_section(request.sections)
    _validate_certified_queries_section(request.sections)

    # session_analysis.interval: a duration the resolver can actually read.
    # The resolver falls back silently by design, so this is the only place a
    # typo surfaces to the operator who made it.
    _validate_session_analysis_section(request.sections)
    _validate_bounded_numbers_in_patch(request.sections)
    _validate_agent_review_section(request.sections)
    _validate_personal_agent_section(request.sections)

    # Defense-in-depth: scrub redaction sentinels (`***` / `<empty>`) out of
    # secret-keyed leaves in the patch before they reach the deep-merge.
    # The client form does the same scrub, but an API caller round-tripping
    # the GET payload could otherwise overwrite real overlay secrets with
    # the placeholder shown in the form.
    scrubbed_sections: dict[str, dict[str, Any]] = {
        section: _strip_redacted_sentinels(patch, section) for section, patch in request.sections.items()
    }

    # Runs on the SCRUBBED sections: the auth.providers availability check reads
    # secret leaves (auth.keboola.client_secret), and a masking sentinel (`***`
    # / `<empty>`) round-tripped from the GET payload is truthy — on the raw
    # patch it would report keboola as "available" and let a lockout config
    # through. After the scrub the sentinel key is gone, so the merge with the
    # current overlay sees the real stored value (Devin review on #1288).
    _validate_auth_providers_in_patch(scrubbed_sections)
    _inherit_default_mcp_redirect_allowlist(scrubbed_sections)

    # A `*_env` field names a server environment variable; refuse one whose
    # reader would not resolve it, so the pair (name, destination host) this
    # editor writes can never point a server secret at an admin-chosen host.
    # Also on the SCRUBBED sections: `token_env` matches `_is_secret_key`, so
    # GET masks it to `***` and a client round-tripping that payload would
    # otherwise be refused for a value it never typed (the scrub drops the
    # sentinel, leaving the stored name untouched).
    _validate_secret_env_names_in_patch(scrubbed_sections)

    # support.*: only the non-secret keys, the env-lock refusal, and the
    # values support_config would otherwise read as unset without a word.
    # On the SCRUBBED sections for the same reason as the check above: a
    # client round-tripping a GET payload whose static config carried a
    # masked `support.push_secret` must not be refused for a sentinel it
    # never typed.
    _validate_support_section(scrubbed_sections)
    _validate_product_events_section(scrubbed_sections)
    _validate_ops_export_section(scrubbed_sections)
    _validate_jira_section(scrubbed_sections)
    _validate_sharepoint_section(scrubbed_sections)
    _validate_group_sources_section(scrubbed_sections)
    _validate_artifacts_section(scrubbed_sections)
    _validate_observability_section(scrubbed_sections)
    _validate_data_apps_section(scrubbed_sections)
    _validate_voice_switchboard_number(scrubbed_sections)
    _validate_agents_section(scrubbed_sections)
    _validate_wallet_section(scrubbed_sections)
    _validate_artifacts_reports_refs(scrubbed_sections, user)
    _probe_artifacts_code_review_model(scrubbed_sections, user)

    # Serialize read-modify-write across concurrent admin saves. Without the
    # lock, two saves would each read the same overlay snapshot, merge their
    # disjoint patches, and the second os.replace would silently drop the
    # first patch. The lock spans the cache-invalidate → load → merge →
    # atomic-write sequence; the audit log sits outside since it operates on
    # local snapshots.
    from app.instance_config import reset_cache
    from app.secrets import _state_dir

    config_path = _state_dir() / "instance.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)

    leased = _bigquery_project_lease_needed(
        lambda: _effective_config_after(config_path, scrubbed_sections),
        touches_bigquery=_sections_touch_bigquery(scrubbed_sections),
    )
    with _bigquery_project_lease(leased), _overlay_write_lock:
        # Drop the in-process cache so we read the latest on-disk state,
        # including any update that landed from a concurrent caller before
        # we acquired the lock.
        reset_cache()
        projects_before = resolved_bigquery_projects()
        before = _load_current_instance_yaml()
        overlay_before = _read_overlay_leniently(config_path)

        _validate_logo_mark_in_patch(before, request.sections)

        # Field-level danger gate, INSIDE the lock and before any write, on the
        # SAME snapshot the merge below and the audit diff are computed from — a
        # pre-lock read could disagree with them under a concurrent save, and the
        # audit row's `danger_fields` would then contradict its own `diff`.
        danger_fields = _danger_fields_touched(before, request.sections)
        if danger_fields and not request.confirm_danger:
            raise HTTPException(
                status_code=400,
                detail=f"field(s) {', '.join(danger_fields)} require confirm_danger=true",
            )

        # Same snapshot, same lock: only a value this save CHANGES is held to the sink rules.
        _validate_sink_values_in_patch(before, request.sections)
        _refuse_ambiguous_model_regions(before, request.sections)

        # Blast-radius gate, INSIDE the lock and before any write: `before` is
        # the snapshot the merge below is computed from, so the count the
        # operator confirmed against is the one that actually applies.
        for section, patch in scrubbed_sections.items():
            if not isinstance(patch, dict):
                raise HTTPException(
                    status_code=422,
                    detail=f"section '{section}' must be an object, got {type(patch).__name__}",
                )
        prospective = _effective_config_after(config_path, scrubbed_sections)
        _guard_connection_repoint(
            before,
            scrubbed_sections,
            request.confirm_connection_change,
            prospective=prospective,
        )
        tables_widened = _gate_bigquery_data_project(
            before, prospective, leased=leased, confirm_widen=request.confirm_widen
        )

        # Write only the sections the user actually patched in this request.
        # Two reasons:
        #   1. Persisting the full merged config (or every editable section)
        #      would snapshot non-editable static sections into the overlay,
        #      shadowing later operator updates to those sections in the
        #      static file (`_load_current_instance_yaml` merges static + overlay,
        #      overlay wins per leaf).
        #   2. The merged config has `${ENV_VAR}` placeholders RESOLVED to the
        #      runtime values by config.loader. Writing every editable section
        #      back would persist real cleartext secrets where the static file
        #      had only env-var references — turning `smtp_password:
        #      ${SMTP_PASSWORD}` into `smtp_password: hunter2` in the overlay.
        # By writing only the sections in `request.sections` we keep both the
        # static-evolution and the env-var-placeholder properties intact.
        reset_cache()
        _validate_group_sources_section(scrubbed_sections)
        _write_overlay_sections(
            config_path,
            {section: patch for section, patch in scrubbed_sections.items() if section in _EDITABLE_SECTIONS},
        )
        logger.info("server-config: wrote %d section(s) to %s", len(request.sections), config_path)

        # Invalidate cached instance config so subsequent reads pick up the
        # change. Hot-reload of running modules (auth providers, SMTP client)
        # is out of scope — the restart banner tells the operator to bounce.
        reset_cache()
        after = _load_current_instance_yaml()
        overlay_after = _read_overlay_leniently(config_path)
    rebuild_bigquery_extract_if_projects_moved(background, projects_before)

    # Saving the usage-telemetry config resumes a paused flush (spec
    # 2026-09-26 §2 "Pipeline") — the admin has just looked at it. Best-effort.
    if isinstance((scrubbed_sections.get("artifacts") or {}).get("usage_telemetry"), dict):
        from src.artifacts.usage_telemetry import resume as _resume_usage_telemetry

        _resume_usage_telemetry()

    product_events_patch = scrubbed_sections.get("product_events")
    if isinstance(product_events_patch, dict):
        from src.product_events import sink as _product_events_sink

        _product_events_sink.resume()
        if product_events_patch.get("enabled") is True:
            _product_events_sink.mark_live()

    features_patch = request.sections.get("features")
    if isinstance(features_patch, dict) and "improvement_review_counts" in features_patch:
        from app.services.admin_queue_notify import refresh_waiting_counts

        refresh_waiting_counts()

    # Audit entry — diff is computed on RAW values then `_diff_dicts`
    # redacts each row whose leaf key matches `_is_secret_key`. Pre-
    # masking the inputs would collapse a secret rotation into "no
    # diff" because both sides redact to ``***``, hiding the most
    # security-relevant changes from the audit log. We log even if no
    # fields changed so the operator's intent (touched the page, hit
    # save) is auditable.
    diff = _diff_dicts(before, after)
    audit_repo().log(
        user_id=user.get("id"),
        action="instance_config.update",
        resource="instance.yaml",
        params={
            "sections": sorted(request.sections.keys()),
            "danger_sections": danger_touched,
            "danger_fields": danger_fields,
            "diff": diff,
            "diff_count": len(diff),
            **({"tables_widened": tables_widened} if tables_widened else {}),
        },
    )

    # Honest per-section effect (see `_effect_for_section` above) instead of
    # the hardcoded `restart_required=True` this endpoint used to return
    # unconditionally.
    sections_effect = {
        section: _effect_for_section(
            section,
            patch,
            _section_changes(
                before.get(section), after.get(section), overlay_before.get(section), overlay_after.get(section)
            ),
        )
        for section, patch in request.sections.items()
    }
    restart_required = any(effect != "live" for effect in sections_effect.values())

    return {
        "status": "ok",
        "restart_required": restart_required,
        "sections_effect": sections_effect,
        # Processes to restart for the `restart` sections above to apply —
        # /admin/server-config turns each into a "Restart … now" button.
        "restart_targets": _restart_targets(sections_effect),
        "sections_updated": sorted(request.sections.keys()),
        "diff_count": len(diff),
        # The gated leaves this save treated as CHANGED (also in the audit row): a clearing or a resend of the
        # stored value is not one, which a client's own diff cannot tell.
        "danger_fields": danger_fields,
        "warnings": _model_id_warnings(request.sections),
    }


# --- End server-config editor -----------------------------------------------


# Source types accepted by /api/admin/register-table. Anything else is
# rejected with 422 — keeps a typo'd source_type from silently landing in
# table_registry (where it would later confuse the orchestrator scan).
_VALID_SOURCE_TYPES: tuple[str, ...] = ("keboola", "bigquery", "jira", "local", "databricks", "snowflake")
_VALID_QUERY_MODES: tuple[str, ...] = ("local", "remote", "materialized")

# Explicit allowlist of audit-payload keys whose values must be masked
# before they reach `audit_log.params` — credentials AND, per the audit
# playbook's "content never enters params" rule, opaque content bodies
# such as a table access policy's SQL text (#1979). Substring-scan +
# ad-hoc whitelist (the previous shape) is fragile in two ways:
#   1. False positive: legit fields like `primary_key` get masked because
#      they contain "key" — we then need a whitelist exception, which has
#      to be kept in sync as new fields are added.
#   2. False negative: a future field like `primary_key_hash` *would* be
#      masked (defensible) but `not_actually_a_token` ALSO matches "token"
#      and gets masked unnecessarily; conversely, a brand-new credential
#      field that doesn't contain one of the patterns (`auth_material`,
#      `bearer`) silently leaks.
# Allowlist puts the burden on the developer adding a new secret- or
# content-bearing field: they must add the literal key name here, which
# forces a code-review touch on the audit path. Audit the current Pydantic
# models (RegisterTableRequest / UpdateTableRequest / ConfigureRequest /
# ServerConfigUpdateRequest / PolicyPreviewRequest) when extending —
# ConfigureRequest carries Keboola creds (`keboola_token`), and
# `access_policy_sql` / `candidate_sql` / `source_query` carry SQL (or
# extraction-filter) bodies that are already durably persisted on
# `table_registry` (or, for a preview candidate, never persisted at all)
# — the audit row only needs to say THAT it changed/was previewed, never
# the body itself.
_SECRET_FIELDS: frozenset = frozenset(
    {
        # ConfigureRequest — POST /api/admin/configure carries Keboola creds.
        "keboola_token",
        # Generic names that have appeared in earlier iterations of admin
        # request bodies and could resurface — keep them masked defensively.
        "api_token",
        "auth_token",
        "bot_token",
        "client_secret",
        "google_client_secret",
        "google_oauth_client_secret",
        "password",
        "smtp_password",
        "webapp_secret_key",
        "bot_secret",
        # Marketplace PATs (private repos) — see src/marketplace.py.
        "marketplace_token",
        "marketplace_pat",
        # #1979 — table access policy SQL bodies are content, not metadata.
        # The full text is already on `table_registry.access_policy_sql`
        # (`access_policy_updated_at`/`_by` cover who/when); `updated_fields`
        # already tells the audit row THAT it changed. `access_policy_note`
        # deliberately stays OUT of this set — it's the admin's own "why",
        # documentation like `description`, not the policy body.
        "access_policy_sql",
        # PolicyPreviewRequest.sql — a candidate policy body previewed
        # before (or instead of) ever being saved. Same rationale, and it
        # never even reaches persistent storage, so redacting it here is
        # the ONLY place it would otherwise be recoverable from.
        "candidate_sql",
        # #1979 — RegisterTableRequest.source_query / UpdateTableRequest.
        # source_query is the extraction SQL (or, for Keboola materialized,
        # a JSON filter spec) that defines the table body itself. It is
        # already durably persisted on `table_registry.source_query`;
        # `updated_fields` (update_table) already tells the audit row THAT
        # it changed, and register_table's `resource` names the table. Same
        # "content never enters params" rationale as access_policy_sql.
        "source_query",
    }
)


def _sanitize_for_audit(payload: dict[str, Any]) -> dict[str, Any]:
    """Mask credential-bearing fields in a request payload before audit_log.

    Uses an explicit `_SECRET_FIELDS` allowlist (case-insensitive) instead
    of substring matching. The trade-off is that adding a new secret field
    requires updating the set — but that's the *point*: the test suite
    asserts `not_actually_a_token` does NOT get masked, so a substring-
    based regression would surface immediately, and a missing entry for a
    real new credential gets caught at code review of the audit path.
    """
    out: dict[str, Any] = {}
    for k, v in payload.items():
        if k.lower() in _SECRET_FIELDS:
            out[k] = "***" if v not in (None, "") else "<empty>"
        else:
            out[k] = v
    return out


# Both the BigQuery and Keboola materialize paths funnel `source_query`
# through DuckDB (BQ via the bigquery extension's COPY translation, Keboola
# via an ATTACH'd extension and a direct COPY). DuckDB uses double quotes
# for quoted identifiers — backticks are a BigQuery-native syntactic form
# DuckDB's parser does not honor, so a backtick-quoted source_query either
# parse-errors at COPY time or silently scans nothing. Surfaced from the
# field validator on RegisterTableRequest AND the merged-record path in
# `update_table` so neither route can persist a backtick query.
_BACKTICK_REJECTION_MESSAGE = (
    "source_query uses BigQuery-native backtick identifiers (e.g. "
    "`project.dataset.table`), but the materialize path runs the SQL "
    "through DuckDB's BigQuery extension which uses DuckDB-flavor "
    'identifiers. Rewrite to DuckDB syntax: bq."dataset"."table" '
    "(with the attached catalog alias `bq` plus double-quoted dataset/"
    "table). The instance is configured with the data project, so you "
    "don't need to repeat it in the FROM clause."
)


# A Keboola materialized row exports through the Storage API, whose filter is
# a JSON spec (`connectors.keboola.storage_api.ExportFilter`) — never SQL.
# ONE validator for it, called from the RegisterTableRequest model validator
# (POST /register-table) AND the merged-record path in `update_table` (PUT),
# so the two routes cannot disagree about what a filter spec is.
_KEBOOLA_FILTER_NOT_SQL_MESSAGE = (
    "Keboola materialized source_query must be a JSON filter spec "
    "(columns/whereFilters/changedSince), not SQL. "
    "Use null for full-table export, or set query_mode='local' "
    "for DuckDB-based Keboola pulls."
)


def _validate_keboola_filter_spec(sq: str) -> None:
    """Raise ValueError unless ``sq`` is a filter spec the exporter honors.

    Three refusals, in order: SQL (the Storage API takes no SQL), invalid
    JSON, and — since #1979 — a spec carrying a key nobody reads.
    `ExportFilter.from_dict` used to drop unknown keys, so a misspelled row
    filter (`where_filter`, `whereFilters`, …) was accepted here and the next
    sync exported and distributed the FULL table. The parser is the same one
    the sync runs, so registration cannot accept what sync will refuse.
    """
    if sq.upper().startswith(("SELECT", "WITH")):
        raise ValueError(_KEBOOLA_FILTER_NOT_SQL_MESSAGE)
    try:
        parsed = json.loads(sq)
    except json.JSONDecodeError as e:
        raise ValueError(f"Keboola materialized source_query must be valid JSON: {e}") from e
    # Imported locally: `app.api.admin` must not pull a connector module in at
    # import time.
    from connectors.keboola.storage_api import ExportFilter

    try:
        ExportFilter.from_dict(parsed)
    except ValueError as e:
        raise ValueError(str(e)) from e


class RegisterTableRequest(BaseModel):
    name: str
    folder: str | None = None
    sync_strategy: str = Field(
        default="full_refresh",
        description=(
            "Per-table extraction strategy. v26+: drives the Keboola "
            "extractor's dispatcher in connectors/keboola/extractor.py. "
            "Allowed values: 'full_refresh' (default; full table dump on "
            "each sync), 'incremental' (Storage API changedSince + "
            "primary-key dedup merge), 'partitioned' (per-partition "
            "parquet files keyed by partition_by column, per-partition "
            "merge for daily updates, chunked initial load). "
            "Pre-v26 this field was inert; existing rows default to "
            "'full_refresh' so behavior is unchanged unless an admin "
            "opts a table in to incremental/partitioned."
        ),
    )
    # Composite primary keys are real (session-grain MSA tables key on
    # `(session_id, event_date)`, browse rows on more). The frontend sends +
    # reads this as a list; backend stores it JSON-serialized in VARCHAR.
    # A bare string is accepted for backward compat — see _normalize_primary_key.
    primary_key: list[str] | None = None
    description: str | None = None
    source_type: str | None = None
    bucket: str | None = None
    source_table: str | None = None
    # Backs query_mode='materialized'. Stored verbatim in
    # table_registry.source_query (schema v20); the trigger pass runs it
    # through the DuckDB BQ extension via BqAccess and writes the result
    # to /data/extracts/bigquery/data/<id>.parquet.
    source_query: str | None = None
    query_mode: str = "local"
    defer_rebuild: bool = Field(
        default=False,
        description=(
            "BigQuery only. When true, skip the synchronous post-insert "
            "rebuild of the extract + master views; the registry row is "
            "created but the table is not yet queryable. Intended for bulk "
            "onboarding: register many tables with defer_rebuild=true (each "
            "skipping the O(registry) per-insert rebuild), then call "
            "POST /api/admin/registry/rebuild ONCE to materialize them all in "
            "a single rebuild. No effect for non-BigQuery or materialized rows."
        ),
    )
    sync_schedule: str | None = None
    profile_after_sync: bool = Field(
        default=True,
        deprecated=True,
        description=(
            "DEPRECATED: not consumed by the runtime (Agent 1 finding "
            "2026-05-01). Profiler runs unconditionally on every synced "
            "table; this flag has no effect. Field stays for back-compat."
        ),
    )
    # v26 — Keboola sync-strategy support fields. All optional; meaningful
    # only when paired with the matching sync_strategy. Per-strategy
    # required-field rules + conflict policy enforced in the model_validator
    # below.
    incremental_window_days: int | None = Field(default=None, ge=MIN_INT4, le=MAX_INT4)
    max_history_days: int | None = Field(default=None, ge=MIN_INT4, le=MAX_INT4)
    incremental_column: str | None = None
    where_filters: list[dict[str, Any]] | None = None
    partition_by: str | None = None
    partition_granularity: str | None = None
    initial_load_chunk_days: int | None = Field(default=None, ge=MIN_INT4, le=MAX_INT4)
    # v51 — fully-qualified BigQuery path. When set on a BigQuery row,
    # the extractor uses ``project.dataset.table`` from this field instead
    # of constructing the path from ``bucket`` + ``source_table`` against
    # the globally-attached project. Decouples UX/RBAC ``bucket`` label
    # from physical BQ dataset (issue #343). Format ``project.dataset.table``;
    # validated by ``connectors.bigquery.extractor.parse_bq_fqn``.
    bq_fqn: str | None = Field(
        default=None,
        description=(
            "Fully-qualified BigQuery path (``project.dataset.table``). "
            "Only applies to source_type='bigquery'. When set, overrides "
            "the legacy bucket+source_table path construction. Use this "
            "to register a table whose BQ dataset name differs from the "
            "Agnes ``bucket`` label."
        ),
    )
    # v74 (#607) — distribution flag decoupled from query_mode. When true the
    # table is kept server-side & queryable via `agnes query --remote`, but
    # `agnes pull` does NOT download its parquet (the manifest still lists it
    # for catalog discovery + RBAC). Only meaningful for query_mode IN
    # ('local', 'materialized'); the model_validator below rejects it paired
    # with query_mode='remote' (no server-stored parquet to suppress).
    server_only: bool = Field(
        default=False,
        description=(
            "Keep the table server-side & queryable via `agnes query "
            "--remote`, but exclude its parquet from `agnes pull` download. "
            "Only valid for query_mode='local'/'materialized'; rejected with "
            "query_mode='remote'. Default false leaves distribution unchanged."
        ),
    )
    # v79 — nullable FK to source_connections.id. NULL = use the instance-default
    # connection for the row's source_type (spec 2026-06-12). When provided,
    # the register-table handler validates the id exists before persisting.
    connection_id: str | None = Field(
        default=None,
        description=(
            "Pin this table to a named source connection (source_connections.id). "
            "NULL uses the default connection for the row's source_type. "
            "The referenced connection must exist; an unknown id returns 400."
        ),
    )

    enforcement_mode: str | None = Field(
        default=None,
        description=(
            "BigQuery only. How reads of this table are authorized: 'inherit' (default) follows the "
            "table's connection, 'service' reads as the connection's service identity, 'passthrough' "
            "reads as each user's own Google credential. Postgres app-state only; on the DuckDB "
            "app-state backend a value other than 'inherit' answers 501."
        ),
    )

    @model_validator(mode="after")
    def _check_server_only_query_mode(self):
        """``server_only`` is a *distribution* suppressor — it only makes
        sense when there IS a server-stored parquet to suppress. A
        ``query_mode='remote'`` row has none (every query goes live to the
        upstream source), so ``server_only=true`` there is incoherent.
        Reject it explicitly rather than silently ignore so the admin sees
        the conflict at register/update time (issue #607)."""
        if self.server_only and self.query_mode == "remote":
            raise ValueError(
                "server_only=true is only valid for query_mode='local' or "
                "'materialized' (a 'remote' table has no server-stored parquet "
                "to suppress from agnes pull)"
            )
        return self

    @model_validator(mode="after")
    def _check_mode_query_coherence(self):
        """Enforce query_mode ↔ source_query invariants up front so an admin
        can't persist a remote/local row carrying an orphan source_query.

        For BigQuery materialized rows, an empty source_query is allowed here
        because _validate_bigquery_register_payload generates it from
        bucket+source_table after this validator runs. For all other source
        types (e.g. Keboola), source_query is still required for materialized.
        """
        sq = (self.source_query or "").strip() or None
        if self.query_mode != "materialized" and sq:
            raise ValueError("source_query is only valid when query_mode='materialized'")
        # Databricks supports two modes. 'materialized': the scheduler runs the
        # SQL on the warehouse and distributes the parquet. 'remote': nothing
        # syncs — the analyst's statement ships to the warehouse per query
        # (`agnes query --remote`), which is the only way to reach a Unity
        # Catalog metric view's MEASURE() or a table too large to materialize.
        # 'local' stays rejected: there is no extractor subprocess for it, so a
        # row would land in the registry with a mode nothing will ever sync.
        if self.source_type in ("databricks", "snowflake") and self.query_mode not in ("materialized", "remote"):
            raise ValueError(
                f"source_type='{self.source_type}' supports query_mode='materialized' (scheduled sync to a "
                "parquet) or 'remote' (per-query execution on the SQL warehouse); "
                f"got '{self.query_mode}'"
            )
        # BigQuery materialized auto-generates a full-table-dump SQL from
        # `bucket`+`source_table` when source_query is omitted (see
        # `register_table` BQ branch). Keboola materialized: a NULL
        # source_query means "full-table export via Storage API
        # export-async" — no SQL needed (the API takes a structured
        # filter, see `connectors/keboola/storage_api.py:ExportFilter`).
        # Other source_types (e.g. jira) don't support materialized mode
        # and require an explicit source_query if the operator opts in.
        if (
            self.query_mode == "materialized"
            and not sq
            and self.source_type not in ("bigquery", "keboola", "databricks", "snowflake")
        ):
            raise ValueError(
                f"query_mode='materialized' for source_type='{self.source_type}' requires a non-empty source_query"
            )
        # Backtick guard stays for non-materialized rows (DuckDB-flavor SQL
        # contract); materialized SQL is BigQuery-native and MUST allow
        # backticks for dashed identifiers (e.g. `prj-org.dataset.table`).
        if self.query_mode != "materialized" and sq and "`" in sq:
            raise ValueError(_BACKTICK_REJECTION_MESSAGE)
        # Keboola materialized source_query must be a JSON filter spec, not SQL.
        # The extractor uses the Storage API with structured filters (columns,
        # whereFilters, changedSince) — DuckDB SQL belongs on BigQuery rows.
        if self.query_mode == "materialized" and self.source_type == "keboola" and sq:
            _validate_keboola_filter_spec(sq)
        # Normalise: stash the trimmed-or-None form so the persisted column
        # never carries surrounding whitespace or empty-string sentinels.
        self.source_query = sq
        return self

    @field_validator("primary_key", mode="before")
    @classmethod
    def _coerce_primary_key(cls, v):
        return _normalize_primary_key(v)

    @field_validator("description", mode="before")
    @classmethod
    def _normalize_description(cls, v):
        # Defensive normalization for descriptions arriving via shell-quoting
        # tooling that injects literal backslash escapes (e.g. `Don\'t`, `\n`).
        return _unescape_shell_quoting(v)

    @field_validator("source_type", mode="before")
    @classmethod
    def _validate_source_type(cls, v):
        # None is tolerated for backward compat with old CLI scripts that
        # didn't set a source_type; the route resolves it later. Anything
        # else must be in the canonical list.
        if v in (None, ""):
            return v
        if v not in _VALID_SOURCE_TYPES:
            raise ValueError(f"source_type must be one of {sorted(_VALID_SOURCE_TYPES)}, got {v!r}")
        return v

    @field_validator("sync_schedule", mode="before")
    @classmethod
    def _validate_sync_schedule(cls, v):
        # None / "" → no schedule, accepted.
        # Any non-empty string (including pure whitespace) must parse as a
        # valid schedule — otherwise it would be persisted and silently
        # ignored by the runtime evaluator.
        if v in (None, ""):
            return v
        if not is_valid_schedule(v):
            raise ValueError(
                f"sync_schedule must be 'every Nm' / 'every Nh' / "
                f"'daily HH:MM[,HH:MM,...]' / 'cron <min hour dom month dow>' "
                f"(e.g. 'cron 0 5 7 * *'), got {v!r}"
            )
        return v

    @field_validator("sync_strategy", mode="before")
    @classmethod
    def _validate_sync_strategy(cls, v):
        """v26: enforce the strategy enum. NULL/empty → 'full_refresh' default.

        Pre-v26 the column accepted any string (catalog/profiler metadata
        only). Now the extractor dispatches off this value, so unknown
        strings would silently fall through to the default branch and
        confuse operators.
        """
        if v in (None, ""):
            return "full_refresh"
        allowed = {"full_refresh", "incremental", "partitioned"}
        if v not in allowed:
            raise ValueError(f"sync_strategy must be one of {sorted(allowed)}, got {v!r}")
        return v

    @field_validator("query_mode", mode="before")
    @classmethod
    def _validate_query_mode(cls, v):
        if v in (None, ""):
            return "local"
        if v not in _VALID_QUERY_MODES:
            raise ValueError(f"query_mode must be one of {list(_VALID_QUERY_MODES)}, got {v!r}")
        return v

    @field_validator("partition_granularity", mode="before")
    @classmethod
    def _validate_partition_granularity(cls, v):
        if v in (None, ""):
            return v
        allowed = {"day", "month", "year"}
        if v not in allowed:
            raise ValueError(f"partition_granularity must be one of {sorted(allowed)}, got {v!r}")
        return v

    @field_validator("where_filters", mode="before")
    @classmethod
    def _validate_where_filters(cls, v):
        """Validate filter shape via parse_filters from the keboola module.

        Accepts None / empty list, a JSON string, or a pre-parsed list.
        Returns the canonical list-of-dicts form for storage. Raises
        ValueError(InvalidFilterError message) on malformed shape so
        FastAPI returns 422 with a useful body. Placeholders are NOT
        resolved here — they're resolved at sync time so a misspelled
        token is caught when the next sync runs (admin can register a
        rolling-window filter today and the sync next month uses the
        same filter shape with a fresh date)."""
        if v in (None, "", []):
            return None
        from connectors.keboola.where_filters import InvalidFilterError, parse_filters

        try:
            return parse_filters(v)
        except InvalidFilterError as e:
            raise ValueError(str(e))

    @model_validator(mode="after")
    def _check_strategy_invariants(self):
        """v27 conflict policy + per-strategy required-field rules.

        Reject combinations that are silently broken at the extractor
        layer rather than letting the row land in the registry and
        confuse operators when the next sync misbehaves.

        - partitioned ⇒ partition_by required, query_mode='local' only.
          partition_granularity defaults to 'month' if omitted.
        - incremental + where_filters → 400. changedSince already does
          temporal filtering; layering server-side row filters on top is
          not supported by the extractor (legacy repo silently drops
          filters in this combination — match the rejection here).
        - partitioned + where_filters → 400. extract_partitioned does
          not thread where_filters through to its chunked downloads;
          accepting the pair would persist a filter that gets silently
          ignored at sync time (Devin Review concern). Reject explicitly
          until threading lands.
        - query_mode='remote' + where_filters → 400. _extract_via_extension
          (the remote/extension path) doesn't take a filters argument;
          accepting would silently drop them.
        """
        if self.sync_strategy == "partitioned":
            if not self.partition_by:
                raise ValueError("sync_strategy='partitioned' requires partition_by to be set")
            if self.query_mode == "remote":
                raise ValueError(
                    "sync_strategy='partitioned' is incompatible with query_mode='remote' "
                    "— partitioned writes per-partition parquet files locally"
                )
            if self.where_filters:
                raise ValueError(
                    "sync_strategy='partitioned' is incompatible with where_filters "
                    "in v27 — extract_partitioned does not thread where_filters "
                    "through its chunked downloads; the filter would be silently "
                    "ignored. Use 'full_refresh' for filter+full-overwrite, or "
                    "wait for partitioned + where_filters wiring in a future PR."
                )
            if not self.partition_granularity:
                self.partition_granularity = "month"

        if self.sync_strategy == "incremental" and self.where_filters:
            raise ValueError(
                "sync_strategy='incremental' is incompatible with where_filters "
                "— changedSince already filters temporally; layering whereFilters "
                "on top is silently dropped by the extractor (use 'full_refresh' "
                "for filter+full-overwrite)"
            )

        # query_mode='remote' + where_filters: the DuckDB Keboola extension
        # path does not consume whereFilters. Accepting would silently drop
        # them at sync time. Caller must use query_mode='local' (Direct
        # extract) to apply filters.
        if self.query_mode == "remote" and self.where_filters:
            raise ValueError(
                "query_mode='remote' is incompatible with where_filters "
                "— the DuckDB Keboola extension does not expose whereFilters. "
                "Use query_mode='local' (Direct extract) to apply server-side "
                "row filters."
            )

        return self


def _generate_materialized_source_query(
    bucket: str,
    source_table: str,
    project_id: str,
) -> str:
    """Build the canonical full-table-dump source_query for a materialized
    BQ row when admin only supplies dataset + table. The result is
    BigQuery-native SQL — wrapped at materialize time into
    bigquery_query(...) by connectors.bigquery.extractor.materialize_query."""
    if not _is_safe_quoted_identifier(bucket):
        raise HTTPException(
            status_code=400,
            detail=f"bigquery: dataset {bucket!r} is unsafe",
        )
    if not _is_safe_quoted_identifier(source_table):
        raise HTTPException(
            status_code=400,
            detail=f"bigquery: source_table {source_table!r} is unsafe",
        )
    if not _is_safe_project_id(project_id):
        raise HTTPException(
            status_code=400,
            detail=f"bigquery: data_source.bigquery.project {project_id!r} is malformed",
        )
    return f"SELECT * FROM `{project_id}.{bucket}.{source_table}`"


def _rebuild_databricks_remote_extract() -> str | None:
    """Refresh the Databricks remote extract; return a note for the response.

    Called after a ``query_mode='remote'`` Databricks row is registered or
    updated. Returns ``None`` when there is nothing to say (the common case:
    the instance has not opted into the Unity Catalog ATTACH, so no extract is
    written and the row is served by the warehouse path alone).

    Never raises: the registry row is already committed and correct, and the
    only thing a failure here costs is the *optional* local view. Surfacing it
    as a 500 would tell the admin their registration failed when it did not.
    """
    try:
        from connectors.databricks.extract_init import rebuild_from_registry

        result = rebuild_from_registry()
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("databricks remote extract rebuild failed: %s", e)
        return "Registered. The Unity Catalog ATTACH extract could not be rebuilt; see server logs."
    if result.get("skipped"):
        return None
    errors = result.get("errors") or []
    if errors:
        return f"Registered. Unity Catalog extract rebuilt with {len(errors)} error(s); see server logs."
    return None


def _verify_keboola_source_table(request: "RegisterTableRequest") -> list[str]:
    """Refuse a Keboola ``local``/``remote`` row whose Storage table is absent (#3077).

    A registration that names a table the project does not have is not a
    harmless typo: every sync pass 404s on it, and one failing ``local`` row
    fails the whole source's ``data-refresh`` job. The 404 is deterministic, so
    it is cheaper to say so once, here, than on every sweep.

    Only a definite ``404`` refuses (422). Anything else — no credential
    configured, an unreachable stack, a 5xx — must not stop an admin from
    managing the registry, so it returns warnings for the caller to surface
    (nothing at all when no credential is configured: that is already the
    ``_validate_source_type_configured`` gate's business).
    ``materialized`` rows have no source table to look up.
    """
    if request.source_type != "keboola" or (request.query_mode or "local") not in ("local", "remote"):
        return []
    if not (request.bucket and request.source_table):
        return []

    from app.api.sync import _KeboolaCredentialError, _resolve_keboola_credentials
    from connectors.keboola import storage_api

    table_id = f"{request.bucket}.{storage_api.normalize_source_table(request.bucket, request.source_table)}"
    try:
        url, token = _resolve_keboola_credentials(request.connection_id)
    except _KeboolaCredentialError:
        return []
    try:
        storage_api.KeboolaStorageClient(url=url, token=token).get_table_info(table_id)
    except storage_api.StorageApiError as exc:
        if exc.status == 404:
            raise HTTPException(
                status_code=422,
                detail=f"Keboola table '{table_id}' was not found in the project; check the bucket and table name.",
            )
        return [f"Keboola table '{table_id}' could not be verified (HTTP {exc.status}); registered anyway."]
    except Exception as exc:
        logger.warning("keboola source-table check for %s failed: %s", table_id, type(exc).__name__)
        return [f"Keboola table '{table_id}' could not be verified ({type(exc).__name__}); registered anyway."]
    return []


def _rebuild_keboola_remote_extract() -> str | None:
    """Refresh ``extracts/keboola/extract.duckdb``'s `remote` surface AND the
    analytics master views over it; return a note for the response.

    Called after a ``query_mode='remote'`` Keboola row is registered. Unlike
    the Databricks/Snowflake extracts (built solely from ``remote`` rows,
    and optional there), a Keboola remote row's ``kbc*.<bucket>.<table>``
    view is its ONLY query path — so this makes the row queryable
    synchronously, rather than waiting for the next scheduler tick's bare
    sweep (see ``app.api.sync._run_sync``, which now folds ``remote`` rows
    into that sweep too — #2624).

    Devin review on #2624/#2711 (BUG_..._0001): rewriting the extract alone
    is not enough — analysts query the MASTER view in ``analytics.duckdb``,
    which only ``SyncOrchestrator.rebuild()`` creates from the extract's
    ``_meta``. Mirrors ``_materialize_bigquery_extract``, the one other
    synchronous-registration path that already does both steps.

    Never raises: the registry row is already committed and correct, and the
    only thing a failure here costs is the view being stale until the next
    sweep. Surfacing it as a 500 would tell the admin their registration
    failed when it did not.
    """
    try:
        from connectors.keboola.extract_init import rebuild_from_registry

        result = rebuild_from_registry()
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("keboola remote extract rebuild failed: %s", e)
        return "Registered. The kbc remote extract could not be rebuilt; see server logs."
    if result.get("skipped"):
        return None
    errors = result.get("errors") or []
    try:
        from src.orchestrator import SyncOrchestrator

        SyncOrchestrator().rebuild()
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("keboola remote extract rebuilt but master-view rebuild failed: %s", e)
        return "Registered. The extract was rebuilt but the master view could not be; see server logs."
    if errors:
        return f"Registered. Keboola extract rebuilt with {len(errors)} error(s); see server logs."
    return None


def _databricks_default_catalog(connection_id: str | None) -> str:
    """Resolve the default catalog a schema-only ``bucket`` (no dotted
    ``catalog.schema``) falls back on.

    Connection-scoped when the row is pinned (``connection_id`` set): reads
    the pinned ``source_connections`` row's own ``config.catalog`` — never
    the legacy ``data_source.databricks.catalog`` instance config, which is
    an entirely different workspace's setting on an instance whose Databricks
    source is configured only through ``source_connections`` (no legacy
    ``data_source.databricks.*`` block at all). An unknown or wrong-source-
    type ``connection_id`` never reaches this function at all —
    ``_validate_connection_id_coherence`` runs earlier in the register/
    update flow and reports that as its own 400; this function only
    decides what catalog to fall back on for a row that turns out to be
    validly pinned.

    When ``connection_id`` is ``None`` the row uses the type's DEFAULT
    connection, so that row's ``config.catalog`` is what the table contract
    (and ``resolve_databricks_settings``, which materialization goes
    through) will actually use — read it from ``get_default("databricks")``
    first, so registration and materialization agree. The legacy
    ``data_source.databricks.catalog`` instance config is the last resort,
    for an instance that predates the connection registry and has no
    Databricks connection row at all.
    """
    from src.repositories import source_connections_repo

    repo = source_connections_repo()
    conn = repo.get(connection_id) if connection_id else repo.get_default("databricks")
    if conn is not None:
        return str((conn.get("config") or {}).get("catalog") or "").strip()
    if connection_id:
        return ""
    from app.instance_config import get_value

    return get_value("data_source", "databricks", "catalog", default="") or ""


def _unpinned_catalog_remedy() -> str:
    """The remedy to offer an UNPINNED row whose catalog resolved to nothing.

    An unpinned row takes its catalog from the type's DEFAULT connection —
    both here and in materialization (`resolve_source_connection` is
    `get_default` too), so the two agree. But `registered` counts any
    connection of the type, so an instance holding Databricks connections
    where none is marked default answers `registered` and then lands here.
    Telling that operator to edit instance.yaml points at the wrong lever:
    the catalog they want is already on a connection row, it is just not the
    default one. Name that when it is the case, and keep the legacy config
    advice for an instance with no Databricks connection at all.
    """

    def _names(rows: list) -> str:
        return ", ".join(sorted(f"'{r.get('name') or r['id']}'" for r in rows)[:3])

    try:
        from src.repositories import source_connections_repo

        repo = source_connections_repo()
        rows = repo.list(source_type="databricks") or []
        if rows and repo.get_default("databricks") is None:
            # Marking a connection default only helps if that connection HAS a
            # catalog — a Databricks connection is valid without one, so
            # "pick a default" on its own can send the admin round the same
            # 422. Name the ones that would actually resolve; when none would,
            # say the catalog has to be set first.
            # A connection config takes arbitrary JSON, so `catalog` can be a
            # number, a list, an object — anything. This list answers one
            # question: which connections would actually resolve a usable
            # catalog if promoted. So the test is a non-empty STRING, which
            # settles both ways of getting it wrong: calling `.strip()` on a
            # non-string raises and the catch-all below would then discard a
            # remedy that was available (the usable connection beside the
            # malformed one), while coercing with `str()` would offer a
            # dict-valued catalog as a promotion candidate whose generated SQL
            # cannot survive identifier validation. Neither is a candidate,
            # and neither hides the ones that are.
            with_catalog = [
                r
                for r in rows
                if isinstance((r.get("config") or {}).get("catalog"), str)
                and ((r.get("config") or {}).get("catalog") or "").strip()
            ]
            if with_catalog:
                return (
                    f"one of the Databricks connections that carries a catalog as the default "
                    f"({_names(with_catalog)}) — an unpinned table resolves its catalog from the "
                    "default one, or "
                )
            return (
                f"a catalog on a registered Databricks connection ({_names(rows)}) and mark that one "
                "the default — an unpinned table resolves its catalog from the default one, or "
            )
    except Exception:
        logger.exception("databricks: could not inspect connections for the catalog remedy hint")
    return "data_source.databricks.catalog in instance.yaml / /admin/server-config, or "


def _validate_databricks_register_payload(req: "RegisterTableRequest") -> None:
    """Enforce Databricks-specific shape on a register/update request.

    The Pydantic model validator already pinned ``query_mode`` to
    ``'materialized'`` or ``'remote'``; this hook server-generates the
    full-table-dump ``source_query`` from ``bucket``+``source_table`` (+ the
    configured default catalog) when a materialized row omitted custom SQL —
    mirroring the BigQuery register path. Custom SQL passes through untouched:
    that is where semantic-layer queries live (``SELECT dim, MEASURE(m) FROM
    <metric_view> GROUP BY dim``).

    A ``query_mode='remote'`` row carries no ``source_query`` at all — nothing
    is ever scheduled for it, and the statement that runs is the analyst's. It
    still needs ``bucket``+``source_table``, because that pair is what the
    remote path rewrites a bare registered name into.
    """
    if req.query_mode == "remote":
        if not (req.bucket and req.source_table):
            raise HTTPException(
                status_code=422,
                detail=(
                    "databricks remote requires bucket+source_table — they resolve the "
                    "`catalog`.`schema`.`table` an analyst's bare reference to this row is "
                    "rewritten into (bucket is the schema, or 'catalog.schema' to override "
                    "the default catalog)"
                ),
            )
        return
    if req.source_query and req.source_query.strip():
        return
    if not (req.bucket and req.source_table):
        raise HTTPException(
            status_code=422,
            detail=(
                "databricks materialized requires either source_query (custom "
                "Databricks SQL — e.g. SELECT dim, MEASURE(m) FROM a metric view) "
                "or bucket+source_table (server-generates the full-table-dump SQL; "
                "bucket is the schema, or 'catalog.schema' to override the default catalog)"
            ),
        )
    from connectors.databricks.extractor import full_table_sql, split_bucket

    default_catalog = _databricks_default_catalog(req.connection_id)
    catalog, schema = split_bucket(req.bucket.strip(), default_catalog)
    if not catalog:
        raise HTTPException(
            status_code=422,
            detail=(
                "databricks: no catalog to resolve against — set "
                + (
                    f"catalog on connection '{req.connection_id}', or "
                    if req.connection_id
                    else _unpinned_catalog_remedy()
                )
                + "use a dotted bucket 'catalog.schema'"
            ),
        )
    try:
        req.source_query = full_table_sql(catalog, schema, req.source_table.strip())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"databricks: {e}") from e


def _normalize_bq_source_table(req: "RegisterTableRequest") -> None:
    """Collapse a pasted FQN in ``source_table`` to the bare table name.

    BigQuery table names cannot contain dots, so a dotted ``source_table``
    is always a pasted path (``dataset.table`` or ``project.dataset.table``),
    never a real table name. Stored verbatim, the extractor composes
    ``project.bucket.source_table`` and produces a doubled path that fails to
    register on every sync. Mutates the request in place when the dotted
    value is unambiguous (its dataset component equals ``bucket``); raises
    HTTPException(400) when it contradicts ``bucket`` or points at a foreign
    project (that's what ``bq_fqn`` is for).
    """
    st = req.source_table or ""
    if "." not in st:
        return
    parts = st.split(".")
    bucket = req.bucket or ""
    if len(parts) == 2 and parts[0] == bucket and parts[1]:
        bare = parts[1]
    elif len(parts) == 3 and parts[1] == bucket and parts[2]:
        from connectors.bigquery.access import bigquery_data_project

        project_id = bigquery_data_project()
        if project_id and parts[0] != project_id:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"bigquery: source_table {st!r} points at project "
                    f"{parts[0]!r} but this instance is configured for "
                    f"{project_id!r} — for cross-project tables use the "
                    "bq_fqn field"
                ),
            )
        bare = parts[2]
    else:
        raise HTTPException(
            status_code=400,
            detail=(
                f"bigquery: source_table {st!r} looks like a fully-qualified "
                f"path but does not match bucket {req.bucket!r} — put the BQ "
                "dataset in 'bucket' and the bare table name in 'source_table'"
            ),
        )
    logger.info("normalized dotted BQ source_table %r -> %r", st, bare)
    req.source_table = bare


_RETIREMENT_FIELDS = ("retired", "replaced_by", "retired_note")
_RETIRED_NOTE_MAX = 500


def _requested_retirement(
    table_id: str, existing: dict[str, Any], fields: dict[str, Any]
) -> tuple[datetime | None, str | None, str | None] | None:
    if not fields:
        return None
    from src.repositories import use_pg
    from src.table_retirement import retirement_enabled

    if not retirement_enabled():
        raise HTTPException(status_code=404, detail="table_retirement_disabled")
    retired = fields.get("retired")
    if retired is None:
        retired = existing.get("retired_at") is not None
    if not retired:
        if fields.get("replaced_by") or (fields.get("retired_note") or "").strip():
            raise HTTPException(
                status_code=422,
                detail="replaced_by and retired_note only apply to a retired table: send retired: true as well",
            )
        return None, None, None
    if (existing.get("source_type") or "") == "internal":
        raise HTTPException(status_code=422, detail="an internal Agnes table cannot be retired")
    if not use_pg():
        raise RequiresPostgresBackend("Retiring a table")
    successor = (fields["replaced_by"] if "replaced_by" in fields else existing.get("replaced_by")) or None
    if successor is not None:
        successor = successor.strip() or None
    if successor is not None and "replaced_by" in fields:
        if successor == table_id:
            raise HTTPException(status_code=422, detail="replaced_by cannot name the table itself")
        target = table_registry_repo().get(successor)
        if not target:
            raise HTTPException(status_code=422, detail=f"replaced_by names no registered table: '{successor}'")
        if target.get("retired_at") is not None:
            raise HTTPException(
                status_code=422,
                detail=f"replaced_by names a table that is retired itself: '{successor}'. Name its successor instead.",
            )
    note = fields["retired_note"] if "retired_note" in fields else existing.get("retired_note")
    note = (note or "").strip() or None
    retired_at = existing.get("retired_at") or datetime.now(UTC)
    return retired_at, successor, note


def _requested_enforcement_mode(value: str | None, source_type: str | None) -> str | None:
    from src.source_access.modes import parse_table_mode_input

    mode = parse_table_mode_input(value)
    if mode is None:
        return None
    if (source_type or "").strip().lower() != "bigquery":
        raise HTTPException(status_code=422, detail="enforcement_mode only applies to source_type='bigquery'")
    from src.repositories import use_pg

    if not use_pg():
        raise RequiresPostgresBackend("BigQuery per-table enforcement mode")
    return mode


def _registered_bigquery_row(request: "RegisterTableRequest") -> dict[str, Any]:
    return {
        "id": request.name,
        "name": request.name,
        "source_type": "bigquery",
        "query_mode": request.query_mode,
        "connection_id": request.connection_id,
        "enforcement_mode": request.enforcement_mode,
        "bucket": request.bucket,
        "source_table": request.source_table,
        "bq_fqn": request.bq_fqn,
    }


def _enforcement_shared_with(rows: list[dict[str, Any]]) -> dict[str, list[str]]:
    from src.source_access.modes import current_snapshot, is_bigquery_row, passthrough_siblings

    if not any(is_bigquery_row(r) for r in rows):
        return {}
    try:
        snapshot = current_snapshot()
        siblings = passthrough_siblings(snapshot)
        names = {str(r.get("id")): str(r.get("name") or r.get("id")) for r in snapshot.rows}
    except Exception:
        logger.exception("could not resolve which BigQuery tables share a source; leaving it unnamed")
        return {}
    return {table_id: sorted(names.get(i, i) for i in ids) for table_id, ids in siblings.items()}


def _enforcement_mode_fields(row: dict[str, Any] | None) -> dict[str, Any]:
    from src.source_access.modes import effective_modes_for, forget_request_snapshot, is_bigquery_row

    if not is_bigquery_row(row):
        return {}
    forget_request_snapshot()
    table_id = str((row or {}).get("id"))
    effective, errors = effective_modes_for([row or {}])
    inherited, _ = effective_modes_for([row or {}], as_if_inherit=True)
    return {
        "enforcement_mode": (row or {}).get("enforcement_mode"),
        "inherited_enforcement_mode": inherited.get(table_id),
        "effective_enforcement_mode": effective.get(table_id),
        "enforcement_error": errors.get(table_id),
        "enforcement_shared_with": _enforcement_shared_with([row or {}]).get(table_id, []),
    }


def _validate_bigquery_register_payload(req: "RegisterTableRequest") -> None:
    """Enforce BQ-specific shape on a register/precheck request.

    Two BQ paths:

    - ``query_mode='materialized'`` — admin-registered SQL writes a parquet on
      schedule. Requires ``source_query``; ``bucket`` / ``source_table`` are
      not used (the SQL inlines the references). Doesn't force any field; the
      Pydantic ``model_validator`` already gated the query/mode coherence.

    - ``query_mode='remote'`` (or default) — remote view over a single BQ
      table. Requires ``bucket`` (BQ dataset) + ``source_table``. Mutates
      the model: forces ``query_mode='remote'`` and ``profile_after_sync=False``
      (per Decision 7 in #108) so a caller can't accidentally enqueue a
      parquet profiling pass for a remote view that has no local file.

    Raises HTTPException(422) for missing required fields and
    HTTPException(400) for unsafe identifiers / bogus project_id.
    """
    _normalize_bq_source_table(req)
    if req.query_mode == "materialized":
        from src.source_access.modes import refuse_local_copy

        refuse_local_copy(
            {
                "id": req.name,
                "source_type": "bigquery",
                "query_mode": "materialized",
                "connection_id": req.connection_id,
                "enforcement_mode": req.enforcement_mode,
            }
        )
        # Materialized BQ rows: the SQL body replaces dataset+table refs.
        # source_query may be empty if admin supplied bucket+source_table —
        # in that case the server generates a full-table-dump SQL below.
        raw_name = req.name or ""
        if raw_name.strip() != raw_name or not _is_safe_identifier(raw_name):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"bigquery: view name {raw_name!r} is unsafe — must match "
                    f"^[a-zA-Z_][a-zA-Z0-9_]{{0,63}}$ (DuckDB identifier rules) "
                    "with no leading/trailing whitespace"
                ),
            )
        from connectors.bigquery.access import bigquery_data_project

        project_id = bigquery_data_project()
        if not project_id:
            raise HTTPException(
                status_code=400,
                detail=(
                    "bigquery: data_source.bigquery.project is not set in "
                    "instance.yaml; configure it via /admin/server-config or "
                    "/api/admin/configure first"
                ),
            )
        if not _is_safe_project_id(project_id):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"bigquery: data_source.bigquery.project {project_id!r} "
                    "is malformed — must match GCP project_id grammar "
                    "^[a-z][a-z0-9-]{4,28}[a-z0-9]$"
                ),
            )

        if not (req.source_query and req.source_query.strip()):
            # Server-generate from bucket+source_table. Trivial full-table
            # dump path; admin only sets dataset+table and the server
            # builds BQ-native SQL from instance.yaml's configured project.
            if not (req.bucket and req.source_table):
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "bigquery materialized requires either source_query "
                        "(custom SQL) or bucket+source_table (server-generates "
                        "the full-table-dump SQL)"
                    ),
                )
            req.source_query = _generate_materialized_source_query(
                req.bucket,
                req.source_table,
                project_id,
            )

        # Phase C: profile_after_sync is now inert (Pydantic field marked
        # deprecated; not read by app/api/sync.py:410-438). The runtime
        # profiles every synced table unconditionally, so we no longer
        # force-set this here as a "signal."
        return

    if not req.bucket or not req.bucket.strip():
        raise HTTPException(
            status_code=422,
            detail="bigquery: 'bucket' (BQ dataset) is required",
        )
    if not req.source_table or not req.source_table.strip():
        raise HTTPException(
            status_code=422,
            detail="bigquery: 'source_table' is required",
        )
    # No wildcard / sharded BQ tables in M1 (Decision 8).
    if "*" in (req.source_table or "") or "*" in (req.bucket or ""):
        raise HTTPException(
            status_code=400,
            detail="bigquery: wildcard / sharded tables are not supported",
        )
    # Strict identifier on the DuckDB view name. CRITICAL: validate the RAW
    # name (the value that ``register_table`` actually persists to
    # ``table_registry.name`` and which the BQ extractor reads back as the
    # DuckDB view name at next rebuild). Earlier revisions normalized first
    # (``strip().lower().replace(" ", "_")``) and then checked, which let
    # names like ``"my table"`` pass here, get stored verbatim, and then
    # blow up inside ``_init_extract`` at view-create time — defeating the
    # whole point of fast-fail-at-register. We do NOT silently rewrite the
    # operator's name; if they typed ``"my table"``, return 400 with a
    # clear message and let them retype with a corrected name.
    raw_name = req.name or ""
    if raw_name.strip() != raw_name or not _is_safe_identifier(raw_name):
        raise HTTPException(
            status_code=400,
            detail=(
                f"bigquery: view name {raw_name!r} is unsafe — must match "
                f"^[a-zA-Z_][a-zA-Z0-9_]{{0,63}}$ (DuckDB identifier rules) "
                "with no leading/trailing whitespace"
            ),
        )
    # Same fast-fail rule as ``raw_name`` above: validate the RAW value the
    # caller sent, not a stripped form. ``register_table`` persists ``bucket``
    # / ``source_table`` verbatim, and the BQ extractor splices them straight
    # into the ``ATTACH … AS bq_<bucket>`` and view DDL at next rebuild — so a
    # value with leading/trailing whitespace passes validation here, gets
    # stored as-is, and explodes inside DuckDB at view-create time. Surface
    # the offending raw value in the 400 detail and let the operator retype.
    raw_bucket = req.bucket
    if raw_bucket.strip() != raw_bucket or not _is_safe_quoted_identifier(raw_bucket):
        raise HTTPException(
            status_code=400,
            detail=(
                f"bigquery: dataset {raw_bucket!r} is unsafe (only [A-Za-z0-9_.-] "
                "allowed, no leading/trailing whitespace)"
            ),
        )
    raw_source_table = req.source_table
    if raw_source_table.strip() != raw_source_table or not _is_safe_quoted_identifier(raw_source_table):
        raise HTTPException(
            status_code=400,
            detail=(
                f"bigquery: source_table {raw_source_table!r} is unsafe (only "
                "[A-Za-z0-9_.-] allowed, no leading/trailing whitespace)"
            ),
        )
    # Pull project from instance.yaml — single-project model in M1
    # (Decision: no per-table project field). Validate the format here so
    # we surface a config issue at registration rather than at first
    # rebuild, where the operator no longer has a request to look at.
    from connectors.bigquery.access import bigquery_data_project

    project_id = bigquery_data_project()
    if not project_id:
        raise HTTPException(
            status_code=400,
            detail=(
                "bigquery: data_source.bigquery.project is not set in instance.yaml; "
                "configure it via /admin/server-config or /api/admin/configure first"
            ),
        )
    if not _is_safe_project_id(project_id):
        raise HTTPException(
            status_code=400,
            detail=(
                f"bigquery: data_source.bigquery.project {project_id!r} is malformed — "
                "must match GCP project_id grammar ^[a-z][a-z0-9-]{4,28}[a-z0-9]$"
            ),
        )
    # Force the BQ-required mode (Decision 7). The orchestrator and
    # extractor both assume remote; persisting `local` here would later create
    # a profiling job against a non-existent parquet file.
    # Phase C: profile_after_sync is now inert (deprecated, not read by the
    # runtime); no longer force-set here.
    req.query_mode = "remote"
    # v74 (#607) — re-assert the server_only ↔ query_mode invariant AFTER the
    # coercion above. The Pydantic validator ran against the caller's
    # pre-coercion query_mode (often the 'local' default), so a BQ live
    # registration with server_only=true would otherwise slip past it and
    # persist the exact incoherent state it exists to reject.
    if req.server_only:
        raise HTTPException(
            status_code=422,
            detail=(
                "server_only=true is only valid for query_mode='local' or "
                "'materialized' — a live BigQuery registration is coerced to "
                "query_mode='remote', which has no server-stored parquet to "
                "suppress from agnes pull"
            ),
        )


def _assert_snowflake_custom_sql_targets_sf(sql: str) -> None:
    """Refuse custom Snowflake SQL that reaches outside the attached ``sf`` catalog.

    ``connectors.snowflake.extractor.materialize_query`` opens a scratch DuckDB,
    ATTACHes the configured Snowflake database as ``sf``, and nothing else — so a
    statement naming any other catalog (or naming a table with no catalog at all)
    resolves against an empty database and fails at COPY time, on a scheduler
    tick, hours after registration. That is the "registered but never
    materializes" state the BigQuery and Databricks validators exist to prevent;
    catch it while the operator is still looking at the register form.

    The statement is parsed as DuckDB SQL — which is what actually runs; only the
    table scan is pushed down to Snowflake — so a CTE alias is a local name and
    is not a catalog reference. Table *functions* (``range(10)``, ``VALUES``) are
    not table references either and are left alone.
    """
    import sqlglot
    from sqlglot import exp

    from connectors.snowflake.attach import SF_ALIAS

    try:
        statements = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail=(
                f"snowflake: source_query could not be parsed as DuckDB SQL ({e}). "
                "The statement runs through DuckDB's Snowflake extension, so it must "
                "be valid DuckDB SQL, not Snowflake-flavour SQL."
            ),
        ) from e

    if not statements:
        raise HTTPException(status_code=422, detail="snowflake: source_query is empty")

    for statement in statements:
        cte_names = {c.alias_or_name.lower() for c in statement.find_all(exp.CTE) if c.alias_or_name}
        for table in statement.find_all(exp.Table):
            if not isinstance(table.this, exp.Identifier):
                # A table function / subquery source has no static catalog to check.
                continue
            catalog = (table.catalog or "").strip('"')
            if not catalog and table.name.lower() in cte_names:
                continue
            if catalog.lower() != SF_ALIAS:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"snowflake: source_query references {table.sql(dialect='duckdb')!r}, "
                        f"which is not in the {SF_ALIAS!r} catalog. The materialize session "
                        f"attaches only the configured Snowflake database as {SF_ALIAS!r}; "
                        f'write every table as {SF_ALIAS}."<schema>"."<table>".'
                    ),
                )


def _validate_snowflake_register_payload(req: "RegisterTableRequest") -> None:
    """Enforce Snowflake-specific shape on a register/update request.

    Snowflake supports ``query_mode='materialized'`` (scheduler runs the SQL
    through the DuckDB Snowflake extension and writes a parquet) and
    ``query_mode='remote'`` (a local view over the attached ``sf`` catalog).
    The server generates ``SELECT * FROM sf."<schema>"."<table>"`` when the
    admin supplies ``bucket`` (schema) + ``source_table`` and omits custom SQL.
    """
    from connectors.snowflake.extractor import full_table_sql, split_bucket
    from connectors.snowflake.settings import resolve_snowflake_settings

    raw_name = req.name or ""
    if raw_name.strip() != raw_name or not _is_safe_identifier(raw_name):
        raise HTTPException(
            status_code=400,
            detail=(
                f"snowflake: view name {raw_name!r} is unsafe — must match "
                f"^[a-zA-Z_][a-zA-Z0-9_]{{0,63}}$ (DuckDB identifier rules) "
                "with no leading/trailing whitespace"
            ),
        )

    settings = resolve_snowflake_settings()
    if not settings:
        raise HTTPException(
            status_code=400,
            detail=(
                "snowflake: data_source.snowflake.* is not configured; "
                "set account, user, database, warehouse and either the SNOWFLAKE_PASSWORD env / vault secret "
                "(password auth) or the SNOWFLAKE_PRIVATE_KEY env / vault secret (key-pair auth) "
                "via instance.yaml or /admin/server-config first"
            ),
        )

    default_database = (settings.get("database") or "").strip()
    if not default_database:
        raise HTTPException(
            status_code=400,
            detail="snowflake: data_source.snowflake.database is required",
        )

    if req.query_mode == "materialized" and req.source_query and req.source_query.strip():
        # Custom SQL is self-contained; bucket/source_table are only required when
        # the server generates the full-table dump itself (mirrors Databricks validator).
        # It still has to obey the one contract the materialize session imposes:
        # the only catalog that exists there is `sf`.
        _assert_snowflake_custom_sql_targets_sf(req.source_query)
        return

    bucket = (req.bucket or "").strip()
    source_table = (req.source_table or "").strip()
    if not bucket or not source_table:
        raise HTTPException(
            status_code=422,
            detail="snowflake: bucket (schema) and source_table are required",
        )

    row_database, schema = split_bucket(bucket, default_database)
    if row_database.lower() != default_database.lower():
        raise HTTPException(
            status_code=400,
            detail=(
                f"snowflake: bucket {bucket!r} resolves to database {row_database!r} "
                f"which does not match the configured database {default_database!r}"
            ),
        )

    if schema.strip() != schema or not _is_safe_quoted_identifier(schema):
        raise HTTPException(
            status_code=400,
            detail=(
                f"snowflake: schema {schema!r} is unsafe (only [A-Za-z0-9_.-] allowed, no leading/trailing whitespace)"
            ),
        )
    if source_table.strip() != source_table or not _is_safe_quoted_identifier(source_table):
        raise HTTPException(
            status_code=400,
            detail=(
                f"snowflake: source_table {source_table!r} is unsafe (only [A-Za-z0-9_.-] "
                "allowed, no leading/trailing whitespace)"
            ),
        )

    if req.query_mode == "remote":
        # Remote rows do not carry source_query; the view is built from bucket/source_table.
        return

    if req.query_mode == "materialized":
        # No custom SQL provided; generate the full-table SELECT for the scheduler.
        try:
            req.source_query = full_table_sql(schema, source_table)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"snowflake: {e}") from e
        return


class _SnowflakeRebuild(NamedTuple):
    """Outcome of one ``extracts/snowflake/extract.duckdb`` rebuild.

    ``ok=False`` is reserved for a *hard* failure (an exception, or per-table
    errors) — a skipped rebuild is a message, so a benign skip never turns a
    successful registration into a 500.

    ``failed_tables`` names the registry rows the rebuild could not build.
    ``rebuild_from_registry`` walks EVERY remote row, not just the one being
    registered, so the aggregate message routinely describes somebody else's
    broken row; a caller that records the failure against a specific row must
    check this set first or it marks a healthy new row as failed. Empty on a
    hard exception, where there is no per-table attribution to be had and the
    rebuild genuinely failed for every row.

    ``rebuilt`` separates "ran and produced views" from "skipped" — both of
    which report ``ok=True``. A caller that CLEARS recorded state (rather than
    recording new state) must gate on this: a skip verified nothing, so wiping
    a row's real failure on the back of one turns a broken table green.
    """

    ok: bool
    message: str
    failed_tables: set[str]
    rebuilt: bool


def _rebuild_snowflake_remote_extract() -> _SnowflakeRebuild:
    """Rebuild ``extracts/snowflake/extract.duckdb`` for remote rows."""
    from connectors.snowflake.extract_init import rebuild_from_registry

    try:
        result = rebuild_from_registry()
    except Exception as exc:
        logger.exception("snowflake remote extract rebuild failed")
        return _SnowflakeRebuild(False, f"snowflake remote extract rebuild failed: {exc}", set(), False)

    if result.get("skipped"):
        # A *skipped* rebuild is a message, never a failed registration —
        # mirroring `_rebuild_databricks_remote_extract`. The registry row is
        # already persisted by the time we get here, so answering 500 would
        # tell the operator the registration failed while the row is in fact
        # live. `no_remote_rows` is a plain no-op (e.g. the update_table
        # background pass); `not_configured` is reachable whenever the password
        # resolved at validation time but not at rebuild time — in both cases
        # the fix is to re-trigger a sync once the instance is configured, not
        # to re-register.
        reason = result.get("reason")
        if reason == "not_configured":
            return _SnowflakeRebuild(
                True,
                "snowflake remote extract skipped: Snowflake is not configured, so the "
                "sf catalog was not attached. Set data_source.snowflake.* + the password "
                "env/vault secret, then POST /api/sync/trigger to build the extract.",
                set(),
                False,
            )
        return _SnowflakeRebuild(True, f"snowflake remote extract skipped: {reason}", set(), False)

    errors = result.get("errors") or []
    if errors:
        failed = {str(e.get("table")) for e in errors if isinstance(e, dict) and e.get("table")}
        return _SnowflakeRebuild(False, f"snowflake remote extract rebuilt with errors: {errors}", failed, True)

    return _SnowflakeRebuild(
        True,
        f"snowflake remote extract rebuilt; {result.get('tables_registered', 0)} table(s) registered",
        set(),
        True,
    )


def _rebuild_snowflake_remote_extract_bg(table_name: str | None = None) -> None:
    """Fire-and-forget wrapper used by ``update_table`` BackgroundTasks.

    ``table_name`` is the edited row's registry ``name``. Correcting a
    schema/table that does not exist upstream is the whole point of this edit
    path, and registration records such a failure on the row (see
    ``register_table``), so a rebuild that now succeeds has to CLEAR it —
    otherwise ``GET /api/admin/registry`` and /admin/sync keep serving the old
    error until the next full orchestrator sweep re-derives ``sync_state`` from
    ``_meta``, and the fix reads as if it did not take.
    """
    outcome = _rebuild_snowflake_remote_extract()
    (logger.info if outcome.ok else logger.error)("%s", outcome.message)

    # Clear on THIS row's outcome, never on the aggregate. Two separate traps
    # live here, and `outcome.ok` alone walks into both:
    #
    #   * `ok` is False as soon as ANY registered remote row errors, and the
    #     rebuild walks every one of them. On the instance this whole change
    #     set came from — which carries pre-existing phantom rows — `ok` is
    #     permanently False, so gating on it means the row the operator just
    #     corrected NEVER gets its error cleared, and the fix reads as if it
    #     did not take. That is the exact symptom being removed here.
    #   * `ok` is True for a benign SKIP (`not_configured` / `no_remote_rows`)
    #     by design, so a skip cannot 500 a registration. But a skip verified
    #     nothing, and the row's recorded failure is still true — clearing it
    #     would flip a table the operator cannot query to a green row.
    #
    # So: the rebuild must have actually RUN, and this row must not be among
    # the ones it could not build. Mirrors the attribution `register_table`
    # uses on the recording side.
    if table_name and outcome.rebuilt and table_name not in outcome.failed_tables:
        try:
            sync_state_repo().clear_error(table_name)
        except Exception as exc:
            logger.warning(
                "rebuild for %s succeeded but its recorded failure could not be "
                "cleared (%s); /admin/sync may show a stale error until the next sweep",
                table_name,
                exc,
            )


# Source types that don't depend on a `data_source.<name>.*` block — they
# get their data through a different ingestion path (e.g. Jira via
# webhooks). Registrations against these types are allowed regardless of
# the configured primary `data_source.type`.
_SOURCE_TYPES_INDEPENDENT_OF_DATA_SOURCE: frozenset[str] = frozenset(
    {
        "jira",
        "local",
    }
)


def _source_type_has_real_configuration(source_type: str | None) -> bool:
    """True when ``source_type`` is backed by something real on this
    instance — a named ``source_connections`` row of that type, a match
    with the instance's primary ``data_source.type``, a non-empty legacy
    ``data_source.<source_type>`` yaml block, or membership in
    ``_SOURCE_TYPES_INDEPENDENT_OF_DATA_SOURCE`` (Jira/local — no
    connection concept to check at all).

    False only for the one case ``_validate_source_type_configured`` still
    lets THROUGH (its bootstrap-permissive branch): a fresh/local-only
    instance registering some other source_type with nothing behind it —
    no connection, no credential, nothing. Shared by that validator (which
    raises when this is False AND the primary isn't local/csv) and
    ``register_table``'s ``registered``/``registered_unverified`` status
    (TCRD-277 item 2) — a row that only got through because of the
    bootstrap-permissive branch is exactly the "claiming work it did not
    do" defect the Databricks warehouse probe (item 1) closes one layer up.

    A bare/None ``source_type`` reads as configured (True) — legacy CLI
    scripts that omit it are a pre-existing tolerance, not this predicate's
    concern.

    Deliberately EXISTENCE, not readiness: a ``source_connections`` row of
    the type counts even if its credentials are wrong or its coordinates
    incomplete. Proving readiness costs a round-trip to the warehouse, which
    this predicate — called on every register — must not pay. That is the
    probe's job (TCRD-277 item 1), and it is why the status it feeds reads
    ``registered`` / ``registered_unverified`` rather than anything claiming
    the source was reached.
    """
    if not source_type:
        return True
    if source_type in _SOURCE_TYPES_INDEPENDENT_OF_DATA_SOURCE:
        return True

    from app.instance_config import get_data_source_type, get_value

    if source_type == get_data_source_type():
        return True

    # Registry is the source of truth (spec 2026-06-12): a configured
    # `source_connections` row of this type means the row can sync, regardless
    # of the legacy `data_source.type`. Checked before the instance.yaml
    # fallback below — a keboola connection added via /admin/data-sources must
    # count as configured even on a bigquery-primary instance.
    from src.repositories import source_connections_repo

    if source_connections_repo().list(source_type=source_type):
        return True

    # Legacy fallback (instance.yaml is a first-boot seed, not the authority):
    # a non-empty `data_source.<source_type>` block counts too. Empty
    # dict / None / "" all count as "not configured".
    return bool(get_value("data_source", source_type, default=None))


def _validate_source_type_configured(source_type: str | None) -> None:
    """Refuse register-table requests whose ``source_type`` isn't actually
    configured on this instance.

    Pre-fix the route happily persisted e.g. ``source_type='keboola'`` on a
    BQ-only instance — the row landed in the registry but the scheduler had
    no Keboola URL/token to ATTACH against, so it silently never synced.
    No upfront error, no operator-visible signal until they noticed the
    table was missing from `agnes catalog`.

    See :func:`_source_type_has_real_configuration` for what counts as
    configured.

    Special case: when the configured primary is ``'local'`` (or its
    documented alias ``'csv'`` — the default when an instance is freshly
    bootstrapped and no `data_source.type` has been set yet), the validator
    stays permissive — refusing registrations here would block the
    first-time-setup workflow where the operator registers a few tables
    against a not-yet-fully-configured instance. The misconfiguration that
    this validator targets is the *explicit mismatch*: `type=bigquery`
    instance + `source_type=keboola` payload with no keboola connection and
    no `data_source.keboola.*` block. That case still 422s. (This
    permissive branch is also the one gap ``register_table`` reports back
    as ``registered_unverified`` rather than a bare ``registered`` — see
    the shared predicate's docstring.)
    """
    if _source_type_has_real_configuration(source_type):
        return

    from app.instance_config import get_data_source_type

    configured_primary = get_data_source_type()

    # Bootstrap-friendliness: a primary of 'local' (or its documented alias
    # 'csv') means the instance hasn't been pointed at a real source yet (or
    # has been deliberately set to local-only). Don't gate registrations in
    # that state — the operator is likely in the middle of first-time setup
    # and will fill in the config next. The check still fires when primary is
    # an actual source type (bigquery / keboola) and the requested source_type
    # doesn't match AND has no connection or secondary block.
    if configured_primary in ("local", "csv"):
        return

    raise HTTPException(
        status_code=422,
        detail=(
            f"source_type={source_type!r} is not configured on this instance. "
            f"The configured data source is {configured_primary!r}. To enable "
            f"a secondary source, set data_source.{source_type}.* fields in "
            "instance.yaml or via /admin/server-config."
        ),
    )


def _validate_connection_id_coherence(connection_id: str | None, source_type: str | None) -> None:
    """v79 FK check, extended: the pinned connection must both exist AND
    belong to the same ``source_type`` as this row.

    Pre-fix, only existence was checked — a keboola ``connection_id`` on a
    databricks payload passed straight through, and connection-scoped
    readers downstream (e.g. ``_databricks_default_catalog``, which reads
    the pinned row's own ``config.catalog``) silently resolved against an
    unrelated connection's config instead of failing loudly.

    Both call sites (register_table, update_table) run this BEFORE the
    per-source-type payload validators (``_validate_databricks_register_
    payload`` and friends) — a bad ``connection_id`` must always surface as
    this 400, never get masked by one of those validators' own error (e.g.
    a databricks schema-only bucket 422ing on "no catalog to resolve
    against" when the real problem is the connection itself).
    """
    if connection_id is None:
        return
    from src.repositories import source_connections_repo

    conn = source_connections_repo().get(connection_id)
    if conn is None:
        raise HTTPException(
            status_code=400,
            detail=f"connection_id '{connection_id}' not found in source_connections",
        )
    if source_type is None:
        # No source_type was declared for this row, so there is no type for
        # the connection to disagree with. `RegisterTableRequest.source_type`
        # is nullable for legacy clients, and comparing a concrete connection
        # type against `None` rejected every one of them — a legacy
        # `{"name": ..., "connection_id": "conn-kbc"}` started returning
        # "is a 'keboola' connection, not None". Existence (checked above) is
        # what that path always enforced; keep it at that.
        return
    conn_source_type = conn.get("source_type")
    if conn_source_type != source_type:
        raise HTTPException(
            status_code=400,
            detail=(f"connection_id '{connection_id}' is a {conn_source_type!r} connection, not {source_type!r}"),
        )


class UpdateTableRequest(BaseModel):
    name: str | None = None
    sync_strategy: str | None = Field(
        default=None,
        description=(
            "v26+: drives the Keboola extractor dispatcher. PUT-shape "
            "requires a value if sent. See RegisterTableRequest.sync_strategy."
        ),
    )
    primary_key: list[str] | None = None
    description: str | None = None
    source_type: str | None = None
    bucket: str | None = None
    source_table: str | None = None
    source_query: str | None = None
    query_mode: str | None = None
    sync_schedule: str | None = None
    profile_after_sync: bool | None = Field(
        default=None,
        deprecated=True,
        description=("DEPRECATED: not consumed by the runtime. See RegisterTableRequest.profile_after_sync."),
    )
    # v26 — same fields as RegisterTableRequest, all optional. The PUT
    # handler overlays the body on the existing row and re-runs the
    # synthetic RegisterTableRequest validator on the merged record, so
    # cross-field invariants are checked against the post-update state.
    incremental_window_days: int | None = Field(default=None, ge=MIN_INT4, le=MAX_INT4)
    max_history_days: int | None = Field(default=None, ge=MIN_INT4, le=MAX_INT4)
    incremental_column: str | None = None
    where_filters: list[dict[str, Any]] | None = None
    partition_by: str | None = None
    partition_granularity: str | None = None
    initial_load_chunk_days: int | None = Field(default=None, ge=MIN_INT4, le=MAX_INT4)
    # v51 — see RegisterTableRequest.bq_fqn. PUT lets an admin add or
    # clear bq_fqn on an existing row (cleared via explicit `null`,
    # per the PUT shape contract documented on the handler below).
    bq_fqn: str | None = None
    # v74 (#607) — distribution flag. PUT lets an admin toggle it on/off.
    # The query_mode='remote' conflict is enforced against the *merged*
    # record in the update_table handler (the PUT body alone may omit
    # query_mode, so it can't be validated here in isolation).
    server_only: bool | None = None
    # v116 (table access policies design doc) — PUT lets an admin attach,
    # replace, or clear (explicit null) the SQL access policy on this row.
    # The feature flag gate, the SQL validator, and the distribution
    # interlock (§3.1/§3.2) all run in update_table against the *merged*
    # record — a PUT body alone can't judge coherence with the row's other
    # fields (query_mode, server_only, physical source). Persisted through
    # table_registry_repo().set_access_policy()/.set_policy_mapping(), not
    # register() — see the strip-tuple comment in update_table below.
    access_policy_sql: str | None = None
    access_policy_note: str | None = None
    policy_mapping: bool | None = None
    # v79 — see RegisterTableRequest.connection_id. PUT lets an admin pin (or
    # re-pin) an already-registered row to a named connection — including
    # fixing a row that was registered before this field existed and is
    # sitting on a NULL connection_id.
    connection_id: str | None = Field(
        default=None,
        description=(
            "Pin this table to a named source connection (source_connections.id). "
            "NULL uses the default connection for the row's source_type. "
            "The referenced connection must exist; an unknown id returns 400."
        ),
    )

    enforcement_mode: str | None = Field(
        default=None,
        description=(
            "BigQuery only. How reads of this table are authorized: 'inherit' (default) follows the "
            "table's connection, 'service' reads as the connection's service identity, 'passthrough' "
            "reads as each user's own Google credential. Postgres app-state only; on the DuckDB "
            "app-state backend a value other than 'inherit' answers 501."
        ),
    )

    retired: bool | None = Field(
        default=None,
        description=(
            "true marks the table retired: every read of it answers that it was retired, naming "
            "`replaced_by` to a caller who can read that table, plus `retired_note`. false clears the mark "
            "and both fields. Needs the table_retirement switch (404 table_retirement_disabled when off). "
            "Postgres app-state only; on the DuckDB app-state backend retiring answers 501."
        ),
    )
    replaced_by: str | None = Field(
        default=None,
        description="Id of the registered table that replaces this one. Only on a retired table; null clears it.",
    )
    retired_note: str | None = Field(
        default=None,
        max_length=_RETIRED_NOTE_MAX,
        description="Short note shown with the retired refusal to everyone who reads the table. null clears it.",
    )

    confirm_widen: bool = Field(
        default=False,
        description=(
            "Apply the edit even when it makes BigQuery tables (this one or another sharing its source) read "
            "with the connection's service identity instead of each person's own Google access. Without it "
            "such an edit answers 409 enforcement_mode_would_widen, naming the tables."
        ),
    )

    @field_validator("access_policy_sql", mode="before")
    @classmethod
    def _normalize_access_policy_sql(cls, v):
        """Mirror source_query's whitespace-only -> None normalization
        below: a blank string is neither a valid policy body nor an
        explicit clear-via-null, so treat it as the latter rather than
        persist an incoherent empty VARCHAR."""
        if v is None:
            return None
        v = str(v).strip()
        return v or None

    @field_validator("sync_strategy", mode="before")
    @classmethod
    def _validate_sync_strategy(cls, v):
        if v in (None, ""):
            return v
        allowed = {"full_refresh", "incremental", "partitioned"}
        if v not in allowed:
            raise ValueError(f"sync_strategy must be one of {sorted(allowed)}, got {v!r}")
        return v

    @field_validator("query_mode", mode="before")
    @classmethod
    def _validate_query_mode(cls, v):
        if v in (None, ""):
            return v
        if v not in _VALID_QUERY_MODES:
            raise ValueError(f"query_mode must be one of {list(_VALID_QUERY_MODES)}, got {v!r}")
        return v

    @field_validator("partition_granularity", mode="before")
    @classmethod
    def _validate_partition_granularity(cls, v):
        if v in (None, ""):
            return v
        allowed = {"day", "month", "year"}
        if v not in allowed:
            raise ValueError(f"partition_granularity must be one of {sorted(allowed)}, got {v!r}")
        return v

    @field_validator("where_filters", mode="before")
    @classmethod
    def _validate_where_filters(cls, v):
        if v in (None, "", []):
            return None
        from connectors.keboola.where_filters import InvalidFilterError, parse_filters

        try:
            return parse_filters(v)
        except InvalidFilterError as e:
            raise ValueError(str(e))

    @model_validator(mode="after")
    def _check_mode_query_coherence(self):
        """PUT semantics — only the fields explicitly in the body are
        validated. The body is overlaid on the existing row at the handler
        level (see ``update_table``), so omitted fields keep their stored
        values and the synthetic ``RegisterTableRequest`` constructed against
        the merged record runs the strict cross-field check before persist.

        The only invariants enforceable from the PUT body alone:

        - explicit ``source_query='SELECT ...'`` paired with ``query_mode``
          that isn't materialized → coherent reject (the SQL would be dead);
        - explicit ``source_query='SELECT ...'`` without any ``query_mode``
          in the body → reject; the operator must commit to materialized;
        - explicit empty/whitespace ``source_query=''`` paired with
          ``query_mode='materialized'`` → reject (operator clearly
          mistyped — they sent the field).

        Pre-fix this validator also rejected ``{"query_mode": "materialized",
        "sync_schedule": "every 12h"}`` because ``source_query`` was None
        — but that's the canonical "edit the schedule on a materialized
        row" use-case from the Edit modal, which always sends
        ``query_mode`` to indicate intent. Devin BUG_0002 on PR #148
        commit 2219255.
        """
        if self.query_mode is None and self.source_query is None:
            return self

        sq_raw = self.source_query
        sq = (sq_raw or "").strip() or None

        # Operator explicitly sent source_query as empty/whitespace while
        # claiming materialized — typo / bad form data, reject.
        if self.query_mode == "materialized" and sq_raw is not None and not sq:
            raise ValueError("query_mode='materialized' requires a non-empty source_query")

        # source_query only makes sense with materialized mode. Allow None
        # (omitted) to flow through; only reject when explicitly set with
        # the wrong mode.
        if self.query_mode is not None and self.query_mode != "materialized" and sq:
            raise ValueError("source_query is only valid when query_mode='materialized'")
        if self.query_mode is None and sq:
            raise ValueError("source_query requires query_mode='materialized' to be set in the same request")

        # Normalise: drop whitespace-only strings to None so the persisted
        # column is clean. Don't touch when source_query was None to begin
        # with — that signals "PUT didn't touch this field, keep existing".
        if sq_raw is not None:
            self.source_query = sq
        return self

    @field_validator("primary_key", mode="before")
    @classmethod
    def _coerce_primary_key(cls, v):
        return _normalize_primary_key(v)

    @field_validator("description", mode="before")
    @classmethod
    def _normalize_description(cls, v):
        # Defensive normalization for descriptions arriving via shell-quoting
        # tooling that injects literal backslash escapes (e.g. `Don\'t`, `\n`).
        return _unescape_shell_quoting(v)

    # Duplicated from RegisterTableRequest — Pydantic v2 validators don't
    # inherit cleanly across unrelated BaseModel classes; a shared mixin
    # would be overkill for two fields.
    @field_validator("sync_schedule", mode="before")
    @classmethod
    def _validate_sync_schedule(cls, v):
        # None / "" → no schedule, accepted.
        # Any non-empty string (including pure whitespace) must parse as a
        # valid schedule — otherwise it would be persisted and silently
        # ignored by the runtime evaluator.
        if v in (None, ""):
            return v
        if not is_valid_schedule(v):
            raise ValueError(
                f"sync_schedule must be 'every Nm' / 'every Nh' / "
                f"'daily HH:MM[,HH:MM,...]' / 'cron <min hour dom month dow>' "
                f"(e.g. 'cron 0 5 7 * *'), got {v!r}"
            )
        return v


class ConfigureResponse(BaseModel):
    status: Literal["ok"]
    data_source: Literal["keboola", "bigquery", "local"]
    connection: Literal["verified", "local"]


class ConfigureRequest(BaseModel):
    data_source: str  # "keboola" | "bigquery" | "local"
    keboola_token: str | None = None
    keboola_url: str | None = None
    bigquery_project: str | None = None
    bigquery_location: str | None = None
    instance_name: str | None = None
    allowed_domain: str | None = None
    confirm_connection_change: bool = False
    confirm_widen: bool = False


def _configured_bigquery_block(request: ConfigureRequest) -> dict:
    return {"project": request.bigquery_project, "location": request.bigquery_location or "us"}


def _overlay_after_configure(overlay: dict, request: ConfigureRequest) -> dict:
    if request.data_source != "bigquery":
        return overlay
    data_source = overlay.get("data_source")
    data_source = data_source if isinstance(data_source, dict) else {}
    return {**overlay, "data_source": {**data_source, "bigquery": _configured_bigquery_block(request)}}


class DiscoveredTable(BaseModel):
    """One table or dataset the configured data source offers for registration."""

    model_config = ConfigDict(extra="allow")

    id: str | None = None
    name: str | None = None
    bucket_id: str | None = None
    bucket_name: str | None = None
    row_count: int | None = None


class DiscoveredDataset(BaseModel):
    """One BigQuery dataset the configured project offers for browsing."""

    model_config = ConfigDict(extra="allow")

    dataset_id: str
    full_id: str | None = None


class DiscoveredTables(BaseModel):
    """What the instance's configured data source offers for registration."""

    model_config = ConfigDict(extra="allow")

    tables: list[DiscoveredTable] | None = None
    datasets: list[DiscoveredDataset] | None = None
    dataset: str | None = None
    count: int
    source: str | None = None
    error: str | None = None


@router.get("/discover-tables", response_model=DiscoveredTables, response_model_exclude_unset=True)
async def discover_tables(
    user: dict = Depends(require_admin),
    dataset: str | None = None,
):
    """Discover available tables from the configured data source.

    For ``data_source.type='keboola'`` returns the full Storage API table
    list (single round-trip). For ``data_source.type='bigquery'``:

    - Without ``dataset``: list datasets in the configured project.
    - With ``dataset=name``: list tables (BASE TABLE + VIEW) in that dataset.

    Two-step shape avoids paying the per-dataset list_tables cost up-front
    on projects with hundreds of datasets — the UI populates the dataset
    dropdown first, then fetches tables only for the selected dataset.
    """
    try:
        from app.instance_config import get_data_source_type

        source_type = get_data_source_type()

        if source_type == "keboola":
            from app.datasource_secrets import keboola_instance_token
            from app.instance_config import get_value
            from connectors.keboola.client import KeboolaClient

            url = get_value("data_source", "keboola", "stack_url", default="")
            token_env = get_value("data_source", "keboola", "token_env", default="KEBOOLA_STORAGE_TOKEN")
            token, _provenance = keboola_instance_token(token_env)
            client = KeboolaClient(token=token or "", url=url)
            tables = client.discover_all_tables()
            return {"tables": tables, "count": len(tables), "source": "keboola"}

        if source_type == "bigquery":
            return _discover_bigquery(dataset=dataset)

        return {
            "tables": [],
            "count": 0,
            "source": source_type,
            "error": f"Discovery not implemented for source_type={source_type!r}",
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Discovery failed: {e}")


def _discover_bigquery(dataset: str | None) -> dict[str, Any]:
    """List BQ datasets (when ``dataset`` is None) or tables-in-dataset.

    Routes through ``BqAccess.client()`` so config / auth / error
    translation matches the rest of the BQ surface (#138 facade). Returns
    the same shape as the Keboola path so the UI doesn't have to branch.
    """
    from connectors.bigquery.access import (
        BqAccessError,
        get_bq_access,
        translate_bq_error,
    )

    try:
        bq = get_bq_access()
        client = bq.client()
    except BqAccessError as e:
        raise HTTPException(
            status_code=BqAccessError.HTTP_STATUS.get(e.kind, 500),
            detail={"error": e.message, "kind": e.kind, "details": e.details},
        )

    try:
        if dataset is None:
            datasets = []
            for ds in client.list_datasets():
                datasets.append(
                    {
                        "dataset_id": ds.dataset_id,
                        "full_id": f"{ds.project}.{ds.dataset_id}",
                    }
                )
            return {
                "datasets": sorted(datasets, key=lambda d: d["dataset_id"]),
                "count": len(datasets),
                "source": "bigquery",
            }

        # List tables in the named dataset. `list_tables` returns
        # `TableListItem` with `table_id` + `table_type` ('TABLE', 'VIEW',
        # 'MATERIALIZED_VIEW', 'EXTERNAL', 'SNAPSHOT'). UI maps TABLE → Type
        # selector "table" and VIEW/MATERIALIZED_VIEW → "view"; the rest are
        # passed through with their raw type so the operator can decide.
        tables = []
        for t in client.list_tables(dataset):
            tables.append(
                {
                    "table_id": t.table_id,
                    "table_type": t.table_type,
                    "full_id": f"{t.project}.{t.dataset_id}.{t.table_id}",
                }
            )
        return {
            "tables": sorted(tables, key=lambda t: t["table_id"]),
            "count": len(tables),
            "source": "bigquery",
            "dataset": dataset,
        }
    except Exception as e:
        # `translate_bq_error` re-raises non-Google exceptions unchanged,
        # so wrap in HTTPException to keep the JSON-shape contract.
        try:
            err = translate_bq_error(e, bq.projects, bad_request_status="upstream_error")
        except Exception:
            raise HTTPException(status_code=502, detail=f"BQ discovery failed: {e}")
        raise HTTPException(
            status_code=BqAccessError.HTTP_STATUS.get(err.kind, 502),
            detail={"error": err.message, "kind": err.kind, "details": err.details},
        )


# Bound automatic dashboard reads across tabs without changing the contract
# of ordinary CLI/UI/MCP reads. Polls opt into fast rejection and retry.
_registry_read_lock = threading.Lock()


@router.get("/tables/overview", response_model=AdminTablesOverview)
def get_admin_tables_overview(user: dict = Depends(require_admin)):
    """Typed read model for the /admin/tables page: per-table delivery (packages, reach, last sync), source project names, connected source types, pending semantic drafts and the switches the page branches on."""
    return build_admin_tables_overview()


@router.get("/registry", response_model=RegistryListResponse, response_model_exclude_unset=True)
def list_registry(
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Get full table registry.

    Each table row is enriched with its `sync_state` counterpart (#754) so
    the admin dashboard (`admin_sync.html`) and `agnes admin list-tables`
    can explain a "N total, 0 synced" run without trawling scheduler logs:

      - `last_sync_status`: 'ok' | 'error' | 'skipped' | 'pending' (never
        synced). Mirrors `sync_state.status`, defaulted to 'pending' when
        no sync_state row exists yet.
      - `last_sync_error`: the persisted error/skip-reason string when
        `last_sync_status` is 'error' or 'skipped'; None otherwise.
      - `last_sync`: full ISO timestamp of the last successful sync, or
        None if never synced. (`last_sync_display` below is the
        pre-existing truncated "YYYY-MM-DD HH:MM" form, kept for backward
        compatibility with any existing consumer.)
      - `rows` / `file_size_bytes`: the last successful sync's row count /
        parquet size, so the dashboard's "Rows" / "Size" columns aren't
        silently blank for tables that DID sync.
      - `packaged`: is this table in ANY data package. A table in no package
        reaches nobody — the product's central distribution rule — so it is
        the one condition worth filtering a registry by, and the package
        builder's picker offers it as a toggle. One batched membership read,
        like the sync_state join above; False for every row if that read
        fails, since a filter that silently claims everything is unpackaged
        is worse than one that offers nothing. The top-level
        `packaged_read_ok` says whether that read succeeded, so a consumer
        can tell "genuinely unpackaged" from "the stamp is a fallback".
      - `policy_mapping_status` (#2147): present only on a row with a
        policy attached (`access_policy_sql`). A list of
        `{"mapping_table": <id>, "state": "ok"|"empty"|"never_synced"|
        "remote_unknown", "last_sync": ...}`, one entry per
        `policy_mapping=true` table the policy body joins (excluding the
        row's own mandatory self-reference) — the same read-only,
        `sync_state`-derived state `src.access_policy.policy_mapping_
        statuses` computes for the live-read fail-closed check
        (`raise_if_policy_mapping_empty`), never a live `COUNT(*)`, so this
        never disagrees with (or is more expensive than) what a real query
        through the policy would do. Absent entirely on an unpolicied row.
    """
    if request.headers.get("X-Agnes-Registry-Poll") != "1":
        return _read_registry()
    if not _registry_read_lock.acquire(blocking=False):
        raise HTTPException(status_code=503, detail="Registry read already in progress", headers={"Retry-After": "3"})
    try:
        return _read_registry()
    finally:
        _registry_read_lock.release()


def _keboola_change_detection_status() -> tuple[dict[str, dict[str, Any]], dict[str, datetime]]:
    """Per-table Keboola freshness signals for :func:`_read_registry`, read
    ONCE per request rather than once per row.

    Returns ``(sidecar_by_table, downloaded_at_by_table)``:

    - ``sidecar_by_table``: ``table_name -> {"upstream_changed_at",
      "last_checked_at", "last_check_outcome"}`` from the change-detection
      sidecar the scheduled sync writes
      (``${DATA_DIR}/extracts/keboola/change_detection.json`` — see
      ``connectors/keboola/change_detection.py``). Tolerant of both shapes:
      v2 (``tables[name]`` a dict with ``fp``/``checked_at``/
      ``upstream_changed_at``/``last_outcome``) and the pre-existing v1
      shape (``tables[name]`` a bare fingerprint string, no freshness
      fields recorded — every value comes back ``None``). ``{}`` on a
      missing file, a malformed file, or any read error: nothing can be
      proven fresh or stale, so every row just shows blank rather than a
      guess.
    - ``downloaded_at_by_table``: ``table_name -> _meta.extracted_at`` for
      every ``query_mode='local'`` row of the extract
      (:func:`connectors.keboola.change_detection.read_extracted_at`),
      ``{}`` on any read error.

    Never raises — every field here is best-effort observability for the
    admin dashboard, never the source of truth for a scheduling decision.
    """
    from app.utils import get_data_dir

    extract_dir = get_data_dir() / "extracts" / "keboola"

    sidecar: dict[str, dict[str, Any]] = {}
    try:
        raw = json.loads((extract_dir / "change_detection.json").read_text(encoding="utf-8"))
        raw_tables = raw.get("tables") if isinstance(raw, dict) else None
        if isinstance(raw_tables, dict):
            for name, entry in raw_tables.items():
                if isinstance(entry, dict):
                    sidecar[str(name)] = {
                        "upstream_changed_at": entry.get("upstream_changed_at"),
                        "last_checked_at": entry.get("checked_at"),
                        "last_check_outcome": entry.get("last_outcome"),
                    }
                else:
                    # v1 shape: a bare fingerprint string, no freshness fields.
                    sidecar[str(name)] = {
                        "upstream_changed_at": None,
                        "last_checked_at": None,
                        "last_check_outcome": None,
                    }
    except FileNotFoundError:
        pass
    except Exception:
        logger.exception("Failed to read Keboola change-detection sidecar for registry")

    downloaded_at: dict[str, datetime] = {}
    try:
        from connectors.keboola.change_detection import read_extracted_at

        downloaded_at = read_extracted_at(extract_dir / "extract.duckdb")
    except Exception:
        logger.exception("Failed to read Keboola extract _meta for registry")

    return sidecar, downloaded_at


def keboola_freshness_fields(
    row: dict[str, Any],
    state_row: dict[str, Any] | None,
    kb_sidecar: dict[str, dict[str, Any]],
    kb_downloaded_at: dict[str, Any],
) -> dict[str, Any]:
    """The per-table Keboola freshness fields every listing surface carries
    — ``GET /api/admin/registry``, ``GET /api/catalog/tables`` and
    ``GET /api/v2/catalog`` (so `agnes catalog` and the MCP tool) — derived in
    ONE place so the surfaces cannot disagree on what "fresh" means.

    The sidecar and ``_meta`` maps from :func:`_keboola_change_detection_status`
    are keyed by table NAME, which is unique only within the Keboola extract:
    a BigQuery row that happens to share a name must not inherit a Keboola
    table's stamps, so every field is gated on the row being a Keboola row.
    ``downloaded_at`` is ``_meta.extracted_at`` for a ``local`` row and
    ``sync_state.last_sync`` for a ``materialized`` one — no ``_meta`` row
    exists for it, and the materialized pass owns that stamp (the orchestrator
    never re-stamps it, see ``_update_sync_state``). A ``remote`` row downloads
    nothing and gets ``None``."""
    out: dict[str, Any] = {
        "upstream_changed_at": None,
        "last_checked_at": None,
        "last_check_outcome": None,
        "downloaded_at": None,
    }
    # Same ownership rule as the sync dispatch. An EMPTY `source_type` is a
    # legacy Keboola row on the extractor path (`_is_keboola_row`: the column
    # post-dates the connector) — but `_run_materialized_pass` dispatches a
    # materialized row with no source_type to BigQuery, so there it is NOT
    # Keboola and its `sync_state.last_sync` is a BigQuery materialization,
    # never a Keboola download. An explicitly foreign source is refused too.
    source_type = (row.get("source_type") or "").lower()
    mode = row.get("query_mode") or "local"
    legacy_keboola = source_type == "" and mode != "materialized"
    if source_type != "keboola" and not legacy_keboola:
        return out
    name = row.get("name")
    sc = kb_sidecar.get(name) if name else None
    if sc:
        out["upstream_changed_at"] = sc.get("upstream_changed_at")
        out["last_checked_at"] = sc.get("last_checked_at")
        out["last_check_outcome"] = sc.get("last_check_outcome")
    mode = row.get("query_mode") or "local"
    downloaded_at: Any = None
    if mode == "local":
        downloaded_at = kb_downloaded_at.get(name) if name else None
    elif mode == "materialized":
        downloaded_at = (state_row or {}).get("last_sync")
    out["downloaded_at"] = downloaded_at.isoformat() if hasattr(downloaded_at, "isoformat") else downloaded_at
    return out


def _read_registry():
    repo = table_registry_repo()
    tables = repo.list_all()

    # Single batched read of sync_state — avoid N+1 GETs against
    # `sync_state` for large registries. B1: writers resolve `table_id` to
    # the registry `id` when a matching row exists at write time (see
    # `src.sync_state_key.resolve_sync_state_key`), so the join below tries
    # `id` first. A row still keyed by `name` — a legacy row the backfill
    # migration hasn't reached yet, or a fallback write for a table whose
    # `_meta.table_name` had no registry match — is picked up by name so it
    # doesn't silently vanish from this view.
    #
    # #2606: that id-then-name join is what let an orphan's name-keyed row
    # be reported as the sync status of an unrelated live table whose `id`
    # equalled that name. `sync_state_row_for_registry_row` keeps the same
    # two-step lookup but refuses a hit the row's own `key_kind`
    # contradicts; a legacy `'unknown'` row still matches either way.
    from src.sync_state_key import sync_state_row_for_registry_row

    state_by_key: dict[str, dict[str, Any]] = {}
    try:
        rows = sync_state_repo().get_all_states()
        for row in rows:
            tid = row.get("table_id")
            if tid:
                state_by_key[tid] = row
    except Exception:
        # Defensive: if sync_state is unreadable for any reason, the
        # registry response still serializes — operators just lose the
        # enriched columns on this call.
        logger.exception("Failed to read sync_state for registry")

    # TEAG-45 Part 1c: per-table refresh mode + Keboola freshness stamps, so
    # the admin can see the effect of a per-table `sync_schedule` choice
    # (`on_change` / `manual` / a schedule expression) instead of just its
    # raw string. `refresh_mode` is generic (any `sync_schedule`); the three
    # Keboola-only stamps come from one sidecar + extract read, done once for
    # the whole registry rather than once per row.
    kb_sidecar, kb_downloaded_at = _keboola_change_detection_status()

    for t in tables:
        state = sync_state_row_for_registry_row(t, state_by_key)
        status = state.get("status") if state else None
        error = state.get("error") if state else None
        ls = state.get("last_sync") if state else None

        t["last_sync_status"] = status or "pending"
        t["last_sync_error"] = error if (status in ("error", "skipped") and error) else None
        t["last_sync"] = ls.isoformat() if hasattr(ls, "isoformat") else ls
        t["last_sync_display"] = str(ls)[:16] if ls else None  # "YYYY-MM-DD HH:MM"
        t["rows"] = state.get("rows") if state else None
        t["file_size_bytes"] = state.get("file_size_bytes") if state else None

        t["display_name"] = display_name_for_registry_row(t)
        t["refresh_mode"] = refresh_mode_for_row(t)
        # The cadence the sweep actually applies — differs from the stored
        # string only for a materialized row with none (the hourly default).
        t["effective_sync_schedule"] = effective_sync_schedule(t)
        t.update(keboola_freshness_fields(t, state, kb_sidecar, kb_downloaded_at))

    packaged: set = set()
    # `packaged_read_ok` tells a reader whether the stamps below are real. On a
    # failed membership read every row is stamped False -- which, read naively,
    # claims every table is orphaned -- so a composed consumer (the
    # `admin_access_picture` MCP tool) needs the flag to fall back rather than
    # fabricate a gap list. The per-row fallback itself is unchanged.
    packaged_read_ok = True
    try:
        from src.repositories import data_packages_repo

        for ids in data_packages_repo().list_member_ids_bulk().values():
            packaged.update(ids)
    except Exception:
        packaged_read_ok = False
        logger.exception("Failed to read data-package membership for registry")
    for t in tables:
        t["packaged"] = t.get("id") in packaged

    from src.source_access.modes import effective_modes_for

    effective_modes, enforcement_errors = effective_modes_for(tables)
    inherited_modes, _ = effective_modes_for(tables, as_if_inherit=True)
    shared_with = _enforcement_shared_with(tables)
    for t in tables:
        t.setdefault("enforcement_mode", None)
        t["inherited_enforcement_mode"] = inherited_modes.get(str(t.get("id")))
        t["effective_enforcement_mode"] = effective_modes.get(str(t.get("id")))
        if str(t.get("id")) in enforcement_errors:
            t["enforcement_error"] = enforcement_errors[str(t.get("id"))]
        if (t.get("source_type") or "") == "bigquery":
            t["enforcement_shared_with"] = shared_with.get(str(t.get("id")), [])

    # #2147: `policy_mapping_status` — read-only, sync_state-derived
    # observability for a policied row's `policy_mapping` dependencies (see
    # docstring above). Absent entirely on an unpolicied row rather than an
    # empty list, matching this endpoint's own field-presence convention
    # elsewhere (e.g. `row_scope` on the query surfaces).
    if any(t.get("access_policy_sql") for t in tables):
        from src.access_policy import policy_mapping_statuses

        for t in tables:
            if not t.get("access_policy_sql"):
                continue
            try:
                statuses = policy_mapping_statuses(
                    t["access_policy_sql"], table_id=t.get("id"), table_name=t.get("name")
                )
            except Exception:
                logger.exception("Failed to compute policy_mapping_status for %s", t.get("id"))
                continue
            for s in statuses:
                ls = s.get("last_sync")
                s["last_sync"] = ls.isoformat() if hasattr(ls, "isoformat") else ls
            t["policy_mapping_status"] = statuses

    return {"tables": tables, "count": len(tables), "packaged_read_ok": packaged_read_ok}


# Wall-clock budget for the synchronous BQ materialization that runs after
# a successful BQ register. If the rebuild + view creation exceeds this,
# we hand the rest off to BackgroundTasks and return 202. 5s matches the
# UX contract in #108 ("Queryable as <view> within seconds") — long enough
# to cover a healthy GCE round-trip, short enough that a hung GCE call
# doesn't park the request handler.
_BQ_SYNC_REGISTER_TIMEOUT_S: float = 5.0


def _materialize_bigquery_extract() -> dict[str, Any]:
    """Re-build the BigQuery extract.duckdb + master views.

    Wrapper used by both the synchronous (in-band) and async (BackgroundTask)
    code paths after a BQ register/update/delete. Imports kept inside the
    function so non-BQ instances don't pay the import cost on app start.

    Opens a FRESH system DB connection rather than reusing the request-scoped
    one. The request handler closes its connection in a `finally` after the
    response, but BackgroundTask + the timeout-fallback daemon thread can
    both outlive that close — they would then operate on a closed handle (or
    one being torn down concurrently). A fresh handle is cheap (DuckDB is an
    embedded engine) and isolates the worker's lifetime from the request's.

    Returns the rebuild result dict (``{"errors": [...], "tables_registered":
    N, ...}``) so the synchronous caller can propagate failures to the
    operator. Background-task callers ignore the return value, but the loud
    log inside ``_run_bigquery_materialize_with_timeout`` covers that path.
    """
    from connectors.bigquery import extractor as _bq_extractor
    from src.db import get_system_db
    from src.orchestrator import SyncOrchestrator
    from src.repositories import use_pg

    # rebuild_from_registry reads the table registry through the repository
    # factory when use_pg() (ignoring ``conn``); on Postgres pass None so the
    # system DuckDB is never opened (forbidden invariant). The analytics
    # extract.duckdb it writes is a separate DuckDB file on both backends.
    fresh_conn = None if use_pg() else get_system_db()
    try:
        result = _bq_extractor.rebuild_from_registry(conn=fresh_conn)
        SyncOrchestrator().rebuild()
        return result or {}
    finally:
        if fresh_conn is not None:
            try:
                fresh_conn.close()
            except Exception:
                pass


class _SingleFlightRebuild:
    """At most one in-process BigQuery rebuild at a time, plus at most one queued.

    The rebuild is registry-wide, so N requests that each want "the extract to
    reflect the registry as of now" are all satisfied by ONE rebuild that
    starts after the last of them wrote. Without this, every register/update
    of a BigQuery row added its own BackgroundTask and a burst of ten edits
    ran ten back-to-back full rebuilds (``rebuild_from_registry`` +
    ``SyncOrchestrator.rebuild``, minutes each on a large registry), holding
    memory the whole time. The role-split job path already coalesces through
    the ``analytics-rebuild`` idempotency key; this is the same guarantee for
    the in-process path.

    A caller that finds a rebuild running does not run one; it marks the
    runner ``pending`` and returns. The runner, when its pass finishes, runs
    exactly one more pass if anything was marked while it ran — that pass
    reads the registry after every write that asked for it — and releases the
    slot otherwise. Scope is one process: with ``UVICORN_WORKERS > 1`` each
    worker keeps its own slot, and nothing here serializes their extract-file
    swaps — ``_INIT_EXTRACT_LOCK`` in the extractor is a process-local RLock
    too. That cross-process gap predates this class; it only narrows it, by
    running fewer rebuilds per process.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = False
        self._pending = False

    def try_acquire(self) -> bool:
        """Take the runner slot, or record that one more pass is wanted."""
        with self._lock:
            if self._running:
                self._pending = True
                return False
            self._running = True
            return True

    def next_pass(self) -> bool:
        """Called by the slot holder after a pass: ``True`` = run again, ``False`` = slot released."""
        with self._lock:
            if self._pending:
                self._pending = False
                return True
            self._running = False
            return False

    def drain(self, run_pass: Callable[[], Any]) -> None:
        """Run the queued passes (if any) and release the slot. Caller holds the slot."""
        while self.next_pass():
            try:
                run_pass()
            except Exception:  # pragma: no cover — run_pass logs its own failures
                logger.exception("BQ coalesced rebuild pass crashed")

    def abandon(self) -> None:
        """Release the slot without running — for a holder that could not start its pass.

        Also clears ``pending``: the caller hands the work to a fresh
        BackgroundTask, whose pass reads the registry after every write that
        marked it, so those requests are covered there.
        """
        with self._lock:
            self._running = False
            self._pending = False

    def is_idle(self) -> bool:
        with self._lock:
            return not self._running and not self._pending


_BQ_REBUILD = _SingleFlightRebuild()


def _bq_rebuild_pass() -> None:
    """One rebuild pass whose result is only logged (no caller waits on it).

    BackgroundTasks discard return values, but `rebuild_from_registry` can
    surface auth / config / identifier errors via the ``errors`` list. Log
    those at ERROR level so the failure is loud in the operator's logs even
    though the 202 response can't carry the detail (Decision 3 in #108: a
    202 is documented as "accepted, may not be queryable yet" — we don't
    block on it but we shouldn't swallow it either).
    """
    try:
        result = _materialize_bigquery_extract()
    except Exception:
        logger.exception("BQ post-register background materialize crashed")
        return
    _log_background_rebuild_errors(result)


def _log_background_rebuild_errors(result: dict[str, Any] | None) -> None:
    errors = (result or {}).get("errors") or []
    if errors:
        logger.error(
            "BQ post-register background materialize completed with %d error(s): %s",
            len(errors),
            errors,
        )


def _materialize_bigquery_extract_bg() -> None:
    """BackgroundTask entry for a BQ rebuild, coalesced through `_BQ_REBUILD`.

    If a rebuild is already running in this process, this returns at once and
    the running one does a single follow-up pass instead (see
    `_SingleFlightRebuild`).
    """
    if not _BQ_REBUILD.try_acquire():
        logger.info("BQ rebuild already running — coalesced into its follow-up pass")
        return
    try:
        _bq_rebuild_pass()
    finally:
        _BQ_REBUILD.drain(_bq_rebuild_pass)


# Registry columns whose value the BigQuery rebuild turns into something
# observable. `connectors/bigquery/extractor.py` (`_rebuild_from_registry_locked`
# + `init_extract`) selects rows by `source_type`, skips `query_mode=
# 'materialized'` ones, and builds each view from `name` + `bucket` /
# `source_table` or `bq_fqn`; `SyncOrchestrator.rebuild` keys master views and
# `sync_state` on `name` and `query_mode`. `id` is read too (the entity-type
# cache key) but a PUT cannot change it. `description` is copied into the
# extract's `_meta`, but nothing reads that column back for this source — the
# orchestrator reads `table_name, rows, size_bytes, query_mode` and the catalog
# serves descriptions from the registry — so it is deliberately absent.
# `tests/test_bq_rebuild_coalescing.py` fails if the extractor starts reading a
# key this list does not account for.
_BQ_EXTRACT_FIELDS: tuple[str, ...] = ("source_type", "query_mode", "name", "bucket", "source_table", "bq_fqn")


def _bq_extract_affected(before: dict[str, Any] | None, after: dict[str, Any] | None) -> bool:
    """Whether an edit from ``before`` to ``after`` changes the BigQuery extract.

    True only when the row is BigQuery on at least one side of the edit (a row
    moved OFF BigQuery must drop out of the extract too) and a field in
    `_BQ_EXTRACT_FIELDS` actually changed. ``None`` and ``""`` compare equal:
    the extractor treats an empty ``bq_fqn`` exactly like an absent one.
    """
    before = before or {}
    after = after or {}
    if "bigquery" not in (before.get("source_type"), after.get("source_type")):
        return False
    return any((before.get(f) or None) != (after.get(f) or None) for f in _BQ_EXTRACT_FIELDS)


def _schedule_bq_materialize(background: BackgroundTasks) -> bool:
    """Route a fire-and-forget BQ post-register/update rebuild to the right
    executor.

    Worker-role process (single-box ``all``) → FastAPI BackgroundTask, the
    original behavior. Process WITHOUT the worker role (role-split ``api``
    replica) → enqueue the ``analytics-rebuild`` job so the worker plane does
    the write — the api plane must stay analytics-write-free (three-plane
    spec §3.1). Idempotency-keyed so a burst of registers/updates coalesces
    into one queued rebuild (the rebuild is registry-wide anyway).

    Returns ``True`` when the work was enqueued (job path), ``False`` when it
    was scheduled on the BackgroundTask (in-process path).
    """
    from app.roles import Role, role_enabled

    if role_enabled(Role.WORKER):
        background.add_task(_materialize_bigquery_extract_bg)
        return False
    from src.repositories import jobs_repo

    row = jobs_repo().enqueue("analytics-rebuild", payload={}, idempotency_key="analytics-rebuild")
    logger.info(
        "api-role replica: BQ rebuild enqueued as analytics-rebuild job %s (deduped=%s)",
        row.get("id"),
        row.get("deduped"),
    )
    return True


_UNRESOLVED_BIGQUERY_PROJECTS = object()


def resolved_bigquery_projects() -> object:
    try:
        from connectors.bigquery.access import bigquery_projects

        return bigquery_projects()
    except Exception:
        logger.exception("BigQuery projects unresolvable; treating the next save as a project move")
        return _UNRESOLVED_BIGQUERY_PROJECTS


def rebuild_bigquery_extract_if_projects_moved(background: BackgroundTasks, before: object) -> bool:
    from src.db import invalidate_bigquery_attach_url_cache

    invalidate_bigquery_attach_url_cache()
    if before is not _UNRESOLVED_BIGQUERY_PROJECTS and resolved_bigquery_projects() == before:
        return False
    try:
        _schedule_bq_materialize(background)
    except Exception:
        logger.exception("Could not schedule the BigQuery extract rebuild after a project move")
        return False
    return True


class BigQueryStateBefore(NamedTuple):
    projects: object
    protected: frozenset[str] | None


def _protected_bigquery_table_ids() -> frozenset[str] | None:
    from src.source_access.modes import load_snapshot
    from src.source_access.refusals import EnforcementUnresolvable

    try:
        return frozenset(str(r.get("id")) for r in load_snapshot().protected_rows())
    except EnforcementUnresolvable:
        return None


def bigquery_state_now() -> BigQueryStateBefore:
    return BigQueryStateBefore(projects=resolved_bigquery_projects(), protected=_protected_bigquery_table_ids())


def rebuild_bigquery_extract_if_changed(background: BackgroundTasks, before: BigQueryStateBefore) -> bool:
    if rebuild_bigquery_extract_if_projects_moved(background, before.projects):
        return True
    if before.protected is not None and _protected_bigquery_table_ids() == before.protected:
        return False
    try:
        _schedule_bq_materialize(background)
    except Exception:
        logger.exception("Could not schedule the BigQuery rebuild after an enforcement mode change")
        return False
    return True


def _run_bigquery_materialize_with_timeout(
    background: BackgroundTasks,
) -> dict[str, Any]:
    """Try to materialize synchronously within the wall-clock budget.

    Returns a dict with:
      - ``status`` ∈ {"ok", "errors", "timeout", "enqueued"} — caller maps
        to HTTP code
      - ``errors``: list of {table, error} surfaced by ``rebuild_from_registry``
        (only present on ``status="errors"``)

    Mapping by caller (`register_table`):
      - "ok"       → 200 (synchronous success)
      - "errors"   → 500 (rebuild ran but reported errors — propagate so
                     the operator knows the registry row exists but the
                     view wasn't created)
      - "timeout"  → 202 (rebuild still running on its daemon thread, or
                     another in-process rebuild was already running and
                     will run one follow-up pass that covers this write —
                     see `_SingleFlightRebuild`)
      - "enqueued" → 202 (process lacks the worker role — the rebuild rides
                     the ``analytics-rebuild`` job on the worker plane; the
                     api plane is analytics-write-free per three-plane §3.1)

    The synchronous worker runs on a daemon thread (so a hung GCE call
    can't park the request) that opens its OWN system DB connection (see
    `_materialize_bigquery_extract`). Even though FastAPI now invokes the
    sync route in a threadpool — and `done.wait()` no longer blocks the
    event loop — we still off-load to a daemon so the wait is bounded
    even if `rebuild_from_registry` ignores its own timeouts.
    """
    from app.roles import Role, role_enabled

    if not role_enabled(Role.WORKER):
        # Role-split api replica: never run (or thread off) the rebuild in
        # this process — hand it to the worker plane via the job queue.
        _schedule_bq_materialize(background)
        return {"status": "enqueued"}

    if not _BQ_REBUILD.try_acquire():
        # A rebuild is already running in this process. Its registry read may
        # predate the write this request just made, so its result cannot
        # answer for it — but it will run one more pass when it finishes, and
        # that pass sees this write. Same 202 contract as a timeout.
        logger.info("BQ rebuild already running — this request rides its follow-up pass")
        return {"status": "timeout"}

    done = threading.Event()
    state_lock = threading.Lock()
    err_holder: dict[str, Any] = {}
    result_holder: dict[str, Any] = {}
    abandoned = {"value": False}

    def _worker():
        try:
            try:
                result_holder["result"] = _materialize_bigquery_extract()
            except Exception as e:  # pragma: no cover — logged below
                err_holder["error"] = e
            # Release the slot (or claim the queued pass) BEFORE waking the
            # request, so a follow-up request from the same client never finds
            # a slot held only by this thread's epilogue and gets a 202.
            more = _BQ_REBUILD.next_pass()
            with state_lock:
                done.set()
                gave_up = abandoned["value"]
            if gave_up:
                # The request already answered 202 — nobody else will report
                # what this run found, so log it the background way.
                if "error" in err_holder:
                    logger.error("BQ post-register background materialize crashed: %r", err_holder["error"])
                else:
                    _log_background_rebuild_errors(result_holder.get("result"))
            if more:
                _bq_rebuild_pass()
                _BQ_REBUILD.drain(_bq_rebuild_pass)
        finally:
            done.set()

    t = threading.Thread(target=_worker, daemon=True, name="bq-register-rebuild")
    try:
        t.start()
    except RuntimeError:
        # `Thread.start` raises when the process cannot start a thread (thread
        # exhaustion). The slot was claimed above for a runner that will never
        # exist; holding it would make every later rebuild in this process
        # coalesce into nothing until a restart. Release it and fall back to
        # the BackgroundTask path, which re-acquires the slot itself.
        logger.exception("BQ post-register rebuild thread failed to start — falling back to a BackgroundTask")
        _BQ_REBUILD.abandon()
        background.add_task(_materialize_bigquery_extract_bg)
        return {"status": "timeout"}
    done.wait(_BQ_SYNC_REGISTER_TIMEOUT_S)
    with state_lock:
        finished = done.is_set()
        if not finished:
            abandoned["value"] = True

    if finished:
        if "error" in err_holder:
            # Worker finished within the wall-clock budget but raised. This
            # is a HARD ERROR, not a timeout — surface it as such so the
            # operator gets the actual exception in the 500 body instead
            # of a misleading 202 + "still working in the background".
            # Earlier revisions returned ``{"status": "timeout"}`` here,
            # which the register handler then mapped to 202 + a retry
            # BackgroundTask; that hid the real failure for `_BQ_SYNC_
            # REGISTER_TIMEOUT_S` seconds before the BG retry surfaced
            # the same exception in the logs.
            exc = err_holder["error"]
            logger.error(
                "BQ post-register rebuild raised within budget: %r",
                exc,
            )
            return {
                "status": "errors",
                "errors": [{"error": f"{type(exc).__name__}: {exc}"}],
            }
        # Synchronous worker finished cleanly — but check whether
        # `rebuild_from_registry` itself surfaced any errors (auth fail,
        # missing project from the overlay, unsafe identifier slipping the
        # validator, etc.). Without this, those errors got silently logged
        # and the API claimed success.
        result = result_holder.get("result") or {}
        errors = result.get("errors") or []
        if errors:
            logger.error(
                "BQ post-register rebuild reported %d error(s): %s",
                len(errors),
                errors,
            )
            return {"status": "errors", "errors": errors}
        return {"status": "ok"}

    # Timed out — the worker keeps running on its daemon thread and logs its
    # own errors (it sees `abandoned`). No second rebuild is scheduled: the
    # daemon's pass started after this request's registry write, so it already
    # covers it, and a BackgroundTask here used to run a whole second
    # registry-wide rebuild right behind it.
    logger.info(
        "BQ post-register rebuild exceeded %ss budget — continuing in background",
        _BQ_SYNC_REGISTER_TIMEOUT_S,
    )
    return {"status": "timeout"}


class RegisteredTable(BaseModel):
    """The registry row a registration created, and what happens to it next."""

    model_config = ConfigDict(extra="allow")

    id: str
    name: str | None = None
    status: str | None = None
    view_name: str | None = None
    message: str | None = None
    detail: str | None = None
    warnings: list[Any] | None = None


@router.post(
    "/register-table",
    response_model=RegisteredTable,
    responses={
        200: {"description": "BigQuery row registered + materialized synchronously"},
        201: {
            "model": RegisteredTable,
            "description": "Non-BigQuery row registered (no post-insert materialize)",
        },
        202: {
            "model": RegisteredTable,
            "description": "BigQuery row registered; materialize continues in background",
        },
        409: {"description": "Table id or view name already in use"},
        500: {"description": "BigQuery row registered but post-insert rebuild failed"},
    },
)
def register_table(
    request: RegisterTableRequest,
    background: BackgroundTasks,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Register a new table in the system.

    Behavior by source_type:
    - **bigquery**: validates BQ-specific shape (dataset / source_table /
      identifier safety / project_id format), forces query_mode='remote' and
      profile_after_sync=False, then synchronously rebuilds extract.duckdb +
      master views with a wall-clock budget. Returns 200 with the view name
      on success, 202 on budget overrun (rebuild continues in a
      BackgroundTask), or 500 if the synchronous rebuild ran but reported
      an error (e.g. auth failure, missing project, unsafe identifier).
    - other source types: insert-only, no post-register hook. Returns 201.

    Defined as a plain ``def`` (not ``async def``) so FastAPI runs it in a
    threadpool — the synchronous-materialize path waits on
    ``threading.Event.wait()``, which would otherwise block the asyncio
    event loop and stall every other request for up to ``_BQ_SYNC_REGISTER_
    TIMEOUT_S``. ``Depends(...)``, ``BackgroundTasks``, and
    ``JSONResponse`` all work the same in sync handlers; the rest of the
    admin module mixes both styles already.

    The route does NOT carry a default ``status_code`` — each branch returns
    its own JSONResponse with the right code. A blanket ``status_code=201``
    on the decorator would mislead OpenAPI consumers about the BQ branch.

    Always: 409 on view-name collision against the existing registry, audit
    log entry on success.
    """
    from fastapi.responses import JSONResponse

    if not request.name or not request.name.strip():
        raise HTTPException(status_code=422, detail="Table name cannot be empty")
    import re as _re

    repo = table_registry_repo()
    table_id = request.name.strip().lower().replace(" ", "_")

    if not _re.fullmatch(r"[a-z_][a-z0-9_]*", table_id):
        # This check runs for EVERY source type, well before the
        # BigQuery-only fields are looked at (`bq_fqn` is refused outright
        # for a non-BigQuery source further down), so the advice has to hold
        # for every connector. `source_table` is the one source-side field
        # they all share, and `is_safe_quoted_identifier` does accept a
        # leading digit there -- which is what makes "rename the
        # registration, not the source table" true rather than a guess.
        detail = (
            f"Table name produces unsafe identifier '{table_id}'. "
            "It becomes a view name, so it must start with a letter or underscore "
            "and then use only letters, digits and underscores. Rename the "
            "registration, not the source table: `source_table` is validated "
            "separately and does accept a leading digit."
        )
        if request.source_type == "bigquery":
            detail += " The same goes for the table segment of `bq_fqn`."
        raise HTTPException(status_code=422, detail=detail)

    if repo.get(table_id):
        raise HTTPException(status_code=409, detail=f"Table '{table_id}' already registered")

    # View-name collision pre-check — distinct from id collision above.
    # `id` is derived from `name`, but two callers could legally pick
    # different display names that lower-case + slugify to the same view
    # (e.g. "Orders v2" + "orders_v2"); the strict view-name uniqueness
    # check stops that here, before the orchestrator surfaces it as a
    # silent overwrite at next rebuild.
    existing_by_name = next(
        (r for r in repo.list_all() if (r.get("name") or "") == request.name),
        None,
    )
    if existing_by_name is not None:
        raise HTTPException(
            status_code=409,
            detail=f"View name '{request.name}' is already in use by table id '{existing_by_name.get('id')}'",
        )

    # Refuse rows whose source_type isn't actually configured — pre-fix the
    # row landed in the registry but never synced because there was no
    # Keboola URL/token (or BQ project) to ATTACH against. Surfaces the
    # misconfig at registration time so the operator sees the gap before
    # they wonder why `agnes catalog` is missing the table.
    _validate_source_type_configured(request.source_type)

    # v79 — validate connection_id FK (+ source_type coherence) before any
    # source-type-specific payload validator runs below. Must precede those
    # validators: a databricks row with a schema-only bucket AND an unknown
    # connection_id would otherwise 422 out of
    # `_validate_databricks_register_payload` ("no catalog to resolve
    # against") instead of reporting the real, actionable problem as this
    # 400.
    _validate_connection_id_coherence(request.connection_id, request.source_type)
    request.enforcement_mode = _requested_enforcement_mode(request.enforcement_mode, request.source_type)

    # #3077: a Keboola table that does not exist upstream 404s every sync pass.
    source_warnings = _verify_keboola_source_table(request)

    # BQ rows go through the extra validation + post-insert materialization
    # contract from issue #108. Other source types keep the legacy insert-only
    # flow — Keboola materialization happens via the scheduled sync, Jira via
    # webhook, local via a manual extractor run.
    is_bigquery = request.source_type == "bigquery"
    if is_bigquery:
        _validate_bigquery_register_payload(request)
    if request.source_type == "databricks":
        # Materialized-only (model validator enforced); server-generate the
        # full-table SQL when the admin supplied bucket+source_table only.
        _validate_databricks_register_payload(request)
    if request.source_type == "snowflake":
        # Materialized or remote; server-generate the full-table SQL when the
        # admin supplied bucket (schema) + source_table and omitted custom SQL.
        _validate_snowflake_register_payload(request)

    # Phase C: profile_after_sync is no longer passed — the field is
    # deprecated and inert at the runtime layer. The DB column keeps its
    # schema default; the registry response no longer reflects request
    # values for this flag.
    # v51 — validate bq_fqn upfront. The extractor would catch a malformed
    # value at next rebuild and skip the row, but failing at register time
    # gives the admin a clean 422 with the specific complaint instead of
    # a silent "table registered but never materialized" state.
    if request.bq_fqn is not None and request.source_type != "bigquery":
        raise HTTPException(
            status_code=422,
            detail="bq_fqn only applies to source_type='bigquery'",
        )
    if request.bq_fqn is not None:
        from connectors.bigquery.extractor import parse_bq_fqn

        try:
            parse_bq_fqn(request.bq_fqn)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))

    # §3.2 (table access policies design doc) — the physical-source twin.
    # Must run against the fully-normalized request (after the BQ coercion
    # above forced query_mode='remote' for a non-materialized BQ row, or
    # left 'materialized' alone) and BEFORE repo.register() persists
    # anything — a row this check rejects must never reach the registry,
    # let alone the BQ branch below that can materialize it. Shared with
    # update_table via _check_access_policy_physical_source_conflict.
    _check_access_policy_physical_source_conflict(
        source_type=request.source_type,
        connection_id=request.connection_id,
        bucket=request.bucket,
        source_table=request.source_table,
        bq_fqn=request.bq_fqn,
        source_query=request.source_query,
        query_mode=request.query_mode,
        server_only=bool(request.server_only),
        has_access_policy=False,
        exclude_id=None,
    )

    # #1979 (PR #2023 review, finding 3; hardened per finding A of the
    # follow-up review) — defense in depth, purge-BEFORE-insert, symmetric
    # with `unregister_table`. Table ids are derived from names (see
    # `table_id` above), so a table unregistered and then re-registered
    # under the same name reuses the same id. This row is confirmed
    # brand-new here (the 409 check above proved no registry row existed
    # for `table_id`) regardless of how it got here — so any revision still
    # sitting under this id is, by construction, an orphan from before this
    # registration and must not be offered as this table's restorable
    # history. Purging before the registry insert (rather than after) means
    # a genuine purge failure aborts the registration cleanly instead of
    # committing a row whose "history" can resurrect a previous table's
    # policy bodies. `RequiresPostgresBackend` is the one exception
    # swallowed (the frozen DuckDB backend has no store to purge at all);
    # everything else is a structured 500, matching unregister_table.
    #
    # R17-1 (review follow-up) — purge and insert together under the
    # per-table registry write lock, so a save, a delete and a
    # re-registration of ONE table id are mutually exclusive: an in-flight
    # policy save holding the lock can no longer land a revision between
    # this purge and the row it is clearing the way for.
    with _registry_write_lock(table_id, bigquery=is_bigquery):
        if repo.get(table_id):
            raise HTTPException(status_code=409, detail=f"Table '{table_id}' already registered")
        if is_bigquery:
            from src.source_access.modes import gate_table_change

            gate_table_change(None, _registered_bigquery_row(request))
        try:
            _orphaned = access_policy_revisions_repo().delete_for_table(table_id)
            if _orphaned:
                logger.warning(
                    "register_table: purged %d orphaned access-policy revision(s) for reused table id %s",
                    _orphaned,
                    table_id,
                )
        except RequiresPostgresBackend:
            pass
        except Exception as e:
            logger.error(
                "Could not purge pre-existing access-policy revisions for newly "
                "registered table %s before inserting the registry row -- "
                "aborting the registration rather than risk offering a previous "
                "table's history as this one's: %s",
                table_id,
                e,
            )
            raise HTTPException(
                status_code=500,
                detail={"reason": "access_policy_revision_purge_failed", "table": table_id},
            )

        repo.register(
            id=table_id,
            name=request.name,
            folder=request.folder,
            sync_strategy=request.sync_strategy,
            primary_key=request.primary_key,
            description=request.description,
            registered_by=user.get("email"),
            source_type=request.source_type,
            bucket=request.bucket,
            source_table=request.source_table,
            source_query=request.source_query,
            query_mode=request.query_mode,
            sync_schedule=request.sync_schedule,
            # v26 sync-strategy support fields. None for non-Keboola or
            # full_refresh tables; persisted as NULL.
            incremental_window_days=request.incremental_window_days,
            max_history_days=request.max_history_days,
            incremental_column=request.incremental_column,
            where_filters=request.where_filters,
            partition_by=request.partition_by,
            partition_granularity=request.partition_granularity,
            initial_load_chunk_days=request.initial_load_chunk_days,
            bq_fqn=request.bq_fqn,
            server_only=request.server_only,
            connection_id=request.connection_id,
            **({"enforcement_mode": request.enforcement_mode} if request.enforcement_mode is not None else {}),
        )

    # Audit entry — masked params; description kept raw (it's documentation).
    audit_repo().log(
        user_id=user.get("id"),
        action="register_table",
        resource=table_id,
        params=_sanitize_for_audit(request.model_dump()),
    )

    from app.api.v2_catalog import invalidate_for_table

    invalidate_for_table(table_id)

    if not is_bigquery:
        message = None
        # TCRD-277 item 2: on a fresh instance (an unset `data_source.type`
        # defaults to 'local'/'csv'), `_validate_source_type_configured`
        # above lets a registration through via its bootstrap-permissive
        # branch even when NOTHING backs the source_type — no
        # `source_connections` row, no credential, nothing. The row still
        # answered a bare `{"status": "registered"}`, indistinguishable from
        # one pointed at a real, working connection — the same "claiming
        # work it did not do" defect the Databricks warehouse probe (item 1)
        # exists to close, one layer up. `_source_type_has_real_
        # configuration` is the SAME predicate the validator above uses to
        # decide whether to raise — reused rather than re-derived, so this
        # can't drift from what "configured" means there (in particular: a
        # legacy `data_source.<type>` yaml block, or a match with the
        # instance's primary type, both count as configured and must NOT
        # read as unverified — only the bootstrap-permissive gap does).
        status_label = (
            "registered" if _source_type_has_real_configuration(request.source_type) else "registered_unverified"
        )
        if request.source_type == "keboola" and request.query_mode == "remote":
            # Unlike Databricks/Snowflake, a Keboola remote row's `kbc*` view
            # is its ONLY query path — so this rebuild is what makes the row
            # queryable at all, not merely an optional local join target.
            # Best-effort: the row stays registered even if the rebuild
            # fails (message-only, no 500) — the next scheduled sweep (which
            # now also reaches `remote` rows, #2624) retries it.
            message = _rebuild_keboola_remote_extract()
        if request.source_type == "databricks" and request.query_mode == "remote":
            # A remote Databricks row is queryable the moment it is registered
            # — `agnes query --remote` reads the registry directly and ships
            # the statement to the warehouse. The extract rebuild below is only
            # for the optional Unity Catalog ATTACH (which gives DuckDB a local
            # view so the row can be joined against local data); it no-ops on
            # every instance that has not opted in.
            message = _rebuild_databricks_remote_extract()
        if request.source_type == "snowflake" and request.query_mode == "remote":
            # Snowflake remote rows need a local extract.duckdb with the
            # _remote_attach row and per-table views so the orchestrator can
            # ATTACH the sf catalog and create master views.
            ok, message, failed_tables, _rebuilt = _rebuild_snowflake_remote_extract()
            if not ok:
                # The row stays registered on purpose — the usual cause is a
                # mistyped schema/table, and editing the existing row beats
                # re-entering everything. But a bare row would then read
                # `pending` ("never synced") in /admin/sync and
                # `GET /api/admin/registry` forever: nothing retries a remote
                # rebuild except a re-save, so the operator has no way to tell
                # "this name does not exist upstream" from "waiting for the
                # first tick". Record the failure against the row so both
                # surfaces say so.
                # …but ONLY when this row is the one that failed. The rebuild
                # walks every registered remote row, so a single pre-existing
                # broken row (a schema dropped upstream, say) otherwise stamps
                # its error onto every healthy table registered afterwards —
                # the operator reads "error" plus somebody else's table name on
                # a row that is in fact fine, until the next orchestrator sweep
                # re-derives state from _meta. An empty `failed_tables` means a
                # hard exception with no per-table attribution, where the
                # rebuild did fail for this row too.
                if not failed_tables or request.name in failed_tables:
                    try:
                        # #2606: through the resolver, so this row carries the
                        # same key AND provenance the next successful rebuild
                        # will write — a first-ever failure creates the row.
                        from src.sync_state_key import resolve_sync_state_key_and_kind

                        _key, _kind = resolve_sync_state_key_and_kind(
                            request.name, table_registry_repo().get_by_name(request.name)
                        )
                        sync_state_repo().set_error(_key, message, key_kind=_kind)
                    except Exception as exc:
                        logger.warning(
                            "could not record rebuild failure for %s in sync_state (%s); the 500 "
                            "response still carries the reason",
                            table_id,
                            exc,
                        )
                return JSONResponse(
                    status_code=500,
                    content={
                        "id": table_id,
                        "name": request.name,
                        "status": "rebuild_failed",
                        "view_name": table_id,
                        # `detail` is the key every client renders (FastAPI's own
                        # error shape, and what the admin UI reads); `message` is
                        # kept for existing consumers. Same content — pre-fix only
                        # `message` was set, so the UI fell through to a bare
                        # "✗ failed" and threw the real reason away.
                        "detail": message,
                        "message": message,
                    },
                )
        # Keboola / Jira / local rows are insert-only here. 201 Created — the
        # decorator no longer carries a default status, so each branch is
        # explicit about its code (BQ branch overrides via JSONResponse).
        content = {"id": table_id, "name": request.name, "status": status_label}
        if message:
            content["message"] = message
        if source_warnings:
            content["warnings"] = source_warnings
        return JSONResponse(status_code=201, content=content)

    bq_mode_fields = _enforcement_mode_fields(table_registry_repo().get(table_id))
    if request.query_mode == "materialized":
        # Materialized BQ rows are picked up by the trigger pass on the next
        # scheduled tick (or via POST /api/sync/trigger). No synchronous
        # rebuild — the COPY can scan multi-GB and would block the request.
        return JSONResponse(
            status_code=201,
            content={
                "id": table_id,
                "name": request.name,
                "status": "registered",
                "view_name": table_id,
                **bq_mode_fields,
                "message": (
                    "Materialized — parquet will be written on the next sync "
                    "tick. Trigger now via POST /api/sync/trigger."
                ),
            },
        )

    if request.defer_rebuild:
        # Bulk-onboarding path: the registry row is created but the
        # (O(registry)) extract + master-view rebuild is skipped. The caller
        # registers a batch this way and then triggers a single rebuild via
        # POST /api/admin/registry/rebuild — turning N per-insert rebuilds into
        # one. The table is NOT queryable until that rebuild runs.
        return JSONResponse(
            status_code=202,
            content={
                "id": table_id,
                "name": request.name,
                "status": "registered",
                "view_name": table_id,
                **bq_mode_fields,
                "message": ("Registered; rebuild deferred. Trigger once via POST /api/admin/registry/rebuild."),
            },
        )

    # BQ post-register: rebuild extract + master views, with timeout fallback.
    # Decision 1: 200 on synchronous success, 202 on timeout, 500 if the
    # synchronous rebuild surfaced errors. Distinct from the 201 Keboola
    # path above, so the BQ branch builds its own response.
    outcome = _run_bigquery_materialize_with_timeout(background)
    status = outcome.get("status")
    if status == "ok":
        return JSONResponse(
            status_code=200,
            content={
                "id": table_id,
                "name": request.name,
                "status": "ok",
                "view_name": table_id,
                **bq_mode_fields,
            },
        )
    if status == "errors":
        # Registry insert succeeded but the post-insert rebuild reported
        # errors — the row is in the registry but the master view was NOT
        # created. Surface the failure verbatim so the operator can fix
        # the underlying config (typically a missing
        # `data_source.bigquery.project` in the overlay or auth that lacks
        # bigquery.metadata.get on the dataset). The row stays in the
        # registry; after fixing the config, `POST /api/admin/registry/rebuild`
        # (or the next register, an update that changes an extract field —
        # `_BQ_EXTRACT_FIELDS` — or a scheduler tick) picks up the existing
        # row and creates the view. A metadata-only re-save does not.
        return JSONResponse(
            status_code=500,
            content={
                "id": table_id,
                "name": request.name,
                "status": "rebuild_failed",
                "view_name": table_id,
                **bq_mode_fields,
                "errors": outcome.get("errors") or [],
                "message": (
                    "Registry row created but post-insert rebuild failed; "
                    "view is not queryable. See `errors` for details."
                ),
            },
        )
    # Default: "timeout" (rebuild continues on a BackgroundTask) or
    # "enqueued" (api-role replica — rebuild rides the analytics-rebuild
    # job on the worker plane). Both are the same 202 contract: the row is
    # registered, the view materializes asynchronously.
    return JSONResponse(
        status_code=202,
        content={
            "id": table_id,
            "name": request.name,
            "status": "accepted",
            "view_name": table_id,
            **bq_mode_fields,
            "message": "Registration accepted; materializing in background",
        },
    )


@router.post(
    "/registry/rebuild",
    responses={
        200: {"description": "Extract + master views rebuilt synchronously"},
        202: {"description": "Rebuild exceeded the wall-clock budget; continues in background"},
        500: {"description": "Rebuild surfaced errors; master views may be incomplete"},
    },
)
def rebuild_registry(
    background: BackgroundTasks,
    user: dict = Depends(require_admin),
):
    """Rebuild the BigQuery extract + master views once, across the whole registry.

    Companion to ``register-table``'s ``defer_rebuild``: a bulk-onboarding flow
    registers many tables with ``defer_rebuild=true`` (each skipping the
    O(registry) per-insert rebuild) and then calls this endpoint ONCE to
    materialize them all in a single rebuild — turning N registry-wide rebuilds
    into one. Same timeout/background semantics as a synchronous register: 200
    on synchronous success, 202 if the rebuild exceeds the wall-clock budget and
    continues on a BackgroundTask, 500 if it surfaced errors.
    """
    from fastapi.responses import JSONResponse

    from app.instance_config import get_data_source_type

    # The rebuild only makes sense on a BigQuery instance (it rebuilds the BQ
    # extract). On a non-BQ instance rebuild_from_registry would fail with a
    # "project missing" 500 — pre-check for a clean 422 instead.
    if get_data_source_type() != "bigquery":
        raise HTTPException(
            status_code=422,
            detail="registry rebuild applies only to BigQuery instances",
        )

    outcome = _run_bigquery_materialize_with_timeout(background)
    status = outcome.get("status")
    audit_repo().log(
        user_id=user.get("id"),
        action="rebuild_registry",
        resource="registry",
        params={"status": status},
    )
    if status == "ok":
        # Views are materialized — drop every per-table catalog cache so reads
        # taken during the deferred-register window (which would have cached a
        # no-view schema) don't serve stale results. (The 202 background path
        # mirrors register-table: caches were invalidated per table at register.)
        from app.api.v2_catalog import invalidate_all

        invalidate_all()
        return JSONResponse(status_code=200, content={"status": "ok"})
    if status == "errors":
        return JSONResponse(
            status_code=500,
            content={"status": "rebuild_failed", "errors": outcome.get("errors") or []},
        )
    return JSONResponse(
        status_code=202,
        content={"status": "accepted", "message": "Rebuild continues in background"},
    )


class PrecheckResponse(BaseModel):
    """Response model for /api/admin/register-table/precheck.

    Documented here so OpenAPI consumers know what to expect; the route
    returns a plain dict for backwards compatibility with the rest of the
    admin API which doesn't use response_model.
    """

    ok: bool
    table: dict[str, Any]


@router.post("/register-table/precheck")
def register_table_precheck(
    request: RegisterTableRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Validate a register-table payload + (BQ only) confirm the source table exists.

    No DB write. Used by the UI to surface row count + size + column count
    in the modal before the operator clicks Register, and by the CLI's
    ``--dry-run`` to print what *would* be registered without touching
    state. Identical Pydantic validation to register-table; for BQ rows we
    additionally make a ``bigquery.Client(project).get_table(...)`` call
    and surface the GCP error verbatim.

    Defined as a plain ``def`` (not ``async def``) so FastAPI runs it in a
    threadpool — the BQ branch makes synchronous ``bigquery.Client(...)``
    /``client.get_table(...)`` calls, which would otherwise block the
    asyncio event loop and stall every other request for the duration of
    the GCE round-trip. Mirrors the same conversion done for
    ``register_table`` (see comment on that route). ``Depends(...)`` works
    identically in sync handlers.
    """
    if not request.name or not request.name.strip():
        raise HTTPException(status_code=422, detail="Table name cannot be empty")

    # Same connection_id FK + source_type coherence the real register route
    # runs, and for the same reason it runs there before the per-source-type
    # validators. The CLI's `--dry-run` reports this response as whether
    # registration can proceed, so leaving the check out of the early
    # validation-only returns below made the dry run say OK for a payload
    # the real POST then 400s on — `register-table --source-type databricks
    # --connection-id conn-kbc --dry-run` passed, and the same payload
    # without `--dry-run` failed.
    _validate_connection_id_coherence(request.connection_id, request.source_type)
    request.enforcement_mode = _requested_enforcement_mode(request.enforcement_mode, request.source_type)

    if request.source_type == "snowflake":
        # Snowflake precheck is validation-only (no round-trip to the
        # warehouse in M1), but we still run the shape validator so the UI
        # surfaces the same errors as the real register call.
        _validate_snowflake_register_payload(request)
        return {
            "ok": True,
            "table": {
                "name": request.name,
                "source_type": "snowflake",
                "query_mode": request.query_mode,
                "bucket": request.bucket,
                "source_table": request.source_table,
                "source_query": request.source_query,
                "rows": None,
                "size_bytes": None,
                "columns": [],
                "note": "snowflake precheck is validation-only",
            },
        }

    if request.source_type != "bigquery":
        # M1 only adds BQ-specific precheck. Other source types get a
        # validation-only response so the CLI / UI can rely on the same
        # endpoint shape across types. Keboola additionally confirms the
        # Storage table exists (#3077) — the dry run must agree with the
        # real POST.
        precheck_warnings = _verify_keboola_source_table(request)
        return {
            "ok": True,
            **({"warnings": precheck_warnings} if precheck_warnings else {}),
            "table": {
                "name": request.name,
                "source_type": request.source_type,
                "bucket": request.bucket,
                "source_table": request.source_table,
                "rows": None,
                "size_bytes": None,
                "columns": [],
                "note": "precheck for non-bigquery sources is validation-only in M1",
            },
        }

    # BQ-specific shape validation (forces query_mode/profile_after_sync,
    # checks identifier safety, validates project_id from instance.yaml).
    _validate_bigquery_register_payload(request)
    if request.enforcement_mode == "passthrough":
        from src.source_access.modes import gate_table_change

        gate_table_change(None, _registered_bigquery_row(request))

    # Materialized BQ rows have no `dataset.source_table` to round-trip —
    # the SQL body is the contract. Skip the BQ-jobs-API call and return a
    # validation-only precheck so the CLI's `--dry-run --query-mode
    # materialized` path doesn't crash on an empty fully-qualified name.
    if request.query_mode == "materialized":
        return {
            "ok": True,
            "table": {
                "name": request.name,
                "source_type": "bigquery",
                "query_mode": "materialized",
                "source_query": request.source_query,
                "rows": None,
                "size_bytes": None,
                "columns": [],
                "note": (
                    "materialized precheck is validation-only — the SQL is "
                    "evaluated for cost on each scheduled materialize tick"
                ),
            },
        }

    # Round-trip the BQ jobs API to confirm the table exists and the SA can
    # see it. Imports kept local to avoid pulling google-cloud-bigquery into
    # the import chain on non-BQ instances.
    try:
        from google.api_core import exceptions as google_exc
        from google.cloud import bigquery
    except ImportError as e:
        raise HTTPException(
            status_code=500,
            detail=(f"google-cloud-bigquery not installed; install the bigquery extras to use BQ precheck ({e})"),
        ) from e

    from connectors.bigquery.access import bigquery_data_project

    project_id = bigquery_data_project()
    dataset = (request.bucket or "").strip()
    source_table = (request.source_table or "").strip()
    fq = f"{project_id}.{dataset}.{source_table}"

    try:
        client = bigquery.Client(project=project_id)
        bq_table = client.get_table(fq)
    except google_exc.NotFound as e:
        raise HTTPException(status_code=404, detail=f"BigQuery table not found: {fq} ({e})") from e
    except google_exc.Forbidden as e:
        raise HTTPException(
            status_code=403,
            detail=(
                f"BigQuery access denied for {fq}: {e}. Service account needs bigquery.metadata.get on the dataset."
            ),
        ) from e
    except Exception as e:
        # Auth errors, transient 5xx, malformed table refs — surface as 400
        # so the operator gets the GCP error verbatim and can fix their
        # config without us guessing the right HTTP code.
        raise HTTPException(status_code=400, detail=f"BigQuery precheck failed for {fq}: {e}") from e

    columns = [{"name": f.name, "type": f.field_type} for f in (bq_table.schema or [])]
    return {
        "ok": True,
        "table": {
            "name": request.name,
            "source_type": "bigquery",
            "bucket": dataset,
            "source_table": source_table,
            "project_id": project_id,
            "rows": int(bq_table.num_rows or 0),
            "size_bytes": int(bq_table.num_bytes or 0),
            "columns": columns,
            "column_count": len(columns),
        },
    }


# Which query engine a registry ``source_type`` speaks — the namespace every
# canonical physical identifier below is scoped by, so two engines that
# coincidentally reuse a schema/bucket label never collide.
_TWIN_ENGINE_BY_SOURCE_TYPE = {
    "bigquery": "bq",
    "databricks": "dbx",
    "keboola": "kbc",
    "snowflake": "sf",
}

# The sqlglot dialect a materialized row's ``source_query`` is written in, per
# engine. Keboola is deliberately absent: its ``source_query`` is a JSON filter
# spec layered on bucket/source_table, not SQL, and the row's own
# bucket/source_table already give the identifier.
_TWIN_SQL_DIALECT_BY_ENGINE = {
    "bq": "bigquery",
    "dbx": "databricks",
    "sf": "snowflake",
}

# The DuckDB alias the Snowflake extractor ATTACHes the account under, which is
# what a generated Snowflake ``source_query`` names instead of the database.
_SF_ATTACH_ALIAS = "sf"


@lru_cache(maxsize=512)
def _parse_sql_table_refs(sql: str, dialect: str) -> tuple | None:
    """Every PHYSICAL table ``sql`` reads, as ``(catalog, db, name)`` triples
    lowercased — or ``None`` when ``sql`` does not parse as ``dialect``.

    Parsing, never substring matching: the whole point of this signal is that
    an alias, a comment, a column list, a backtick or a project qualifier must
    not change the answer. CTE names are dropped (``WITH s AS (…) SELECT * FROM
    s`` reads whatever the CTE body reads, not a table called ``s``), and so is
    any reference the dialect resolves to something other than ``exp.Table``.

    ``None`` (unparseable) is a distinct, load-bearing answer, not an error to
    swallow — see the ``phys_unknown`` signal in
    ``_policy_physical_source_signal_provenance``.

    Cached because the twin scan re-derives signals for every registry row on
    every registry write, and the same handful of statements repeat.
    """
    import sqlglot
    from sqlglot import exp

    try:
        statements = sqlglot.parse(sql, read=dialect)
    except Exception:
        return None
    refs: list = []
    for statement in statements:
        if statement is None:
            continue
        cte_names = {(cte.alias_or_name or "").lower() for cte in statement.find_all(exp.CTE)}
        for table in statement.find_all(exp.Table):
            name = (table.name or "").strip().lower()
            if not name:
                continue
            db = (table.text("db") or "").strip().lower()
            catalog = (table.text("catalog") or "").strip().lower()
            if not db and not catalog and name in cte_names:
                continue
            refs.append((catalog, db, name))
    return tuple(dict.fromkeys(refs))


def _canonical_physical_identifiers(row: dict[str, Any]) -> tuple:
    """``({identifier: provenance}, unknown_signal_or_None)`` for ``row``.

    An identifier is ``(engine, connection_id, namespace, container, table)``,
    all lowercased — the CANONICAL name of a physical table, derived from
    whichever representation the row happens to use:

    * BigQuery — ``bq_fqn`` gives ``(project, dataset, table)`` directly;
      ``bucket``+``source_table`` gives ``(<configured project>, bucket,
      source_table)``. That is what makes the two representations of ONE table
      intersect (they were disjoint signals before). When the project cannot be
      resolved at all (no ``data_source.bigquery.project``) the namespace stays
      blank, which matches ANY project for this check — a deliberately weaker,
      fail-closed match.
    * Databricks — ``split_bucket`` resolves ``bucket`` to ``(catalog,
      schema)`` exactly as the extractor does, so ``sales`` (schema in the
      configured default catalog) and ``main.sales`` are one identifier.
    * Snowflake — ``split_bucket`` against the configured database.
    * Keboola — ``("", bucket, source_table)``; the connection is the only
      namespace Keboola has, and it is already the identifier's own component.

    For a ``query_mode='materialized'`` row the SAME identifiers are ALSO
    derived from every table its ``source_query`` reads, parsed in the engine's
    dialect. That is the difference between "these two rows spell the same
    pointer" and "this row's SQL reads that row's table" — the second is how a
    materialization writes a policied table's unfiltered rows to a parquet
    ``agnes pull`` distributes.

    The second element is the ``("phys_unknown", engine, connection_id)``
    signal, emitted when a materialized ``source_query`` did not parse AND the
    row carries no policy of its own. Unknown means "could read anything", so
    it collides with every identifier of the same engine — fail closed. It is
    emitted only for the UNPOLICIED side on purpose: a policied row's own reads
    go through its policy, and emitting it there would turn one unparseable
    policied row into a blanket refusal of every later registration on that
    engine.
    """
    from app.instance_config import get_value

    source_type = (row.get("source_type") or "").strip().lower()
    engine = _TWIN_ENGINE_BY_SOURCE_TYPE.get(source_type)
    if not engine:
        return {}, None
    connection_id = (row.get("connection_id") or "").strip().lower()
    identifiers: dict[tuple, str] = {}

    def _add(namespace: str, container: str, table: str, provenance: str) -> None:
        table_l = (table or "").strip().lower()
        if not table_l:
            return
        identifiers.setdefault(
            (
                engine,
                connection_id,
                (namespace or "").strip().lower(),
                (container or "").strip().lower(),
                table_l,
            ),
            provenance,
        )

    bucket = (row.get("bucket") or "").strip()
    source_table = (row.get("source_table") or "").strip()
    default_namespace = ""

    if engine == "bq":
        from src.source_access.modes import default_data_project
        from src.source_access.refusals import EnforcementUnresolvable

        try:
            default_namespace = default_data_project() or ""
        except EnforcementUnresolvable:
            default_namespace = ""
        bq_fqn = (row.get("bq_fqn") or "").strip()
        if bq_fqn:
            parts = bq_fqn.split(".")
            if len(parts) == 3 and all(part.strip() for part in parts):
                _add(parts[0], parts[1], parts[2], "bq_fqn")
        if bucket and source_table:
            _add(default_namespace, bucket, source_table, "bucket/source_table")
    elif engine == "dbx":
        from connectors.databricks.extractor import split_bucket as _dbx_split_bucket

        default_namespace = (get_value("data_source", "databricks", "catalog", default="") or "").strip()
        if bucket and source_table:
            catalog, schema = _dbx_split_bucket(bucket, default_namespace)
            _add(catalog, schema, source_table, "bucket/source_table")
    elif engine == "sf":
        from connectors.snowflake.extractor import split_bucket as _sf_split_bucket

        default_namespace = (get_value("data_source", "snowflake", "database", default="") or "").strip()
        if bucket and source_table:
            try:
                database, schema = _sf_split_bucket(bucket, default_namespace)
            except ValueError:
                # An unsafe/unresolvable bucket never reaches the registry
                # through the validator; if one is already there, fall back to
                # the raw bucket as the container with a blank (wildcard)
                # database rather than dropping the row's identifier entirely.
                database, schema = "", bucket
            _add(database, schema, source_table, "bucket/source_table")
    else:  # kbc
        if bucket and source_table:
            _add("", bucket, source_table, "bucket/source_table")

    unknown = None
    dialect = _TWIN_SQL_DIALECT_BY_ENGINE.get(engine)
    source_query = (row.get("source_query") or "").strip()
    is_materialized = (str(row.get("query_mode") or "").strip().lower()) == "materialized"
    if dialect and source_query and is_materialized:
        # Parsed RAW, never whitespace-collapsed: a leading `-- comment` line
        # swallows the whole statement once its newline is gone, which is the
        # opposite of what this signal is for.
        refs = _parse_sql_table_refs(source_query, dialect)
        if refs is None:
            if not row.get("access_policy_sql"):
                unknown = ("phys_unknown", engine, connection_id)
        else:
            for catalog, db, name in refs:
                namespace = catalog
                if engine == "sf" and (not namespace or namespace == _SF_ATTACH_ALIAS) or not namespace:
                    namespace = default_namespace
                _add(namespace, db, name, "source_query")
    return identifiers, unknown


def _policy_physical_source_signal_provenance(row: dict[str, Any]) -> dict[tuple, str]:
    """``_policy_physical_source_signals`` plus, per signal, the field it came
    from — the one extra fact the rejection message needs to name WHY two rows
    were judged the same physical source ("bq_fqn", "bucket/source_table",
    "source_query", "unparseable source_query")."""
    signals: dict[tuple, str] = {}
    for signal in _policy_physical_source_signals_legacy(row):
        signals[signal] = {
            "bq_fqn": "bq_fqn",
            "bucket_table": "bucket/source_table",
            "source_query": "source_query",
        }.get(signal[0], "registry fields")
    identifiers, unknown = _canonical_physical_identifiers(row)
    for identifier, provenance in identifiers.items():
        signals.setdefault(("phys",) + identifier, provenance)
    if unknown is not None:
        signals[unknown] = "unparseable source_query"
    return signals


def _policy_physical_source_signals(row: dict[str, Any]) -> set:
    """Every physical-source signal ``row`` (a ``table_registry`` record)
    carries — the ways a DIFFERENT registry row could resolve to the exact
    same underlying data (table access policies design doc §3.2, "the
    physical-source twin"). A row may carry more than one signal at once
    (e.g. a BigQuery row with both ``bq_fqn`` and ``bucket``/``source_table``
    set); two rows collide when their signal sets intersect at all — through
    ``_physical_signals_conflict`` below, never a bare ``&``, because the
    ``bucket_table`` and ``phys`` signals have wildcard components that a
    plain set intersection can't express (see there).

    Four signal kinds. The first three are REPRESENTATIONS — the literal
    strings a row spells its pointer with — and are kept because they still
    catch exactly what they always caught. The fourth, ``phys``, is the
    CANONICAL physical identifier the row resolves to
    (``_canonical_physical_identifiers``), which is what makes two rows naming
    one table in two different representations — a ``bq_fqn`` beside a
    ``bucket``+``source_table``, a Databricks ``sales`` beside ``main.sales``,
    a materialized ``SELECT`` beside the table it reads — intersect at all.
    """
    return set(_policy_physical_source_signal_provenance(row))


def _policy_physical_source_signals_legacy(row: dict[str, Any]) -> set:
    """The three representation signals (``bq_fqn``, ``bucket_table``,
    verbatim ``source_query``) this check shipped with. Still emitted: they
    cost nothing and cover shapes the canonical identifier deliberately does
    not model (an unrecognized ``source_type``, two rows with byte-identical
    custom SQL that no dialect parses)."""
    signals: set = set()
    bq_fqn = (row.get("bq_fqn") or "").strip().lower()
    if bq_fqn:
        signals.add(("bq_fqn", bq_fqn))
    bucket = (row.get("bucket") or "").strip()
    source_table = (row.get("source_table") or "").strip()
    if bucket and source_table:
        # Namespaced by source_type + connection_id too: two DIFFERENT
        # source systems (or two Keboola projects behind different
        # connections) can coincidentally reuse the same bucket/table label
        # without pointing at the same physical data.
        signals.add(
            (
                "bucket_table",
                (row.get("source_type") or "").strip().lower(),
                row.get("connection_id") or "",
                bucket.lower(),
                source_table.lower(),
            )
        )
    # Keboola's source_query is a JSON *filter* spec layered atop
    # bucket/source_table (see the materialized-mode coherence check in
    # update_table below), not an independent physical pointer — two
    # unrelated Keboola rows can carry byte-identical filter JSON (starting
    # with both blank/null). Every other source type's source_query IS the
    # physical pointer — the design doc's own §3.2 example is a materialized
    # SELECT against a fully-qualified remote table.
    source_query = (row.get("source_query") or "").strip()
    if source_query and (row.get("source_type") or "") != "keboola":
        signals.add(("source_query", " ".join(source_query.split()).lower()))
    return signals


def _bucket_table_signals_conflict(a: tuple, b: tuple) -> bool:
    """Whether two ``("bucket_table", source_type, connection_id, bucket,
    source_table)`` signals point at the same physical source, for the
    physical-source-twin check ONLY.

    An unpinned ``connection_id`` (``""`` — the default a registration that
    never mentions ``connection_id`` gets) means "any connection of that
    source type" here: a real repro showed a second registry row over the
    same Keboola bucket/table with ``connection_id`` omitted sailing past
    the twin check, because ``(keboola, "", b, t)`` does not literally equal
    ``(keboola, <uuid>, b, t)``. Matching wildcards both ways (either side
    blank) closes that gap regardless of which row -- the policied one or
    the twin -- happens to carry the pin. Two rows that both pin DIFFERENT
    non-empty connection_ids are still genuinely different projects and do
    NOT conflict; this does not change how ``connection_id`` is stored or
    resolved anywhere else, only how this one check reads it.
    """
    _, a_type, a_conn, a_bucket, a_table = a
    _, b_type, b_conn, b_bucket, b_table = b
    if a_type != b_type or a_bucket != b_bucket or a_table != b_table:
        return False
    return a_conn == b_conn or not a_conn or not b_conn


def _wildcard_component_match(a: str, b: str) -> bool:
    """Two components of a canonical identifier match when they are equal or
    either is blank. Blank means "not resolvable from this row" (an
    unconfigured BigQuery project, a Databricks bucket with no default
    catalog, an unpinned connection), and an unresolved component must not be
    what lets a twin through — the same wildcard rule
    ``_bucket_table_signals_conflict`` already applies to ``connection_id``."""
    return a == b or not a or not b


def _phys_signals_conflict(a: tuple, b: tuple) -> bool:
    """Whether two canonical-identifier signals (``phys`` /
    ``phys_unknown``) name the same physical table.

    ``phys`` ↔ ``phys``: same engine and table name, with namespace
    (project / catalog / database), container (dataset / schema / bucket) and
    ``connection_id`` each matched through ``_wildcard_component_match``.

    ``phys_unknown`` ↔ anything of the same engine: an unparseable
    materialized ``source_query`` could read any table on that engine, so it
    collides with all of them. Fail closed — the admin's escapes (clear the
    policy, make the row ``server_only`` with a policy of its own, or spell
    the SQL so it parses) are named in the rejection.
    """
    if a[0] == "phys_unknown" or b[0] == "phys_unknown":
        unknown, other = (a, b) if a[0] == "phys_unknown" else (b, a)
        if other[0] not in ("phys", "phys_unknown"):
            return False
        return unknown[1] == other[1] and _wildcard_component_match(unknown[2], other[2])
    _, a_engine, a_conn, a_ns, a_container, a_table = a
    _, b_engine, b_conn, b_ns, b_container, b_table = b
    if a_engine != b_engine or a_table != b_table:
        return False
    return (
        _wildcard_component_match(a_container, b_container)
        and _wildcard_component_match(a_ns, b_ns)
        and _wildcard_component_match(a_conn, b_conn)
    )


def _physical_signal_match(signals_a, signals_b) -> tuple | None:
    """The first ``(signal_a, signal_b)`` pair from the two sets that resolves
    to the same underlying data, or ``None``. Exact-match for
    ``bq_fqn``/``source_query`` signals; ``bucket_table`` signals go through
    ``_bucket_table_signals_conflict``'s wildcard ``connection_id`` rule;
    ``phys``/``phys_unknown`` through ``_phys_signals_conflict``. Every
    twin-check call site MUST go through this — a bare ``&`` only catches the
    exact-pin and both-unpinned cases, missing the pinned/unpinned mix a live
    instance actually hit, and misses every cross-representation match
    outright.

    Returning the matching PAIR rather than a bool is what lets the rejection
    name the physical table (or the parse failure) that matched, instead of
    telling the admin only that "something" did.
    """
    for sig_a in signals_a:
        for sig_b in signals_b:
            if sig_a == sig_b:
                return (sig_a, sig_b)
            if (
                sig_a[0] == "bucket_table"
                and sig_b[0] == "bucket_table"
                and _bucket_table_signals_conflict(sig_a, sig_b)
            ):
                return (sig_a, sig_b)
            if sig_a[0] in ("phys", "phys_unknown") and sig_b[0] in ("phys", "phys_unknown"):
                if _phys_signals_conflict(sig_a, sig_b):
                    return (sig_a, sig_b)
    return None


def _physical_signals_conflict(signals_a: set, signals_b: set) -> bool:
    """Whether two physical-source signal sets (``_policy_physical_source_
    signals``) resolve to the same underlying data — the boolean face of
    ``_physical_signal_match``."""
    return _physical_signal_match(signals_a, signals_b) is not None


def _format_physical_signal(signal: tuple) -> str:
    """One matched signal, as an admin-readable pointer for the rejection."""
    kind = signal[0]
    if kind == "phys":
        _, engine, _conn, namespace, container, table = signal
        path = ".".join(part for part in (namespace, container, table) if part)
        return f"{engine}:{path}"
    if kind == "phys_unknown":
        return f"a materialized source_query that could not be parsed as {signal[1]} SQL"
    if kind == "bq_fqn":
        return f"bq_fqn {signal[1]}"
    if kind == "bucket_table":
        return f"{signal[1]}:{signal[3]}.{signal[4]}"
    if kind == "source_query":
        return "an identical source_query"
    return str(signal)


def _describe_physical_match(
    match: tuple,
    mine: dict[tuple, str],
    theirs: dict[tuple, str],
    *,
    other_id: Any,
) -> str:
    """Why these two rows were judged the same physical source — the matched
    pointer plus, on each side, the field it came from."""
    sig_mine, sig_theirs = match
    if sig_mine[0] == "phys_unknown" or sig_theirs[0] == "phys_unknown":
        unparsed_is_mine = sig_mine[0] == "phys_unknown"
        which = "this row" if unparsed_is_mine else f"table {other_id!r}"
        engine = sig_mine[1] if unparsed_is_mine else sig_theirs[1]
        return (
            f"matched because {which} carries a materialized source_query that "
            f"could not be parsed as {engine} SQL, so Agnes cannot prove it does "
            "not read the other row's physical source (this check fails closed)"
        )
    return (
        f"matched on physical source {_format_physical_signal(sig_mine)} "
        f"(this row: {mine.get(sig_mine, 'registry fields')}; "
        f"table {other_id!r}: {theirs.get(sig_theirs, 'registry fields')})"
    )


def _is_distributable_registry_row(row: dict[str, Any]) -> bool:
    """Whether ``row`` is the shape ``agnes pull`` downloads —
    ``query_mode in ('local', 'materialized')`` and not ``server_only``.
    The single definition both §3.2 directions below are keyed on, so the
    twin check and the attach check can never drift apart on what
    "distributable" means.
    """
    if (str(row.get("query_mode") or "local")).strip().lower() not in ("local", "materialized"):
        return False
    return not row.get("server_only")


def _find_policied_physical_source_twin(
    my_signals: dict[tuple, str],
    *,
    exclude_id: str | None,
) -> tuple:
    """``(row, note)`` for the first existing registry row that carries
    ``access_policy_sql`` and whose physical-source signals intersect
    ``my_signals`` — i.e. the policied table a row with these signals would be
    a twin of. ``(None, None)`` when there is no such row.

    ``my_signals`` is the signal→provenance mapping from
    ``_policy_physical_source_signal_provenance``; ``note`` is the
    human-readable reason the two were judged the same source, which the
    caller splices into the rejection.
    """
    if not my_signals:
        return None, None
    for other in table_registry_repo().list_all():
        if other.get("id") == exclude_id or not other.get("access_policy_sql"):
            continue
        theirs = _policy_physical_source_signal_provenance(other)
        match = _physical_signal_match(my_signals, theirs)
        if match is not None:
            return other, _describe_physical_match(match, my_signals, theirs, other_id=other.get("id"))
    return None, None


def _find_unpolicied_physical_source_twin(
    my_signals: dict[tuple, str],
    *,
    exclude_id: str | None,
) -> tuple:
    """``(row, note)`` for the first existing registry row that carries NO
    policy and whose physical-source signals intersect ``my_signals`` — the
    row a caller granted it reads the raw data through, no matter what policy
    protects the other name. ``(None, None)`` when there is no such row.

    Supersedes the distributable-only scan this file shipped first. That
    one keyed on ``agnes pull``: a twin that never leaves the server was
    treated as harmless, and two undistributed rows over one source were
    explicitly allowed to coexist. Verified against a live instance, that
    is false — ``/api/query`` resolves the twin's own name server-side and
    returns the unfiltered, unmasked rows to anyone granted it, which is
    the same disclosure the parquet would have made, minus the file. The
    scan is therefore on physical-source overlap plus "has no policy of
    its own", not on distributability. Two POLICIED rows over one source
    stay legal: each read goes through a policy, and which one an admin
    wants where is their call.
    """
    if not my_signals:
        return None, None
    for other in table_registry_repo().list_all():
        if other.get("id") == exclude_id or other.get("access_policy_sql"):
            continue
        theirs = _policy_physical_source_signal_provenance(other)
        match = _physical_signal_match(my_signals, theirs)
        if match is not None:
            return other, _describe_physical_match(match, my_signals, theirs, other_id=other.get("id"))
    return None, None


def _check_access_policy_physical_source_conflict(
    *,
    source_type: str | None,
    connection_id: str | None,
    bucket: str | None,
    source_table: str | None,
    bq_fqn: str | None,
    source_query: str | None,
    query_mode: str | None,
    server_only: bool,
    has_access_policy: bool = False,
    clearing_policy: bool = False,
    exclude_id: str | None = None,
) -> None:
    """§3.2 (table access policies design doc) — the physical-source twin.

    Rejects a table-registry row-in-progress (about to be inserted by
    ``register_table``, or the merged shape ``update_table`` is about to
    persist) when BOTH:

    - it carries no policy of its own (``has_access_policy=False``), AND
    - its physical source (``bq_fqn`` / ``(source_type, connection_id,
      bucket, source_table)`` / non-Keboola ``source_query`` — see
      ``_policy_physical_source_signals``) matches that of ANY existing
      registry row carrying ``access_policy_sql``.

    The first draft of this check also required the row to be
    DISTRIBUTABLE, on the reasoning that a row which never leaves the
    server hands nothing to an analyst. That is wrong, and was wrong in
    production: ``/api/query`` resolves an undistributed row by name
    server-side and returns its raw rows to anyone granted it, so an
    unpolicied ``server_only`` / ``remote`` twin discloses exactly what
    the policy withholds. Distributability now only changes the wording of
    the rejection, never whether it fires.

    Shared between ``register_table`` (a brand-new row, not yet persisted —
    call with ``exclude_id=None``) and ``update_table`` (an existing row
    being edited — call with ``exclude_id=table_id`` so the row doesn't
    collide with its own already-persisted signals). Mirrors how
    ``_validate_bigquery_register_payload`` is already shared between the
    two handlers. The caller MUST run this before persisting the row and
    (for ``register_table``) before any materialization can run — a row
    rejected here must never reach disk.

    The ATTACH direction — a policy going onto a row that already has an
    unpolicied twin — is the mirror check
    ``_check_policied_row_has_no_unpolicied_twin`` below; this one
    structurally cannot cover it (the row being written IS the policied
    one there, so the guard above returns early).

    ``clearing_policy`` changes only the WORDING, never the verdict. Two
    policied rows over one source are legal, and clearing either one's policy
    leaves an unpolicied name over a source the other still policies — the
    disclosure this check exists to refuse, so it must still fire. But the
    default wording ("attach a policy to this row too") is nonsense addressed
    to an admin who is *removing* one, and it names neither escape that
    actually works: repoint this row at a different physical source first (its
    policy travels with it, so the clear then succeeds), or unregister one of
    the pair. Set by ``update_table`` when the pre-write row carried a policy
    and the merged one does not.

    Raises ``HTTPException(422, "access_policy_physical_source_conflict")``.
    """
    if has_access_policy:
        return
    my_signals = _policy_physical_source_signal_provenance(
        {
            "source_type": source_type,
            "connection_id": connection_id,
            "bucket": bucket,
            "source_table": source_table,
            "bq_fqn": bq_fqn,
            "source_query": source_query,
            "query_mode": query_mode,
        }
    )
    other, note = _find_policied_physical_source_twin(my_signals, exclude_id=exclude_id)
    if other is not None:
        if clearing_policy:
            raise HTTPException(
                status_code=422,
                detail=(
                    "access_policy_physical_source_conflict: clearing this "
                    "table's access policy would leave it an unpolicied name "
                    "over the same physical source as table "
                    f"{other.get('id')!r} ({other.get('name')!r}), which still "
                    "carries one -- and an unpolicied name returns the "
                    f"unfiltered rows to anyone granted it ({note}). Point this "
                    "row at a different physical source first (its policy "
                    "travels with it, so the clear then succeeds), or "
                    "unregister one of the two rows"
                ),
            )
        raise HTTPException(
            status_code=422,
            detail=(
                "access_policy_physical_source_conflict: this table's "
                f"physical source matches table {other.get('id')!r} "
                f"({other.get('name')!r}), which has an access policy "
                f"attached ({note}) -- a second, unpolicied name over the same "
                "source returns the unfiltered rows to anyone granted it, "
                "so attach a policy to this row too, point it at a "
                "different physical source, unregister one of the two rows, "
                "or read the policied table by its own name. If this is "
                "genuinely a different source connection reusing the same "
                "bucket/table label, pin connection_id on both rows to "
                "disambiguate -- an unpinned connection_id matches any "
                "connection of that source type for this check"
            ),
        )


def _check_policied_row_has_no_unpolicied_twin(merged: dict[str, Any], *, table_id: str) -> None:
    """§3.2, the ATTACH direction — refuse to leave a policy on a row that
    an EXISTING unpolicied row resolves to the same physical source as.

    ``_check_access_policy_physical_source_conflict`` above asks "is THIS
    row an unpolicied twin of a policied one", so on the attach path it
    always short-circuits: the row being written is the policied one.
    Registering ``twin`` first and only THEN attaching the policy to
    ``orig`` would otherwise be accepted with no scan at all — and since
    nothing ever PUTs ``twin`` again, the twin-side interlock never runs
    for it. This is the symmetric scan that closes it.

    A distributable twin leaks through ``agnes pull``; an undistributed
    one leaks through ``/api/query`` resolving its name server-side for
    anyone granted it. Both are refused here — the first draft exempted
    the second, which a live instance disproved.

    Evaluated against the MERGED record on every write that leaves a
    policy attached — not only the PUT that attaches one — exactly like
    the §3.1 interlock, so the incoherent shape can't be reached in two
    steps either. Clearing ``access_policy_sql`` short-circuits HERE (no
    policy on the merged record, nothing to protect) — but that is not by
    itself a safety valve, and the earlier version of this docstring claiming
    "an admin can always undo the policy" was wrong. The twin check on the
    other side then sees an unpolicied row over a still-policied source and
    refuses, which is correct: two policied rows over one source are legal,
    an unpolicied one beside a policied one is the disclosure. What unwinds
    such a pair is repointing one row (its policy travels with it, so the
    clear then succeeds) or unregistering one — both named in that
    rejection.

    Raises ``HTTPException(422, "access_policy_physical_source_conflict")``.
    """
    if not merged.get("access_policy_sql"):
        return
    my_signals = _policy_physical_source_signal_provenance(merged)
    other, note = _find_unpolicied_physical_source_twin(my_signals, exclude_id=table_id)
    if other is not None:
        distributable = _is_distributable_registry_row(other)
        reach = (
            "agnes pull would hand out the unfiltered rows this policy exists to withhold"
            if distributable
            else "any caller granted it reads the unfiltered rows "
            "server-side under that name, which is the same disclosure "
            "without the parquet"
        )
        raise HTTPException(
            status_code=422,
            detail=(
                "access_policy_physical_source_conflict: table "
                f"{other.get('id')!r} ({other.get('name')!r}) points at this "
                "table's physical source and carries no policy of its own "
                f"(query_mode={str(other.get('query_mode') or 'local')!r}, "
                f"server_only={bool(other.get('server_only'))}; {note}), so "
                f"{reach} "
                "-- attach a policy to that row, unregister it, or point it "
                "at a different physical source, then attach this policy. "
                "If this is genuinely a different source connection reusing "
                "the same bucket/table label, pin connection_id on both rows "
                "to disambiguate -- an unpinned connection_id matches any "
                "connection of that source type for this check"
            ),
        )


def _coerce_policy_timestamp(value: Any) -> datetime | None:
    """``table_registry.access_policy_updated_at`` as an aware datetime.

    The column round-trips as a datetime on both backends, but a row read
    back through a JSON-ish path can arrive as an ISO string — and this
    value only ever feeds the BACKFILLED baseline revision's ``saved_at``,
    where "unparseable" must degrade to "stamp it now" rather than to a
    lost revision.
    """
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def _access_policy_write_lock(table_id: str):
    """The per-table REGISTRY WRITE lock — every write to one table id.

    Named for the policy write it was introduced for (#1979), but its scope
    is wider since the R17 review follow-up: a policy save, an ordinary
    registry PUT, a DELETE and a re-registration of ONE table id are now all
    mutually exclusive. The mechanism is the revision store's
    ``policy_write_lock`` — a transaction-scoped Postgres advisory lock keyed
    on the table id — and it is what makes each of these safe:

    * ``update_table`` reads the row, merges this PUT's fields onto it and
      upserts EVERY column back, so two concurrent PUTs touching disjoint
      fields each wrote the other's stale value back (R17-2). Holding the
      lock across the whole read -> validate -> write makes the second PUT
      merge onto the first one's committed row.
    * ``unregister_table`` purges the table's revision bodies and drops its
      row; ``register_table`` purges any orphan under a reused id and
      inserts. Unserialized, a save already past the lock could append a
      revision after either purge, stranding history under a dead id (R17-1).
    * the policy write and its history append stay ORDERED, the original
      reason: without it two savers could commit policy A, commit policy B,
      record B, then record A — a history whose newest revision (A) is not
      the stored policy (B).

    **Ordering, not coupling.** The lock does not put the policy write and
    the history append into one transaction: each keeps its own, exactly as
    before. So the interaction between best-effort history and atomicity is
    that there is none — a revision that cannot be written is still just a
    missing history row (``_record_access_policy_revision`` swallows it), and
    the policy save it belongs to has already landed. What the lock buys is
    only that concurrent writers of ONE table cannot interleave their steps
    into a contradictory order.

    **What it costs.** Writes to the SAME table id serialize; writes to
    DIFFERENT tables never wait on each other, because the advisory lock is
    keyed on the table id. Two admins editing one table were already racing
    — one of them was silently losing their edit — so the serialization
    replaces a lost write, not a concurrent one. The other cost is a pooled
    Postgres connection held for the duration of the guarded section (the
    lock lives in a transaction), which is why the DELETE releases it before
    its filesystem and ``sync_state`` cleanup: no other writer of that id
    contends for those.

    When there is no revision store — a DuckDB-backed instance, where
    resolving the PG-only repo raises ``RequiresPostgresBackend`` — this
    returns ``nullcontext()`` and every one of those writes runs exactly as
    it did before the lock existed. That is deliberate: the frozen DuckDB
    app-state backend is single-process/single-writer by contract, so there
    is no cross-process race to close there, and the A3 ratchet says not to
    extend it. The ability to narrow access to a table must also never
    depend on the history feature being available.
    """
    try:
        return access_policy_revisions_repo().policy_write_lock(table_id)
    except RequiresPostgresBackend:
        return contextlib.nullcontext()
    except Exception as e:  # pragma: no cover - defensive
        logger.warning(
            "Could not take the access-policy write lock for %s: %s -- saving unserialized",
            table_id,
            e,
        )
        return contextlib.nullcontext()


@contextlib.contextmanager
def _registry_write_lock(table_id: str, *, bigquery: bool):
    if not bigquery:
        with _access_policy_write_lock(table_id):
            yield
        return
    from src.source_access.modes import enforcement_write_lease

    with enforcement_write_lease(), _access_policy_write_lock(table_id):
        yield


def _registered_as_bigquery(table_id: str) -> bool:
    return (table_registry_repo().get(table_id) or {}).get("source_type") == "bigquery"


@contextlib.contextmanager
def _locked_registry_row(table_id: str, *, bigquery: bool = False) -> Iterator[dict | None]:
    leased = bigquery or _registered_as_bigquery(table_id)
    while True:
        with _registry_write_lock(table_id, bigquery=leased):
            row = table_registry_repo().get(table_id)
            if leased or (row or {}).get("source_type") != "bigquery":
                yield row
                return
        leased = True


def _norm_policy_text(value: str | None) -> str | None:
    """Fold the two ways "no value" arrives for an access-policy text field
    into one, so a comparison against the stored row does not read a
    round-tripped empty string as an edit.

    The Edit modal serializes an untouched empty textarea as ``""`` while
    the registry stores ``NULL``; whitespace-only is the same nothing. A
    genuine clear (a real body -> ``None``/``""``) still compares as a
    change, because the OTHER side is a real body.
    """
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _record_access_policy_revision(
    table_id: str,
    *,
    existing: dict[str, Any],
    policy_sql: str | None,
    policy_note: str | None,
    policy_mapping: bool,
    saved_by: str | None,
) -> None:
    """Append the state a table's access policy was just saved in (#1979).

    Called from ``update_table`` right after the state was persisted, i.e.
    on exactly the writes the history panel is about: a write through
    ``set_access_policy`` (attach, edit, clear), and a write through
    ``set_policy_mapping`` that actually FLIPPED the "referenceable from
    other policies" switch — a revision carries ``policy_mapping`` and the
    panel's diff calls a mapping toggle out by name, so a mapping-only edit
    that recorded nothing would leave the panel diffing against a state
    nothing ever recorded. Never called for a PUT that merely carried the
    policy fields through untouched, mapping included: a no-op resend (the
    Edit modal round-trips every field) must not manufacture a revision.

    **Never load-bearing.** ``access_policy_revisions`` is a post-A3 PG-only
    table, so on a DuckDB-backed instance resolving it raises
    ``RequiresPostgresBackend``; that (and any other failure) is swallowed
    here. An admin narrowing access to a table must never be blocked
    because the history of that change could not be written — and the modal
    already degrades to the audit-derived, read-only history when this
    store is absent.

    **The baseline backfill.** A table whose policy was attached before this
    store existed has no revision for it, so the first write after that
    would overwrite a body nothing ever recorded — precisely the loss this
    feature exists to prevent. When the table has no revisions yet and IS
    carrying a policy, the state being replaced is recorded first, dated
    with its own ``access_policy_updated_at`` and attributed to its own
    ``access_policy_updated_by``: a history that re-dates or re-attributes
    the past is worse than one that is short.
    """
    try:
        repo = access_policy_revisions_repo()
    except RequiresPostgresBackend:
        return
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("Could not resolve the access-policy revision store for %s: %s", table_id, e)
        return

    try:
        if not repo.count_for_table(table_id) and existing.get("access_policy_sql"):
            repo.record(
                table_id=table_id,
                policy_sql=existing.get("access_policy_sql"),
                policy_note=existing.get("access_policy_note"),
                policy_mapping=bool(existing.get("policy_mapping")),
                saved_by=existing.get("access_policy_updated_by"),
                saved_at=_coerce_policy_timestamp(existing.get("access_policy_updated_at")),
            )
        repo.record(
            table_id=table_id,
            policy_sql=policy_sql,
            policy_note=policy_note,
            policy_mapping=bool(policy_mapping),
            saved_by=saved_by,
        )
    except Exception as e:
        logger.warning(
            "Access policy for %s was saved, but its revision could not be recorded: %s "
            "-- the policy itself is persisted; only its history entry is missing",
            table_id,
            e,
        )


def _collection_owned_table(table_id: str, existing: dict) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "reason": "collection_owned_table",
            "table_id": table_id,
            "collection_id": existing.get("bucket"),
            "fix": "delete the file from its collection to remove the table it was ingested into",
        },
    )


@router.put("/registry/{table_id}")
def update_table(
    table_id: str,
    request: UpdateTableRequest,
    background: BackgroundTasks,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Update a registered table's configuration.

    For BQ rows, schedules a background rebuild so the master view picks
    up changes (e.g. a renamed dataset) without waiting for the next
    scheduled sync.
    """
    # Only when the edit touches a field the rebuild reads
    # (`_BQ_EXTRACT_FIELDS`) — a description-only edit schedules none. Kept
    # out of the docstring above, which is the endpoint's OpenAPI description.
    # R17-2 (review follow-up on PR #2023) — the WHOLE read -> validate ->
    # write sequence below runs under the per-table registry write lock, not
    # just the policy setters the lock was introduced for. This handler
    # upserts EVERY column of the row (``merged`` = the row it read on the
    # way in, plus this PUT's fields), so two concurrent PUTs touching
    # disjoint fields each wrote the other's stale value back: a
    # ``description`` edit silently reverted a ``sync_schedule`` edit saved a
    # moment earlier, last writer wins, no error anywhere. Reading INSIDE the
    # lock is what makes the second PUT merge onto the first one's COMMITTED
    # row instead of onto a pre-lock snapshot of it.
    #
    # The cost is bounded, and was already being paid the hard way: PUTs to
    # the SAME table id serialize (they were racing before — one of them was
    # losing its write), while PUTs to DIFFERENT tables never wait on each
    # other, since the advisory lock is keyed on the table id. On a
    # DuckDB-backed instance the lock is a ``nullcontext``; that is not a gap
    # deliberately left open but the frozen app-state backend's own contract
    # — it is single-process/single-writer — and the A3 ratchet says not to
    # extend it.
    with _locked_registry_row(table_id, bigquery=request.source_type == "bigquery") as existing:
        repo = table_registry_repo()
        if not existing:
            raise HTTPException(status_code=404, detail="Table not found")
        if (existing.get("source_type") or "") == "collection" and request.source_type not in (None, "collection"):
            raise _collection_owned_table(table_id, existing)

        # v79 — validate connection_id FK (+ source_type coherence) before
        # persisting, mirroring register_table. Judged against the row's
        # EFFECTIVE post-merge connection_id, not the raw request field: an
        # omitted `connection_id` retains the existing row's pinned
        # connection (the PUT-shape contract — see `updates`/`merged` below),
        # and that retained connection must still be coherent with whatever
        # source_type this PUT leaves the row on. A PUT that changes only
        # `source_type` and says nothing about `connection_id` used to skip
        # this check entirely, silently keeping a now-incompatible pinned
        # connection. An explicit `connection_id: null` still means "use the
        # default connection" and is unaffected — it resolves to `None` below
        # exactly as it did before, and `_validate_connection_id_coherence`
        # no-ops on `None`. `source_type` is the request's own value when
        # this PUT also re-pins the row to a different source_type, else the
        # existing row's — a re-pin that flips both fields at once must be
        # judged against the NEW type, not the one it's leaving. Runs before
        # the per-source-type payload validators below (e.g.
        # `_validate_databricks_register_payload`) for the same reason as
        # register_table: a bad connection_id must surface as this 400, not
        # get masked by that validator's own error.
        _effective_connection_id = (
            request.connection_id if "connection_id" in request.model_fields_set else existing.get("connection_id")
        )
        # `source_type` needs the same omitted-vs-explicit-null split as
        # `connection_id` above. Reading it as `request.source_type is not
        # None` judged an explicit `source_type: null` against the type the
        # row is LEAVING, while `exclude_unset=True` below then persisted the
        # null — the row ended up with no source_type at all, coherent with
        # nothing, and every source-specific sync path skips it. A row
        # without a source_type is not a state the registry can act on, so
        # refuse it rather than inventing a meaning for it.
        if "source_type" in request.model_fields_set and request.source_type is None:
            raise HTTPException(
                status_code=400,
                detail=(
                    "source_type cannot be cleared: a row with no source_type is skipped by every "
                    "sync path. Omit the field to keep the current one, or send a different source_type."
                ),
            )
        _effective_source_type = (
            request.source_type if "source_type" in request.model_fields_set else existing.get("source_type")
        )
        _validate_connection_id_coherence(
            _effective_connection_id,
            _effective_source_type,
        )
        _mode_requested = "enforcement_mode" in request.model_fields_set
        _final_enforcement_mode = (
            _requested_enforcement_mode(request.enforcement_mode, _effective_source_type)
            if _mode_requested
            else existing.get("enforcement_mode")
        )

        # `exclude_unset=True` honors the PUT-shape distinction between
        # "field omitted from body" (keep existing) vs "field sent as null"
        # (clear to NULL). Pre-v26 the handler used `model_dump()` filtered by
        # `if v is not None`, which collapsed both cases to "omitted" — meaning
        # an admin couldn't clear a field via PUT. v26 needs the clear path so
        # the Edit modal can switch a partitioned row back to full_refresh and
        # have the stale partition_by / partition_granularity / max_history_days
        # actually go away (without this fix, those fields linger and either
        # confuse the dispatcher or trip the v26 conflict-policy validator on
        # the next edit).
        #
        # Contract change (Devin Review finding 0001): callers that previously
        # sent explicit `null` to mean "no-op, keep existing" will now have the
        # field cleared. In practice this is fine — the only known caller is
        # the Edit modal, which pre-populates form fields from the existing row
        # and JSON-encodes the populated (non-null) value back. CLI register-table
        # only POSTs new rows, never PUTs nulls. If a future client needs the
        # old "null = no-op" semantics for some field, it should omit the field
        # from the body instead of sending null — that's the canonical PUT shape.
        updates = request.model_dump(exclude_unset=True)
        _confirm_widen = bool(updates.pop("confirm_widen", False))
        _retirement_updates = {k: updates.pop(k) for k in _RETIREMENT_FIELDS if k in updates}
        _retirement = _requested_retirement(table_id, existing, _retirement_updates)
        from src.source_access.modes import TableModeChange, gate_table_change

        _mode_change = TableModeChange()
        _protected_before: frozenset[str] | None = None
        # Whether this PUT actually CHANGED the stored access policy, and the
        # values it left behind. Computed inside the `if updates:` block below;
        # pre-seeded here because the dedicated `access_policy.set`/`.clear`
        # audit row keys off them AFTER that block, and an empty PUT body never
        # reaches it.
        _policy_body_written = False
        _final_access_policy_sql = existing.get("access_policy_sql")
        _final_access_policy_note = existing.get("access_policy_note")
        # View-name / id collision guard, mirrored from register_table's
        # `existing_by_name` check. `table_registry.name` has no DB-level
        # uniqueness constraint and register_table only pre-checks it against
        # OTHER names on the way in (a duplicate matching another row's ID is
        # already caught there, indirectly, by the derived-id collision check —
        # PUT never re-derives an id, so that protection doesn't carry over
        # here). Left unchecked, a rename could collide with another table's
        # `name` (the original register_table concern: a silent view overwrite
        # at next rebuild) OR — since B1 — with another table's `id`: every
        # id-first sync_state/manifest resolver (`app/api/sync.py::_reg_for`,
        # the distribution mirror job in `app/worker/kinds.py`, this module's
        # own `list_registry`) tries a raw key against the registry BY ID
        # before falling back to name, so a legacy name-keyed sync_state row
        # sharing that string would resolve to the WRONG registry entry.
        if "name" in updates and updates["name"] != existing.get("name"):
            new_name = updates["name"]
            collision = next(
                (
                    r
                    for r in repo.list_all()
                    if r.get("id") != table_id and ((r.get("name") or "") == new_name or r.get("id") == new_name)
                ),
                None,
            )
            if collision is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"View name '{new_name}' is already in use by table id '{collision.get('id')}'",
                )
        # Run BQ-shape validation BEFORE persisting whenever the merged record
        # would be a bigquery row (existing was BQ, or the patch flips it to BQ,
        # or the patch touches BQ-relevant fields on an already-BQ row). Without
        # this gate, an admin could PUT `bucket="evil\"; DROP --"` onto a BQ
        # row and the next rebuild would silently fail at view-create time —
        # surface the bad shape at PUT time instead.
        if updates:
            # Preserve the original `registered_at` across PUTs — `repo.register`
            # now accepts it as an optional kwarg; without this the upsert would
            # stamp a fresh `now()` on every edit (issue #130).
            merged = dict(existing)
            merged.update(updates)
            merged.pop("id", None)  # avoid duplicate id kwarg

            # v52 + v56: per-table docs fields (sample_questions /
            # things_to_know / pairs_well_with + grain / platforms /
            # partition_col / history / gotchas) live on table_registry
            # but have their own PATCH /registry/{id}/docs endpoint.
            # ``repo.register()`` doesn't know them; stripping here keeps
            # the read-modify-write loop the PUT handler relies on
            # (existing → merged → register) from blowing up with
            # TypeError when the docs columns are populated.
            for _docs_key in (
                "sample_questions",
                "things_to_know",
                "pairs_well_with",
                "grain",
                "platforms",
                "partition_col",
                "history",
                "gotchas",
            ):
                merged.pop(_docs_key, None)

            # v116 — table access policies (access_policy_sql/_note/_updated_at/
            # _updated_by + policy_mapping) live on table_registry but, like the
            # docs fields above, are written through their own dedicated setters
            # (``table_registry_repo().set_access_policy`` / ``.set_policy_mapping``),
            # not ``register()``. Unlike the docs fields, the interlock below needs
            # to read these values off ``merged`` first (a PUT that only touches
            # server_only/query_mode must still be judged against a policy that's
            # already persisted and simply carried over from ``existing`` here) —
            # so the strip that keeps ``register()`` from TypeErroring on them runs
            # much later, immediately before the ``register()`` call itself.

            # v74 (#607) — validate the server_only ↔ query_mode invariant
            # against the *merged* record (the PUT body may toggle either field
            # independently). server_only=true is only coherent for a row with a
            # server-stored parquet (local / materialized); a 'remote' row has
            # none. Mirror the RegisterTableRequest validator at PUT time.
            if merged.get("server_only") and merged.get("query_mode") == "remote":
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "server_only=true is only valid for query_mode='local' or "
                        "'materialized' (a 'remote' table has no server-stored "
                        "parquet to suppress from agnes pull)"
                    ),
                )

            # When switching the merged record away from materialized mode, drop
            # the stale source_query — the request validator can't clear it via
            # the `if v is not None` filter above. Without this, a remote/local
            # row would carry an orphan source_query in the registry.
            if merged.get("query_mode") != "materialized":
                merged["source_query"] = None

            # Cross-source coherence: query_mode='materialized' + source_query rules:
            # - bigquery: null OK — server-generates source_query from bucket+source_table.
            # - keboola:  null OK — null means full-table export (valid at registration too;
            #             see RegisterTableRequest validator which guards only non-empty sq).
            # - all others: require an explicit non-empty source_query.
            if merged.get("query_mode") == "materialized":
                sq = merged.get("source_query")
                if not sq or not str(sq).strip():
                    # BQ, Keboola and Snowflake all allow null/empty source_query —
                    # the server generates it from bucket+source_table. All other
                    # source types require an explicit source_query; raise 422.
                    if merged.get("source_type") not in ("bigquery", "keboola", "snowflake"):
                        raise HTTPException(
                            status_code=422,
                            detail=(
                                "query_mode='materialized' requires a non-empty "
                                "source_query. To revert to a non-materialized mode, "
                                "PATCH query_mode='local' (Keboola) or 'remote' "
                                "(BigQuery) and the stale source_query is cleared "
                                "automatically."
                            ),
                        )
                # Backtick guard removed for materialized rows: the Task 2 wrapping
                # path (connectors.bigquery.extractor.materialize_query) now runs
                # admin SQL through the BQ jobs API using BQ-native syntax, which
                # requires backticks for dashed project/dataset identifiers.
                # Non-materialized rows still reject backticks in the model validator.

                # Keboola materialized: source_query must be a JSON filter spec,
                # not SQL. Validate after the non-empty check above so we know sq
                # is a non-empty string here.
                if merged.get("source_type") == "keboola":
                    _sq = str(merged.get("source_query", "") or "").strip()
                    if _sq:
                        # Same validator the register route runs — SQL, invalid
                        # JSON, and (since #1979) any unknown key are refused
                        # identically on both paths. The Edit modal's advanced
                        # JSON editor lands here.
                        try:
                            _validate_keboola_filter_spec(_sq)
                        except ValueError as _e:
                            raise HTTPException(status_code=422, detail=str(_e)) from _e

            if merged.get("source_type") == "databricks":
                # Reuse the register-time contract on updates too: the synthetic
                # runs the model validator (materialized-only gate) and the
                # payload validator (server-generated source_query), so a PUT
                # can neither flip a Databricks row out of 'materialized' nor
                # strand it without runnable SQL.
                try:
                    synthetic = RegisterTableRequest(
                        name=merged.get("name") or table_id,
                        bucket=merged.get("bucket"),
                        source_table=merged.get("source_table"),
                        source_query=merged.get("source_query"),
                        source_type="databricks",
                        query_mode=merged.get("query_mode") or "materialized",
                        primary_key=merged.get("primary_key"),
                        description=merged.get("description"),
                        folder=merged.get("folder"),
                        sync_strategy=merged.get("sync_strategy") or "full_refresh",
                        sync_schedule=merged.get("sync_schedule"),
                        server_only=bool(merged.get("server_only") or False),
                        # Carried through so a schema-only `bucket` resolves
                        # against the ROW's own pinned connection catalog,
                        # not the legacy instance config — see
                        # `_databricks_default_catalog`. Omitting this here
                        # would silently fall back to the legacy path on
                        # every edit of an already-pinned row.
                        connection_id=merged.get("connection_id"),
                    )
                except ValidationError as e:
                    raise HTTPException(status_code=422, detail=str(e)) from e
                _validate_databricks_register_payload(synthetic)
                merged["query_mode"] = synthetic.query_mode
                merged["source_query"] = synthetic.source_query

            if merged.get("source_type") == "snowflake":
                # Reuse the register-time contract on updates too: validate the
                # Snowflake shape and server-generate source_query when omitted.
                try:
                    synthetic = RegisterTableRequest(
                        name=merged.get("name") or table_id,
                        bucket=merged.get("bucket"),
                        source_table=merged.get("source_table"),
                        source_query=merged.get("source_query"),
                        source_type="snowflake",
                        query_mode=merged.get("query_mode") or "materialized",
                        primary_key=merged.get("primary_key"),
                        description=merged.get("description"),
                        folder=merged.get("folder"),
                        sync_strategy=merged.get("sync_strategy") or "full_refresh",
                        sync_schedule=merged.get("sync_schedule"),
                        server_only=bool(merged.get("server_only") or False),
                    )
                except ValidationError as e:
                    raise HTTPException(status_code=422, detail=str(e)) from e
                _validate_snowflake_register_payload(synthetic)
                merged["query_mode"] = synthetic.query_mode
                merged["source_query"] = synthetic.source_query

            if merged.get("source_type") == "bigquery":
                # Reuse the register-time validator. It mutates the request to
                # force query_mode='remote' / profile_after_sync=False (or to
                # leave a materialized row alone) — apply the same coercion to
                # `merged` so the persisted row matches.
                try:
                    synthetic = RegisterTableRequest(
                        name=merged.get("name") or table_id,
                        bucket=merged.get("bucket"),
                        source_table=merged.get("source_table"),
                        source_query=merged.get("source_query"),
                        source_type="bigquery",
                        query_mode=merged.get("query_mode") or "remote",
                        profile_after_sync=bool(merged.get("profile_after_sync") or False),
                        primary_key=merged.get("primary_key"),
                        description=merged.get("description"),
                        folder=merged.get("folder"),
                        sync_strategy=merged.get("sync_strategy") or "full_refresh",
                        sync_schedule=merged.get("sync_schedule"),
                        server_only=bool(merged.get("server_only") or False),
                        connection_id=merged.get("connection_id"),
                        enforcement_mode=_final_enforcement_mode,
                    )
                except ValidationError as e:
                    raise HTTPException(status_code=422, detail=str(e)) from e
                from src.source_access.modes import gate_table_change

                gate_table_change(
                    existing,
                    {**merged, "id": table_id, "enforcement_mode": _final_enforcement_mode},
                    confirm_widen=True,
                )
                _validate_bigquery_register_payload(synthetic)
                merged["query_mode"] = synthetic.query_mode
                merged["profile_after_sync"] = synthetic.profile_after_sync
                merged["source_query"] = synthetic.source_query
                # FQN normalization mutates source_table the same way the
                # validator coerces query_mode — copy it back so the persisted
                # row carries the bare table name, not the pasted path.
                merged["source_table"] = synthetic.source_table

                # v51 — same bq_fqn validation as register-table. PUT can both
                # add a fresh bq_fqn or update an existing one; in either case
                # malformed values should reject at PUT time, not silently
                # land in the DB and break the next rebuild.
                if merged.get("bq_fqn"):
                    from connectors.bigquery.extractor import parse_bq_fqn

                    try:
                        parse_bq_fqn(merged["bq_fqn"])
                    except ValueError as e:
                        raise HTTPException(status_code=422, detail=str(e))
            else:
                # Non-BQ row carrying bq_fqn is nonsensical — reject the same
                # way register-table does.
                if merged.get("bq_fqn"):
                    raise HTTPException(
                        status_code=422,
                        detail="bq_fqn only applies to source_type='bigquery'",
                    )

            # v116 (table access policies design doc §3.1/§3.2) — evaluated
            # against the FINAL, fully-normalized ``merged`` record, i.e. AFTER
            # the BQ coercion above: a PUT that flips query_mode via BQ
            # coercion must be judged on the post-coercion value, the same
            # reason the server_only re-check on the BQ synthetic exists
            # (Devin Review, #630).
            if "access_policy_sql" in updates and updates["access_policy_sql"] is not None:
                # Attaching or replacing a policy in THIS request. Clearing
                # (explicit null, handled by the interlock below via
                # ``merged``) always stays possible regardless of the flag —
                # it is a safety valve, not a new grant — so only an actual
                # non-null SQL body is flag-gated and SQL-validated here.
                from app.instance_config import feature_enabled

                if not feature_enabled(
                    "access_policies", "enabled", env_var="AGNES_ACCESS_POLICIES_ENABLED", default=False
                ):
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            "access_policies_disabled: table access policies are not "
                            "enabled on this instance -- set access_policies.enabled=true "
                            "(or AGNES_ACCESS_POLICIES_ENABLED=1) before attaching one"
                        ),
                    )

                from src.access_policy_validate import PolicyValidationError, validate_policy_sql

                _mapping_table_names = {
                    r["name"] for r in table_registry_repo().list_all() if r.get("policy_mapping") and r.get("name")
                }
                try:
                    validate_policy_sql(
                        updates["access_policy_sql"],
                        table_id=table_id,
                        table_name=merged.get("name") or table_id,
                        mapping_table_names=_mapping_table_names,
                        for_remote=(merged.get("query_mode") == "remote"),
                        view_name=view_name_for_registry_row({**merged, "id": table_id}),
                    )
                except PolicyValidationError as e:
                    raise HTTPException(status_code=422, detail=f"{e.reason}: {e.detail}") from e

            # §4 (Task 14) — access_policy_note is MANDATORY whenever a non-null
            # access_policy_sql is attached or replaced. Tasks 2/4 deliberately
            # left this to the API layer: the repository setter accepts sql and
            # note independently (a future non-HTTP caller may have its own
            # reason to write without one), but every write through THIS
            # endpoint must explain why the policy exists — the inheriting
            # admin who finds forty lines of SQL joining `user_access` otherwise
            # has no way to tell "legal requirement" from "hunch", and the safe
            # move is always "leave it alone", so an unexplained policy
            # calcifies (§4's own reasoning).
            #
            # Evaluated against the MERGED/final record, like the §3.1/§3.2
            # interlocks below — not merely "did THIS PUT's body include a
            # note" — so a SEPARATE PUT that blanks only access_policy_note
            # while access_policy_sql stays attached is caught too (a naive
            # "only check when this PUT touches sql" rule would miss exactly
            # that "one toggle away" shape). Clearing the policy itself
            # (access_policy_sql explicit null) short-circuits this — merged
            # carries no sql, so nothing to explain — the same safety-valve
            # carve-out the flag gate above already gives clearing.
            if merged.get("access_policy_sql") and not (merged.get("access_policy_note") or "").strip():
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "policy_note_required: access_policy_note is required whenever "
                        "access_policy_sql is set -- explain why this policy exists so the "
                        "next admin to find it knows whether it's safe to change"
                    ),
                )

            # §3.1 — the interlock itself: a policy (attached by this PUT, or
            # already persisted and simply left untouched by it) may only
            # survive on a merged record that is 'remote' or server_only=true.
            # One check catches both directions the design doc names —
            # attaching a policy to a distributed table, AND clearing
            # server_only / moving query_mode to 'local' on an already-policied
            # one — because both leave the SAME incoherent shape: a policy on a
            # row `agnes pull` would otherwise download unfiltered.
            if (
                merged.get("access_policy_sql")
                and merged.get("query_mode") != "remote"
                and not merged.get("server_only")
            ):
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "access_policy_requires_undistributed: a table carrying an access "
                        "policy must stay undistributed (query_mode='remote' or "
                        "server_only=true), so the policy can't be routed around via agnes "
                        "pull -- set server_only=true first, attach the policy to a "
                        "query_mode='remote' table instead, or clear access_policy_sql "
                        "before making this table distributable"
                    ),
                )

            # §3.2 — the physical-source twin: a DIFFERENT row with no policy of
            # its own, pointing at the exact same physical source as an existing
            # policied table, hands every granted analyst the raw rows the policy
            # exists to withhold — through `agnes pull` when it is distributable,
            # and through `/api/query` resolving its name server-side when it is
            # not. Runs on every write that leaves the merged row UNPOLICIED (the
            # earlier draft keyed on distributability, which a live instance
            # disproved), independent of which fields this particular PUT changed —
            # the danger is the merged row's current shape, not the delta. Shared
            # with register_table's own call to the same helper, so a brand-new twin
            # is caught at registration too, not only here.
            _check_access_policy_physical_source_conflict(
                source_type=merged.get("source_type"),
                connection_id=merged.get("connection_id"),
                bucket=merged.get("bucket"),
                source_table=merged.get("source_table"),
                bq_fqn=merged.get("bq_fqn"),
                source_query=merged.get("source_query"),
                query_mode=merged.get("query_mode"),
                server_only=bool(merged.get("server_only")),
                has_access_policy=bool(merged.get("access_policy_sql")),
                # Wording only — see the helper. A PUT that REMOVES a policy is
                # still refused while another policied row covers the same source
                # (that is the disclosure), but the default message tells the admin
                # to attach a policy they are in the middle of removing.
                clearing_policy=bool(existing.get("access_policy_sql")) and not merged.get("access_policy_sql"),
                exclude_id=table_id,
            )

            # §3.2, the OTHER direction — the check just above is structurally
            # blind to it. It returns early whenever the row it is called for
            # carries a policy of its own, which on the attach path is always the
            # case, so it can only ever reject the TWIN's own write. A twin
            # registered BEFORE the policy existed is never PUT again, so nothing
            # would ever run that check for it: scan for one here instead.
            _check_policied_row_has_no_unpolicied_twin(merged, table_id=table_id)

            # §14.6 — the live LIMIT 0 execution probe. Runs LAST among the
            # policy-write checks: after static validation (rule 1-5, above)
            # AND after the §3.1/§3.2 interlocks, so a table this PUT would be
            # rejected for on distribution grounds gets that specific, cheaper
            # rejection instead of a probe failure — and never pays for a live
            # DuckDB execution it was always going to reject anyway. Static
            # analysis alone cannot catch a policy that references a column
            # the underlying table has since dropped (or never had) — this
            # turns that failure into a rejected write here, instead of the
            # first analyst's request.
            if "access_policy_sql" in updates and updates["access_policy_sql"] is not None:
                from src.access_policy_validate import PolicyValidationError, probe_policy
                from src.db import get_analytics_db_readonly

                probe_conn = get_analytics_db_readonly()
                try:
                    probe_policy(updates["access_policy_sql"], table_id, probe_conn)
                except PolicyValidationError as e:
                    raise HTTPException(status_code=422, detail=f"{e.reason}: {e.detail}") from e
                finally:
                    probe_conn.close()

            # Strip the policy fields out of ``merged`` now that every check
            # above has been evaluated against them (register() doesn't accept
            # them — see the v116 comment above). What gets PERSISTED for those
            # fields is re-derived under the write lock below, against the
            # registry row as it is THERE rather than against this pre-lock
            # snapshot.
            for _policy_key in (
                "access_policy_sql",
                "access_policy_note",
                "access_policy_updated_at",
                "access_policy_updated_by",
                "policy_mapping",
                # semantic-phase5 wave 1/2 — system-managed auto-draft dedup
                # bookkeeping, not a human-editable PUT field. register() doesn't
                # accept it; it has its own setters
                # (mark_semantic_draft_pending / clear_semantic_draft_pending).
                "semantic_draft_pending_at",
                "retired_at",
                "replaced_by",
                "retired_note",
            ):
                merged.pop(_policy_key, None)

            # finding 1 (follow-up review of PR #2023) — the policy write and its
            # history append are ordered by the SAME per-table lock this whole
            # handler holds (see the top of the function). Without it, two
            # concurrent PUTs on this table could commit policy A, commit policy
            # B, record B, then record A: a history whose newest revision is not
            # the stored policy. Ordering, not coupling — the two steps keep
            # their own transactions, so a history append that fails still leaves
            # the policy saved (see ``_access_policy_write_lock`` and
            # ``_record_access_policy_revision``).
            # finding 3 (third follow-up review of PR #2023) — this PUT's
            # policy fields merge onto the registry row as it is INSIDE the
            # lock, never onto a snapshot taken before it. Otherwise: request
            # A edits the body and commits under the lock; request B (a
            # mapping-only flip) computed its finals from the pre-A row,
            # takes the lock, and writes back — and records — A's PREDECESSOR
            # body, so the newest revision holds a policy nobody saved and
            # "restore this version" restores the wrong one.
            #
            # ``existing`` IS that under-lock row since R17-2 widened the
            # lock over the whole handler, so the separate re-read this block
            # used to do is gone: one read, and nothing can write the policy
            # columns between it and the setters below. The only intervening
            # write is ``repo.register()`` above, whose upsert names every
            # column EXCEPT ``access_policy_*``/``policy_mapping`` (those
            # have their own setters, which is why they were stripped out of
            # ``merged``) — so it provably cannot move what is read here.
            _final_access_policy_sql = (
                updates["access_policy_sql"] if "access_policy_sql" in updates else existing.get("access_policy_sql")
            )
            _final_access_policy_note = (
                updates["access_policy_note"] if "access_policy_note" in updates else existing.get("access_policy_note")
            )
            # finding 1 (second follow-up review of PR #2023) -- keyed on an
            # ACTUAL change, not on the mere presence of the keys. The Edit
            # modal round-trips every field, so a save that touched something
            # else entirely re-sends the identical policy body + note;
            # treating that as a write re-stamped ``access_policy_updated_at``
            # /``_updated_by``, emitted a dedicated ``access_policy.set``
            # audit row, and appended a history revision that changed nothing
            # -- three lies about a policy nobody edited. Compares the FINAL
            # value against the stored one, exactly like the
            # ``policy_mapping`` sibling just below. ``_norm_policy_text``
            # folds ``None`` and ``""`` together so a cleared note reads as
            # cleared on both sides, while a genuine clear (a real body ->
            # ``None``) still counts as a change.
            _policy_body_written = ("access_policy_sql" in updates or "access_policy_note" in updates) and (
                _norm_policy_text(_final_access_policy_sql) != _norm_policy_text(existing.get("access_policy_sql"))
                or _norm_policy_text(_final_access_policy_note) != _norm_policy_text(existing.get("access_policy_note"))
            )
            _final_policy_mapping = bool(
                updates["policy_mapping"] if "policy_mapping" in updates else existing.get("policy_mapping")
            )
            # finding 2 (follow-up review of PR #2023) — a mapping-only edit
            # is a policy edit as far as the history is concerned: a revision
            # stores ``policy_mapping`` and the panel's diff names a mapping
            # toggle explicitly. Only an ACTUAL flip counts, though — the Edit
            # modal round-trips every field, so `"policy_mapping" in updates`
            # alone would fill the history with rows that changed nothing.
            _policy_mapping_flipped = "policy_mapping" in updates and _final_policy_mapping != bool(
                existing.get("policy_mapping")
            )

            # A PUT that CLEARS the policy is allowed to make the table
            # distributable in the SAME request ("clear the policy first" is one
            # request, not two). The repo-level invariant (#2147) reads the row as
            # it stands ON DISK, not as this handler intends to leave it, so the
            # clear has to land BEFORE register() — otherwise the upsert below
            # looks like "distribute a still-policied row" and is refused. Every
            # policy-write check above has already passed at this point, and both
            # writes are on the same row under the same per-table lock, so
            # ordering is the only thing that moves. register() names every
            # column EXCEPT the access_policy_*/policy_mapping ones, so running
            # it here cannot move what the finals above were read from.
            _mode_change = gate_table_change(
                existing,
                {**merged, "id": table_id, "enforcement_mode": _final_enforcement_mode},
                confirm_widen=_confirm_widen,
            )
            if "bigquery" in ((existing or {}).get("source_type"), merged.get("source_type")):
                _protected_before = _protected_bigquery_table_ids()
            _clearing_policy = _policy_body_written and not _final_access_policy_sql
            if _clearing_policy:
                repo.set_access_policy(table_id, sql=None, note=None, updated_by=user.get("email"))

            merged.pop("enforcement_mode", None)
            if _mode_requested:
                merged["enforcement_mode"] = _final_enforcement_mode
            repo.register(id=table_id, **merged)

            # Persist the access-policy fields through their dedicated setters
            # (Task 2's set_access_policy/set_policy_mapping) — only called when
            # this PUT actually touched one of them, so an unrelated edit never
            # re-stamps access_policy_updated_at.
            if _policy_body_written and not _clearing_policy:
                repo.set_access_policy(
                    table_id,
                    sql=_final_access_policy_sql,
                    note=_final_access_policy_note,
                    updated_by=user.get("email"),
                )
            if _policy_mapping_flipped:
                repo.set_policy_mapping(table_id, _final_policy_mapping)

            # #1979 — record the state the policy was just saved in, so the
            # editor's history panel can offer "restore this version". Keyed on
            # the writes that CHANGED something: a write through
            # ``set_access_policy``, or a ``policy_mapping`` flip. Either gets
            # exactly one revision, carrying the table's final policy body —
            # and a PUT that merely carried the policy fields through
            # untouched gets none.
            #
            # Deliberately NOT derived from the audit row this handler writes
            # below: ``audit_log.params`` redacts ``access_policy_sql`` (content
            # never enters the trail), so the trail records THAT a policy changed
            # but never what it was — and restoring needs the body.
            if _policy_body_written or _policy_mapping_flipped:
                # Snapshot the row as PERSISTED, re-read after the setters,
                # rather than the computed finals: a mapping-only flip leaves
                # the body untouched, so its "final" body is whatever is
                # stored — and only a read can say what that is. Nothing can
                # slip between the setters and this read, because we hold the
                # per-table write lock; so unlike the computed finals, this
                # snapshot cannot disagree with the database. (Falls back to
                # the computed values only if the row vanished underneath us.)
                _persisted = repo.get(table_id) or {
                    "access_policy_sql": _final_access_policy_sql,
                    "access_policy_note": _final_access_policy_note,
                    "policy_mapping": _final_policy_mapping,
                }
                _record_access_policy_revision(
                    table_id,
                    existing=existing,
                    policy_sql=_persisted.get("access_policy_sql"),
                    policy_note=_persisted.get("access_policy_note"),
                    policy_mapping=bool(_persisted.get("policy_mapping")),
                    saved_by=user.get("email"),
                )

        if _retirement is not None:
            repo.set_retirement(table_id, *_retirement)

    updates.update(_retirement_updates)
    audit_repo().log(
        user_id=user.get("id"),
        action="update_table",
        resource=table_id,
        params=_sanitize_for_audit(
            {"updated_fields": sorted(updates.keys()), **updates, **_mode_change.audit_params()}
        ),
    )

    # A dedicated action name, alongside the generic `update_table` above --
    # so "every access-policy change in the last N days" is a direct
    # `action_prefix=access_policy.` query instead of grepping `update_table`
    # rows for `access_policy_sql` inside `updated_fields`. Mirrors why
    # `.../policy/preview` already logs its own `access_policy.preview`
    # action: this feature's own docs call "who looked at whose data, when"
    # the first question after an incident, and that applies just as much to
    # who CHANGED a policy as to who previewed one.
    if _policy_body_written:
        # `log_safe`, not a bare `audit_repo().log`: this is a SECOND write
        # for one event, so a failure here must not fail a policy save that
        # already landed (and is already recorded by the `update_table` row
        # above).
        log_safe(
            user_id=user.get("id"),
            action="access_policy.clear" if _final_access_policy_sql is None else "access_policy.set",
            resource=table_id,
            params=_sanitize_for_audit(
                {
                    "access_policy_sql": _final_access_policy_sql,
                    "access_policy_note": _final_access_policy_note,
                }
            ),
        )

    # If we updated a BQ row (or one that's now / no longer BQ) in a way the
    # extract can see, refresh it in the background so the view picks up
    # renames / re-pointed sources. A description-only (or schedule-, docs-,
    # policy-only) edit changes nothing the rebuild reads, and on a large
    # registry that rebuild costs minutes — see `_bq_extract_affected`.
    after = repo.get(table_id) or {}
    if _bq_extract_affected(existing, after) or (
        _protected_before is not None and _protected_bigquery_table_ids() != _protected_before
    ):
        _schedule_bq_materialize(background)
    if after.get("source_type") == "snowflake" and after.get("query_mode") == "remote":
        # The POST-update name, not `existing`'s. `sync_state.table_id ==
        # table_registry.name` by convention, and the rebuild attributes its
        # per-table errors from the CURRENT registry rows — so on a PUT that
        # renames the row, the old name is absent from `failed_tables` no
        # matter what happened, the "not in failed_tables" guard passes, and a
        # rename that left the table still broken would clear the only record
        # of the failure. Renames are an anticipated case here (see above).
        background.add_task(_rebuild_snowflake_remote_extract_bg, after.get("name") or table_id)

    from app.api.v2_catalog import invalidate_for_table

    invalidate_for_table(table_id)

    response: dict[str, Any] = {
        "id": table_id,
        "updated": list(updates.keys()),
        **_enforcement_mode_fields(table_registry_repo().get(table_id)),
    }
    if _policy_body_written and _final_access_policy_sql and _final_access_policy_sql.strip():
        response.update(_data_app_share_warning_fields(table_id, user.get("id")))
    return response


def _data_app_share_warning_fields(table_id: str, user_id: str | None) -> dict[str, Any]:
    from src.data_apps.packages import broad_share_risks_for_table

    try:
        risks = broad_share_risks_for_table(table_id)
    except Exception:
        logger.warning("data app share-risk lookup failed for table %s", table_id, exc_info=True)
        return {"data_app_share_check": "failed"}
    if not risks:
        return {}
    for risk in risks:
        log_safe(
            user_id=user_id,
            action="data_app.broad_share_risk_on_policy",
            resource=f"data_app:{risk['slug']}",
            params={
                "table_id": table_id,
                "kind": risk["kind"],
                "package_ids": risk["package_ids"],
                "group_ids": risk["group_ids"],
            },
        )
    hints = []
    if any(risk["kind"] == "hosted" for risk in risks):
        hints.append(
            "The hosted data apps listed run in owner data identity, so every viewer sees the owner's "
            "policy-filtered rows; switch them to data_identity='viewer' or unshare them."
        )
    if any(risk["kind"] == "linked" for risk in risks):
        hints.append(
            "The linked apps listed run outside Agnes: what each viewer sees depends on the identity the app "
            "itself queries Agnes with, so check how it authenticates."
        )
    return {"data_app_share_warnings": risks, "hint": " ".join(hints)}


class PolicyPreviewRequest(BaseModel):
    """Body for ``POST /registry/{table_id}/policy/preview`` (design doc
    §13.1). ``sql`` is optional — omitted previews the table's currently
    stored ``access_policy_sql``; given, it previews a CANDIDATE body
    before it is ever saved. Exactly one of ``as_user`` / ``as_groups``
    selects the persona to run the policy as: ``as_user`` binds a real,
    existing user's identity (id/email) AND their LIVE group membership;
    ``as_groups`` is an ad-hoc group set with no real user behind it — the
    shape Task 15's persona matrix repeatedly calls this endpoint with, one
    distinct group-set at a time, per §13.1's "enumerates the distinct
    group-sets" (an ad-hoc set never needs a real account to exist).
    """

    sql: str | None = None
    as_user: str | None = None
    as_groups: list[str] | None = None


# The only three identity values a policy may reference (§6.2) — mirrors the
# same closed set ``src/access_policy.py`` and
# ``src/access_policy_validate.py`` each already check against.
_POLICY_PREVIEW_KNOWN_VARIABLES = frozenset({"user_email", "user_id", "user_groups"})

_POLICY_PREVIEW_SAMPLE_LIMIT = 20


def _policy_preview_sample_is_redirectable(policy_sql: str, table_names: tuple[str, ...]) -> bool:
    """True when a ``WITH "<table_name>" AS (<bounded sample>)`` prelude
    provably redirects EVERY read the policy makes of its own table.

    The before/after preview is only honest if both lists cover the same
    source rows (see ``_policy_preview_samples``), and the prelude is how
    that is arranged -- but a CTE only shadows a BARE identifier. Two
    shapes escape it, and both are refused here rather than silently
    diffed against unrelated rows:

    * a qualified reference (``main.t``, ``db.main.t``) binds to the real
      table, not the CTE -- the policy validator matches on the last name
      part only, so this passes validation today;
    * a policy-defined CTE of the same name shadows OUR prelude, so the
      policy reads that instead.

    A body we cannot parse is refused too (conservative by construction).
    Note what this never does: rewrite, substitute, or otherwise edit the
    policy SQL. The body is handed to DuckDB verbatim either way.
    """
    import sqlglot
    from sqlglot import exp

    try:
        statement = sqlglot.parse_one(policy_sql, read="duckdb")
    except Exception:
        return False
    if statement is None:
        return False

    lnames = {n.lower() for n in table_names}
    for cte in statement.find_all(exp.CTE):
        if (cte.alias_or_name or "").lower() in lnames:
            return False

    saw_bare_reference = False
    for table in statement.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            continue
        if table.name.lower() not in lnames:
            continue
        if table.args.get("db") or table.args.get("catalog"):
            return False
        saw_bare_reference = True
    return saw_bare_reference


def _policy_preview_names(row: dict) -> tuple[str, tuple[str, ...]]:
    view_name = view_name_for_registry_row(row)
    registry_name = row.get("name") or ""
    if not registry_name or registry_name.lower() == view_name.lower():
        return view_name, ()
    return view_name, (registry_name,)


def _policy_preview_alias_prelude(alias_names: tuple[str, ...], source_sql: str) -> str:
    from src.sql_ident import quote_ident

    if not alias_names:
        return ""
    ctes = ", ".join(f"{quote_ident(n)} AS (SELECT * FROM {source_sql})" for n in alias_names)
    return f"WITH {ctes} "


def _policy_preview_samples(
    analytics_conn,
    table_name: str,
    policy_sql: str,
    params: dict,
    alias_names: tuple[str, ...] = (),
):
    """Both halves of the before/after preview over the SAME bounded rows.

    Returns ``(policied_sample, base_sample, comparable)``.

    The naive shape -- an unbounded ``SELECT * FROM (policy) LIMIT n``
    beside an independent ``SELECT * FROM t LIMIT n`` -- reads two
    different, unordered windows: whenever the rows a persona can see sit
    past the raw sample's window, the policied list carries rows the raw
    list never contains, and the UI pairs unrelated rows into false
    "dropped" rows and false masked-cell diffs.

    So the raw window is materialized ONCE into a per-request temp table
    (one bounded read, replacing the previous two -- strictly cheaper than
    before, which matters on a remote/BQ-backed table) and the policy is
    then run against a CTE that reads it back. Nothing rewrites the policy
    body; DuckDB's own name resolution prefers the CTE over the base
    table, which is exactly why ``_policy_preview_sample_is_redirectable``
    has to certify that every reference is shadowable first.

    When it is not, both samples fall back to independent bounded reads
    and ``comparable`` is True only when the raw sample is provably the
    WHOLE table (fewer rows came back than the limit) -- in which case the
    policied sample is the whole policied output and the two are exactly
    comparable anyway. Otherwise the caller is told not to diff them.
    """
    import uuid

    from src.sql_ident import quote_ident

    limit = _POLICY_PREVIEW_SAMPLE_LIMIT
    quoted_table = quote_ident(table_name)

    def _rows(cursor):
        names = [d[0] for d in cursor.description]
        return [dict(zip(names, r)) for r in cursor.fetchall()]

    if _policy_preview_sample_is_redirectable(policy_sql, (table_name, *alias_names)):
        # Unique per request: a temp table is connection-scoped, but the
        # DuckLake backend hands out cursors off one long-lived connection,
        # so a fixed name could collide between concurrent previews.
        tmp = quote_ident(f"__agnes_policy_base_{uuid.uuid4().hex}")
        created = False
        try:
            analytics_conn.execute(f"CREATE TEMP TABLE {tmp} AS SELECT * FROM {quoted_table} LIMIT {int(limit)}")
            created = True
        except Exception:
            created = False
        if created:
            try:
                base_sample = _rows(analytics_conn.execute(f"SELECT * FROM {tmp}"))
                policied_sample = _rows(
                    analytics_conn.execute(
                        f"WITH {quoted_table} AS (SELECT * FROM {tmp})"
                        + "".join(f", {quote_ident(a)} AS (SELECT * FROM {tmp})" for a in alias_names)
                        + f" SELECT * FROM ({policy_sql}) AS __agnes_policy_preview__ LIMIT {int(limit)}",
                        params,
                    )
                )
                return policied_sample, base_sample, True
            finally:
                try:
                    analytics_conn.execute(f"DROP TABLE IF EXISTS {tmp}")
                except Exception:
                    pass

    fallback_prelude = _policy_preview_alias_prelude(alias_names, quoted_table)
    policied_sample = _rows(
        analytics_conn.execute(
            f"{fallback_prelude}SELECT * FROM ({policy_sql}) AS __agnes_policy_preview__ LIMIT {int(limit)}",
            params,
        )
    )
    base_sample = _rows(analytics_conn.execute(f"SELECT * FROM {quoted_table} LIMIT {int(limit)}"))
    return policied_sample, base_sample, len(base_sample) < limit


def _sanitize_for_json(obj):
    """Recursively replace NaN / ±inf floats with None so a preview's sample
    rows survive JSON serialization -- FastAPI's default encoder rejects
    these even though Python's stdlib ``json`` accepts them by default, and
    NaNs show up routinely in DuckDB scans (NULL through certain casts).
    Same fix as ``app/api/v2_sample.py::_sanitize_for_json`` (duplicated
    rather than imported -- that one is private to its own module and this
    is the only other endpoint that hands back raw policy-query row values)."""
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, list):
        return [_sanitize_for_json(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _sanitize_for_json(v) for k, v in obj.items()}
    return obj


def _policy_preview_variable_usage(sql: str) -> tuple[set, set]:
    """``(referenced, pattern_positioned)`` for a policy body about to be
    previewed — the preview's own copy of what the live resolver computes
    (``src/access_policy.py::_policy_variable_usage``).

    ``referenced``: which of the three known ``$name`` variables ``sql``
    actually references, so the bind dict only ever carries the keys the
    policy text uses — DuckDB rejects a named parameter bound but never
    referenced (§7.1 documents this exact failure mode for the BigQuery
    push-down; the same strictness applies to a plain parameterized DuckDB
    query). Mirrors the identical walk already duplicated in ``probe_policy``
    (``src/access_policy_validate.py``) — each module computes its own
    because the VALUES bound differ per caller (probe: throwaway sentinels;
    the live resolver: the real caller's identity; here: the admin-chosen
    preview persona).

    ``pattern_positioned``: which of them are matched AS A PATTERN (§6.3),
    the one shape the resolver refuses outright — delegated to
    ``variables_in_pattern_position`` rather than re-implemented, so a
    preview can never report a slice a live read would deny (or vice versa).
    """
    import sqlglot
    from sqlglot import exp

    from src.access_policy_validate import variables_in_pattern_position

    statement = sqlglot.parse_one(sql, read="duckdb")
    referenced = {p.name for p in statement.find_all(exp.Placeholder) if p.name in _POLICY_PREVIEW_KNOWN_VARIABLES}
    return referenced, variables_in_pattern_position(statement)


def _policy_preview_bound_variables(policy_sql: str, table_id: str) -> set:
    try:
        referenced, pattern_positioned = _policy_preview_variable_usage(policy_sql)
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=_policy_preview_failed_detail(exc, table_id=table_id),
        ) from exc
    if pattern_positioned & referenced:
        raise HTTPException(
            status_code=422,
            detail=(
                "policy_var_in_pattern_position: this table's stored policy matches an "
                "identity variable as a LIKE/ILIKE/SIMILAR TO or regex pattern, which the "
                "policy resolver refuses to bind -- it can never be served to any caller; "
                "rewrite the policy to compare the variable as a value"
            ),
        )
    return referenced


def _policy_preview_native(row: dict, user: dict, bq: BqAccess, policy_sql: str, referenced: set):
    from app.api.access_policy_native_preview import (
        NativePolicyPreview,
        NativePreviewRefused,
        native_preview_applies,
    )
    from src.access_policy import PolicyError

    if not native_preview_applies(row):
        return None
    try:
        return NativePolicyPreview(
            row=row,
            user=user,
            bq=bq,
            policy_sql=policy_sql,
            referenced=referenced,
            sample_limit=_POLICY_PREVIEW_SAMPLE_LIMIT,
        )
    except PolicyError:
        raise HTTPException(
            status_code=422,
            detail=(
                "policy_preview_transpile_failed: this policy body does not transpile to "
                "bigquery SQL, which is what a live read of this remote table actually runs"
            ),
        )
    except NativePreviewRefused as exc:
        raise HTTPException(status_code=422, detail=f"{exc.reason}: {exc.detail}") from exc


def _policy_preview_native_run(
    native, personas: list, *, table_id: str, with_samples: bool = True, continue_on_persona_error: bool = False
):
    from app.api.access_policy_native_preview import NativePreviewFailed, NativePreviewRefused

    try:
        return native.run(personas, with_samples=with_samples, continue_on_persona_error=continue_on_persona_error)
    except NativePreviewRefused as exc:
        raise HTTPException(status_code=422, detail=f"{exc.reason}: {exc.detail}") from exc
    except NativePreviewFailed as exc:
        raise HTTPException(
            status_code=422, detail=_policy_preview_failed_detail(exc.cause, table_id=table_id)
        ) from exc


def _policy_preview_native_columns(table_id: str, row: dict, conn, bq: BqAccess, probed: list[dict]) -> list[dict]:
    base_columns, _base_columns_error = _policy_builder_schema_columns(table_id, row, conn, bq)
    base_names = [c["name"] for c in base_columns]
    probed_names = {c["name"] for c in probed}
    columns = [{"name": name, "hidden": name not in probed_names} for name in base_names]
    for probed_col in probed:
        if probed_col["name"] not in base_names:
            columns.append({"name": probed_col["name"], "hidden": False})
    return columns


def _policy_preview_matrix_personas(
    table_id: str, policy_sql: str, *, families: str, max_group_sets: int
) -> tuple[list[dict[str, Any]], bool]:
    personas: list[dict[str, Any]] = []
    seen_group_tuples: set = set()
    truncated = False

    if families in ("group_sets", "both"):
        group_sets, truncated = _policy_preview_group_set_personas(table_id, max_group_sets=max_group_sets)
        for groups in group_sets:
            key = tuple(groups)
            if key in seen_group_tuples:
                continue
            seen_group_tuples.add(key)
            personas.append(
                {
                    "kind": "group_set",
                    "label": ", ".join(groups) if groups else "(no groups)",
                    "groups": list(groups),
                }
            )

    if families in ("policy_groups", "both"):
        for literal_group in _policy_preview_referenced_group_literals(policy_sql):
            key = (literal_group,)
            if key in seen_group_tuples:
                continue
            seen_group_tuples.add(key)
            personas.append({"kind": "policy_group", "label": literal_group, "groups": [literal_group]})
        if () not in seen_group_tuples:
            seen_group_tuples.add(())
            personas.append({"kind": "policy_group", "label": "(no groups)", "groups": []})
    return personas, truncated


def _policy_preview_matrix_derived(
    entries: list[dict[str, Any]], persona_visible_keys: list[set], universe_keys: set
) -> tuple[float | None, bool | None, list[dict[str, Any]]]:
    union_coverage = None
    no_op = None
    if universe_keys:
        union_visible: set = set()
        for keys in persona_visible_keys:
            union_visible |= keys
        union_coverage = len(union_visible) / len(universe_keys)
        per_persona_coverage = [len(keys) / len(universe_keys) for keys in persona_visible_keys]
        no_op = bool(entries) and union_coverage == 1.0 and all(c == 1.0 for c in per_persona_coverage)

    pairwise_overlap = []
    for i in range(len(entries)):
        for j in range(i + 1, len(entries)):
            a_keys, b_keys = persona_visible_keys[i], persona_visible_keys[j]
            intersection = a_keys & b_keys
            denom = min(len(a_keys), len(b_keys))
            pairwise_overlap.append(
                {
                    "persona_a": entries[i]["label"],
                    "persona_b": entries[j]["label"],
                    "overlap_rows": len(intersection),
                    "overlap_fraction": (len(intersection) / denom) if denom else 0.0,
                }
            )
    return union_coverage, no_op, pairwise_overlap


def _policy_preview_dialect(row: dict) -> str | None:
    """Which transpile dialect (if any) a LIVE read of this table's policy
    actually executes in -- so the preview's "Transpiled for <dialect>"
    block never shows SQL that is not what would run (K1-sweep finding 3,
    issue #1979).

    Mirrors the live query path's own engine dispatch: only a
    ``query_mode='remote'`` row on ``bigquery`` or ``databricks``
    transpiles at read time (``app/api/query.py``'s
    ``_bq_policied_execution_sql`` / ``_databricks_policy_resolver``, both
    calling ``policied_relation(..., dialect=...)``). A remote Snowflake
    row is deliberately excluded: per ``_transpile_policy_to_snowflake``'s
    own docstring, a registered Snowflake ``query_mode='remote'`` row is a
    plain DuckDB VIEW over the ATTACHed ``sf`` catalog, so its live reads
    run through the ordinary ``dialect="duckdb"`` arm, not the Snowflake
    transpile -- showing that arm's output here would preview a body that
    never actually executes. A ``local``/``materialized`` row (or any other
    ``query_mode``) always runs the verbatim DuckDB body -- ``None``.
    """
    if row.get("query_mode") != "remote":
        return None
    source_type = row.get("source_type")
    return source_type if source_type in ("bigquery", "databricks") else None


# §16 -- a failing policy's raw engine message can quote literal values and
# identifiers straight out of the policy body, which is why ``PolicyError``
# deliberately carries no engine detail. The two admin previews were the one
# place that detail still reached a response (``f"policy_preview_failed:
# {exc}"``, and ``str(exc)`` per failing group). It goes to the server log
# instead; the caller gets a table-scoped message and a coarse reason class
# (#1979, security review).
_POLICY_PREVIEW_REASONS = {
    "CatalogException": "catalog_error",
    "BinderException": "binder_error",
    "ConversionException": "conversion_error",
    "InvalidInputException": "invalid_input",
    "ParserException": "parse_error",
    "ParseError": "parse_error",
    "OutOfMemoryException": "resource_error",
    "PermissionException": "permission_error",
}


def _policy_preview_failure_reason(exc: Exception) -> str:
    """A coarse class for WHY the preview failed, drawn from a closed
    vocabulary keyed on the exception TYPE -- never on its message, so no
    policy-body text can ride along."""
    from connectors.bigquery.access import BqAccessError

    if isinstance(exc, BqAccessError) and isinstance(getattr(exc, "kind", None), str):
        return exc.kind
    return _POLICY_PREVIEW_REASONS.get(type(exc).__name__, "execution_error")


def _policy_preview_failed_detail(exc: Exception, *, table_id: str, group: str | None = None) -> str:
    """The one message both previews return when executing a policy body
    fails -- table-scoped, engine-text-free, and logged in full server-side
    so an operator loses nothing."""
    reason = _policy_preview_failure_reason(exc)
    logger.warning(
        "access-policy preview failed for table %s (%s)%s: %s",
        table_id,
        reason,
        f" as group {group!r}" if group else "",
        exc,
    )
    return (
        f"policy_preview_failed: the access policy for table {table_id!r} could not be "
        f"evaluated ({reason}); the engine's own message is in the server log, not in "
        "this response, because it can quote values out of the policy body"
    )


POLICY_PREVIEW_PASSTHROUGH_HINT = "preview runs under the service identity; not available in passthrough — run agnes query (or ask in chat) as that user"


def _policy_preview_local_view_unavailable(row: dict) -> str | None:
    """Why an admin preview cannot run against this table at all, or ``None``.

    Both previews below execute the policy body on the server's LOCAL
    read-only analytics connection (``get_analytics_db_readonly``). A
    ``query_mode='remote'`` Databricks row only has a local view there when
    the experimental Unity Catalog ATTACH is enabled -- otherwise
    ``connectors/databricks/extract_init.py::rebuild_from_registry`` writes
    no view at all and the first ``SELECT COUNT(*)`` fails with an opaque
    "Table with name ... does not exist" catalog error that says nothing
    about the actual cause.

    Live analyst reads are untouched either way; they never come through
    here.
    """
    if row.get("query_mode") != "remote" or row.get("source_type") != "databricks":
        return None

    from connectors.databricks.attach import attach_enabled

    if attach_enabled():
        return None
    return (
        "the admin preview executes the policy on the server's local analytics view, and a "
        "Databricks `remote` table only has one when `data_source.databricks.attach_enabled` "
        "(the experimental Unity Catalog attach) is on. Live analyst reads are unaffected -- "
        "they run natively on the SQL warehouse through the same transpiled policy; enable the "
        "attach to preview here, or preview the policy against a `materialized` copy of the table"
    )


def _policy_preview_mapping_warning(
    policy_sql: str,
    *,
    table_id: str | None = None,
    table_name: str | None = None,
) -> str | None:
    """review plan P2.6 -- an empty/never-synced ``policy_mapping`` table
    behind a ``JOIN`` reads, from a live query, as an ordinary empty
    result: indistinguishable from "you legitimately have no data"
    (``docs/table-access-policies.md``, "The empty-mapping trap").
    ``GET /api/me/effective-access`` already names this explicitly via
    ``reason: mapping_empty`` and ``POST /api/query`` via
    ``policy_mapping_empty``, but neither is a surface an admin authoring a
    policy has open. This calls the SAME shared check both of those use
    (``src.access_policy.raise_if_policy_mapping_empty``) rather than
    re-deriving the condition, so the three surfaces cannot drift apart.
    Surfacing it here means a suspiciously-low ``rows_visible`` in THIS
    preview carries its own explanation inline, rather than sending the
    admin to check effective-access by hand. Best-effort: any failure other
    than the named condition is swallowed -- this is a hint, not a new
    failure mode for the preview itself.

    ``table_id``/``table_name`` name the PROTECTED table and are passed
    straight through, so the policy's own mandatory ``FROM <itself>`` is
    never warned about when that table is also marked
    ``policy_mapping=True`` and simply has no rows yet -- the same
    exclusion the live-query and effective-access surfaces apply, because
    all three call this one helper (#1979, review follow-up).
    """
    from src.access_policy import PolicyMappingEmpty, raise_if_policy_mapping_empty

    try:
        raise_if_policy_mapping_empty(policy_sql, table_id=table_id, table_name=table_name)
    except PolicyMappingEmpty as exc:
        return str(exc)
    except Exception:
        return None
    return None


def _policy_preview_run_persona(
    analytics_conn,
    policy_sql: str,
    table_name: str,
    referenced: set,
    *,
    alias_names: tuple[str, ...] = (),
    persona_user_id: str | None,
    persona_user_email: str | None,
    persona_groups: list[str],
) -> dict[str, Any]:
    """One persona's slice of a policy body -- the COUNT and the before/
    after bounded sample -- factored out of ``preview_table_policy`` so the
    persona-matrix endpoint (design doc §13.1, issue #2147) can run the
    exact same primitive once per persona instead of duplicating the
    CTE-redirect/sampling logic (``_policy_preview_samples``) a second time.

    Every caller has already: resolved ``policy_sql``, run the
    mapping-empty and pattern-position refusals, and computed ``referenced``
    (``_policy_preview_variable_usage``) -- this only binds ONE persona's
    values and runs the live queries.
    """
    params: dict[str, Any] = {}
    if "user_email" in referenced:
        params["user_email"] = persona_user_email
    if "user_id" in referenced:
        params["user_id"] = persona_user_id
    if "user_groups" in referenced:
        params["user_groups"] = persona_groups

    from src.sql_ident import quote_ident

    count_prelude = _policy_preview_alias_prelude(alias_names, quote_ident(table_name))
    rows_visible = analytics_conn.execute(
        f"{count_prelude}SELECT COUNT(*) FROM ({policy_sql}) AS __agnes_policy_preview__",
        params,
    ).fetchone()[0]
    # Slice 2 (§13.1 before/after): the policied slice AND the RAW sample
    # the authoring admin (god-mode) may see, so the UI can diff them --
    # struck-through dropped rows, real->masked cells. Both must cover the
    # SAME bounded rows or the diff pairs unrelated rows; `_policy_preview_
    # samples` arranges that (and says so via `comparable`) on ONE bounded
    # read.
    sample_rows, base_sample_rows, base_sample_comparable = _policy_preview_samples(
        analytics_conn, table_name, policy_sql, params, alias_names
    )
    return {
        "rows_visible": int(rows_visible),
        "sample_rows": _sanitize_for_json(sample_rows),
        "base_sample_rows": _sanitize_for_json(base_sample_rows),
        "base_sample_comparable": bool(base_sample_comparable),
    }


class PolicyPreviewColumn(BaseModel):
    name: str
    hidden: bool = False


class PolicyTranspiled(BaseModel):
    dialect: str
    relation_sql: str


class PolicyNativeExecution(BaseModel):
    dialect: str
    estimated_bytes: int | None
    estimate_source: Literal["dry_run", "unknown"] = "dry_run"
    object_type: str | None = None
    count_filter_column: str | None = None
    bytes_billed: int
    job_ids: list[str] = []
    sample_method: Literal["tablesample", "limit", "partition_days"] | None = None
    sample_percent: float | None = None
    sample_skipped_reason: (
        Literal[
            "identity_only_policy",
            "sampling_unsupported",
            "no_partitioned_window",
            "window_too_expensive",
            "window_price_unknown",
            "window_failed",
        ]
        | None
    ) = None
    sample_column: str | None = None
    sample_days: list[str] = []


PolicyRowVerdict = Literal["all_rows", "no_rows", "some_rows"]


class PolicyPreviewResponse(BaseModel):
    columns: list[PolicyPreviewColumn]
    sample_rows: list[dict[str, Any]]
    base_sample_rows: list[dict[str, Any]]
    base_sample_comparable: bool
    rows_visible: int | None = None
    rows_total: int | None = None
    transpiled: PolicyTranspiled | None = None
    mapping_warning: str | None = None
    native_execution: PolicyNativeExecution | None = None
    row_verdict: PolicyRowVerdict | None = None


class PolicyGroupPreview(BaseModel):
    group: str
    rows_visible: int | None = None
    error: str | None = None
    row_verdict: PolicyRowVerdict | None = None


class PolicyPreviewGroupsResponse(BaseModel):
    rows_total: int | None = None
    groups: list[PolicyGroupPreview]
    mapping_warning: str | None = None
    native_execution: PolicyNativeExecution | None = None


class PolicyRevision(BaseModel):
    id: str | int
    saved_at: datetime
    saved_by: str | None = None
    policy_sql: str | None = None
    policy_note: str | None = None
    policy_mapping: bool = False
    cleared: bool


class PolicyRevisionsResponse(BaseModel):
    table_id: str
    count: int
    limit: int
    revisions: list[PolicyRevision]


class PolicyBuilderColumn(BaseModel):
    name: str
    type: str
    samples: list[str] = []
    distinct: int | None = None
    pii: bool = False


class PolicyBuilderColumnsResponse(BaseModel):
    columns: list[PolicyBuilderColumn]
    mapping_tables: list[str] = []
    eligible: bool
    schema_available: bool
    columns_error: str | None = None
    profiling: bool = False


class PolicyCompileResponse(BaseModel):
    sql: str
    warnings: list[str] = []


@router.post("/registry/{table_id}/policy/preview", response_model=PolicyPreviewResponse)
# Both preview handlers are plain `def` on purpose: they run synchronous
# DuckDB (and, for a remote table, engine-attached) COUNT/sample queries --
# the all-groups sweep once per group -- so as `async def` they would block
# the event loop for every other request until the sweep finished. FastAPI
# runs a sync route in its threadpool instead (#1979, review follow-up).
def preview_table_policy(
    table_id: str,
    request: PolicyPreviewRequest,
    user: dict = Depends(require_admin_all_surface),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    bq: BqAccess = Depends(get_bq_access),
):
    """Run a stored or candidate access policy as a chosen persona and
    report what it does (design doc §13.1) — the single-persona primitive
    admins use to check a policy before trusting it, and that Task 15's
    admin-UI matrix (multiple personas, union/overlap) is built from
    repeated calls to.

    Deliberately does NOT route through ``policied_relation``'s admin-bypass
    path (§12): that bypass exists for LIVE reads, where "is this caller
    exempt from filtering" is a real authorization decision keyed off the
    CALLING admin's own credential surface. A preview's entire point is
    "what would THIS CHOSEN persona see", independent of who is asking for
    it — so identity/groups are resolved directly from the request (or, for
    ``as_user``, from that user's own live membership), never from the
    calling admin's principal.

    Gated by ``require_admin_all_surface``, not plain ``require_admin``
    (#1979, security review): this route hands back policy CONTENT with no
    per-table grant check and no policy rewrite standing behind it, so its
    admin gate is the ONLY thing between the caller and unpolicied data --
    the same shape K2 fixed on ``POST /api/query/hybrid``. A
    ``surface='stack'`` admin PAT (the ``agnes init`` default, deliberately
    filtered like an analyst everywhere else) is refused here; a browser
    session or a full-surface PAT is not.

    Every preview is audited (§13.1: "it shows one person another person's
    slice, and 'who looked at whose data, when' is the first question asked
    after an incident").
    """
    from src.sql_ident import quote_ident

    row = table_registry_repo().get(table_id)
    if not row:
        raise HTTPException(status_code=404, detail="Table not found")
    refuse_unsupported_bigquery_path(user, hint=POLICY_PREVIEW_PASSTHROUGH_HINT, row=row)

    if request.as_user and request.as_groups is not None:
        raise HTTPException(
            status_code=422,
            detail=(
                "policy_preview_persona_conflict: choose one persona selector -- "
                "as_user (an existing user) OR as_groups (an ad-hoc group set), not both"
            ),
        )
    if not request.as_user and request.as_groups is None:
        raise HTTPException(
            status_code=422,
            detail=(
                "policy_preview_persona_required: identify a persona to preview as -- "
                "as_user (an existing user) or as_groups (an ad-hoc group set)"
            ),
        )

    is_candidate = request.sql is not None
    policy_sql = request.sql if is_candidate else row.get("access_policy_sql")
    if not policy_sql:
        raise HTTPException(
            status_code=422,
            detail=(
                "policy_preview_no_policy: this table has no stored access policy, and "
                "no candidate `sql` was given to preview"
            ),
        )

    if is_candidate:
        from src.access_policy_validate import PolicyValidationError, validate_policy_sql

        mapping_table_names = {
            r["name"] for r in table_registry_repo().list_all() if r.get("policy_mapping") and r.get("name")
        }
        try:
            validate_policy_sql(
                policy_sql,
                table_id=table_id,
                table_name=row.get("name") or table_id,
                mapping_table_names=mapping_table_names,
                for_remote=(row.get("query_mode") == "remote"),
                view_name=view_name_for_registry_row(row),
            )
        except PolicyValidationError as e:
            raise HTTPException(status_code=422, detail=f"{e.reason}: {e.detail}") from e

    # K1-sweep finding 3 (#1979): a `query_mode='remote'` table on a
    # transpiling engine does NOT execute the DuckDB-dialect text above on a
    # live read -- it executes that body TRANSPILED to the engine's own SQL
    # (`_bq_policied_execution_sql` for BigQuery, `_databricks_policy_resolver`
    # for Databricks; see `app/api/query.py`). Showing the DuckDB text alone
    # here would preview SQL that never actually runs for these two engines.
    # `_policy_preview_dialect` decides which (if any) -- `None` for
    # local/materialized tables and for remote Snowflake, whose live reads
    # stay on the `dialect="duckdb"` arm (`_transpile_policy_to_snowflake`'s
    # own docstring), so a Snowflake-transpiled block here would show a body
    # that likewise never executes.
    transpiled = None
    preview_dialect = _policy_preview_dialect(row)
    if preview_dialect is not None:
        from src.access_policy import PolicyError, transpile_policy_sql

        try:
            transpiled_sql = transpile_policy_sql(policy_sql, table_id=table_id, dialect=preview_dialect)
        except PolicyError:
            # Fail-soft (§16: no engine detail leaked): a CANDIDATE body on
            # a currently-remote table is already caught earlier by
            # `validate_policy_sql`'s `for_remote` transpile check above, so
            # this branch is mainly the STORED-policy case -- a body saved
            # while the table was still local/server_only (never checked
            # against `for_remote=True`) whose table was later switched to
            # `query_mode='remote'` without the SQL itself being re-saved.
            # Surfacing it here, inline, beats discovering it as the first
            # live analyst's `500 policy_error`.
            raise HTTPException(
                status_code=422,
                detail=(
                    f"policy_preview_transpile_failed: this policy body does not transpile to "
                    f"{preview_dialect} SQL, which is what a live read of this remote table actually runs"
                ),
            )
        transpiled = {"dialect": preview_dialect, "relation_sql": transpiled_sql}

    # Persona resolution -- exactly one of as_user / as_groups was required
    # above, so exactly one branch below runs. This MUST run before the
    # mapping-empty short-circuit below: an `as_user` that does not resolve
    # to a real user is a 404 regardless of the table's mapping state, and
    # the previous ordering let an empty mapping table mask that 404 behind
    # a 200 `mapping_warning` response for a persona that was never valid.
    if request.as_user:
        from src.repositories import user_group_members_repo, users_repo

        target = users_repo().get_by_id(request.as_user) or users_repo().get_by_email(request.as_user)
        if not target:
            raise HTTPException(status_code=404, detail=f"user_not_found: no such user {request.as_user!r}")
        persona_user_id, persona_user_email = target["id"], target["email"]
        persona_groups = user_group_members_repo().list_group_names_for_user(persona_user_id)
    else:
        persona_user_id, persona_user_email = None, None
        persona_groups = list(request.as_groups)

    # P2.6 -- checked BEFORE execution, not just added to the response: a
    # mapping table that never synced at all has no view in the analytics
    # connection, so the live queries below would crash on "table does not
    # exist" instead of explaining why. Mirrors GET /api/me/effective-access's
    # mapping_empty short-circuit (§15.1) for the same condition. Persona
    # resolution above already ran, so this is only reached for a persona
    # that resolves cleanly (an existing `as_user`, or any `as_groups`).
    mapping_warning = _policy_preview_mapping_warning(policy_sql, table_id=table_id, table_name=row.get("name"))
    if mapping_warning:
        # Finding B (follow-up review of PR #2023) -- this early return skips
        # every live query below, but it is still a preview that shows one
        # persona's (attempted) slice, so it owes the same audit row the
        # success path writes further down. `log_safe` (never raises) rather
        # than `audit_repo().log` directly: an audit-write failure here must
        # not turn an otherwise-clean 200 into a 500.
        log_safe(
            user_id=user.get("id"),
            action="access_policy.preview",
            resource=table_id,
            params=_sanitize_for_audit(
                {
                    "as_user": request.as_user,
                    "as_groups": request.as_groups,
                    "candidate_sql": request.sql,
                    "mapping_warning": True,
                }
            ),
        )
        return {
            "columns": [],
            "sample_rows": [],
            "base_sample_rows": [],
            "base_sample_comparable": True,
            "rows_visible": None,
            "rows_total": None,
            "transpiled": transpiled,
            "mapping_warning": mapping_warning,
        }

    preview_unavailable = _policy_preview_local_view_unavailable(row)
    if preview_unavailable:
        raise HTTPException(
            status_code=422,
            detail=f"policy_preview_remote_unsupported: {preview_unavailable}",
        )

    referenced = _policy_preview_bound_variables(policy_sql, table_id)

    native = _policy_preview_native(row, user, bq, policy_sql, referenced)
    if native is not None:
        from app.api.access_policy_native_preview import NativePersona

        persona = NativePersona(
            label=request.as_user or ", ".join(persona_groups),
            user_id=persona_user_id,
            user_email=persona_user_email,
            groups=persona_groups,
        )
        outcome = _policy_preview_native_run(native, [persona], table_id=table_id)
        persona_outcome = outcome.personas[0]
        log_safe(
            user_id=user.get("id"),
            action="access_policy.preview",
            resource=table_id,
            params=_sanitize_for_audit(
                {
                    "as_user": request.as_user,
                    "as_groups": request.as_groups,
                    "candidate_sql": request.sql,
                    "rows_visible": int(persona_outcome.rows_visible),
                    "rows_total": int(outcome.rows_total),
                    "native": "bigquery",
                    "estimated_bytes": outcome.estimated_bytes,
                    "bytes_billed": outcome.bytes_billed,
                }
            ),
        )
        return {
            "columns": _policy_preview_native_columns(table_id, row, conn, bq, outcome.columns),
            "sample_rows": _sanitize_for_json(persona_outcome.sample_rows),
            "base_sample_rows": _sanitize_for_json(outcome.base_sample_rows),
            "base_sample_comparable": bool(persona_outcome.base_sample_comparable),
            "rows_visible": int(persona_outcome.rows_visible),
            "rows_total": int(outcome.rows_total),
            "transpiled": transpiled,
            "mapping_warning": mapping_warning,
            "native_execution": outcome.execution(),
            "row_verdict": persona_outcome.row_verdict,
        }

    from src.access_policy_validate import PolicyValidationError, probe_policy
    from src.db import get_analytics_db_readonly

    analytics_conn = get_analytics_db_readonly()
    try:
        try:
            probed_columns = probe_policy(policy_sql, table_id, analytics_conn)
        except PolicyValidationError as e:
            raise HTTPException(status_code=422, detail=f"{e.reason}: {e.detail}") from e

        # Same schema source as the builder's column picker
        # (`_policy_builder_schema_columns`) — a bare local DESCRIBE only
        # resolves for a table with a view already built in the shared
        # analytics connection, so a genuinely remote/never-synced table
        # used to report zero base columns here, which made every probed
        # column look "hidden" instead of simply new.
        base_columns, _base_columns_error = _policy_builder_schema_columns(table_id, row, conn, bq)
        base_names = [c["name"] for c in base_columns]
        probed_names = {c["name"] for c in probed_columns}
        columns = [{"name": name, "hidden": name not in probed_names} for name in base_names]
        for probed_col in probed_columns:
            if probed_col["name"] not in base_names:
                columns.append({"name": probed_col["name"], "hidden": False})

        try:
            view_name, alias_names = _policy_preview_names(row)
            rows_total = analytics_conn.execute(f"SELECT COUNT(*) FROM {quote_ident(view_name)}").fetchone()[0]
            persona_result = _policy_preview_run_persona(
                analytics_conn,
                policy_sql,
                view_name,
                referenced,
                alias_names=alias_names,
                persona_user_id=persona_user_id,
                persona_user_email=persona_user_email,
                persona_groups=persona_groups,
            )
        except Exception as exc:
            raise HTTPException(status_code=422, detail=_policy_preview_failed_detail(exc, table_id=table_id)) from exc
    finally:
        analytics_conn.close()

    rows_visible = persona_result["rows_visible"]
    sample_rows = persona_result["sample_rows"]
    base_sample_rows = persona_result["base_sample_rows"]
    base_sample_comparable = persona_result["base_sample_comparable"]

    audit_repo().log(
        user_id=user.get("id"),
        action="access_policy.preview",
        resource=table_id,
        params=_sanitize_for_audit(
            {
                "as_user": request.as_user,
                "as_groups": request.as_groups,
                "candidate_sql": request.sql,
                "rows_visible": int(rows_visible),
                "rows_total": int(rows_total),
            }
        ),
    )

    return {
        "columns": columns,
        "sample_rows": sample_rows,
        "base_sample_rows": base_sample_rows,
        # False = the two samples are NOT guaranteed to cover the same rows,
        # so the UI must render the policied slice on its own rather than a
        # row-by-row before/after diff.
        "base_sample_comparable": bool(base_sample_comparable),
        "rows_visible": int(rows_visible),
        "rows_total": int(rows_total),
        # `None` for local/materialized tables and for remote Snowflake
        # (§ K1-sweep finding 3 above) -- present only for a remote
        # BigQuery/Databricks table, where it is what the live read
        # actually executes. `relation_sql` never carries a bound VALUE --
        # only the SAME `$name`/`@name`/`:name` markers the live resolver
        # sends, so this is safe to render verbatim.
        "transpiled": transpiled,
        # Always None here -- the check above already returned early when it
        # was set, before any of these live queries ran.
        "mapping_warning": mapping_warning,
    }


class PolicyPreviewGroupsRequest(BaseModel):
    """Body for ``POST /registry/{table_id}/policy/preview-groups`` (review
    plan P1.4). ``sql`` is optional, same meaning as
    :class:`PolicyPreviewRequest` -- omitted previews the stored policy,
    given previews a candidate body first.
    """

    sql: str | None = None


@router.post("/registry/{table_id}/policy/preview-groups", response_model=PolicyPreviewGroupsResponse)
def preview_table_policy_all_groups(
    table_id: str,
    request: PolicyPreviewGroupsRequest,
    user: dict = Depends(require_admin_all_surface),
    bq: BqAccess = Depends(get_bq_access),
):
    """Batch single-group preview across every real group in the instance.

    ``preview_table_policy`` above already lets an admin check one persona
    at a time; a policy that branches on ``$user_groups`` with a ``CASE``
    (the documented "missing ``ELSE``" bug class -- see
    ``docs/table-access-policies.md``'s "Row filtering" section) needs every
    group checked before anyone trusts it, and doing that one API call per
    group by hand is exactly the friction that lets the bug slip through.
    This runs the SAME policy once per real ``user_groups`` row and reports
    ``rows_visible``/``rows_total`` for each in one response.

    Deliberately cheaper than the full persona-matrix TODO left in
    ``preview_table_policy``'s docstring (union coverage + pairwise overlap
    across every distinct group-set real users actually hold, which needs a
    "list the distinct group-sets of users with access to this table"
    primitive that does not exist yet): this previews one group at a time,
    never a combination, and only counts rows -- no sample-row
    materialization -- so it stays a single cheap ``COUNT(*)`` per group.

    Gated by ``require_admin_all_surface``, not plain ``require_admin``
    (#1979, security review): it reports per-group visibility over the table's real rows with no per-table grant check and no
    policy rewrite standing behind it, so its admin gate is the ONLY thing
    between the caller and unpolicied data -- the same shape K2 fixed on
    ``POST /api/query/hybrid``. A ``surface='stack'`` admin PAT (the
    ``agnes init`` default, deliberately filtered like an analyst everywhere
    else) is refused here; a browser session or a full-surface PAT is not.
    """
    from src.access_policy_validate import PolicyValidationError, validate_policy_sql
    from src.db import get_analytics_db_readonly
    from src.repositories import user_groups_repo
    from src.sql_ident import quote_ident

    row = table_registry_repo().get(table_id)
    if not row:
        raise HTTPException(status_code=404, detail="Table not found")
    refuse_unsupported_bigquery_path(user, hint=POLICY_PREVIEW_PASSTHROUGH_HINT, row=row)

    is_candidate = request.sql is not None
    policy_sql = request.sql if is_candidate else row.get("access_policy_sql")
    if not policy_sql:
        raise HTTPException(
            status_code=422,
            detail=(
                "policy_preview_no_policy: this table has no stored access policy, and "
                "no candidate `sql` was given to preview"
            ),
        )

    mapping_table_names = {
        r["name"] for r in table_registry_repo().list_all() if r.get("policy_mapping") and r.get("name")
    }
    try:
        validate_policy_sql(
            policy_sql,
            table_id=table_id,
            table_name=row.get("name") or table_id,
            mapping_table_names=mapping_table_names,
            for_remote=(row.get("query_mode") == "remote"),
            view_name=view_name_for_registry_row(row),
        )
    except PolicyValidationError as e:
        raise HTTPException(status_code=422, detail=f"{e.reason}: {e.detail}") from e

    # P2.6 -- checked before running a COUNT per group: a mapping table
    # that never synced at all has no view to query, so every group would
    # otherwise report the same "table does not exist" error individually
    # instead of one explanation up front.
    mapping_warning = _policy_preview_mapping_warning(policy_sql, table_id=table_id, table_name=row.get("name"))
    if mapping_warning:
        # Finding B (follow-up review of PR #2023) -- same reasoning as the
        # single-persona preview's early return above: still audited, just
        # without the per-group results the live sweep below would produce.
        log_safe(
            user_id=user.get("id"),
            action="access_policy.preview_groups",
            resource=table_id,
            params=_sanitize_for_audit({"candidate_sql": request.sql, "mapping_warning": True}),
        )
        return {"rows_total": None, "groups": [], "mapping_warning": mapping_warning}

    referenced = _policy_preview_bound_variables(policy_sql, table_id)

    preview_unavailable = _policy_preview_local_view_unavailable(row)
    if preview_unavailable:
        raise HTTPException(
            status_code=422,
            detail=f"policy_preview_remote_unsupported: {preview_unavailable}",
        )

    group_names = [g["name"] for g in user_groups_repo().list_all()]

    native = _policy_preview_native(row, user, bq, policy_sql, referenced)
    if native is not None:
        from app.api.access_policy_native_preview import NativePersona

        outcome = _policy_preview_native_run(
            native,
            [NativePersona(label=g, groups=[g]) for g in group_names],
            table_id=table_id,
            with_samples=False,
            continue_on_persona_error=True,
        )
        log_safe(
            user_id=user.get("id"),
            action="access_policy.preview_groups",
            resource=table_id,
            params=_sanitize_for_audit(
                {
                    "candidate_sql": request.sql,
                    "groups": group_names,
                    "native": "bigquery",
                    "estimated_bytes": outcome.estimated_bytes,
                    "bytes_billed": outcome.bytes_billed,
                }
            ),
        )
        return {
            "rows_total": int(outcome.rows_total),
            "groups": [
                {
                    "group": g,
                    "rows_visible": None if r.error is not None else int(r.rows_visible or 0),
                    "error": (
                        _policy_preview_failed_detail(r.error, table_id=table_id, group=g)
                        if r.error is not None
                        else None
                    ),
                    "row_verdict": r.row_verdict,
                }
                for g, r in zip(group_names, outcome.personas)
            ],
            "mapping_warning": mapping_warning,
            "native_execution": outcome.execution(),
        }

    analytics_conn = get_analytics_db_readonly()
    try:
        try:
            view_name, alias_names = _policy_preview_names(row)
            rows_total = analytics_conn.execute(f"SELECT COUNT(*) FROM {quote_ident(view_name)}").fetchone()[0]
        except Exception as exc:
            raise HTTPException(status_code=422, detail=_policy_preview_failed_detail(exc, table_id=table_id)) from exc

        results = []
        for group_name in group_names:
            # No screen on the group NAME itself: a bound parameter is a
            # value in every position the pattern check above leaves
            # standing, so a group called `sales_cz` previews exactly as it
            # reads (#1979 -- the live resolver stopped refusing those too).
            params: dict[str, Any] = {}
            if "user_email" in referenced:
                params["user_email"] = None
            if "user_id" in referenced:
                params["user_id"] = None
            if "user_groups" in referenced:
                params["user_groups"] = [group_name]
            try:
                rows_visible = analytics_conn.execute(
                    f"{_policy_preview_alias_prelude(alias_names, quote_ident(view_name))}"
                    f"SELECT COUNT(*) FROM ({policy_sql}) AS __agnes_policy_preview__",
                    params,
                ).fetchone()[0]
            except Exception as exc:
                results.append(
                    {
                        "group": group_name,
                        "rows_visible": None,
                        "error": _policy_preview_failed_detail(exc, table_id=table_id, group=group_name),
                    }
                )
                continue
            results.append({"group": group_name, "rows_visible": int(rows_visible), "error": None})
    finally:
        analytics_conn.close()

    log_safe(
        user_id=user.get("id"),
        action="access_policy.preview_groups",
        resource=table_id,
        params=_sanitize_for_audit({"candidate_sql": request.sql, "groups": group_names}),
    )

    return {
        "rows_total": int(rows_total),
        "groups": results,
        # Always None here -- the check above already returned early when it
        # was set, before any of these live queries ran.
        "mapping_warning": mapping_warning,
    }


class PolicyPreviewMatrixRequest(BaseModel):
    """Body for ``POST /registry/{table_id}/policy/preview-matrix`` (design
    doc §13.1 "The preview is a matrix, not a run"; issue #2147, backlog
    item 18). ``sql`` is optional, same meaning as :class:`PolicyPreviewRequest`
    -- omitted previews the stored policy, given previews a candidate body
    first.

    ``personas`` picks which persona families populate the matrix:
    ``group_sets`` (the distinct group-sets real users who can reach this
    table actually hold), ``policy_groups`` (each group literal the policy
    body itself names, plus the empty group set), or ``both`` (default).

    ``limit`` bounds how many distinct ``group_sets`` personas are
    enumerated -- see ``_POLICY_PREVIEW_MATRIX_MAX_GROUP_SETS`` for the
    absolute ceiling a caller can never raise past.
    """

    sql: str | None = None
    personas: Literal["group_sets", "policy_groups", "both"] = "both"
    limit: int | None = None


# §13.1: "enumerates the distinct group-sets among users who can access the
# table (bounded by group-sets, not users)". Bounding by SETS rather than by
# how many users are scanned means an instance with many users but few real
# group combinations pays no penalty, while one with many ad-hoc per-user
# combinations cannot turn a single preview into an unbounded response --
# enumeration keeps scanning past the cap only long enough to notice a
# DIFFERENT set exists (`truncated`), never to grow the returned list.
_POLICY_PREVIEW_MATRIX_MAX_GROUP_SETS = 50


def _policy_preview_group_set_personas(table_id: str, *, max_group_sets: int) -> tuple[list[list[str]], bool]:
    """``(group_sets, truncated)`` -- the missing primitive
    ``preview_table_policy_all_groups``'s own docstring names: "list the
    distinct group-sets of users with access to this table".

    One entry per DISTINCT sorted tuple of live group names held by an
    active, non-admin user for whom ``can_access_table`` is true. Never an
    admin persona (§13.1 task instructions) -- an admin's live read bypasses
    the policy entirely (§12), so previewing "as" one would show a slice the
    admin bypass makes irrelevant to check; excluded even though this
    preview never itself routes through the bypass, same reasoning
    ``preview_table_policy``/``preview_table_policy_all_groups`` document for
    not using ``policied_relation``'s admin path.
    """
    from app.auth.access import is_user_admin
    from src.rbac import can_access_table

    seen: dict[tuple[str, ...], list[str]] = {}
    truncated = False
    for u in users_repo().list_all():
        if u.get("active") is False:
            continue
        if is_user_admin(u["id"]):
            continue
        if not can_access_table(u, table_id):
            continue
        groups = tuple(sorted(user_group_members_repo().list_group_names_for_user(u["id"])))
        if groups in seen:
            continue
        if len(seen) >= max_group_sets:
            truncated = True
            continue
        seen[groups] = list(groups)
    return list(seen.values()), truncated


def _policy_preview_referenced_group_literals(policy_sql: str) -> list[str]:
    """Group-name literals the policy body itself compares ``$user_groups``
    against -- an sqlglot AST walk, never regex (a policy body is untrusted-
    ish admin-authored SQL, and matching structure rather than substrings is
    the same discipline the rest of this module already applies to it).

    Covers the three shapes ``docs/table-access-policies.md``'s
    "group-membership idiom" documents: ``list_contains($user_groups, 'x')``
    and ``ARRAY_CONTAINS($user_groups, 'x')`` both parse to the same
    ``exp.ArrayContains`` node under sqlglot's duckdb dialect (verified
    empirically -- there is no separate ``ARRAY_CONTAINS`` node), and an
    ``IN`` comparison naming ``$user_groups`` on either side (``$user_groups
    IN ('a', 'b')`` or the reverse, ``'a' IN (SELECT unnest($user_groups))``
    the "not rejected but no reason to use it" unnest form documents).
    """
    import sqlglot
    from sqlglot import exp

    try:
        statement = sqlglot.parse_one(policy_sql, read="duckdb")
    except Exception:
        return []
    if statement is None:
        return []

    def _is_user_groups_placeholder(node: exp.Expression | None) -> bool:
        return isinstance(node, exp.Placeholder) and node.name == "user_groups"

    def _string_literal(node: exp.Expression | None) -> str | None:
        return node.this if isinstance(node, exp.Literal) and node.is_string else None

    names: set = set()

    for call in statement.find_all(exp.ArrayContains):
        a, b = call.this, call.expression
        lit = (
            _string_literal(b)
            if _is_user_groups_placeholder(a)
            else (_string_literal(a) if _is_user_groups_placeholder(b) else None)
        )
        if lit:
            names.add(lit)

    for in_expr in statement.find_all(exp.In):
        this = in_expr.this
        candidates = in_expr.expressions or []
        if _is_user_groups_placeholder(this):
            # `$user_groups IN ('a', 'b')`
            for c in candidates:
                lit = _string_literal(c)
                if lit:
                    names.add(lit)
            continue
        lit = _string_literal(this)
        if lit is None:
            continue
        # `'a' IN (...)` -- only a group-membership check if `$user_groups`
        # appears somewhere on the right-hand side, either as a sibling
        # literal-list member or (the "unnest" idiom the docs name) nested
        # inside the `query`/`expressions` subtree via UNNEST/EXPLODE.
        if any(_is_user_groups_placeholder(c) for c in candidates) or any(
            _is_user_groups_placeholder(p) for p in in_expr.find_all(exp.Placeholder)
        ):
            names.add(lit)

    return sorted(names)


@router.post("/registry/{table_id}/policy/preview-matrix")
# Same threadpool reasoning as the two preview handlers above: this fans out
# into several synchronous DuckDB queries (one persona at a time) plus, for
# `group_sets` personas, a `can_access_table` check per active user, so it
# stays a plain `def` route.
def preview_table_policy_matrix(
    table_id: str,
    request: PolicyPreviewMatrixRequest,
    user: dict = Depends(require_admin_all_surface),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    bq: BqAccess = Depends(get_bq_access),
):
    """The persona MATRIX (design doc §13.1 "The preview is a matrix, not a
    run"; issue #2147, backlog item 18) -- built from the SAME single-
    persona primitive ``preview_table_policy`` uses (``_policy_preview_run_
    persona``), run once per persona in the matrix instead of once for a
    single admin-chosen persona.

    A single-persona preview with a row count against the unfiltered total
    catches only the extremes -- 0 rows and all rows. The dangerous middle
    is invisible, and the permissive bug that actually happens (a ``CASE``
    on ``$user_groups`` with a missing branch falling through to the open
    arm) cannot be seen by previewing one persona. This enumerates the
    distinct group-sets among users who can actually reach the table
    (``_policy_preview_group_set_personas``) plus every group literal the
    policy body itself names (``_policy_preview_referenced_group_literals``,
    plus the empty group set) and reports, per persona, rows/columns, then
    two derived numbers: ``union_coverage`` (rows visible to >=1 persona vs
    the bounded sample -- 100% for every persona AND the union means the
    policy is a no-op) and ``pairwise_overlap`` (a non-zero overlap where a
    partitioning policy should show zero is the permissive bug, rendered).

    Row identity for both is BEST-EFFORT: no stable row key exists on this
    codebase's server side (the modal-side row-matcher §13.1 names is not
    implemented yet), so identity is the full tuple of a row's UNMASKED,
    UNHIDDEN ("visible") column values -- two rows with identical values in
    every visible column are indistinguishable here, and a column whose mask
    itself varies by persona (rare, but the allowlist does not forbid it)
    can under-count overlap for a row that is genuinely the same one. This
    never affects the row FILTERING result (``rows_visible``), only the
    union/overlap math layered on top of the bounded sample.

    Gated by ``require_admin_all_surface`` and audited
    (``access_policy.preview_matrix``), same reasoning as
    ``preview_table_policy``/``preview_table_policy_all_groups`` above: this
    hands back real row content for every enumerated persona with no
    per-table grant check and no policy rewrite standing behind it.
    """
    from src.sql_ident import quote_ident

    row = table_registry_repo().get(table_id)
    if not row:
        raise HTTPException(status_code=404, detail="Table not found")
    refuse_unsupported_bigquery_path(user, hint=POLICY_PREVIEW_PASSTHROUGH_HINT, row=row)

    if request.limit is not None and not (1 <= request.limit <= _POLICY_PREVIEW_MATRIX_MAX_GROUP_SETS):
        raise HTTPException(
            status_code=422,
            detail=(
                "policy_preview_matrix_limit_out_of_range: `limit` must be between 1 and "
                f"{_POLICY_PREVIEW_MATRIX_MAX_GROUP_SETS}"
            ),
        )
    max_group_sets = request.limit or _POLICY_PREVIEW_MATRIX_MAX_GROUP_SETS

    is_candidate = request.sql is not None
    policy_sql = request.sql if is_candidate else row.get("access_policy_sql")
    if not policy_sql:
        raise HTTPException(
            status_code=422,
            detail=(
                "policy_preview_no_policy: this table has no stored access policy, and "
                "no candidate `sql` was given to preview"
            ),
        )

    if is_candidate:
        from src.access_policy_validate import PolicyValidationError, validate_policy_sql

        mapping_table_names = {
            r["name"] for r in table_registry_repo().list_all() if r.get("policy_mapping") and r.get("name")
        }
        try:
            validate_policy_sql(
                policy_sql,
                table_id=table_id,
                table_name=row.get("name") or table_id,
                mapping_table_names=mapping_table_names,
                for_remote=(row.get("query_mode") == "remote"),
                view_name=view_name_for_registry_row(row),
            )
        except PolicyValidationError as e:
            raise HTTPException(status_code=422, detail=f"{e.reason}: {e.detail}") from e

    # K1-sweep finding 3 (#1979), same as `preview_table_policy` above: a
    # `query_mode='remote'` table on a transpiling engine does not execute
    # the DuckDB text below on a live read.
    transpiled = None
    preview_dialect = _policy_preview_dialect(row)
    if preview_dialect is not None:
        from src.access_policy import PolicyError, transpile_policy_sql

        try:
            transpiled_sql = transpile_policy_sql(policy_sql, table_id=table_id, dialect=preview_dialect)
        except PolicyError:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"policy_preview_transpile_failed: this policy body does not transpile to "
                    f"{preview_dialect} SQL, which is what a live read of this remote table actually runs"
                ),
            )
        transpiled = {"dialect": preview_dialect, "relation_sql": transpiled_sql}

    mapping_warning = _policy_preview_mapping_warning(policy_sql, table_id=table_id, table_name=row.get("name"))
    if mapping_warning:
        log_safe(
            user_id=user.get("id"),
            action="access_policy.preview_matrix",
            resource=table_id,
            params=_sanitize_for_audit(
                {"personas": request.personas, "candidate_sql": request.sql, "mapping_warning": True}
            ),
        )
        return {
            "rows_total": None,
            "personas": [],
            "union_coverage": None,
            "no_op": None,
            "pairwise_overlap": [],
            "identity_columns": [],
            "truncated": False,
            "transpiled": transpiled,
            "mapping_warning": mapping_warning,
        }

    preview_unavailable = _policy_preview_local_view_unavailable(row)
    if preview_unavailable:
        raise HTTPException(
            status_code=422,
            detail=f"policy_preview_remote_unsupported: {preview_unavailable}",
        )

    referenced = _policy_preview_bound_variables(policy_sql, table_id)

    native = _policy_preview_native(row, user, bq, policy_sql, referenced)
    if native is not None:
        return _preview_table_policy_matrix_native(
            native,
            table_id=table_id,
            row=row,
            request=request,
            user=user,
            conn=conn,
            bq=bq,
            policy_sql=policy_sql,
            max_group_sets=max_group_sets,
            transpiled=transpiled,
            mapping_warning=mapping_warning,
        )

    from src.access_policy_schema import masked_output_columns
    from src.access_policy_validate import PolicyValidationError, probe_policy
    from src.db import get_analytics_db_readonly

    analytics_conn = get_analytics_db_readonly()
    try:
        try:
            probed_columns = probe_policy(policy_sql, table_id, analytics_conn)
        except PolicyValidationError as e:
            raise HTTPException(status_code=422, detail=f"{e.reason}: {e.detail}") from e

        base_columns, _base_columns_error = _policy_builder_schema_columns(table_id, row, conn, bq)
        base_names = [c["name"] for c in base_columns]
        probed_names = {c["name"] for c in probed_columns}
        hidden_columns = sorted(name for name in base_names if name not in probed_names)
        masked_lower = masked_output_columns(policy_sql)
        masked_columns = sorted(name for name in probed_names if name.lower() in masked_lower)
        # Row identity for union/overlap (docstring above): columns that
        # survive from base to policied output UNCHANGED -- never hidden,
        # never masked. A column absent from this list is one this preview
        # cannot use to recognize "the same underlying row" across personas.
        identity_columns = [n for n in base_names if n not in hidden_columns and n not in masked_columns]

        try:
            view_name, alias_names = _policy_preview_names(row)
            rows_total = analytics_conn.execute(f"SELECT COUNT(*) FROM {quote_ident(view_name)}").fetchone()[0]
        except Exception as exc:
            raise HTTPException(status_code=422, detail=_policy_preview_failed_detail(exc, table_id=table_id)) from exc

        # The fixed universe union coverage is measured against -- read ONCE
        # here rather than trusting N independent per-persona base samples
        # (each `_policy_preview_run_persona` call below creates its own
        # per-request temp table) to happen to read the identical LIMIT
        # window every time.
        universe_cursor = analytics_conn.execute(
            f"SELECT * FROM {quote_ident(view_name)} LIMIT {_POLICY_PREVIEW_SAMPLE_LIMIT}"
        )
        universe_names = [d[0] for d in universe_cursor.description]
        universe_rows = [dict(zip(universe_names, r)) for r in universe_cursor.fetchall()]

        def _row_key(d: dict) -> tuple:
            return tuple(d.get(c) for c in identity_columns)

        universe_keys = {_row_key(r) for r in universe_rows}

        personas, truncated = _policy_preview_matrix_personas(
            table_id, policy_sql, families=request.personas, max_group_sets=max_group_sets
        )

        entries: list[dict[str, Any]] = []
        persona_visible_keys: list[set] = []
        for persona in personas:
            try:
                result = _policy_preview_run_persona(
                    analytics_conn,
                    policy_sql,
                    view_name,
                    referenced,
                    alias_names=alias_names,
                    persona_user_id=None,
                    persona_user_email=None,
                    persona_groups=persona["groups"],
                )
            except Exception as exc:
                raise HTTPException(
                    status_code=422, detail=_policy_preview_failed_detail(exc, table_id=table_id)
                ) from exc
            visible_keys = {_row_key(r) for r in result["sample_rows"]} & universe_keys
            persona_visible_keys.append(visible_keys)
            entries.append(
                {
                    "kind": persona["kind"],
                    "label": persona["label"],
                    "groups": persona["groups"],
                    "rows_visible": result["rows_visible"],
                    "rows_total": int(rows_total),
                    "hidden_columns": hidden_columns,
                    "masked_columns": masked_columns,
                    "sample_rows": result["sample_rows"],
                }
            )
    finally:
        analytics_conn.close()

    union_coverage, no_op, pairwise_overlap = _policy_preview_matrix_derived(
        entries, persona_visible_keys, universe_keys
    )

    log_safe(
        user_id=user.get("id"),
        action="access_policy.preview_matrix",
        resource=table_id,
        params=_sanitize_for_audit(
            {
                "personas": request.personas,
                "persona_count": len(entries),
                "candidate_sql": request.sql,
                "truncated": truncated,
            }
        ),
    )

    return {
        "rows_total": int(rows_total),
        "personas": entries,
        "union_coverage": union_coverage,
        "no_op": no_op,
        "pairwise_overlap": pairwise_overlap,
        "identity_columns": identity_columns,
        "truncated": truncated,
        "transpiled": transpiled,
        # Always None here -- the check above already returned early when it
        # was set, before any of these live queries ran.
        "mapping_warning": mapping_warning,
    }


def _preview_table_policy_matrix_native(
    native,
    *,
    table_id: str,
    row: dict,
    request: "PolicyPreviewMatrixRequest",
    user: dict,
    conn,
    bq: BqAccess,
    policy_sql: str,
    max_group_sets: int,
    transpiled,
    mapping_warning,
):
    from app.api.access_policy_native_preview import NativePersona
    from src.access_policy_schema import masked_output_columns

    personas, truncated = _policy_preview_matrix_personas(
        table_id, policy_sql, families=request.personas, max_group_sets=max_group_sets
    )
    outcome = _policy_preview_native_run(
        native,
        [NativePersona(label=p["label"], groups=list(p["groups"])) for p in personas],
        table_id=table_id,
    )

    base_columns, _base_columns_error = _policy_builder_schema_columns(table_id, row, conn, bq)
    base_names = [c["name"] for c in base_columns]
    probed_names = {c["name"] for c in outcome.columns}
    hidden_columns = sorted(name for name in base_names if name not in probed_names)
    masked_lower = masked_output_columns(policy_sql)
    masked_columns = sorted(name for name in probed_names if name.lower() in masked_lower)
    identity_columns = [n for n in base_names if n not in hidden_columns and n not in masked_columns]

    def _row_key(d: dict) -> tuple:
        return tuple(d.get(c) for c in identity_columns)

    universe_keys = {_row_key(r) for r in outcome.base_sample_rows}
    entries: list[dict[str, Any]] = []
    persona_visible_keys: list[set] = []
    for persona, result in zip(personas, outcome.personas):
        persona_visible_keys.append({_row_key(r) for r in result.sample_rows} & universe_keys)
        entries.append(
            {
                "kind": persona["kind"],
                "label": persona["label"],
                "groups": persona["groups"],
                "rows_visible": int(result.rows_visible),
                "rows_total": int(outcome.rows_total),
                "hidden_columns": hidden_columns,
                "masked_columns": masked_columns,
                "sample_rows": _sanitize_for_json(result.sample_rows),
                "row_verdict": result.row_verdict,
            }
        )
    union_coverage: float | None
    no_op: bool | None
    pairwise_overlap: list[dict[str, Any]] | None
    if outcome.has_sample:
        union_coverage, no_op, pairwise_overlap = _policy_preview_matrix_derived(
            entries, persona_visible_keys, universe_keys
        )
    else:
        union_coverage, pairwise_overlap = None, None
        no_op = (
            bool(entries) and all(e["rows_visible"] == e["rows_total"] for e in entries) if outcome.rows_total else None
        )

    log_safe(
        user_id=user.get("id"),
        action="access_policy.preview_matrix",
        resource=table_id,
        params=_sanitize_for_audit(
            {
                "personas": request.personas,
                "persona_count": len(entries),
                "candidate_sql": request.sql,
                "truncated": truncated,
                "native": "bigquery",
                "estimated_bytes": outcome.estimated_bytes,
                "bytes_billed": outcome.bytes_billed,
            }
        ),
    )

    return {
        "rows_total": int(outcome.rows_total),
        "personas": entries,
        "union_coverage": union_coverage,
        "no_op": no_op,
        "pairwise_overlap": pairwise_overlap,
        "identity_columns": identity_columns,
        "truncated": truncated,
        "transpiled": transpiled,
        "mapping_warning": mapping_warning,
        "native_execution": outcome.execution(),
    }


def _policy_builder_describe(name: str) -> list | None:
    """``DESCRIBE {name}`` on the read-only analytics connection -- the
    last-resort fallback for a name ``_policy_builder_schema_columns``
    below could not resolve any other way. Never trusts a caller-supplied
    name -- every caller resolves ``name`` from the registry row first,
    never from the URL/body.

    ``None`` when the DESCRIBE itself failed, which is NOT the same as a table
    with no columns: this runs on a fresh read-only analytics connection where a
    ``query_mode='remote'`` view's external catalog is not re-ATTACHed, so a
    failure here is the ordinary outcome for exactly the remote rows a policy is
    most often written for. Callers that report "no columns" to a human must be
    able to tell the two apart.
    """
    from src.db import get_analytics_db_readonly
    from src.sql_ident import quote_ident

    analytics_conn = get_analytics_db_readonly()
    try:
        try:
            return analytics_conn.execute(f"DESCRIBE {quote_ident(name)}").fetchall()
        except Exception:
            logger.info("policy builder: DESCRIBE %s failed; schema unavailable", name, exc_info=True)
            return None
    finally:
        analytics_conn.close()


def _policy_builder_schema_columns(
    table_id: str,
    row: dict,
    conn: duckdb.DuckDBPyConnection,
    bq,
) -> tuple:
    """Real column list for the policy builder, sourced the same way
    ``GET /api/v2/schema/{table_id}`` (``agnes schema``) already is --
    ``build_schema_uncached`` reads BigQuery's own INFORMATION_SCHEMA for a
    ``query_mode='remote'`` BQ row, Unity Catalog for a remote Databricks
    row, and the table's own parquet directly for everything else
    (local/materialized, any source_type) -- instead of a bare ``DESCRIBE``
    against the shared analytics connection, which only resolves for a
    table with a view already built there and fails silently (into an
    empty list, previously) for anything else, most commonly a genuinely
    remote table that has never been locally synced.

    Returns ``(columns, error)`` -- ``columns`` is a list of
    ``{"name", "type"}`` dicts, empty ONLY when the table genuinely has
    none; ``error`` is a short, caller-facing string set (with ``columns``
    empty) when the lookup itself failed, so ``GET .../policy/columns`` can
    tell an admin "this table has never synced" apart from "this table has
    no columns" instead of both rendering as the same silent "No columns
    found."  Falls back to the raw local ``DESCRIBE`` only as a last
    resort, for any source/query_mode shape ``build_schema_uncached``
    itself does not recognize.
    """
    from app.api.v2_schema import NotFound as SchemaNotFound
    from app.api.v2_schema import build_schema_uncached

    try:
        payload = build_schema_uncached(conn, table_id, bq=bq, row=row)
        # `type` is normalized to a non-empty string here: `compile_policy`
        # builds `CAST(NULL AS <type>)` from it for a `nullify` mask, so a
        # missing type has to land on a real default rather than on `None`.
        return [{"name": c["name"], "type": c.get("type") or "VARCHAR"} for c in payload.get("columns") or []], None
    except SchemaNotFound:
        pass
    except Exception as exc:
        logger.warning("policy builder: schema lookup failed for table %s: %s", table_id, exc)
        fallback = _policy_builder_describe(view_name_for_registry_row(row) or table_id)
        if fallback:
            return [{"name": c[0], "type": c[1]} for c in fallback], None
        return [], (
            f"could not read this table's schema ({exc}) -- it may not have synced yet, "
            "or the connection it depends on may be unavailable right now"
        )

    fallback = _policy_builder_describe(view_name_for_registry_row(row) or table_id)
    if fallback:
        return [{"name": c[0], "type": c[1]} for c in fallback], None
    return [], "this table has not synced yet -- no data found to read a schema from"


# Best-effort name hints for the builder's `pii` flag (plan Task 2) -- never
# authoritative, just a nudge toward masking a column an admin might not
# think to check.
_POLICY_BUILDER_PII_NAME_HINTS = (
    "email",
    "phone",
    "ssn",
    "national_id",
    "passport",
    "address",
    "birth",
    "dob",
    "credit_card",
    "iban",
    "ip_address",
    "first_name",
    "last_name",
    "full_name",
    "tax_id",
)


def _policy_builder_looks_like_pii(col_name: str, profile_col: dict) -> bool:
    """A name-substring match against common PII field names, OR the
    profiler's own ``"unique"`` alert on a non-numeric column (uniquely
    identifies every row -- a plausible identifier even when the name
    itself gives no hint)."""
    lname = col_name.lower()
    if any(hint in lname for hint in _POLICY_BUILDER_PII_NAME_HINTS):
        return True
    return (
        bool(profile_col)
        and "unique" in (profile_col.get("alerts") or [])
        and profile_col.get("type_category") != "NUMERIC"
    )


@router.get("/registry/{table_id}/policy/revisions", response_model=PolicyRevisionsResponse)
def list_access_policy_revisions(
    table_id: str,
    limit: int = Query(10, ge=1, le=50),
    user: dict = Depends(require_admin_all_surface),
):
    """The saved states of this table's access policy, newest first (#1979).

    What the policy editor's history panel lists, and what its "Restore"
    button prefills the editor from. Each revision carries the full
    ``policy_sql`` body: restoring means putting that body back in the
    textarea, and a truncated preview cannot be restored from.

    **There is no restore endpoint, on purpose.** The client re-submits a
    revision's body through the ordinary ``PUT /registry/{id}``, so a
    restore pays for every interlock a fresh save pays for — the §3.1
    undistributed check, the mandatory note, the static validator, the live
    LIMIT 0 probe — and lands in the audit trail as the ordinary policy
    write that it is. A dedicated restore route would either duplicate that
    validation chain (and drift from it) or quietly skip it, which is
    exactly the shape "reattach yesterday's policy" must not have.

    **PG-only** (post-A3 ``access_policy_revisions``): a DuckDB-backed
    instance gets the typed ``501 requires_postgres_backend`` the factory
    raises, and the modal falls back to its audit-derived, read-only
    history. The registry lookup runs FIRST, so a typo'd table id is a 404
    on every backend rather than advice to migrate a database.

    Gated by ``require_admin_all_surface``, not plain ``require_admin``
    (#1979, security review): every listed revision carries a full historical policy body with no per-table grant check and no
    policy rewrite standing behind it, so its admin gate is the ONLY thing
    between the caller and unpolicied data -- the same shape K2 fixed on
    ``POST /api/query/hybrid``. A ``surface='stack'`` admin PAT (the
    ``agnes init`` default, deliberately filtered like an analyst everywhere
    else) is refused here; a browser session or a full-surface PAT is not.
    """
    if not table_registry_repo().get(table_id):
        raise HTTPException(status_code=404, detail="Table not found")

    repo = access_policy_revisions_repo()
    revisions = repo.list_for_table(table_id, limit=limit)
    total_count = repo.count_for_table(table_id)

    # RBAC-reviewer finding on #1979: each listed revision carries the full
    # historical `policy_sql` body, the same content `.../policy/preview`
    # and `.../preview-groups` are already audited for -- this must be a
    # real, cataloged read, not `exempt:ui_support` (src/audit_posture.py).
    # Metadata only: never the SQL bodies, notes, or mapping names.
    log_safe(
        user_id=user.get("id"),
        action="access_policy.revisions_view",
        resource=table_id,
        params={"table_id": table_id, "count": total_count, "limit": limit},
    )

    return {
        "table_id": table_id,
        # `count` is the UNTRUNCATED total, so a panel showing ten of
        # thirty-four can say so instead of rendering a silent prefix that
        # reads as the whole history.
        "count": total_count,
        "limit": limit,
        "revisions": [
            {
                "id": r["id"],
                "saved_at": r["saved_at"],
                "saved_by": r["saved_by"],
                "policy_sql": r["policy_sql"],
                "policy_note": r["policy_note"],
                "policy_mapping": r["policy_mapping"],
                # Derived in the repository so the API and the modal cannot
                # disagree about what "the policy was removed here" means.
                "cleared": r["cleared"],
            }
            for r in revisions
        ],
    }


# Per-process dedup for the on-demand profile fired by `policy_builder_columns`
# below, keyed by `table_id`. Plain `threading.Lock`, not `asyncio.Lock` --
# `_profile_table_on_demand_bg` runs in Starlette's threadpool (BackgroundTasks
# hands a plain `def` off to `run_in_threadpool`), not the asyncio event loop
# the endpoint itself runs on. Only prevents a second subprocess for the SAME
# worker process firing twice in quick succession (e.g. the admin re-opening
# or refreshing the builder modal); a multi-worker deployment can still run
# this once per worker, which is accepted -- `ProfileRepository.save` is an
# idempotent upsert, so a duplicate run wastes CPU, not correctness.
_ON_DEMAND_PROFILE_LOCK = threading.Lock()
_ON_DEMAND_PROFILE_INFLIGHT: set[str] = set()


def _profile_table_on_demand_bg(table_id: str, name: str, source_type: str | None, parquet_target: str) -> None:
    """One-table background profile for the policy builder's column-sample
    authoring aid.

    The post-sync profiler (`app/api/sync.py`'s `for table_name in
    table_names[:10]`) only ever profiles the first 10 tables per source, so
    any table beyond that limit never gets a profile no matter how many times
    sync runs -- its column samples in the Access Policy modal are
    permanently empty, not just "not yet run". `policy_builder_columns` fires
    this the first time it finds no saved profile for a table that DOES have
    synced local parquet.

    Runs in Starlette's threadpool: `BackgroundTasks` hands a plain `def` off
    to `run_in_threadpool` rather than awaiting it on the event loop, which is
    what keeps `run_subprocess_job`'s blocking `subprocess.run` from stalling
    every other request (see `register_table` above for the same reasoning on
    a different route). Uses the same subprocess-isolated worker
    (`src._profiler_worker`) sync.py's own profile loop uses, just a single
    table and a much shorter timeout -- nobody synchronously waits on this,
    but a runaway subprocess should still be bounded.

    Best-effort, mirroring `app/api/sync.py`'s own profile loop: never
    raises, just logs. The dedup entry is always released in `finally` so a
    failed run doesn't wedge the table out of ever being retried.
    """
    from src._profiler_worker import run_profiler_worker
    from src._subprocess_runner import SubprocessJobError

    try:
        try:
            profile = run_profiler_worker(name, table_id, parquet_target, timeout_sec=60)
            profile_repo().save(table_id, profile)
        except SubprocessJobError as pe:
            logger.warning(
                "on-demand profile for %s failed: %s\n  stderr tail: %s",
                table_id,
                pe,
                pe.stderr[-500:],
            )
        except Exception as exc:
            logger.warning("on-demand profile for %s failed: %s", table_id, exc)
    finally:
        with _ON_DEMAND_PROFILE_LOCK:
            _ON_DEMAND_PROFILE_INFLIGHT.discard(table_id)


@router.get("/registry/{table_id}/policy/columns", response_model=PolicyBuilderColumnsResponse)
def policy_builder_columns(
    table_id: str,
    background: BackgroundTasks,
    user: dict = Depends(require_admin_all_surface),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    bq: BqAccess = Depends(get_bq_access),
):
    """Real schema + sample values for the no-SQL policy builder (plan
    Task 2, access-policy-builder-ux) -- the column list a
    ``policy/compile`` spec (Task 3) is built from, so the builder UI
    never has to know a table's structure up front.

    Read-only and never gated on ``access_policies.enabled``: like
    ``preview_table_policy`` right above, this is an admin-authoring
    read/compute surface, not the ATTACH action that flag actually gates
    (``PUT /registry/{id}`` writing a non-null ``access_policy_sql``, per
    that flag's own hint text in ``_flag_default("access_policies", ...)``
    above).

    Gated by ``require_admin_all_surface``, not plain ``require_admin``
    (#1979, security review): it returns the table's real schema plus profiler SAMPLE VALUES with no per-table grant check and no
    policy rewrite standing behind it, so its admin gate is the ONLY thing
    between the caller and unpolicied data -- the same shape K2 fixed on
    ``POST /api/query/hybrid``. A ``surface='stack'`` admin PAT (the
    ``agnes init`` default, deliberately filtered like an analyst everywhere
    else) is refused here; a browser session or a full-surface PAT is not.
    """
    row = table_registry_repo().get(table_id)
    if not row:
        raise HTTPException(status_code=404, detail="Table not found")
    from src.source_access.refusals import refuse_materialized_bigquery

    refuse_materialized_bigquery(user, row)

    name = row.get("name") or table_id
    eligible = row.get("query_mode") == "remote" or bool(row.get("server_only"))

    # Sourced like `agnes schema`, not a bare local DESCRIBE (see the
    # helper): a `query_mode='remote'` table that never synced locally has
    # no view to describe here, and reporting that as zero columns is
    # indistinguishable from a table whose schema is genuinely empty.
    # `columns_error` carries the reason when the lookup itself failed, so
    # the builder can explain an empty list instead of showing "No columns
    # found" and only surfacing the real reason once a compile is attempted.
    base_rows, columns_error = _policy_builder_schema_columns(table_id, row, conn, bq)

    # A profile may be keyed by the registry id or the table name depending
    # on when/how it was saved (mirrors `catalog.py::get_table_profile`'s own
    # `repo.get(table_name)` lookup -- profiles are keyed by whichever the
    # caller passed at save time, historically the name).
    profile = profile_repo().get(table_id) or profile_repo().get(name)
    profile_by_col = {c["name"]: c for c in (profile or {}).get("columns", []) if isinstance(c, dict)}

    # No profile yet -- kick off a one-table on-demand background profile
    # (see `_profile_table_on_demand_bg`) so column samples eventually show
    # up instead of staying permanently empty for a table the post-sync
    # profiler's `[:10]`-per-source limit never reaches. `resolve_local_
    # parquet_glob` returns `None` when nothing has synced locally yet --
    # same as today, nothing to profile. A `*`-glob result (partitioned/hive
    # layout) is a deliberate scope limit: sync.py's own profiler loop only
    # ever handles the flat `data/<table>.parquet` layout, and this on-demand
    # path does not try to be smarter than that.
    profiling = False
    if profile is None:
        parquet_target = resolve_local_parquet_glob(table_id, row.get("source_type"), registry_name=name)
        if parquet_target and "*" not in parquet_target:
            with _ON_DEMAND_PROFILE_LOCK:
                already_running = table_id in _ON_DEMAND_PROFILE_INFLIGHT
                if not already_running:
                    _ON_DEMAND_PROFILE_INFLIGHT.add(table_id)
            if already_running:
                profiling = True
            else:
                background.add_task(
                    _profile_table_on_demand_bg,
                    table_id,
                    name,
                    row.get("source_type"),
                    parquet_target,
                )
                profiling = True

    columns = []
    for col_row in base_rows:
        col_name, col_type = col_row["name"], col_row["type"]
        prof_col = profile_by_col.get(col_name, {})
        columns.append(
            {
                "name": col_name,
                "type": col_type,
                "samples": [str(v) for v in (prof_col.get("sample_values") or [])],
                "distinct": prof_col.get("unique_count"),
                "pii": _policy_builder_looks_like_pii(col_name, prof_col),
            }
        )

    mapping_tables = [r["name"] for r in table_registry_repo().list_all() if r.get("policy_mapping") and r.get("name")]

    # RBAC-reviewer finding on #1979: `samples` are profiler-derived REAL row
    # values (potentially PII -- the `pii` flag right above is why), the
    # same class of content `GET /api/v2/sample/{table_id}` is audited for
    # as `catalog.sample` -- this must be a real, cataloged read, not
    # `exempt:ui_support` (src/audit_posture.py). Metadata only: never the
    # sample values themselves.
    log_safe(
        user_id=user.get("id"),
        action="access_policy.columns_view",
        resource=table_id,
        params={
            "table_id": table_id,
            "column_count": len(columns),
            "samples_included": any(col["samples"] for col in columns),
        },
    )

    return {
        "columns": columns,
        "mapping_tables": mapping_tables,
        "eligible": eligible,
        # Two views of the same fact, both consumed by the modal:
        # `schema_available` is the boolean the builder branches on,
        # `columns_error` the human sentence it renders when it is false.
        "schema_available": columns_error is None,
        "columns_error": columns_error,
        # True exactly when this call just fired the on-demand background
        # profile above and no profile exists yet -- the modal polls again
        # shortly after instead of rendering "no samples" as a dead end.
        "profiling": profiling,
    }


class PolicyCompileRequest(BaseModel):
    """Body for ``POST /registry/{table_id}/policy/compile`` (plan Task 3)
    -- the structured spec the builder UI assembles from Task 2's column
    list plus its own mask/row-rule pickers. Deliberately has NO ``table``
    field: the compiled SQL always names the REGISTRY row's own ``name``,
    resolved server-side, so a stale or tampered client can never smuggle
    a different table into the generated SQL.
    """

    row_rules: list[dict[str, Any]] = Field(default_factory=list)
    row_combine: str = "and"
    column_masks: dict[str, Any] = Field(default_factory=dict)


@router.post("/registry/{table_id}/policy/compile", response_model=PolicyCompileResponse)
def policy_builder_compile(
    table_id: str,
    request: PolicyCompileRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    bq: BqAccess = Depends(get_bq_access),
):
    """Turn a structured builder spec into the canonical policy SQL (plan
    Task 3) via ``src.access_policy_compile.compile_policy`` -- the ONLY
    place that generator's anti-leak EXCLUDE-before-derive invariant is
    exercised over HTTP. Returns SQL only; nothing is persisted here -- an
    admin who likes the result still saves it through the existing ``PUT
    /registry/{id}`` (``access_policy_sql``), unchanged, so the stored
    artifact stays SQL, never a structured spec.

    Read-only and, like ``policy_builder_columns`` above, deliberately not
    gated on ``access_policies.enabled``: it neither reads nor writes a
    stored policy. The flag gates ATTACHING one (``PUT /registry/{id}``
    with a non-null ``access_policy_sql``).
    """
    row = table_registry_repo().get(table_id)
    if not row:
        raise HTTPException(status_code=404, detail="Table not found")

    name = row.get("name") or table_id
    # Same schema source as `.../policy/columns` above -- the builder
    # compiles against exactly the column list it offered the admin.
    # Still a hard 422 when it is unreadable: compiling against an empty
    # column list would silently emit a policy that masks nothing.
    columns, columns_error = _policy_builder_schema_columns(table_id, row, conn, bq)
    if not columns:
        raise HTTPException(
            status_code=422,
            detail="policy_builder_schema_unavailable: "
            + (
                columns_error
                or "the table schema could not be read; ensure the table is materialized "
                "or remote before building a policy."
            ),
        )

    from src.access_policy_compile import compile_policy

    spec = {
        "table": name,
        "row_rules": request.row_rules,
        "row_combine": request.row_combine,
        "column_masks": request.column_masks,
    }
    try:
        compiled = compile_policy(spec, columns)
    except ValueError as e:
        # `compile_policy` raises a bare ValueError for a spec it cannot
        # understand -- an unknown row `op`, an unknown mask `choice`. That
        # is a malformed CLIENT payload (a stale builder, a hand-rolled
        # caller), not a server fault: surface it as a 4xx the builder can
        # render inline rather than letting it escape as a 500.
        raise HTTPException(status_code=422, detail=f"policy_compile_invalid_spec: {e}") from e
    return {"sql": compiled.sql, "warnings": compiled.warnings}


class _GotchaItem(BaseModel):
    """v56: a single gotcha entry. ``key=True`` marks the first one as
    the "Key gotcha" rendered distinctly by the package detail page."""

    key: bool = False
    body: str


class TableDocsRequest(BaseModel):
    """Per-table docs surface — v52 (sample_questions / things_to_know /
    pairs_well_with) extended in v56 with structured fields (grain /
    platforms / partition_col / history / gotchas) for the
    /catalog/p/<slug> package detail page rewrite.

    All fields optional. Sending `[]` for a list clears it; sending
    `""` for a scalar clears it; omitting leaves it untouched
    (Optional-is-no-op contract).
    """

    # v52 fields.
    sample_questions: list[str] | None = None
    things_to_know: str | None = None
    pairs_well_with: list[str] | None = None
    # v56 fields.
    grain: str | None = None
    platforms: list[str] | None = None
    partition_col: str | None = None
    history: str | None = None
    gotchas: list[_GotchaItem] | None = None

    @field_validator("platforms")
    @classmethod
    def _check_platforms(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        if len(v) > 8:
            raise ValueError("platforms: max 8 entries")
        return v

    @field_validator("gotchas")
    @classmethod
    def _check_gotchas(cls, v):
        if v is None:
            return None
        if len(v) > 8:
            raise ValueError("gotchas: max 8 entries")
        return v


@router.patch("/registry/{table_id}/docs")
async def update_table_docs(
    table_id: str,
    payload: TableDocsRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Write the admin-authored per-table docs read by /catalog/t/<id>
    and (for the v56 structured fields) by the per-table extended
    section on /catalog/p/<slug>. Separated from PUT /registry/{id} so
    admins can flip these fields without re-submitting the whole big
    registration payload."""
    repo = table_registry_repo()
    if not repo.get(table_id):
        raise HTTPException(status_code=404, detail="table_not_found")
    # Empty-string ``things_to_know`` clears; explicit `[]` clears lists.
    clear_things = payload.things_to_know == ""
    clear_questions = payload.sample_questions == []
    clear_pairs = payload.pairs_well_with == []
    # v56 ``gotchas`` Pydantic models → list of dicts for the repo (JSON
    # serializer handles plain dicts; we'd lose the validator if we
    # passed _GotchaItem instances through).
    gotchas_payload = [g.model_dump() for g in payload.gotchas] if payload.gotchas is not None else None
    repo.update_docs(
        table_id,
        sample_questions=(None if clear_questions else payload.sample_questions),
        things_to_know=(None if clear_things else payload.things_to_know),
        pairs_well_with=(None if clear_pairs else payload.pairs_well_with),
        clear_sample_questions=clear_questions,
        clear_things_to_know=clear_things,
        clear_pairs_well_with=clear_pairs,
        # v56 — same Optional-is-no-op contract.
        grain=payload.grain,
        platforms=payload.platforms,
        partition_col=payload.partition_col,
        history=payload.history,
        gotchas=gotchas_payload,
    )
    # Echo the fresh state so the admin client can re-render without a
    # second GET. Lets the test suite (and the eventual admin UI) inspect
    # what landed in DB.
    fresh = repo.get(table_id) or {}
    return {
        "id": table_id,
        "sample_questions": fresh.get("sample_questions") or [],
        "things_to_know": fresh.get("things_to_know"),
        "pairs_well_with": fresh.get("pairs_well_with") or [],
        "grain": fresh.get("grain"),
        "platforms": fresh.get("platforms") or [],
        "partition_col": fresh.get("partition_col"),
        "history": fresh.get("history"),
        "gotchas": fresh.get("gotchas") or [],
    }


@router.delete("/registry/{table_id}", status_code=204)
def unregister_table(
    table_id: str,
    background: BackgroundTasks,
    confirm_widen: bool = False,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Unregister a table from the system.

    A row ingested from a collection file (`source_type='collection'`) is
    refused with 409 `collection_owned_table`: the file owns the table, so it
    is removed by deleting the file from its collection.

    For BQ rows, schedules a background rebuild so the dropped row's
    master view is removed from analytics.duckdb (rather than hanging
    around until the next scheduled sync).

    For materialized rows, also removes the canonical parquet at
    `${DATA_DIR}/extracts/<source_type>/data/<id>.parquet` and clears
    the matching `sync_state` row. Without these two cleanups, the
    manifest endpoint kept advertising the dropped table to `agnes pull`
    (sync_state-driven) and the orchestrator's next rebuild could
    resurrect a master view from the leftover parquet (E2E sub-agent
    finding 2026-05-01). That parquet drop used to be limited to an
    allowlist of `source_type in ("bigquery", "keboola")`; it is not any
    more (#2587) — a materialized Snowflake or Databricks row left its
    parquet behind on every unregistration, for no reason the allowlist
    ever expressed.

    The source's extract directory is NOT touched, even when this was its
    last registered row. `src.remote_attach_gate` makes a leftover
    `_remote_attach` inert — nothing replays it without a registry row
    behind it — and each connector's `rebuild_from_registry` disarms the
    file itself. Deleting the directory from here was tried and pulled
    back out: it races a concurrent registration of another table under
    the same source, and a wrong delete costs an operator their parquets
    while a wrong keep costs nothing but disk.

    The table's `data_package_tables` memberships and `resource_grants`
    rows go with it — cleared inside `TableRegistryRepository.unregister`
    on both backends, since a DELETE that leaves them behind means
    something different on DuckDB (a foreign-key violation surfacing as a
    raw 500) than on Postgres (an orphan junction row). See that repo
    method's docstring.

    How many of each went with it is recorded in the audit row
    (`package_memberships_removed` / `grants_revoked`, both always present
    even at zero — same shape as the plugin-disable precedent in
    `app/api/marketplaces.py`). Revoking grants is an access-control
    change, and without the counts the audit log cannot answer "who lost
    access to what" for the event that caused it.
    """
    repo = table_registry_repo()

    # R17-1 (review follow-up on PR #2023) — the revision purge and the
    # registry drop run under the per-table registry write lock, which this
    # handler previously did not take at all. An in-flight policy save
    # holding that lock could otherwise append its revision AFTER the purge
    # had run, stranding history under a table id that no longer exists —
    # and, since ids are derived from names, handing it to whatever is
    # registered at that reused id next. Reading the row inside the lock too
    # means the 404 and the drop cannot disagree with a concurrent
    # re-registration. Released before the filesystem cleanup below, which no
    # other writer of this id contends for. The sync_state cleanup DOES
    # contend — a replacement registration can sync between the verdict and
    # the delete — so it retakes this lock per candidate key rather than
    # riding this one, which covers only `table_id` (#2606).
    with _locked_registry_row(table_id) as existing:
        if not existing:
            raise HTTPException(status_code=404, detail="Table not found")

        was_bigquery = existing.get("source_type") == "bigquery"
        was_materialized = existing.get("query_mode") == "materialized"
        source_type = existing.get("source_type") or ""
        name = existing.get("name") or table_id

        if source_type == "collection":
            raise _collection_owned_table(table_id, existing)

        from src.source_access.modes import gate_table_change

        mode_change = gate_table_change(existing, None, confirm_widen=confirm_widen)

        # #1979 (PR #2023 review, finding 3) — purge the table's access-policy
        # revision bodies BEFORE dropping the registry row, not after. Table ids
        # are derived from names, so re-registering the same name yields the same
        # id; without this purge-first ordering, a Postgres failure here after the
        # registry row was already deleted would leave the old revisions orphaned
        # but reachable the moment an identically named table is registered again
        # (its policy history would show the PREVIOUS table's bodies). Purging
        # first means a genuine failure aborts the whole unregistration cleanly
        # instead of orphaning. Still PG-only and still not load-bearing in that
        # narrow sense: `RequiresPostgresBackend` (the frozen DuckDB backend has no
        # store to purge at all) is the ONE exception this swallows — everything
        # else denies the unregistration rather than risk stranding history.
        try:
            access_policy_revisions_repo().delete_for_table(table_id)
        except RequiresPostgresBackend:
            pass
        except Exception as e:
            logger.error(
                "Could not drop access-policy revisions for table %s before "
                "unregistering it -- aborting the unregistration rather than risk "
                "orphaning them: %s",
                table_id,
                e,
            )
            raise HTTPException(
                status_code=500,
                detail={"reason": "access_policy_revision_purge_failed", "table": table_id},
            )

        cascade = repo.unregister(table_id)

    # Drop the canonical parquet for materialized rows. Path layout:
    # `${DATA_DIR}/extracts/<source_type>/data/<name>.parquet` — the
    # filename is keyed by `table_registry.name` (matches sync_state
    # bookkeeping convention; see _run_materialized_pass + the manifest
    # builder for the same name-keyed lookup). Defensively remove the
    # `.parquet.tmp` sibling too in case a prior materialize crashed
    # mid-COPY. Failure to remove (file missing, permission error) is
    # logged but doesn't fail the DELETE — the registry row is already
    # gone, and the orphan parquet will not produce a master view at
    # next rebuild because the orchestrator's _meta-driven scan never
    # picks up bare parquet files.
    if was_materialized and source_type:
        try:
            data_dir = Path(os.environ.get("DATA_DIR", "./data"))
            base = data_dir / "extracts" / source_type / "data"
            # The publish temp is per-process since #1359
            # (`<name>.parquet.<pid>.tmp`, see src/parquet_publish.py), so a
            # single fixed `.parquet.tmp` no longer names anything a writer
            # produces. Both spellings are swept: the glob for temps this
            # build leaves behind, and the legacy fixed name for ones already
            # sitting on deployed volumes from before that change. Escaped
            # because the glob is built from a registry-supplied name.
            candidates = [
                base / f"{name}.parquet",
                base / f"{name}.parquet.tmp",
                *sorted(base.glob(f"{glob.escape(name)}.parquet.*.tmp")),
            ]
            for candidate in candidates:
                if candidate.exists():
                    candidate.unlink()
                    logger.info(
                        "Removed materialized parquet for unregistered table %s: %s",
                        table_id,
                        candidate,
                    )
        except Exception as e:
            logger.warning(
                "Failed to remove materialized parquet for %s: %s — registry row is "
                "still dropped; clean up the file manually if it lingers",
                table_id,
                e,
            )

    # Clear sync_state for any source/mode (a row that was synced at any
    # point — local/materialized — has a sync_state entry that the manifest
    # serves regardless of registry state). Pre-fix, the manifest still
    # advertised the dropped table to `agnes pull` because sync_state was
    # never cleaned up, and analysts kept getting it through the manifest.
    #
    # BOTH keys, because `sync_state.table_id` holds either (B1,
    # `src.sync_state_key`): since writers resolve the registry id, a table
    # with `id != name` has an ID-keyed row that a name-only clear left
    # behind — an orphan under a string that is now free for any other table
    # to be NAMED, which is how one table's stale bookkeeping ends up
    # answering for another (#2606, Devin Review on #2633). Clearing by name
    # as well keeps the legacy/pre-B1 row covered. `clear_for_table` is a
    # keyed DELETE, so the second call is a no-op when id == name.
    #
    # But a key is not a deed. The id and name namespaces are not disjoint —
    # table A (`id='sales_report'`, `name='sales'`) and table B (`id='sales'`)
    # can coexist — and `clear_for_table` deletes `sync_state` AND the whole
    # `sync_history` trail, so clearing A's NAME would destroy B's current
    # state and its entire history while B is still registered (Devin Review
    # on #2633). So each candidate key is checked before it is deleted: if
    # any STILL-REGISTERED table resolves to the row under that key, the row
    # is that table's and is left alone. The registry row being unregistered
    # is already gone by this point, so its own rows resolve to nothing and
    # are cleared; an unresolvable key is at worst an orphan, which the
    # manifest already withholds.
    #
    # Each key is attempted on its own, because they are independent and this
    # block is best-effort by design: the registry row drops whether or not
    # the cleanup succeeds — a stuck registry row is worse than a leftover
    # sync_state row, which re-running the unregister clears. Wrapping both
    # keys in ONE try meant a failure on the first silently skipped the
    # second, which is the partial state this is trying to avoid.
    from src.sync_state_key import registry_row_for_sync_state_row

    for _key in dict.fromkeys((table_id, name)):
        if not _key:
            continue
        try:
            # Under the per-table registry write lock FOR THIS KEY, not the
            # one the drop above took. The registry read, the ownership
            # verdict and the DELETE have to be one critical section against
            # a registration at this id: taking a snapshot outside it let a
            # replacement register and sync between the read and the delete,
            # and the cleanup then deleted the replacement's fresh row and
            # its whole history from a registry view that predated it (Devin
            # Review on #2633). `register_table` takes this same lock, so
            # holding it here serialises the two.
            with _access_policy_write_lock(_key):
                repo_ = sync_state_repo()
                _row = repo_.get_table_state(_key)
                if _row is None:
                    continue
                _live_tables = table_registry_repo().list_all()
                _owner = registry_row_for_sync_state_row(
                    _row,
                    {t["id"]: t for t in _live_tables},
                    {t["name"]: t for t in _live_tables},
                )
                if _owner is not None:
                    logger.info(
                        "Not clearing sync_state keyed %r while unregistering %s — that row "
                        "belongs to the still-registered table %r (see #2606)",
                        _key,
                        table_id,
                        _owner.get("id"),
                    )
                    continue
                repo_.clear_for_table(_key)
        except Exception as e:
            # Fail CLOSED, as this whole block does: without a verdict we
            # leave the row. Deleting another table's history is not
            # recoverable; leaving ours behind is — the manifest withholds an
            # ownerless row anyway, and re-running the unregister clears it.
            logger.warning(
                "Failed to clear sync_state keyed %r for unregistered table %s: %s — "
                "manifest may still advertise the dropped row to agnes pull; re-running "
                "the unregister clears it",
                _key,
                table_id,
                e,
            )

    audit_repo().log(
        user_id=user.get("id"),
        action="unregister_table",
        resource=table_id,
        params=_sanitize_for_audit(
            {
                "name": existing.get("name"),
                "source_type": existing.get("source_type"),
                "bucket": existing.get("bucket"),
                "source_table": existing.get("source_table"),
                **cascade,
                **mode_change.audit_params(),
            }
        ),
    )

    from app.api.v2_catalog import invalidate_for_table

    invalidate_for_table(table_id)

    if was_bigquery:
        _schedule_bq_materialize(background)


@router.post("/configure", response_model=ConfigureResponse)
def configure_instance(
    request: ConfigureRequest,
    background: BackgroundTasks,
    user: dict = Depends(require_super_admin),
):
    """Configure data source and instance settings via API.

    Writes config to instance.yaml and persists secrets to .env_overlay.
    AI agents and the /setup wizard use this instead of manual file editing.
    """
    import yaml

    if request.data_source not in ("keboola", "bigquery", "local"):
        raise HTTPException(status_code=400, detail="data_source must be 'keboola', 'bigquery', or 'local'")

    # Validate credentials if provided
    if request.data_source == "keboola":
        if not request.keboola_token or not request.keboola_url:
            raise HTTPException(
                status_code=400, detail="keboola_token and keboola_url are required for Keboola data source"
            )
        _validate_url_not_private(request.keboola_url, field_name="keboola_url")
        # A deployment that pins `data_source.keboola.stack_url` (#2515) owns
        # that leaf: the pin wins at read time, so accepting a different URL
        # here would write a value the runtime ignores and leave the wizard
        # claiming a stack the instance never talks to. Refuse instead of
        # storing something inert — same 409 the server-config editor gives.
        _pinned_stack = _pinned_endpoint(("data_source", "keboola", "stack_url"))
        if _pinned_stack is not None and normalize_endpoint(request.keboola_url) != normalize_endpoint(_pinned_stack):
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "field_locked_by_deployment",
                    "section": "data_source",
                    "field": "data_source.keboola.stack_url",
                    "env_var": "AGNES_CONFIG_ENDPOINT_LOCKS",
                    "value": _pinned_stack,
                    "message": (
                        f"This deployment is pinned to the Keboola stack {_pinned_stack} via "
                        "AGNES_CONFIG_ENDPOINT_LOCKS and the URL cannot be changed here — it is where "
                        "the Storage token is sent. Remove the lock on the deployment side first."
                    ),
                },
            )
        try:
            from connectors.keboola.client import KeboolaClient

            client = KeboolaClient(token=request.keboola_token, url=request.keboola_url)
            client.test_connection()
        except Exception as e:
            logger.error("Keboola connection validation failed: %s", e)
            raise HTTPException(status_code=400, detail="Keboola connection failed. Check your token and URL.")

    elif request.data_source == "bigquery":
        if not request.bigquery_project:
            raise HTTPException(status_code=400, detail="bigquery_project is required for BigQuery data source")

    # Write instance.yaml to DATA_DIR/state/ (writable Docker volume),
    # NOT to CONFIG_DIR which is mounted read-only in Docker.
    #
    # Narrow-overlay write strategy — must match `/api/admin/server-config`:
    # 1. Read overlay verbatim (do NOT fall back to static). Falling back
    #    would copy env-resolved cleartext secrets from the merged static
    #    file back into the overlay (e.g. `smtp_password: ${SMTP_PASSWORD}`
    #    → `smtp_password: hunter2`). The wizard only ever sets
    #    `instance`, `auth`, `data_source` here, so other sections must
    #    flow from the static file via `load_instance_config`'s deep-merge
    #    — they don't belong in the overlay at all.
    # 2. Patch only the sections this endpoint touches.
    # 3. Write the narrow overlay back atomically (tmp + os.replace).
    from app.secrets import _state_dir

    config_path = _state_dir() / "instance.yaml"

    # Changed top-level overlay KEY NAMES only (never values) — the audit
    # row `instance.configure` reports at the end of this handler.
    changed_keys: set = set()

    leased = _bigquery_project_lease_needed(
        lambda: _effective_config_for_overlay(_overlay_after_configure(_read_overlay_leniently(config_path), request)),
        touches_bigquery=request.data_source == "bigquery",
    )
    with _bigquery_project_lease(leased), _overlay_write_lock:
        projects_before = resolved_bigquery_projects()
        overlay: dict = {}
        if config_path.exists():
            try:
                overlay = yaml.safe_load(config_path.read_text()) or {}
            except Exception as e:
                logger.exception("configure: refusing to overwrite corrupt overlay at %s", config_path)
                raise HTTPException(
                    status_code=500,
                    detail=f"refusing to overwrite corrupt overlay at {config_path} ({e}); "
                    "back up and remove the file, or fix it by hand",
                ) from e

        # Same repoint gate as POST /server-config. This endpoint writes the
        # very same `data_source.<source>` coordinates, so skipping it here
        # would leave a second, unguarded door to the same silent breakage
        # (the wizard is admin-callable long after first boot). Compared
        # against the EFFECTIVE config, not the overlay: a connection that
        # lives in the static instance.yaml is what registrations resolved
        # against, and reading only the overlay would score it as unset and
        # report a change where there is none.
        repoint_patch: dict[str, dict[str, Any]] = {}
        if request.data_source == "keboola":
            repoint_patch = {"keboola": {"stack_url": request.keboola_url, "token_env": "KEBOOLA_STORAGE_TOKEN"}}
        elif request.data_source == "bigquery":
            repoint_patch = {"bigquery": _configured_bigquery_block(request)}
        from app.instance_config import reset_cache as _reset_config_cache

        _reset_config_cache()
        before = _load_current_instance_yaml()
        if repoint_patch:
            _guard_connection_repoint(
                before,
                {"data_source": repoint_patch},
                request.confirm_connection_change,
            )
        tables_widened = _gate_bigquery_data_project(
            before,
            _effective_config_for_overlay(_overlay_after_configure(overlay, request)),
            leased=leased,
            confirm_widen=request.confirm_widen,
        )

        # Merge instance settings into the overlay only — never seed from the
        # env-resolved merged config.
        if request.instance_name:
            overlay.setdefault("instance", {})["name"] = request.instance_name
            changed_keys.add("instance")

        if request.allowed_domain:
            overlay.setdefault("auth", {})["allowed_domain"] = request.allowed_domain
            changed_keys.add("auth")

        # data_source.type is fully owned by this endpoint, but the REST of
        # the data_source block is not — an instance can already carry
        # sibling connection coordinates (data_source.snowflake/databricks/
        # ...) saved through /admin/server-config, and re-running first-time
        # setup must not silently drop them. Merge `type` into whatever is
        # already there instead of replacing the block wholesale.
        existing_data_source = overlay.get("data_source")
        if not isinstance(existing_data_source, dict):
            existing_data_source = {}
        existing_data_source["type"] = request.data_source
        overlay["data_source"] = existing_data_source
        changed_keys.add("data_source")
        if request.data_source == "keboola":
            overlay["data_source"]["keboola"] = {
                "stack_url": request.keboola_url,
                "token_env": "KEBOOLA_STORAGE_TOKEN",
            }
        elif request.data_source == "bigquery":
            overlay["data_source"]["bigquery"] = _configured_bigquery_block(request)

        if "ai" not in overlay:
            anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
            llm_key = os.environ.get("LLM_API_KEY", "").strip()
            if anthropic_key:
                overlay["ai"] = {
                    "provider": "anthropic",
                    "api_key": "${ANTHROPIC_API_KEY}",
                    "model": "claude-haiku-5-5",
                    "structured_output": "auto",
                }
                changed_keys.add("ai")
            elif llm_key:
                overlay["ai"] = {
                    "provider": "anthropic",
                    "api_key": "${LLM_API_KEY}",
                    "model": "claude-haiku-5-5",
                    "structured_output": "auto",
                }
                changed_keys.add("ai")

        # Atomic write to writable data volume — same tmp + os.replace pattern
        # as the server-config editor so a concurrent save can't tear the file.
        config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = config_path.with_suffix(config_path.suffix + ".tmp")
        tmp_path.write_text(yaml.dump(overlay, default_flow_style=False, sort_keys=False))
        # 0600 before the rename — see the server-config editor above.
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, config_path)
        logger.info("Wrote instance config to %s", config_path)

    # Persist secrets to .env_overlay (in data volume, never in git)
    secrets_to_persist = {}
    if request.keboola_token:
        secrets_to_persist["KEBOOLA_STORAGE_TOKEN"] = request.keboola_token
    if request.keboola_url:
        secrets_to_persist["KEBOOLA_STACK_URL"] = request.keboola_url

    if secrets_to_persist:
        changed_keys.add("secrets")
        # SECURITY (#12): this path writes KEBOOLA_STORAGE_TOKEN to the plaintext
        # .env_overlay even when the Fernet vault is configured, bypassing
        # encryption-at-rest. Warn so it's visible; full fix (route datasource
        # tokens through system_secrets_repo()/persist_overlay_token, which needs
        # the token read-path audited so resolution doesn't break) is a tracked
        # follow-up. chmod 0o600 below limits exposure to same-uid readers only.
        from app.secrets_vault import vault_key_configured

        if request.keboola_token and vault_key_configured():
            logger.warning(
                "Persisting KEBOOLA_STORAGE_TOKEN to plaintext .env_overlay while "
                "AGNES_VAULT_KEY is configured — this bypasses the encrypted vault "
                "(tracked follow-up: route datasource tokens through the vault)."
            )

        # Resolve via _state_dir() so the path matches app/main.py's
        # startup-time read of the same overlay. Without this, an operator
        # on the flat-mount layout (STATE_DIR=/data-state) would write
        # secrets to /data/state/.env_overlay here while the app reads
        # from /data-state/.env_overlay — silent loss on next restart.
        from app.secrets import _state_dir

        overlay_path = _state_dir() / ".env_overlay"
        overlay_path.parent.mkdir(parents=True, exist_ok=True)

        # Merge with existing overlay
        existing_overlay = {}
        if overlay_path.exists():
            for line in overlay_path.read_text().splitlines():
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    existing_overlay[k.strip()] = v.strip()
        existing_overlay.update(secrets_to_persist)

        overlay_path.write_text("\n".join(f"{k}={v}" for k, v in existing_overlay.items()) + "\n")
        try:
            overlay_path.chmod(0o600)
        except OSError:
            pass
        logger.info("Persisted %d secrets to .env_overlay", len(secrets_to_persist))

        # Inject into current process environment
        for k, v in secrets_to_persist.items():
            os.environ[k] = v

    # Invalidate cached instance config so next read picks up changes.
    # Use the public helper (matches `/api/admin/server-config`); reaching
    # into the private global silently breaks if the cache layout changes.
    from app.instance_config import reset_cache

    reset_cache()
    if request.data_source == "keboola":
        from app.connections_seed import point_setup_keboola_connection

        try:
            point_setup_keboola_connection(request.keboola_url)
        except Exception:
            logger.exception("Could not point the Keboola source connection at the configured stack")
    rebuild_bigquery_extract_if_projects_moved(background, projects_before)

    # Changed key NAMES only — never values (secret-bearing keys/config
    # content never enters an audit record).
    log_safe(
        user_id=user.get("id"),
        action="instance.configure",
        resource="instance.yaml",
        params={"keys": sorted(changed_keys), **({"tables_widened": tables_widened} if tables_widened else {})},
    )

    return {
        "status": "ok",
        "data_source": request.data_source,
        "connection": "verified" if request.data_source != "local" else "local",
    }


def _split_keboola_table_id(full_id: str, fallback_name: str = "") -> tuple[str, str]:
    """Split a Keboola table id into ``(bucket, source_table)``.

    Keboola convention: ``<stage>.<bucket-id>.<table>`` where stage ∈
    ``{in, out, sys}`` and bucket-id typically starts with ``c-``
    (e.g. ``in.c-finance.orders``). Storage API export-async needs the
    FULL ``<stage>.<bucket-id>`` as the bucket arg — a stripped
    ``c-finance`` 404s. The 2-segment fallback covers id strings
    without the stage prefix; the 0/1-segment path returns empty
    bucket and uses ``fallback_name`` as the table name so the row
    fails loud at sync time rather than silently registering with
    no source coordinates.
    """
    parts = (full_id or "").strip().split(".")
    if len(parts) >= 3:
        return ".".join(parts[:-1]), parts[-1]
    if len(parts) == 2:
        return parts[0], parts[1]
    return "", fallback_name or full_id


def _build_keboola_discovery_plan(
    conn: duckdb.DuckDBPyConnection,
    discovered: list[dict],
) -> dict:
    """Inspect ``discovered`` (output of ``KeboolaClient.discover_all_tables``)
    against the live registry and bucket every entry into one of:

      - ``new``: not in registry, will be inserted.
      - ``existing_match``: row already in registry under the same id
        AND its ``(bucket, source_table)`` matches what discovery would
        write — no-op, nothing to do.
      - ``existing_drift``: a row in the registry conflicts with what
        discovery would write. Two flavours, both surfaced for operator
        visibility but **never overwritten**:

          1. Same registry id, different ``(bucket, source_table)`` —
             admin corrected the coordinates inline (rarer).
          2. Different registry id but the discovered ``name`` clashes
             with an existing row's ``name`` (case-insensitive). Real
             example: registry has ``id='kbc_job', name='kbc_job',
             bucket='in.c-kbc_telemetry'``; Keboola exposes the same
             logical table at id ``in.c-keboola-storage.job`` (which
             slugs to a different ``table_id``). Without this
             check, auto-discovery would insert a duplicate ``kbc_job``
             whose Storage API export-async 404s.

      - ``invalid``: id couldn't produce a usable ``table_id`` slug.

    Each bucket carries the exact rows; the API endpoint composes a
    summary + (optionally) executes. Pre-fix, this logic was inlined
    in ``_discover_and_register_tables`` and there was no way to see
    what would change without writing.
    """
    repo = table_registry_repo()
    # Pre-load all keboola rows once so the name-collision lookup
    # below is O(1) per discovered entry. Falls back to per-id
    # `repo.get(...)` calls when list_all isn't available — keeps
    # the single-row test stubs working without forcing them to
    # implement list_all.
    try:
        registry_rows = repo.list_all()
    except AttributeError:
        registry_rows = []
    all_rows = [r for r in registry_rows if r.get("source_type") == "keboola"]
    by_name: dict[str, dict] = {(r.get("name") or "").strip().lower(): r for r in all_rows}
    # §3.2 — one pass over the policied rows, so the physical-source-twin
    # check below is an O(1) dict hit per discovered entry rather than a
    # fresh `list_all()` scan each time (discovery routinely walks
    # hundreds of tables). Same signal vocabulary as the register/update
    # interlocks, via `_policy_physical_source_signals`. A discovered
    # entry never carries a `connection_id` (Keboola discovery is
    # single-connection by construction here), so its `bucket_table`
    # signal is always the wildcard case (`_bucket_table_signals_conflict`)
    # -- `policied_by_bucket_table` drops the connection component so that
    # lookup still catches a policied row that pins one, matching the
    # register/update interlocks' wildcard semantics rather than requiring
    # an exact, unreachable `connection_id` match.
    #
    # `policied_by_physical` is the same idea over the CANONICAL identifier
    # (`_canonical_physical_identifiers`), keyed on (engine, container, table)
    # with the connection and namespace components dropped for the same
    # wildcard reason. For Keboola the two indexes agree by construction, but
    # keying discovery on the canonical identifier is what keeps this plan and
    # the register/update interlocks from drifting apart as new
    # representations are added.
    policied_by_signal: dict = {}
    policied_by_bucket_table: dict = {}
    policied_by_physical: dict = {}
    for row in registry_rows:
        if not row.get("access_policy_sql"):
            continue
        for signal in _policy_physical_source_signals(row):
            policied_by_signal.setdefault(signal, row)
            if signal[0] == "bucket_table":
                _, sig_type, _sig_conn, sig_bucket, sig_table = signal
                policied_by_bucket_table.setdefault((sig_type, sig_bucket, sig_table), row)
            elif signal[0] == "phys":
                _, sig_engine, _sig_conn, _sig_ns, sig_container, sig_table = signal
                policied_by_physical.setdefault((sig_engine, sig_container, sig_table), row)

    plan = {"new": [], "existing_match": [], "existing_drift": [], "invalid": []}
    for table in discovered:
        full_id = (table.get("id") or "").strip()
        # Slug used as the registry primary key. Lowercase, dots/spaces
        # → underscores. Stable across discovery runs.
        table_id = full_id.lower().replace(".", "_").replace(" ", "_")
        if not table_id:
            plan["invalid"].append(
                {
                    "table_id": "",
                    "full_id": full_id,
                    "reason": "empty id from discovery payload",
                }
            )
            continue

        # Prefer Keboola's authoritative `bucket_id` (separate field in
        # the API response, normalised by `discover_all_tables`) over
        # parsing the full id string. Fall back to the parser when
        # the API didn't return bucket_id (older fallback path inside
        # discover_all_tables).
        bucket = (table.get("bucket_id") or "").strip()
        name = (table.get("name") or "").strip()
        source_table = name
        if not bucket or not source_table:
            bucket, source_table = _split_keboola_table_id(full_id, source_table)

        entry = {
            "table_id": table_id,
            "name": table.get("name", table_id),
            "full_id": full_id,
            "bucket": bucket,
            "source_table": source_table,
        }

        existing = repo.get(table_id)
        if existing is not None:
            ex_bucket = existing.get("bucket") or ""
            ex_source_table = existing.get("source_table") or ""
            if ex_bucket == bucket and ex_source_table == source_table:
                plan["existing_match"].append(entry)
            else:
                plan["existing_drift"].append(
                    {
                        **entry,
                        "registry_bucket": ex_bucket,
                        "registry_source_table": ex_source_table,
                        "registry_id": existing.get("id"),
                        "drift_kind": "same_id_diff_coords",
                    }
                )
            continue

        # No row at this id. Look for a name collision (admin
        # registered the same logical table under a different id).
        name_match = by_name.get(name.lower()) if name else None
        if name_match is not None:
            plan["existing_drift"].append(
                {
                    **entry,
                    "registry_bucket": name_match.get("bucket") or "",
                    "registry_source_table": name_match.get("source_table") or "",
                    "registry_id": name_match.get("id"),
                    "drift_kind": "name_collision",
                }
            )
            continue

        # §3.2 — the physical-source twin. Everything the writer takes out
        # of `new` is registered as `query_mode='materialized'` with no
        # `server_only`: the distributable shape `agnes pull` downloads,
        # and one whose next sync tick writes the raw rows to parquet with
        # no further admin action. The id/name checks above do NOT cover
        # this: a policied row that was renamed, or registered under a
        # hand-picked id, matches neither — so discovery would insert a
        # twin of it and route the policy around in bulk. Classify it
        # `invalid` (rather than raising) so one governed table never
        # aborts a whole discovery run, and the operator sees in the
        # dry-run exactly which row blocked it and why.
        my_signals = _policy_physical_source_signals(
            {
                "source_type": "keboola",
                "bucket": bucket,
                "source_table": source_table,
            }
        )
        policied_twin = next(
            (policied_by_signal[s] for s in my_signals if s in policied_by_signal),
            None,
        )
        if policied_twin is None:
            # Wildcard direction: this discovered entry carries no
            # `connection_id`, so fall back to the connection-agnostic
            # index for a policied row over the same bucket/table pinned
            # to a specific connection.
            policied_twin = next(
                (
                    policied_by_bucket_table[(s[1], s[3], s[4])]
                    for s in my_signals
                    if s[0] == "bucket_table" and (s[1], s[3], s[4]) in policied_by_bucket_table
                ),
                None,
            )
        if policied_twin is None:
            # Canonical-identifier direction — the index the register/update
            # interlocks resolve a twin through, so a policied row that spells
            # its pointer differently (today: nothing extra for Keboola;
            # tomorrow: whatever representation is added next) is caught here
            # too rather than only on the hand-registration path.
            policied_twin = next(
                (
                    policied_by_physical[(s[1], s[4], s[5])]
                    for s in my_signals
                    if s[0] == "phys" and (s[1], s[4], s[5]) in policied_by_physical
                ),
                None,
            )
        if policied_twin is not None:
            plan["invalid"].append(
                {
                    **entry,
                    "reason": (
                        "access_policy_physical_source_conflict: this source is already "
                        f"registered as {policied_twin.get('id')!r} "
                        f"({policied_twin.get('name')!r}) with an access policy attached -- "
                        "auto-discovery would register a copy with no policy of its own, "
                        "which routes the policy around; if you need a second row, register "
                        "it by hand and attach a policy to it in the same breath, or point "
                        "it at a different physical source"
                    ),
                }
            )
            continue

        plan["new"].append(entry)
    return plan


def _discover_and_register_tables(
    conn: duckdb.DuckDBPyConnection,
    user_email: str,
    *,
    dry_run: bool = False,
) -> dict:
    """Discover tables from configured source and register them.

    Behavior:
      - Only the configured source type ``keboola`` is supported here
        (BigQuery uses a different discovery endpoint).
      - Already-registered rows are NEVER overwritten. The plan
        classifies them as ``existing_match`` (no-op, registry agrees
        with discovery) or ``existing_drift`` (admin edited the
        coordinates; left alone, surfaced in the response so the
        operator sees the divergence).
      - ``dry_run=True`` returns the plan without writing anything —
        useful for auditing before a re-discovery on a registry that
        already has admin overrides.
    """
    from app.instance_config import get_data_source_type, get_value

    source_type = get_data_source_type()
    if source_type != "keboola":
        return {
            "registered": 0,
            "skipped": 0,
            "errors": 0,
            "drifted": 0,
            "tables": [],
            "source": source_type,
            "dry_run": dry_run,
        }

    from app.datasource_secrets import keboola_instance_token
    from connectors.keboola.client import KeboolaClient

    # Read from data_source.keboola (matches what /api/admin/configure writes)
    url = get_value("data_source", "keboola", "stack_url", default="")
    token_env = get_value("data_source", "keboola", "token_env", default="KEBOOLA_STORAGE_TOKEN")
    token, _provenance = keboola_instance_token(token_env)

    client = KeboolaClient(token=token or "", url=url)
    discovered = client.discover_all_tables()

    plan = _build_keboola_discovery_plan(conn, discovered)
    drift_summary = [
        {
            "table_id": e["table_id"],
            "discovery": {"bucket": e["bucket"], "source_table": e["source_table"]},
            "registry": {"bucket": e["registry_bucket"], "source_table": e["registry_source_table"]},
        }
        for e in plan["existing_drift"]
    ]

    if dry_run:
        return {
            "registered": 0,
            "skipped": len(plan["existing_match"]),
            "errors": len(plan["invalid"]),
            "drifted": len(plan["existing_drift"]),
            "tables": [e["table_id"] for e in plan["new"]],
            "would_register": [e["table_id"] for e in plan["new"]],
            "drift": drift_summary,
            "invalid": plan["invalid"],
            "source": "keboola",
            "dry_run": True,
        }

    repo = table_registry_repo()
    registered = 0
    errors = 0
    raced = 0
    table_names = []

    for entry in plan["new"]:
        try:
            with _locked_registry_row(entry["table_id"]) as existing:
                if existing is not None:
                    logger.warning(
                        "Auto-discover skipped %s: a %s row was registered under that id after the plan was built",
                        entry["table_id"],
                        existing.get("source_type"),
                    )
                    raced += 1
                    continue
                _register_discovered_keboola_table(repo, entry, user_email)
            registered += 1
            table_names.append(entry["table_id"])
        except Exception as e:
            logger.warning("Failed to register %s: %s", entry["table_id"], e)
            errors += 1

    if plan["existing_drift"]:
        logger.warning(
            "Auto-discover skipped %d row(s) where the admin-edited "
            "bucket/source_table differs from discovery — preserving "
            "the admin values. Run with dry_run=True to see the deltas.",
            len(plan["existing_drift"]),
        )

    return {
        "registered": registered,
        "skipped": len(plan["existing_match"]) + raced,
        "errors": errors + len(plan["invalid"]),
        "drifted": len(plan["existing_drift"]),
        "tables": table_names,
        "drift": drift_summary,
        "invalid": plan["invalid"],
        "source": "keboola",
        "dry_run": False,
    }


def _register_discovered_keboola_table(repo, entry: dict, user_email: str) -> None:
    repo.register(
        id=entry["table_id"],
        name=entry["name"],
        source_type="keboola",
        bucket=entry["bucket"],
        source_table=entry["source_table"],
        query_mode="materialized",
        registered_by=user_email,
        description=f"Auto-discovered from Keboola: {entry['full_id']}",
    )


@router.post("/discover-and-register")
def discover_and_register(
    dry_run: bool = False,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Discover tables from configured source and auto-register them.

    Combines discover-tables + register-table into one call. Already-
    registered rows are NEVER overwritten — admin edits to bucket /
    source_table win. The response surfaces a ``drift`` array listing
    any rows where discovery would have written different coordinates
    than what's in the registry, so operators can audit divergence
    after a Keboola-side bucket rename / table move.

    Query params:
      - ``dry_run=true`` returns the plan without writing anything.
        Lists ``would_register``, ``drift``, and ``invalid`` so an
        operator can decide whether to proceed (or, in the drift case,
        which side they want to fix).

    Used by /setup wizard and AI agents.
    """
    try:
        result = _discover_and_register_tables(
            conn,
            user.get("email", "admin"),
            dry_run=dry_run,
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Discovery and registration failed: {e}")


# ---------------------------------------------------------------------------
# Scheduler-driven LLM pipeline endpoints (#176)
#
# The scheduler container drives these via HTTP rather than running them
# in-process — same reasoning as the existing /api/marketplaces/sync-all
# job: DuckDB allows only one writer per file across processes, and the
# app keeps a long-lived handle on system.duckdb. Routing through the app
# inherits the existing connection without contention.
#
# Each endpoint is `def` (sync), so FastAPI runs it in a thread pool —
# the underlying jobs do blocking I/O (LLM calls, DuckDB writes,
# filesystem scans). Running on the asyncio thread would block health
# checks for the duration of a job.
# ---------------------------------------------------------------------------


@router.post("/run-session-collector")
def run_session_collector(
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Trigger the session-collector job from the scheduler.

    Walks /home/*/user/sessions/*.jsonl and copies new files into
    /data/user_sessions/<user>/. Idempotent — already-collected files
    are skipped.
    """
    from services.session_collector import collector

    # Call run() not main(): main() does argparse.parse_args() which would
    # try to parse uvicorn's sys.argv and SystemExit(2) the worker.
    rc: int = 1
    stats: dict = {}
    job_error: Exception | None = None
    try:
        rc, stats = collector.run(dry_run=False, verbose=False)
    except Exception as e:
        job_error = e

    audit_params: dict = {"rc": rc, **stats}
    if job_error is not None:
        audit_params["unhandled_error"] = f"{type(job_error).__name__}: {job_error}"

    audit_repo().log(
        user_id=user.get("id"),
        client_kind=client_kind_from_user(user),
        action="run_session_collector",
        resource="job:session-collector",
        params=audit_params,
    )

    if job_error is not None:
        raise HTTPException(status_code=500, detail=audit_params["unhandled_error"])

    return {"ok": rc == 0, "details": {"rc": rc, **stats}}


def _first_provider_refusal(errors_detail: list[dict]) -> str | None:
    from src.session_analysis.extract import parse_provider_refusal

    for entry in errors_detail:
        error = str(entry.get("error") or "")
        if parse_provider_refusal(error) is not None:
            return error[:_PROVIDER_REFUSAL_AUDIT_CHARS]
    return None


_PROVIDER_REFUSAL_AUDIT_CHARS = 1000


def record_session_processor_run(user: dict, processor: str, stats: dict, job_error: Exception | None = None) -> dict:
    audit_params: dict = {
        "processor": processor,
        "scanned": stats.get("scanned", 0),
        "processed": stats.get("processed", 0),
        "skipped": stats.get("skipped", 0),
        "capped": stats.get("capped", 0),
        "errors": stats.get("errors", 0),
        "items_extracted": stats.get("items_extracted", 0),
    }
    if "store" in stats:
        audit_params["store"] = stats["store"]
    if job_error is not None:
        audit_params["unhandled_error"] = f"{type(job_error).__name__}: {job_error}"
    refused = _first_provider_refusal(stats.get("errors_detail") or [])
    if refused is not None:
        audit_params["provider_refused"] = refused
    log_safe(
        user_id=user.get("id"),
        client_kind=client_kind_from_user(user),
        action=f"run_session_processor:{processor}",
        resource=f"job:session-processor:{processor}",
        params=audit_params,
    )
    return audit_params


@router.post("/run-session-processor")
def run_session_processor(
    processor: str = Query(..., description="Processor name (e.g. 'verification', 'usage')"),
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Trigger one session-pipeline processor against /data/user_sessions/*.

    Replaces the per-processor /run-* endpoints with a single parametrized
    entry. The scheduler invokes this once per registered processor on its
    own cadence; processors are independent (one slow / failing processor
    can't block any other).

    Returns 400 if `processor` is unknown. The verification processor
    requires an LLM extractor — if the instance has no ai: config and no
    ANTHROPIC_API_KEY / LLM_API_KEY, it won't appear in the registry and
    the call returns 400 the same as a misspelled name.
    """
    from services.session_pipeline.runner import run_processor as _run_processor
    from services.session_processors import get_processor, list_processor_names
    from src.db import get_system_db
    from src.repositories import use_pg

    proc = get_processor(processor)
    if proc is None:
        raise HTTPException(
            status_code=400,
            detail=(f"Unknown processor '{processor}'. Known: {', '.join(list_processor_names())}"),
        )

    # Reject overlapping invocations of the same processor (PR #232 review).
    # See `_get_processor_run_lock` docstring for why this matters
    # (verification_evidence row duplication on race).
    proc_lock = _get_processor_run_lock(processor)
    if not proc_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail=f"Processor '{processor}' is already running",
        )

    # run_processor / the processors resolve their state through the repository
    # factory and ignore ``conn``; on Postgres pass None so the system DuckDB is
    # never opened (forbidden invariant).
    job_conn = None if use_pg() else get_system_db()
    # This attempt-count cap exists to bound wall-clock/CPU from processors
    # that make synchronous, blocking LLM calls per session (verification).
    # "usage" is pure local jsonl parsing + repository writes — no network
    # I/O — so it stays exempt from THIS cap (Devin Review, PR #894: capping
    # it too would just throttle telemetry-extraction throughput, draining a
    # bulk backfill/onboarding wave at cap-size-per-tick instead of clearing
    # it in one run). Default-capped for any other/future processor
    # (safe-by-default).
    #
    # CORRECTION (incident 2026-07-20): the #894 claim that exempting usage
    # from a per-tick cap has "no safety benefit" was wrong — an uncapped
    # usage run against a large onboarding-wave backlog held the
    # request-serving process for ~6 minutes (app-wide 503s), because an
    # attempt-count cap was never the only lever. run_processor() now also
    # enforces a per-tick WALL-CLOCK time budget
    # (services/session_pipeline/runner.py, time_budget_seconds, default
    # 150s) that applies to every processor regardless of this exemption —
    # that budget is the load-bearing guard against a repeat of this
    # incident, so usage stays safely exempt from the attempt-count cap
    # without being unbounded in wall-clock terms. Do not re-exempt usage
    # from the time budget too.
    session_processor_cap = None if processor == "usage" else _session_processor_max_per_run()
    # A processor may declare its own, config-driven per-run cap as a
    # `max_sessions_per_run` attribute (read via getattr, so no existing
    # processor has to change). `facets` sets it from
    # `session_analysis.max_conversations_per_run`, which instance.yaml
    # documents as "per scheduler tick, per corpus" — without this the
    # analyst corpus was bounded only by the env default above and lowering
    # that YAML knob to cap a backfill did nothing at all. The TIGHTER of
    # the two wins: the env var is the platform-wide protective ceiling, the
    # processor's own value is the operator's explicit cost control for that
    # corpus, and neither should be able to loosen the other.
    declared_cap = getattr(proc, "max_sessions_per_run", None)
    if isinstance(declared_cap, int) and declared_cap > 0:
        session_processor_cap = (
            declared_cap if session_processor_cap is None else min(session_processor_cap, declared_cap)
        )
    stats: dict = {}
    job_error: Exception | None = None
    try:
        if processor == "facets":
            from services.session_processors.facets_store import run_facets_tick

            stats = run_facets_tick(job_conn, proc, max_sessions_per_run=session_processor_cap)
        else:
            stats = _run_processor(job_conn, proc, max_sessions_per_run=session_processor_cap)
        # Rebuild daily rollups after a successful usage run so the
        # marketplace / admin dashboards see fresh aggregates. Backend-aware
        # (#728 — the free-function DuckDB-only producer left rollups
        # permanently empty on Postgres); incremental (last-7-days) so it's
        # cheap. Kept here (not in runner.py) to stay processor-agnostic at
        # the framework level.
        if processor == "usage" and stats.get("errors", 0) == 0:
            from datetime import datetime, timedelta

            try:
                since_day = (datetime.now(UTC) - timedelta(days=7)).date()
                usage_repo().rebuild_rollups(since_day=since_day, upgrade_attribution=stats.get("capped", 0) == 0)
            except Exception as rollup_exc:
                logger.warning("usage rollup rebuild failed: %s", rollup_exc)
    except Exception as e:
        # Capture and re-raise after audit so an unhandled runner error
        # (DuckDB lock, network blip, unexpected SDK type) still leaves a
        # row in audit_log — the /admin/scheduler-runs page is the
        # operator's only signal beyond docker logs.
        job_error = e
    finally:
        if job_conn is not None:
            try:
                job_conn.close()
            except Exception:
                pass
        # Always release, even if the runner raised. A leaked lock would
        # wedge the processor permanently until process restart.
        proc_lock.release()

    audit_params = record_session_processor_run(user, processor, stats, job_error)

    if job_error is not None:
        raise HTTPException(status_code=500, detail=audit_params["unhandled_error"])

    return {"ok": stats.get("errors", 0) == 0, "details": stats}


@router.post("/run-knowledge-packaging", status_code=202)
def run_knowledge_packaging(
    user: dict = Depends(require_admin),
):
    """Enqueue a ``knowledge-packaging`` worker job (K3, #798).

    TCRD-296 synthesis C.15: this used to run the packaging pass INLINE,
    synchronously, inside the request — the scheduler's own 600s client
    timeout was the only bound on it, and a pass slower than that left the
    NEXT scheduler tick free to fire a second, overlapping call. Two
    overlapping in-process runs raced each other hard enough to OOM the
    app (see ``src.knowledge_packaging``'s module docstring for the exact
    collision). This endpoint is now a thin enqueue: the actual pass runs
    as the ``knowledge-packaging`` worker job kind
    (``app/worker/kinds.py::_run_knowledge_packaging``), which supplies the
    single-run guarantee (idempotency-keyed enqueue below, plus a
    belt-and-braces PG advisory lock inside the handler) and a wall-clock
    time budget — a scheduler tick can no longer overlap a still-running
    pass. Poll ``GET /api/jobs/{job_id}`` (or ``agnes admin jobs show
    <job_id>``) for the result, or use
    ``GET /api/admin/knowledge-packaging/status`` for a summary of the
    last run.

    Returns 202 with ``{"status": "queued", "job_id": ...}`` on a fresh
    enqueue. Returns 409 with the in-flight ``job_id`` when a run is
    already ``'queued'``/``'running'`` (the scheduler's own cadence can
    legitimately outpace a slow pass — this is expected, not an error to
    page on). Returns 501 (typed ``requires_worker_role``) when this
    process has no worker role: enqueueing here would leave the job
    ``'queued'`` forever with nothing to claim it — see
    ``docs/observability.md`` -> "Knowledge packaging" for the operator
    fix (give a process ``AGNES_ROLE`` including ``worker`` — the default
    ``all`` role already does).
    """
    from app.roles import Role, role_enabled
    from src.repositories import jobs_repo

    if not role_enabled(Role.WORKER):
        raise HTTPException(
            status_code=501,
            detail={
                "error": "requires_worker_role",
                "message": (
                    "knowledge packaging needs the worker role — this process has no "
                    "worker loop to claim the job. Run it on (or add) a process whose "
                    "AGNES_ROLE includes 'worker' (the default 'all' role already does)."
                ),
            },
        )

    job = jobs_repo().enqueue("knowledge-packaging", {}, idempotency_key="knowledge-packaging")
    already_in_progress = job["deduped"]

    log_safe(
        user_id=user.get("id"),
        client_kind=client_kind_from_user(user),
        action="run_knowledge_packaging",
        resource="job:knowledge-packaging",
        params={"job_id": job["id"], "deduped": already_in_progress},
        result="error.in_progress" if already_in_progress else "success",
    )

    if already_in_progress:
        raise HTTPException(
            status_code=409,
            detail={"error": "knowledge_packaging_already_in_progress", "job_id": job["id"]},
        )

    return {"status": "queued", "job_id": job["id"]}


@router.get("/knowledge-packaging/status")
def knowledge_packaging_status(
    _user: dict = Depends(require_admin),
):
    """Observability summary for the ``knowledge-packaging`` worker job
    kind (TCRD-296 synthesis C.15): the most recent run's outcome, whether
    one is running right now, and (best-effort) when the next scheduled
    run is due.

    ``last_run``: the most recent ``knowledge-packaging`` job row
    (regardless of status), or ``null`` if the kind has never run on this
    instance — ``{"job_id", "status", "created_at", "finished_at",
    "result"}`` where ``result`` is the pass summary (built/skipped/
    pruned/errors/interrupted_reason/duration_s/collections_total/
    collections_processed) when the job completed.
    ``running``: whether a ``knowledge-packaging`` job is currently
    ``'queued'`` or ``'running'``.
    ``next_due``: an ISO timestamp estimate (last completed run's
    ``created_at`` + ``SCHEDULER_KNOWLEDGE_PACKAGING_INTERVAL``), or
    ``null`` when no run has completed yet or the scheduler's durable
    last-run marker can't be read — this is an ESTIMATE (the scheduler
    process's own last-run/interval state is the authority; see
    ``services/scheduler/__main__.py``), not a guaranteed next-fire time.
    """
    from src.repositories import jobs_repo

    rows = jobs_repo().list(kind="knowledge-packaging", limit=1)
    last_run = None
    running = False
    if rows:
        row = rows[0]
        running = row.get("status") in ("queued", "running")
        last_run = {
            "job_id": row.get("id"),
            "status": row.get("status"),
            "created_at": row.get("created_at"),
            "finished_at": row.get("finished_at"),
            "result": (row.get("payload_json") or {}).get("result"),
        }

    return {"last_run": last_run, "running": running, "next_due": _knowledge_packaging_next_due()}


def _knowledge_packaging_next_due() -> str | None:
    """Best-effort estimate of the next ``knowledge-packaging`` scheduler
    tick, read from the scheduler's durable last-run marker
    (``services/scheduler/__main__.py``'s ``scheduler_last_run.json``, on
    the ``DATA_DIR`` volume the app and scheduler containers share).

    Never raises — this is observability, not a correctness dependency: a
    missing/unreadable marker file, an unset entry, or a malformed
    timestamp all resolve to ``None`` (unknown) rather than failing the
    status endpoint.
    """
    try:
        data_dir = Path(os.environ.get("DATA_DIR", "/data"))
        marker_path = data_dir / "state" / "scheduler_last_run.json"
        if not marker_path.exists():
            return None
        marker = json.loads(marker_path.read_text())
        last_run_iso = marker.get("knowledge-packaging")
        if not last_run_iso:
            return None
        last_run_dt = datetime.fromisoformat(last_run_iso)
        interval_s = int(os.environ.get("SCHEDULER_KNOWLEDGE_PACKAGING_INTERVAL", 15 * 60))
        return (last_run_dt + timedelta(seconds=interval_s)).isoformat()
    except Exception:
        logger.warning("knowledge-packaging status: could not estimate next_due", exc_info=True)
        return None


@router.post("/run-knowledge-digests")
def run_knowledge_digests(
    user: dict = Depends(require_admin),
):
    """Regenerate maintained digests whose source fingerprint changed.

    Scheduler-driven (K4, #799): fingerprints each digest's instructions +
    source corpora, regenerates via LLM only when the fingerprint changed
    (concurrency 1, budget/timeout-capped). Failures keep the previous
    markdown and mark the digest visibly stale. Mirrors
    run_knowledge_packaging's audit + error posture.
    """
    from src.knowledge_digests import run_digest_pass

    job_error: Exception | None = None
    summary: dict = {}
    try:
        summary = run_digest_pass()
    except Exception as e:
        job_error = e

    audit_params: dict = {
        "generated": len(summary.get("generated", [])),
        "skipped": len(summary.get("skipped", [])),
        "stale": len(summary.get("stale", [])),
        "errors": len(summary.get("errors", [])),
    }
    if job_error is not None:
        audit_params["unhandled_error"] = f"{type(job_error).__name__}: {job_error}"

    audit_repo().log(
        user_id=user.get("id"),
        client_kind=client_kind_from_user(user),
        action="run_knowledge_digests",
        resource="job:knowledge-digests",
        params=audit_params,
    )

    if job_error is not None:
        raise HTTPException(status_code=500, detail=audit_params["unhandled_error"])

    return {"ok": not summary.get("errors"), "details": summary}


# ---------------------------------------------------------------------------
# Jira self-healing endpoints — driven by the scheduler
#
# Parity with the legacy Data Broker ``jira-sla-poll.timer`` /
# ``jira-consistency.timer`` systemd units, but invoked from the in-cluster
# scheduler container instead of host systemd. Both endpoints
# short-circuit with ``{"status": "skipped", "reason":
# "jira_not_configured"}`` when the ``JIRA_*`` env vars are unset — a
# customer without Jira ingest pays nothing for the default scheduler
# entries.
# ---------------------------------------------------------------------------


@router.post("/run-jira-sla-poll")
def run_jira_sla_poll(
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Refresh SLA + status fields for open Jira tickets.

    Webhooks update tickets on activity. Tickets that sit idle for hours
    don't fire webhooks; their ``elapsed_millis`` ages out, and SLA
    breaches go undetected. This job polls every open ticket with SLA
    data and re-fetches the live values from the Jira API. Self-heals
    stale ``status`` / ``resolution`` fields on the same pass — tickets
    closed during a webhook outage get corrected.

    Cadence: every 45 min by default (SCHEDULER_JIRA_SLA_POLL_INTERVAL) —
    long enough that a serial pass over every open ticket finishes before
    the next one is due; see the DEFAULTS comment in services/scheduler.
    Skipped gracefully when Jira is not configured.
    """
    from connectors.jira.scripts.poll_sla import run as _run_poll_sla

    stats: dict = {}
    job_error: Exception | None = None
    try:
        stats = _run_poll_sla(dry_run=False)
    except ValueError as e:
        # Scheduler-driven endpoints prefer a 200 skip over a 500 — the
        # operator sees the no-op in audit_log without alert noise.
        audit_repo().log(
            user_id=user.get("id"),
            client_kind=client_kind_from_user(user),
            action="run_jira_sla_poll",
            resource="job:jira-sla-poll",
            params={"status": "skipped", "reason": str(e)[:200]},
        )
        return {"status": "skipped", "reason": "jira_not_configured", "detail": str(e)}
    except Exception as e:
        job_error = e

    audit_params: dict = {
        "open_issues": stats.get("open_issues", 0),
        "updated": stats.get("updated", 0),
        "healed": stats.get("healed", 0),
        "skipped": stats.get("skipped", 0),
        "failed": stats.get("failed", 0),
        "elapsed_sec": round(float(stats.get("elapsed_sec", 0.0)), 2),
    }
    if job_error is not None:
        audit_params["unhandled_error"] = f"{type(job_error).__name__}: {job_error}"

    audit_repo().log(
        user_id=user.get("id"),
        client_kind=client_kind_from_user(user),
        action="run_jira_sla_poll",
        resource="job:jira-sla-poll",
        params=audit_params,
    )

    if job_error is not None:
        raise HTTPException(status_code=500, detail=audit_params["unhandled_error"])

    return {"ok": stats.get("failed", 0) == 0, "details": stats}


@router.post("/run-jira-consistency-check")
def run_jira_consistency_check(
    max_age_days: int = 30,
    auto_fix: bool = True,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Validate Jira parquet against the Jira API and backfill small gaps.

    Compares three sources: Jira API (ground truth), raw JSON, and
    parquet. Auto-fixes small webhook-loss gaps (≤10 issues); larger
    gaps are reported and require manual review.

    Cadence: every 30 min by default (SCHEDULER_JIRA_CONSISTENCY_INTERVAL).
    Default ``max_age_days=30`` keeps the routine cost bounded; an
    operator triggering a deeper validation passes a larger value.
    """
    from connectors.jira.scripts.consistency_check import (
        Config,
        JiraConsistencyChecker,
    )

    try:
        config = Config.from_env()
    except (ValueError, KeyError) as e:
        audit_repo().log(
            user_id=user.get("id"),
            client_kind=client_kind_from_user(user),
            action="run_jira_consistency_check",
            resource="job:jira-consistency-check",
            params={"status": "skipped", "reason": str(e)[:200]},
        )
        return {"status": "skipped", "reason": "jira_not_configured", "detail": str(e)}

    report: dict = {}
    job_error: Exception | None = None
    try:
        checker = JiraConsistencyChecker(config)
        report = checker.run_check(
            max_age_days=max_age_days,
            auto_fix=auto_fix,
            dry_run=False,
        )
    except Exception as e:
        job_error = e

    audit_params: dict = {
        "max_age_days": max_age_days,
        "auto_fix": auto_fix,
        "status": report.get("status"),
        "alert_level": report.get("alert_level"),
    }
    if job_error is not None:
        audit_params["unhandled_error"] = f"{type(job_error).__name__}: {job_error}"

    audit_repo().log(
        user_id=user.get("id"),
        client_kind=client_kind_from_user(user),
        action="run_jira_consistency_check",
        resource="job:jira-consistency-check",
        params=audit_params,
    )

    if job_error is not None:
        raise HTTPException(status_code=500, detail=audit_params["unhandled_error"])

    ok = report.get("status") == "success" and report.get("alert_level") != "ERROR"
    return {"ok": ok, "details": report}


# ---------------------------------------------------------------------------
# Flea-market guardrails — admin endpoints
#
# Backs /admin/store/submissions (the human triage page) and the override /
# retry / delete-submission action buttons. Every action here writes an
# audit_log row so the trail of "who force-published what, and why" is
# permanent — same governance posture as the corporate-memory + scheduler
# runs surfaces.
# ---------------------------------------------------------------------------


class StoreSubmissionAdminItem(BaseModel):
    """One store submission with its entity lifecycle fields."""

    id: str
    entity_id: str | None = None
    submitter_id: str
    submitter_email: str | None = None
    type: str
    name: str
    version: str | None = None
    status: str
    inline_checks: dict[str, Any] | None = None
    llm_findings: dict[str, Any] | None = None
    reviewed_by_model: str | None = None
    override_by: str | None = None
    override_reason: str | None = None
    file_size: int | None = None
    bundle_sha256: str | None = None
    bundle_purged_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    entity_visibility_status: str | None = None
    entity_version_history: list[dict[str, Any]] = []
    entity_version_no: int | None = None
    version_no: int | None = None


class StoreSubmitterItem(BaseModel):
    submitter_id: str
    submitter_email: str | None = None


class StoreSubmissionsListResponse(BaseModel):
    items: list[StoreSubmissionAdminItem]
    total: int
    limit: int
    skip: int
    submitters: list[StoreSubmitterItem] = []


@router.get("/store/submissions", response_model=StoreSubmissionsListResponse)
async def admin_list_store_submissions(
    status: str | None = None,
    submitter: str | None = None,
    type: str | None = None,
    name: str | None = None,
    version: str | None = None,
    q: str | None = None,
    sort: str | None = None,
    order: str | None = None,
    limit: int = 100,
    skip: Annotated[int, Query(le=MAX_OFFSET)] = 0,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """List flea-market guardrail submissions newest-first.

    All filters AND together. ``status`` is comma-separated
    (e.g. ``blocked_inline,blocked_llm``); ``archived`` and ``deleted`` are
    lifecycle states and combine with the verdict statuses as alternatives.
    ``submitter`` matches ``submitter_id`` exactly. ``type`` is a
    comma-separated list of ``skill`` / ``agent`` / ``plugin``. ``name`` and
    ``version`` are case-insensitive substrings; ``q`` matches the name,
    version or submitter email. ``limit`` clamped to [1, 500].
    """

    statuses = [s.strip() for s in (status or "").split(",") if s.strip()]
    lifecycles = [s for s in statuses if s in {"archived", "deleted"}]
    statuses = [s for s in statuses if s not in {"archived", "deleted"}]
    types = [t.strip() for t in (type or "").split(",") if t.strip()]
    if any(t not in {"skill", "agent", "plugin"} for t in types):
        raise HTTPException(status_code=400, detail="invalid_type")
    limit = max(1, min(int(limit), 500))
    skip = max(0, int(skip))

    try:
        items, total = store_submissions_repo().list_for_admin(
            status=statuses or None,
            submitter_id=submitter or None,
            types=types or None,
            name_substr=name or None,
            version_substr=version or None,
            query=(q or "").strip() or None,
            sort_by=sort or None,
            sort_order=order or None,
            lifecycle=lifecycles or None,
            limit=limit,
            skip=skip,
        )
    except ValueError as e:
        # Sort key whitelist rejection (#23) — surface as 400 so the UI
        # can show the operator a meaningful message instead of 500.
        msg = str(e)
        if msg.startswith("invalid_sort_key"):
            raise HTTPException(status_code=400, detail="invalid_sort_key")
        raise
    return {
        "items": items,
        "total": total,
        "limit": limit,
        "skip": skip,
        "submitters": store_submissions_repo().list_submitters(),
    }


class ModerationVerificationRequestItem(BaseModel):
    """One store entity whose author requested an organization verification
    review — the ``/admin/store`` moderation hub's "Verification requests"
    row. ``title`` falls back to ``name`` in the caller the same way the
    Jinja twin's ``e.title or e.name`` does."""

    id: str
    type: str
    name: str
    title: str | None = None
    owner_username: str | None = None
    created_at: datetime | None = None


class ModerationVerificationRequestsResponse(BaseModel):
    enabled: bool
    items: list[ModerationVerificationRequestItem]
    total: int
    limit: int


@router.get("/store/verification-requests", response_model=ModerationVerificationRequestsResponse)
async def admin_list_verification_requests(
    limit: int = 200,
    user: dict = Depends(require_admin),
):
    """Store entities with ``verification_state='requested'`` — the
    moderation hub's admin queue, no visibility filter so a pending/hidden
    entity still surfaces. ``GET /api/store/entities``'s own ``verification``
    facet only distinguishes ``verified``/``unverified`` (the union of
    ``none``/``requested``/``changes_requested``) for the public browse
    grid, so it cannot select ``requested`` alone; this is the read model
    ``/admin/store`` needs that no existing endpoint gives.

    ``enabled=false`` (``store.verification_enabled`` off) returns an empty
    queue rather than 404/501 — verification is a data-shape switch, not a
    backend requirement.
    """
    from app.instance_config import get_store_verification_enabled

    enabled = get_store_verification_enabled()
    limit = max(1, min(int(limit), 500))
    if not enabled:
        return ModerationVerificationRequestsResponse(enabled=False, items=[], total=0, limit=limit)

    items, total = store_entities_repo().list(verification_state=["requested"], limit=limit)
    return ModerationVerificationRequestsResponse(
        enabled=True,
        items=[ModerationVerificationRequestItem(**e) for e in items],
        total=total,
        limit=limit,
    )


@router.get("/store/submissions/{submission_id}", response_model=StoreSubmissionAdminItem)
async def admin_get_store_submission(
    submission_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    sub = store_submissions_repo().get(submission_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="submission_not_found")
    return sub


class StoreSubmissionSiblingItem(BaseModel):
    id: str
    status: str | None = None
    version: str | None = None
    created_at: datetime | None = None
    version_no: int | None = None
    reviewed_by_model: str | None = None
    is_current: bool


class StoreSubmissionAuditRow(BaseModel):
    id: str | None = None
    timestamp: datetime | None = None
    user_id: str | None = None
    actor_email: str = ""
    action: str
    resource: str | None = None
    params: dict[str, Any] | None = None
    result: str | None = None


class StoreSubmissionDetailResponse(BaseModel):
    sub: StoreSubmissionAdminItem
    other_count: int
    override_email: str
    submission_audit_rows: list[StoreSubmissionAuditRow]
    entity_audit_rows: list[StoreSubmissionAuditRow]
    entity_visibility_status: str | None = None
    entity_version_no: int | None = None
    submission_version_no: int | None = None
    entity_installer_count: int
    submission_delete_scope: Literal["record", "gone", "item", "elsewhere"]
    entity_manage_url: str
    delete_blocked_reason: str
    sibling_submissions: list[StoreSubmissionSiblingItem]
    guardrails_llm_ready: bool
    review_state: Literal["held", "in_flight"] | None = None


@router.get(
    "/store/submissions/{submission_id}/detail",
    response_model=StoreSubmissionDetailResponse,
)
async def admin_get_store_submission_detail(
    submission_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Everything the ``/admin/store/submissions/{id}`` detail page renders,
    as one typed read model — the React rebuild's sole data source."""

    subs = store_submissions_repo()
    sub = subs.get(submission_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="submission_not_found")

    ents = store_entities_repo()
    ent = None
    entity_visibility_status = None
    entity_version_no = None
    submission_version_no = None
    entity_installer_count = 0
    sibling_submissions: list[dict[str, Any]] = []
    if sub.get("entity_id"):
        entity_installer_count = user_store_installs_repo().installer_count(sub["entity_id"])
        ent = ents.get(sub["entity_id"])
        if ent:
            entity_visibility_status = ent.get("visibility_status")
            entity_version_no = ent.get("version_no")
            from app.api.store import _version_no_for_submission

            submission_version_no = _version_no_for_submission(ent, submission_id)
            history = ent.get("version_history") or []
            history_by_sub: dict[str, int] = {}
            for entry in history:
                sid = entry.get("submission_id")
                if sid:
                    try:
                        history_by_sub[sid] = int(entry.get("n"))
                    except (TypeError, ValueError):
                        continue
            for row in subs.list_for_entity(sub["entity_id"]):
                sibling_submissions.append(
                    {
                        "id": row["id"],
                        "status": row.get("status"),
                        "version": row.get("version"),
                        "created_at": row.get("created_at"),
                        "version_no": history_by_sub.get(row["id"]),
                        "reviewed_by_model": row.get("reviewed_by_model"),
                        "is_current": row["id"] == submission_id,
                    }
                )

    from src.store_versions import LIVE_VISIBILITY_STATUSES, safe_to_remove_whole_item

    entity_manage_url = ""
    delete_blocked_reason = ""
    if not sub.get("entity_id"):
        submission_delete_scope: Literal["record", "gone", "item", "elsewhere"] = "record"
    elif ent is None:
        submission_delete_scope = "gone"
    elif safe_to_remove_whole_item(
        sub["entity_id"],
        subs_repo=subs,
        ents_repo=ents,
        installs_repo=user_store_installs_repo(),
    ):
        submission_delete_scope = "item"
    else:
        submission_delete_scope = "elsewhere"
        entity_manage_url = f"/marketplace/flea/{sub['entity_id']}"
        reasons: list[tuple[str, str]] = []
        if entity_installer_count:
            people = (
                f"{entity_installer_count} "
                f"{'person has' if entity_installer_count == 1 else 'people have'} it installed"
            )
            reasons.append((people, people))
        try:
            from src.repositories import resource_grants_repo

            granted_groups = {
                g.get("group_id")
                for g in resource_grants_repo().list_all(resource_type="store_entity")
                if g.get("resource_id") == sub["entity_id"]
            }
        except Exception:
            granted_groups = set()
        if granted_groups:
            shared = f"it is shared with {len(granted_groups)} {'group' if len(granted_groups) == 1 else 'groups'}"
            reasons.append((f"{shared}, whose members can install it", shared))
        if entity_visibility_status in LIVE_VISIBILITY_STATUSES:
            if entity_visibility_status == "approved":
                reasons.append(("it is published, so anyone can install it", "it is published"))
            else:
                reasons.append(
                    (
                        "it is archived, and people who installed it are still served it",
                        "it is archived",
                    )
                )
        if (entity_version_no or 1) > 1 or len(sibling_submissions) > 1:
            reasons.append(("it has versions beyond this submission", "it has other versions"))
        if len(reasons) > 1:
            short = [r[1] for r in reasons]
            delete_blocked_reason = ", ".join(short[:-1]) + f" and {short[-1]}"
        elif reasons:
            delete_blocked_reason = reasons[0][0]
        else:
            delete_blocked_reason = "its history could not be read, so it is treated as depended on"

    other_count = subs.count_for_submitter(sub["submitter_id"], exclude_id=submission_id)

    user_repo = users_repo()
    override_email = ""
    if sub.get("override_by"):
        urow = user_repo.get_by_id(sub["override_by"])
        if urow:
            override_email = urow.get("email") or sub["override_by"]

    submission_resources = [
        f"store_submission:{submission_id}",
        f"store_entity:{submission_id}",
        submission_id,
    ]
    submission_audit_rows = audit_repo().query_for_resources(submission_resources, limit=100)
    entity_audit_rows: list[dict[str, Any]] = []
    if sub.get("entity_id"):
        entity_audit_rows = audit_repo().query_for_resources(
            [f"store_entity:{sub['entity_id']}"],
            limit=100,
        )
        entity_audit_rows = [
            r for r in entity_audit_rows if not (r.get("action") or "").startswith("store.submission.")
        ]

    actor_cache: dict[str, str] = {}

    def _resolve_actor(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            uid = row.get("user_id")
            if not uid:
                row["actor_email"] = ""
                continue
            if uid not in actor_cache:
                urow = user_repo.get_by_id(uid)
                actor_cache[uid] = (urow or {}).get("email") or uid
            row["actor_email"] = actor_cache[uid]

    _resolve_actor(submission_audit_rows)
    _resolve_actor(entity_audit_rows)

    from app.instance_config import get_guardrails_enabled, get_guardrails_llm_provider_ready

    return StoreSubmissionDetailResponse(
        sub=StoreSubmissionAdminItem(**sub),
        other_count=other_count,
        override_email=override_email,
        submission_audit_rows=[StoreSubmissionAuditRow(**r) for r in submission_audit_rows],
        entity_audit_rows=[StoreSubmissionAuditRow(**r) for r in entity_audit_rows],
        entity_visibility_status=entity_visibility_status,
        entity_version_no=entity_version_no,
        submission_version_no=submission_version_no,
        entity_installer_count=entity_installer_count,
        submission_delete_scope=submission_delete_scope,
        entity_manage_url=entity_manage_url,
        delete_blocked_reason=delete_blocked_reason,
        sibling_submissions=[StoreSubmissionSiblingItem(**s) for s in sibling_submissions],
        guardrails_llm_ready=get_guardrails_enabled() and get_guardrails_llm_provider_ready(),
        review_state=review_marker.review_state(sub),
    )


class _OverrideRequest(BaseModel):
    reason: str = Field(..., min_length=4, max_length=2000)


class StoreSubmissionOverrideResponse(BaseModel):
    ok: bool
    submission_id: str
    entity_id: str | None = None


class StoreSubmissionActionStatusResponse(BaseModel):
    ok: bool
    submission_id: str
    status: str


@router.post(
    "/store/submissions/{submission_id}/override",
    response_model=StoreSubmissionOverrideResponse,
)
@refreshes_admin_queue
async def admin_override_store_submission(
    submission_id: str,
    body: _OverrideRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Force-publish a previously-blocked submission.

    Flips the submission to ``status='overridden'`` and the linked
    store_entities row to ``visibility_status='approved'``, except a
    ``hidden`` row, which is Private and stays Private: the override clears
    the verdict, it does not choose the audience. Audit row captures who,
    why, and the verdict that was overridden so the next time this
    submission shows up, the trail is intact.
    """

    subs = store_submissions_repo()
    sub = subs.get(submission_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="submission_not_found")
    if sub["status"] not in {"blocked_inline", "blocked_llm", "review_error", "pending_llm"}:
        raise HTTPException(
            status_code=409,
            detail=f"cannot_override_status:{sub['status']}",
        )

    entity_id = sub.get("entity_id")
    if not entity_id:
        # v30+ ought to always carry entity_id. Legacy rows from the
        # pre-v30 inline-rollback design land here — refuse with a
        # message that points at the only path forward (Delete +
        # ask submitter to re-upload).
        raise HTTPException(
            status_code=409,
            detail="cannot_override_legacy_without_entity",
        )

    subs.set_override(submission_id, admin_user_id=user["id"], reason=body.reason)
    ents_repo = store_entities_repo()
    from app.api.store import _current_access, _version_no_for_submission

    entity_before = ents_repo.get(entity_id) or {}
    publish = _current_access(entity_before) != "private"
    overridden_n = _version_no_for_submission(entity_before, submission_id)
    publish_after_promotion = (
        publish
        and overridden_n is not None
        and overridden_n > int(entity_before.get("version_no") or 0)
        and review_quarantined(entity_before, subs.list_for_entity(entity_id))
    )
    if publish and not publish_after_promotion:
        ents_repo.set_visibility(entity_id, "approved")

    # Mirror the runner's deferred-promotion path. An override on a
    # v2+ edit/restore must promote the overridden version + swap the
    # on-disk live bundle, otherwise the entity stays at the prior
    # approved version and installers keep receiving stale bytes the
    # admin just told us to replace. For an initial v1 submission
    # (no prior approved) the version_no already matches — the loop
    # just no-ops and we skip promotion harmlessly.
    entity_row = ents_repo.get(entity_id) or {}
    promoted_to: int | None = None
    # Look up THIS submission's version entry by submission_id, NOT
    # by hash. Hash-based lookup breaks when the user re-uploads
    # byte-identical bundles (e.g. v2 same content as v1): the loop
    # picks the FIRST history entry with that hash (always v1, n=1),
    # so target_version_no lands at 1 instead of the actual new
    # entry's n. The forward-only `target > current` guard then
    # skips the promote, leaving the entity stuck at v1. Surfaced
    # live on a development deployment.
    target_version_no: int | None = _version_no_for_submission(
        entity_row,
        submission_id,
    )
    if target_version_no is not None and target_version_no > int(entity_row.get("version_no") or 0):
        from app.api.store import promote_to_version

        promoted_to = promote_to_version(
            entity_id,
            target_version_no,
            ents_repo,
        )
        if promoted_to is not None:
            # Re-read after promotion so attribution picks up the
            # new version's name/type if a rename was bundled in.
            entity_row = ents_repo.get(entity_id) or entity_row
            if publish_after_promotion:
                ents_repo.set_visibility(entity_id, "approved")
    if target_version_no == 1:
        from app.api.store import add_for_author

        try:
            add_for_author(entity_id)
        except Exception:
            logger.exception("admin override: could not add %s for its author", entity_id)

    # v46: attribution lookup is live — the next UsageProcessor tick
    # preloads the newly-approved entity by name.

    audit_repo().log(
        user_id=user["id"],
        action="store.submission.overridden",
        resource=f"store_submission:{submission_id}",
        params={
            "entity_id": entity_id,
            "reason": body.reason,
            "prior_status": sub["status"],
            "prior_findings": sub.get("llm_findings"),
            "prior_inline": sub.get("inline_checks"),
            "promoted_to_version_no": promoted_to,
        },
        result="success",
    )

    from app.api.store import _notify_submitter

    await run_in_threadpool(_notify_submitter, sub, decision="overridden", note=body.reason, actor=user)
    return {"ok": True, "submission_id": submission_id, "entity_id": entity_id}


def _claim_review_slot(submission_id: str) -> str:
    try:
        token = review_marker.mark_scheduled(submission_id)
    except CoordinationUnavailable:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "review_state_unavailable",
                "hint": "Cannot tell whether a review is already running for this submission. Try again shortly.",
            },
        )
    if token is None:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "review_in_flight",
                "hint": "A review is already running for this submission. Wait for its verdict.",
            },
        )
    return token


@router.post(
    "/store/submissions/{submission_id}/rescan",
    response_model=StoreSubmissionActionStatusResponse,
)
@refreshes_admin_queue
async def admin_rescan_store_submission(
    submission_id: str,
    background: BackgroundTasks,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Re-run **all** guardrail checks (inline + LLM) against the current
    bundle.

    Different from ``/retry``: rescan starts from scratch (re-runs the
    deterministic inline checks too) and is allowed regardless of
    current status. Use when check rules have changed and a previously-
    approved entity might now fail (or vice versa).

    Effects:
      * inline checks run sync; verdict written to ``inline_checks``
      * on inline fail → ``status='blocked_inline'``, entity held at
        ``pending`` (a ``hidden`` Private entity stays ``hidden``)
      * on inline pass → ``status='pending_llm'``, LLM call scheduled,
        entity visibility flipped to ``pending`` until verdict lands
        (a ``hidden`` Private entity stays ``hidden``; the runner still
        promotes the version when it passes)
      * audit_log entry recorded for both outcomes — admin sees the
        rescan in the detail-page activity timeline
      * audit row recorded

    Requires the bundle to still be on disk. Inline-blocked submissions
    whose bundle was rolled back (no ``entity_id``) cannot be rescanned —
    nothing to scan.

    Refused with 409 ``review_would_serve_blocked_bundle`` when the verdict
    is what keeps a Private item's live bundle quarantined: the rescan would
    reopen it to its owner and groups while the review runs. Override the
    verdict, or have the owner upload a fixed version.
    """
    from app.api.store import (
        _plugin_dir,
        _submission_plugin_dir,
        _version_no_for_submission,
    )

    subs = store_submissions_repo()
    sub = subs.get(submission_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="submission_not_found")
    entity_id = sub.get("entity_id")
    if not entity_id:
        raise HTTPException(status_code=409, detail="cannot_rescan_without_entity")

    ents = store_entities_repo()
    entity = ents.get(entity_id)
    # Rescan the bundle this submission represents — not live. See the
    # equivalent fix in /retry for the full reasoning. Same fall-back
    # to live for legacy rows that never seeded a versions/v<N>/plugin/.
    target_n = _version_no_for_submission(entity or {}, submission_id)
    if target_n is not None:
        plugin_dir = _submission_plugin_dir(entity_id, target_n)
        if not plugin_dir.exists():
            plugin_dir = _plugin_dir(entity_id)
    else:
        plugin_dir = _plugin_dir(entity_id)
    if not plugin_dir.exists():
        raise HTTPException(status_code=410, detail="bundle_missing")

    description = (entity or {}).get("description")

    review_token = _claim_review_slot(submission_id)
    try:
        if entity:
            _refuse_reopening_blocked_bundle(entity, submission_id, subs)
        return _rescan_under_claim(
            submission_id,
            sub=sub,
            subs=subs,
            ents=ents,
            entity_id=entity_id,
            plugin_dir=plugin_dir,
            description=description,
            target_n=target_n,
            user=user,
            background=background,
            review_token=review_token,
        )
    except BaseException:
        review_marker.clear(submission_id, review_token)
        raise


def _refuse_reopening_blocked_bundle(entity: dict, submission_id: str, subs: Any) -> None:
    from app.api.store import _current_access

    if _current_access(entity) != "private":
        return
    history = subs.list_for_entity(entity["id"])
    reviewing = [{**s, "status": "pending_llm"} if s.get("id") == submission_id else s for s in history]
    if review_quarantined(entity, history) and not review_quarantined(entity, reviewing):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "review_would_serve_blocked_bundle",
                "hint": "Review blocked the version this private item serves, so reviewing it again would serve "
                "it while the review runs. Override the verdict, or ask the owner to upload a fixed version.",
            },
        )


def _rescan_under_claim(
    submission_id: str,
    *,
    sub: dict,
    subs: Any,
    ents: Any,
    entity_id: str,
    plugin_dir: Path,
    description: str | None,
    target_n: int | None,
    user: dict,
    background: BackgroundTasks,
    review_token: str,
) -> dict:
    from app.instance_config import (
        get_guardrails_enabled,
        get_guardrails_llm_provider_ready,
    )
    from src.db import get_system_db
    from src.store_guardrails import run_inline_checks
    from src.store_guardrails.runner import (
        default_api_key_loader,
        default_model_loader,
        run_llm_review,
    )

    inline = run_inline_checks(
        plugin_dir,
        type_=sub["type"],
        description=description,
    )
    from app.api.store import _current_access

    private = _current_access(ents.get(entity_id) or {}) == "private"

    if not inline.passed:
        subs.set_inline_result(
            submission_id,
            inline_checks=inline.to_response_dict(),
            status="blocked_inline",
        )
        if not private:
            ents.set_visibility(entity_id, "pending")
        audit_repo().log(
            user_id=user["id"],
            action="store.submission.rescan",
            resource=f"store_submission:{submission_id}",
            params={"entity_id": entity_id, "outcome": "blocked_inline"},
        )
        review_marker.clear(submission_id, review_token)
        return {"ok": True, "submission_id": submission_id, "status": "blocked_inline"}

    # Inline passes. Three-state matrix:
    #   - intent False           → auto-approve (operator opt-out)
    #   - intent True + ready    → pending_llm, schedule LLM
    #   - intent True + not-ready → pending_llm, DO NOT schedule (admin
    #     retries from the same endpoint after providing credentials)
    guardrails_enabled = get_guardrails_enabled()
    provider_ready = get_guardrails_llm_provider_ready()
    hold_for_review = guardrails_enabled
    schedule_async_llm = guardrails_enabled and provider_ready
    guardrails_on = hold_for_review  # retained for audit-log compat
    new_status = "pending_llm" if hold_for_review else "approved"
    subs.set_inline_result(
        submission_id,
        inline_checks=inline.to_response_dict(),
        status=new_status,
    )
    if not private:
        ents.set_visibility(entity_id, "pending" if hold_for_review else "approved")
    if not hold_for_review:
        # Guardrails explicitly disabled — immediately live. Promote
        # the rescanned submission's version forward (same atomic
        # helper the create / update / restore inline-promote paths
        # use). Pre-fix this branch flipped visibility but never
        # called promote_to_version, so a rescan that re-approved a
        # non-current v2+ left the entity stuck at the prior version.
        # Surfaced by adversarial review of PR #330.
        from app.api.store import promote_to_version

        entity_row = ents.get(entity_id) or {}
        if target_n is not None and target_n > int(entity_row.get("version_no") or 0):
            promote_to_version(entity_id, target_n, ents)
        if target_n == 1:
            from app.api.store import add_for_author

            try:
                add_for_author(entity_id)
            except Exception:
                logger.exception("admin rescan: could not add %s for its author", entity_id)
        # v46: attribution lookup is live — no explicit refresh needed.
    audit_repo().log(
        user_id=user["id"],
        action="store.submission.rescan",
        resource=f"store_submission:{submission_id}",
        params={
            "entity_id": entity_id,
            "outcome": new_status,
            "guardrails_enabled": guardrails_on,
            "provider_ready": provider_ready,
        },
    )
    if schedule_async_llm:
        background.add_task(
            run_llm_review,
            submission_id,
            plugin_dir=plugin_dir,
            conn_factory=get_system_db,
            api_key_loader=default_api_key_loader,
            model_loader=default_model_loader,
            review_token=review_token,
            reuse_earlier=False,
        )
    else:
        review_marker.clear(submission_id, review_token)
    return {"ok": True, "submission_id": submission_id, "status": new_status}


@router.post(
    "/store/submissions/{submission_id}/retry",
    response_model=StoreSubmissionActionStatusResponse,
)
@refreshes_admin_queue
async def admin_retry_store_submission(
    submission_id: str,
    background: BackgroundTasks,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Re-queue the LLM review for a submission.

    Eligible statuses:
      * ``review_error`` — LLM call failed, admin retrying after the
        underlying issue (rate limit, timeout, transient outage) clears.
      * ``blocked_llm`` — admin disagrees with the prior verdict; rerun
        from a clean slate (review rules may have shifted since).
      * ``pending_llm`` — submission was held when the LLM provider had
        no credentials in env (fail-CLOSED matrix: intent True + not
        ready). Admin sets the key and re-fires from here. A row whose
        review is already running (``review_state="in_flight"`` on the
        detail payload) is refused with 409 ``review_in_flight`` rather
        than reviewed a second time.
      * ``unpublished`` — the entity was created Private, so it was never
        put into review (see ``UNPUBLISHED_SUBMISSION_STATUS``). This is
        the path an admin takes to review one BEFORE publishing it: the
        bundle is still on disk, resolved below exactly as for any other
        retried status.

    Only valid when the original submission's plugin tree is still on
    disk — for inline-blocked rows the bundle was deleted at POST time.

    Refused with 409 ``review_would_serve_blocked_bundle`` when the verdict
    is what keeps a Private item's live bundle quarantined, as for rescan.
    """
    from app.api.store import (
        _plugin_dir,
        _submission_plugin_dir,
        _version_no_for_submission,
    )
    from src.db import get_system_db
    from src.store_guardrails.runner import (
        default_api_key_loader,
        default_model_loader,
        run_llm_review,
    )

    subs = store_submissions_repo()
    sub = subs.get(submission_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="submission_not_found")
    if sub["status"] not in {"review_error", "blocked_llm", "pending_llm", "unpublished"}:
        raise HTTPException(
            status_code=409,
            detail=f"cannot_retry_status:{sub['status']}",
        )
    entity_id = sub.get("entity_id")
    if not entity_id:
        raise HTTPException(
            status_code=409,
            detail="cannot_retry_without_entity",
        )

    # Review the STAGED version's bytes — not live. For a v2+ edit
    # held at pending_llm or blocked_llm, live `plugin/` still holds
    # the prior approved version. Reviewing live would produce a
    # verdict against the wrong bytes; the runner's hash-match
    # promotion would then advance the entity to staged bytes that
    # were never actually reviewed.
    ent = store_entities_repo().get(entity_id) or {}
    target_n = _version_no_for_submission(ent, submission_id)
    if target_n is not None:
        plugin_dir = _submission_plugin_dir(entity_id, target_n)
        # Fall back to live for legacy pre-v37 rows where the version
        # dir was never seeded.
        if not plugin_dir.exists():
            plugin_dir = _plugin_dir(entity_id)
    else:
        plugin_dir = _plugin_dir(entity_id)
    if not plugin_dir.exists():
        raise HTTPException(status_code=410, detail="bundle_missing")

    review_token = _claim_review_slot(submission_id)
    try:
        if ent:
            _refuse_reopening_blocked_bundle(ent, submission_id, subs)
        subs.update_status(submission_id, status="pending_llm")
        audit_repo().log(
            user_id=user["id"],
            action="store.submission.retry",
            resource=f"store_submission:{submission_id}",
            params={"entity_id": entity_id},
        )
    except BaseException:
        review_marker.clear(submission_id, review_token)
        raise
    background.add_task(
        run_llm_review,
        submission_id,
        plugin_dir=plugin_dir,
        conn_factory=get_system_db,
        api_key_loader=default_api_key_loader,
        model_loader=default_model_loader,
        review_token=review_token,
        reuse_earlier=False,
    )
    return {"ok": True, "submission_id": submission_id, "status": "pending_llm"}


@router.delete("/store/submissions/{submission_id}", status_code=204)
@refreshes_admin_queue
async def admin_delete_store_submission(
    submission_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Delete a spam / accidental upload, bundle and all.

    Only for an upload nobody depends on — never published, nothing
    installed, no versions beyond this submission. Anything else returns
    409 ``item_has_dependents``: removing an item people rely on is done
    from the item itself (``DELETE /api/store/entities/{id}?hard=true``),
    not from the review queue.

    Removes the item, its bundle and its votes / lint findings. Submission
    rows are kept as ``status='deleted'`` tombstones, so the verdict, size
    and sha256 stay readable. 204 on success.
    """
    # TCRD-276. The button used to read "Delete" under a confirm reading
    # "Delete submission and its bundle?" while the handler dropped the whole
    # entity, its directory and every user's install — so an admin triaging
    # one queue row could remove a published skill from everyone who had it.
    #
    # Truthful copy alone would not have fixed that: a review queue should
    # never be one click from removing something people depend on. Hence the
    # bound, which is deliberately about DEPENDENTS and not about version
    # count — a published skill that only ever had one version is still
    # somebody's skill, and "sole version" waved through the majority of
    # published items. See src/store_versions.py for the rule and why each of
    # its four conditions is load-bearing.
    #
    # Within the bound the reach IS the item: a rejected first upload has no
    # other home to be removed from, and leaving it would strand the bundle on
    # disk with no queue row pointing at it.
    #
    # The cleanup is not open-coded here — it goes through
    # `app.api.store._purge_entity`, the same path the entity hard-delete
    # uses, so this route cannot leave the orphan votes, lint findings and
    # dangling sibling `entity_id` pointers it used to.
    from app.api.store import _notify_submitter, _purge_entity

    subs = store_submissions_repo()
    sub = subs.get(submission_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="submission_not_found")

    entity_id = sub.get("entity_id")
    if entity_id:
        # One rule, shared with the nightly purge — see src/store_versions.py.
        if not safe_to_remove_whole_item(
            entity_id,
            subs_repo=subs,
            ents_repo=store_entities_repo(),
            installs_repo=user_store_installs_repo(),
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "item_has_dependents",
                    "hint": "Somebody depends on this item — it is published, "
                    "installed, shared with a group, or has versions beyond this submission — so "
                    "removing it is an item-level decision, not a queue action. "
                    f"Do it from the item's own page (/marketplace/flea/{entity_id}), "
                    "where the confirm covers every version and install.",
                },
            )
        removed = _purge_entity(entity_id)
    else:
        subs.delete(submission_id)
        removed = {
            "installs_removed": 0,
            "submissions_tombstoned": 0,
            "votes_removed": 0,
        }

    audit_repo().log(
        user_id=user["id"],
        action="store.submission.deleted",
        resource=f"store_submission:{submission_id}",
        params={
            "entity_id": entity_id,
            "submitter_id": sub.get("submitter_id"),
            "name": sub.get("name"),
            "status": sub.get("status"),
            **removed,
        },
    )

    await run_in_threadpool(_notify_submitter, sub, decision="deleted", actor=user)


# ---------------------------------------------------------------------------
# v30: download blocked bundle for forensic inspection
# ---------------------------------------------------------------------------

from fastapi.responses import StreamingResponse


@router.get("/store/submissions/{submission_id}/bundle.zip")
async def admin_download_store_submission_bundle(
    submission_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Stream the on-disk bundle as a fresh ZIP for admin inspection.

    Required by the forensic use case: admin needs to inspect what a
    submitter actually tried to upload (not just the verdict). Bundle
    must still be on disk — TTL purge nulls ``entity_id`` and removes
    the directory, in which case this returns 410.
    """
    import io as _io
    import zipfile as _zipfile
    from pathlib import Path as _P

    from app.api.store import (
        _plugin_dir as _sp_plugin_dir,
    )
    from app.api.store import (
        _submission_plugin_dir,
        _version_no_for_submission,
    )

    sub = store_submissions_repo().get(submission_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="submission_not_found")
    entity_id = sub.get("entity_id")
    if not entity_id:
        raise HTTPException(status_code=410, detail="bundle_purged_or_missing")

    # Resolve the STAGED bundle this submission represents, not live.
    # Under deferred promotion, live `plugin/` holds the prior approved
    # version — so for a blocked v2 row, live shows v1's safe bytes
    # while the staged v2 bytes (the actual risky upload the admin is
    # reviewing) sit in `versions/v2/plugin/`. Falls back to live for
    # legacy rows that never seeded a versions/ dir.
    ent = store_entities_repo().get(entity_id) or {}
    target_n = _version_no_for_submission(ent, submission_id)
    if target_n is not None:
        plugin_dir = _submission_plugin_dir(entity_id, target_n)
        if not plugin_dir.exists():
            plugin_dir = _sp_plugin_dir(entity_id)
    else:
        plugin_dir = _sp_plugin_dir(entity_id)
    if not plugin_dir.exists():
        raise HTTPException(status_code=410, detail="bundle_missing")

    audit_repo().log(
        user_id=user["id"],
        action="store.submission.bundle_downloaded",
        resource=f"store_submission:{submission_id}",
        params={"entity_id": entity_id, "name": sub.get("name")},
    )

    buf = _io.BytesIO()
    with _zipfile.ZipFile(buf, "w", _zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(_P(plugin_dir).rglob("*")):
            if not f.is_file():
                continue
            arcname = f.relative_to(plugin_dir).as_posix()
            zf.write(f, arcname)
    buf.seek(0)

    from app.api.chat_session_files import _attachment_headers

    safe_name = (sub.get("name") or "bundle").replace("/", "_")
    filename = f"{safe_name}-{submission_id[:8]}.zip"
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers=_attachment_headers(filename),
    )


# ---------------------------------------------------------------------------
# v30: scheduled TTL purge of blocked bundle bytes
# ---------------------------------------------------------------------------


@router.post("/run-blocked-purge")
async def run_blocked_purge(
    user: dict = Depends(require_admin),
):
    """Trigger the TTL purge of blocked bundle bytes.

    Wraps :func:`src.store_guardrails.purge.purge_blocked_bundles`. The
    scheduler service hits this endpoint daily (under
    ``SCHEDULER_API_TOKEN`` like the corporate-memory + verification
    jobs); admins can also run it on demand from the UI.

    ``purge_blocked_bundles`` resolves its repositories from the
    ``src.repositories`` factory (backend-agnostic), so no DuckDB
    connection is threaded through this handler anymore.
    """
    from app.instance_config import get_guardrails_blocked_bundle_ttl_days
    from src.store_guardrails.purge import purge_blocked_bundles

    ttl = get_guardrails_blocked_bundle_ttl_days()
    result = purge_blocked_bundles(ttl_days=ttl)

    audit_repo().log(
        user_id=user.get("id"),
        client_kind=client_kind_from_user(user),
        action="run_blocked_purge",
        resource="job:store-blocked-purge",
        # `items_spared` is the whole point of the TCRD-276 change to this
        # job: the sweep used to drop a live item along with a rejected
        # version's bytes, and it now leaves such items standing. The count
        # was already returned — `purge_blocked_bundles`' own docstring says
        # it exists "so the admin endpoint can emit a sensible audit row" —
        # and this row dropped it, so the one job that runs unattended at
        # 04:00 reported nothing about the case it was fixed for. An admin
        # can now read on /admin/activity that it spared something rather
        # than having to read the logs to find out.
        params={
            "ttl_days": ttl,
            "purged": result.get("purged", 0),
            "items_spared": result.get("items_spared", 0),
            "skipped": result.get("skipped", False),
        },
    )
    return {"ok": True, "details": result}


# ---------------------------------------------------------------------------
# B8: scheduled retention pruning of audit_log
# ---------------------------------------------------------------------------


@router.post("/run-audit-prune")
async def run_audit_prune(
    user: dict = Depends(require_admin),
):
    """Trigger the retention-based ``audit_log`` prune.

    Wraps :func:`src.audit_retention.prune_audit_log`. The scheduler service
    hits this endpoint daily (under ``SCHEDULER_API_TOKEN`` like the
    corporate-memory + blocked-purge jobs); admins can also run it on demand.

    ``retention_days`` comes from ``audit.retention_days`` (default 365, 0
    keeps rows forever). Only ``audit_log`` has a retention policy — see
    docs/observability.md for the other audit/observability trails.
    """
    from app.instance_config import get_audit_retention_days
    from src.audit_retention import prune_audit_log

    retention_days = get_audit_retention_days()
    result = prune_audit_log(retention_days=retention_days)

    audit_repo().log(
        user_id=user.get("id"),
        client_kind=client_kind_from_user(user),
        action="run_audit_prune",
        resource="job:audit-prune",
        params={"retention_days": retention_days, **result},
    )
    return {"ok": True, "details": result}


# ---------------------------------------------------------------------------
# Track E3 Slice 1: scheduled retention pruning of the other unbounded
# audit/activity trails (sync_history, llm_usage, agent_scope_snapshots,
# llm_calls)
# ---------------------------------------------------------------------------


@router.post("/run-retention-prune")
async def run_retention_prune(
    user: dict = Depends(require_admin),
):
    """Trigger the opt-in retention sweep for ``sync_history``,
    ``llm_usage``, ``agent_scope_snapshots``, ``llm_calls``,
    ``web_journeys``, ``session_transcripts`` (the transcript files of
    the session store, each removed together with the rows derived from it),
    ``client_sessions`` (sessions received over OTLP or uploaded, with their
    events), ``telemetry_batches`` (raw OTLP request bodies), ``otlp_inbox``
    (OTLP request bodies the worker failed to process, fixed at 7 days) and
    ``notifications`` (the notification inbox, fixed at 90 days, Postgres-only).

    Wraps :func:`src.audit_retention.run_retention_sweep`. The scheduler
    service hits this endpoint daily (under ``SCHEDULER_API_TOKEN``, same as
    ``run-audit-prune``); admins can also run it on demand.

    Every trail's window comes from ``retention.<trail>_days`` in
    ``instance.yaml``, except ``client_sessions``, which follows
    ``retention.session_transcripts_days``, and ``telemetry_batches`` and
    ``otlp_inbox``, which are fixed at 7 days and always run. A configured
    window defaults to 0 (keep forever) — nothing is pruned until an admin explicitly sets one — except
    ``web_journeys``, which defaults to 90 days: its rows hold only timings,
    never content or a user id, so a bounded default is the safer one.
    ``client_sessions`` and ``telemetry_batches`` are Postgres-only and report
    nothing pruned on a DuckDB-backed instance. ``audit_log`` has its own
    standalone job (``run-audit-prune`` above, unchanged); ``usage_events``
    keeps its own standalone job (``POST /api/admin/telemetry/prune``) — see
    ``src/audit_retention.py``'s module docstring for why those two aren't
    folded into this sweep. ``llm_calls`` is Postgres-only (the LLM
    observability ledger, design 2026-09-08); its pruner reports nothing
    pruned on a DuckDB-backed instance rather than raising.
    """
    from starlette.concurrency import run_in_threadpool

    from app.instance_config import (
        get_agent_scope_snapshots_retention_days,
        get_chat_feedback_retention_days,
        get_llm_calls_retention_days,
        get_llm_usage_retention_days,
        get_session_transcripts_retention_days,
        get_sync_history_retention_days,
        get_web_journey_retention_days,
    )
    from src.audit_retention import NOTIFICATION_RETENTION_DAYS, TELEMETRY_BATCH_RETENTION_DAYS, run_retention_sweep

    windows = {
        "sync_history": get_sync_history_retention_days(),
        "llm_usage": get_llm_usage_retention_days(),
        "agent_scope_snapshots": get_agent_scope_snapshots_retention_days(),
        "llm_calls": get_llm_calls_retention_days(),
        "chat_feedback": get_chat_feedback_retention_days(),
        "web_journeys": get_web_journey_retention_days(),
        "session_transcripts": get_session_transcripts_retention_days(),
        "client_sessions": get_session_transcripts_retention_days(),
        "telemetry_batches": TELEMETRY_BATCH_RETENTION_DAYS,
        "otlp_inbox": TELEMETRY_BATCH_RETENTION_DAYS,
        "notifications": NOTIFICATION_RETENTION_DAYS,
    }
    result = await run_in_threadpool(run_retention_sweep, windows)

    audit_repo().log(
        user_id=user.get("id"),
        client_kind=client_kind_from_user(user),
        action="run_retention_prune",
        resource="job:retention-prune",
        params={"windows": windows, **result},
    )
    return {"ok": True, "details": result}


@router.post("/run-reap-stuck-reviews")
async def run_reap_stuck_reviews(
    user: dict = Depends(require_admin),
):
    """Trigger the stuck-review reaper.

    Wraps :func:`src.store_guardrails.reaper.reap_stuck_llm_reviews`.
    The scheduler hits this every 15 minutes; admins can run it on
    demand if a worker crash is suspected. Flips any
    ``status='pending_llm'`` row older than the configured grace to
    ``review_error`` so the queue stops growing indefinitely.

    No DuckDB ``conn`` dependency: the reaper resolves the submissions
    repo from the factory so it flips rows on whichever backend holds
    them. Injecting a DuckDB ``conn`` here was the bug that made the
    reaper a silent no-op on Postgres-backed instances — the rows live
    in PG, the conn pointed at an empty local DuckDB.
    """
    from app.instance_config import get_guardrails_stuck_review_grace_seconds
    from src.store_guardrails.reaper import reap_stuck_llm_reviews

    grace = get_guardrails_stuck_review_grace_seconds()
    result = reap_stuck_llm_reviews(grace_seconds=grace)

    audit_repo().log(
        user_id=user.get("id"),
        client_kind=client_kind_from_user(user),
        action="run_reap_stuck_reviews",
        resource="job:store-reap-stuck-reviews",
        params={"grace_seconds": grace, "reaped": result.get("reaped", 0), "skipped": result.get("skipped", False)},
    )
    return {"ok": True, "details": result}


class SourceTablesCell(BaseModel):
    """Registered tables attributed to one source."""

    count: int
    basis: str
    unlinked: int
    distributable: int
    unpackaged: int


class SourceSyncCell(BaseModel):
    """The freshest sync across a source's tables."""

    errors: int
    last_sync: str | None
    age_minutes: int | None
    title: str | None = None


class SourceSemanticCell(BaseModel):
    """Keboola-only: the master token and what the Metastore imported."""

    token: bool
    metrics: int
    terms: int


class SourceCostCell(BaseModel):
    """BigQuery / Snowflake / Databricks query caps, as the operator wrote them."""

    scan: str
    materialize: str
    title: str | None = None


class SourceCertificate(BaseModel):
    origin: str | None = None
    env_name: str | None = None
    set_at: str | None = None
    auth_method: str | None = None
    error: str | None = None
    thumbprint_x5t: str | None = None
    thumbprint_sha1_hex: str | None = None
    subject: str | None = None
    not_after: str | None = None
    expires_in_days: int | None = None
    status: str | None = None
    metadata_reason: str | None = None


class RejectionDoc(BaseModel):
    name: str | None = None
    collection: str | None = None


class RejectionRow(BaseModel):
    doc_id: str | None = None
    reason: str | None = None
    doc: RejectionDoc | None = None


class SourceLastRun(BaseModel):
    id: str | None = None
    created_at: str | None = None
    rejected_quotes: list[RejectionRow] = []
    deferred: list[RejectionRow] = []
    protocol_errors: list[RejectionRow] = []
    source_urls_rejected: list[RejectionRow] = []


class SourceFileCell(BaseModel):
    """SharePoint status inputs; the full cell stays on ``/source-pipelines``."""

    certificate_status: str | None
    crawl_status: str | None
    collections_no_group: int
    collections_total: int = 0
    groups_matched: int = 0
    group_names: list[str] = []
    document_permissions: bool = False
    extraction_ready: bool = False
    extraction_unready_reason: str | None = None
    facts_extraction_ready: bool = False
    facts_extraction_unready_switch: str | None = None
    next_run_at: str | None = None
    certificate: SourceCertificate | None = None
    last_run: SourceLastRun | None = None


class SourceNextStep(BaseModel):
    """The one move that gets a source's data to a person."""

    key: Literal["package", "share", "people"]
    text: str
    cta: str
    href: str
    verify_cta: str | None = None
    verify_href: str | None = None


class SourceFeedsCell(BaseModel):
    """Packages holding a source's tables and who they reach (``people`` -1 = everyone)."""

    packages: int
    groups: int
    people: int
    next: SourceNextStep | None = None


class KeboolaImport(BaseModel):
    stack_url: str
    token_env: str | None = None


class DataSourceCard(BaseModel):
    """One card on /admin/data-sources: a connection row or a derived source."""

    id: str
    name: str
    source_type: str
    derived: bool
    is_default: bool
    subtitle: str | None = None
    settings_href: str | None = None
    settings_label: str | None = None
    tables: SourceTablesCell | None = None
    sync: SourceSyncCell | None = None
    semantic: SourceSemanticCell | None = None
    cost: SourceCostCell | None = None
    file_source: SourceFileCell | None = None
    feeds: SourceFeedsCell | None = None
    keboola_import: KeboolaImport | None = None


class DataSourcesOverview(BaseModel):
    """Every source on this instance, connection rows first, derived ones last."""

    can_store_secrets: bool
    admin_uploads_shared: bool = False
    sources: list[DataSourceCard]


def _source_certificate(raw: Any) -> SourceCertificate | None:
    if not isinstance(raw, dict):
        return None
    fields = SourceCertificate.model_fields
    return SourceCertificate(**{key: value for key, value in raw.items() if key in fields})


def _rejection_rows(rows: Any) -> list[RejectionRow]:
    if not isinstance(rows, list):
        return []
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        doc = row.get("doc")
        out.append(
            RejectionRow(
                doc_id=row.get("doc_id"),
                reason=row.get("reason"),
                doc=RejectionDoc(name=doc.get("name"), collection=doc.get("collection"))
                if isinstance(doc, dict)
                else None,
            )
        )
    return out


def _source_last_run(raw: Any) -> SourceLastRun | None:
    if not isinstance(raw, dict):
        return None
    created = raw.get("created_at")
    return SourceLastRun(
        id=str(raw["id"]) if raw.get("id") is not None else None,
        created_at=created.isoformat() if hasattr(created, "isoformat") else (str(created) if created else None),
        rejected_quotes=_rejection_rows(raw.get("rejected_quotes")),
        deferred=_rejection_rows(raw.get("deferred")),
        protocol_errors=_rejection_rows(raw.get("protocol_errors")),
        source_urls_rejected=_rejection_rows(raw.get("source_urls_rejected")),
    )


def _file_source_cell(cell: dict) -> SourceFileCell:
    in_agnes = (cell.get("schedule") or {}).get("in_agnes") or {}
    identity = cell.get("identity") or {}
    return SourceFileCell(
        certificate_status=(cell.get("certificate") or {}).get("status"),
        crawl_status=(cell.get("last_crawl") or {}).get("status"),
        collections_no_group=identity.get("collections_no_group") or 0,
        collections_total=identity.get("collections_total") or 0,
        groups_matched=identity.get("groups_matched") or 0,
        group_names=[str(name) for name in identity.get("group_names") or []],
        document_permissions=bool(cell.get("document_permissions")),
        extraction_ready=bool(in_agnes.get("extraction_ready")),
        extraction_unready_reason=in_agnes.get("extraction_unready_reason"),
        facts_extraction_ready=bool(in_agnes.get("facts_extraction_ready")),
        facts_extraction_unready_switch=in_agnes.get("facts_extraction_unready_switch"),
        next_run_at=in_agnes.get("next_run_at"),
        certificate=_source_certificate(cell.get("certificate")),
        last_run=_source_last_run(cell.get("last_run")),
    )


def _sharepoint_identity(config: dict) -> str:
    tenant = str(config.get("tenant_id") or "")
    bits = [f"tenant {tenant[:8]}…" if tenant else "no tenant configured"]
    scopes = config.get("scopes") if isinstance(config.get("scopes"), list) else []
    if scopes:
        sites = {
            str((scope or {}).get("display_path") or "").split("/")[0].strip()
            for scope in scopes
            if isinstance(scope, dict)
        }
        sites.discard("")
        site_label = next(iter(sites)) if len(sites) == 1 else f"{len(sites)} sites"
        bits.append(f"{len(scopes)} scope{'' if len(scopes) == 1 else 's'} · {site_label}")
    else:
        bits.append("no scopes selected")
    return " · ".join(bits)


def _connection_subtitle(row: dict) -> str | None:
    config = row.get("config") if isinstance(row.get("config"), dict) else {}
    source_type = row.get("source_type")
    if source_type == "sharepoint":
        return _sharepoint_identity(config)
    bits: list[str] = []
    if source_type == "bigquery":
        bits.append(f"project {config['project']}" if config.get("project") else "no project")
    else:
        stack_url = str(config.get("stack_url") or "").removeprefix("https://").removeprefix("http://").rstrip("/")
        host = stack_url or str(config.get("host") or config.get("account") or "")
        if host:
            bits.append(host)
    if config.get("project_id") is not None:
        bits.append(f"{config.get('project_name') or 'unnamed'} · project {config['project_id']}")
    return " · ".join(bits) or None


def _keboola_import(row: dict) -> KeboolaImport | None:
    importable = (
        row.get("derived")
        and row.get("source_type") == "keboola"
        and row.get("stack_url")
        and row.get("credentialed")
        and row.get("token_env_allowlisted")
    )
    if not importable:
        return None
    return KeboolaImport(stack_url=row["stack_url"], token_env=row.get("token_env") or None)


def _data_source_card(row: dict, cells: dict) -> DataSourceCard:
    file_source = cells.get("file_source")
    return DataSourceCard(
        id=str(row["id"]),
        name=row.get("name") or str(row["id"]),
        source_type=row.get("source_type") or "",
        derived=bool(row.get("derived")),
        is_default=bool(row.get("is_default")),
        subtitle=row.get("subtitle") if row.get("derived") else _connection_subtitle(row),
        settings_href=row.get("settings_href"),
        settings_label=row.get("settings_label"),
        tables=cells.get("tables"),
        sync=cells.get("sync"),
        semantic=cells.get("semantic"),
        cost=cells.get("cost"),
        file_source=_file_source_cell(file_source) if file_source else None,
        feeds=cells.get("feeds"),
        keboola_import=_keboola_import(row),
    )


@router.get("/data-sources/overview", response_model=DataSourcesOverview)
def get_data_sources_overview(
    user: dict = Depends(require_admin),
) -> DataSourcesOverview:
    """Every source card with its pipeline cells, typed for the SPA.

    - Same fold as ``/source-pipelines`` (``_source_inventory``), over the one connection read it made.
    - Derived sources (no connection row) come last, as on the Jinja page.
    - Plain ``def``: every call below is blocking I/O, so it runs in the thread pool.
    """
    from app.secrets_vault import can_store_secrets
    from app.switches import switch_value
    from app.web.router import _source_inventory

    inventory = _source_inventory(user=user)
    pipelines = inventory["pipelines"]
    rows = [*inventory["connections"], *inventory["derived"]]
    return DataSourcesOverview(
        can_store_secrets=can_store_secrets(),
        admin_uploads_shared=bool(switch_value("library_auto_share_admin_uploads")),
        sources=[_data_source_card(row, pipelines.get(str(row["id"]), {})) for row in rows],
    )


@router.get("/source-pipelines")
def get_source_pipelines(
    user: dict = Depends(require_admin),
):
    """The per-source pipeline strip — tables → sync → semantic → feeds.

    Read-only, and deliberately no new data: it returns exactly the dict
    ``/admin/data-sources`` inlines into its own HTML (``SOURCE_PIPELINES``),
    from the same ``_source_pipelines()`` fold. The page needs it because
    everything on it — the Add-tables wizard, package creation, token
    saves — happens over fetch, so a strip baked at render time kept
    reporting "Add the first tables → / Never synced / 0 packages" long
    after the admin had registered two dozen tables. Same admin gate as the
    page, so this exposes nothing the caller could not already read there.

    ``user`` is threaded through for the one caller-scoped cell (a
    SharePoint source's facts/edges counts); every other cell is
    caller-independent.
    """
    from app.web.router import _source_pipelines

    return _source_pipelines(user=user)
