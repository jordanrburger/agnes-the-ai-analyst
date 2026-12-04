"""Admin REST API for Universal MCP — sources + tool registry + grants (RFC #461 M5).

Surface (all gated by ``Depends(require_admin)``):

  - ``POST   /api/admin/mcp-sources``                                — create / register
  - ``GET    /api/admin/mcp-sources``                                — list (?enabled_only=)
  - ``GET    /api/admin/mcp-sources/{source_id}``                    — detail (includes tools)
  - ``PUT    /api/admin/mcp-sources/{source_id}``                    — patch (partial)
  - ``DELETE /api/admin/mcp-sources/{source_id}``                    — cascade tools + grants

  - ``POST   /api/admin/mcp-sources/{source_id}/introspect``         — discover tools live
  - ``POST   /api/admin/mcp-sources/{source_id}/classify``           — introspect + heuristic
  - ``POST   /api/admin/mcp-sources/{source_id}/test``               — connectivity check
  - ``POST   /api/admin/mcp-sources/{source_id}/materialize``        — run extractor

  - ``POST   /api/admin/mcp-tools``                                  — register tool row
  - ``GET    /api/admin/mcp-tools``                                  — list (?source_id=)
  - ``GET    /api/admin/mcp-tools/{tool_id}``                        — detail
  - ``PUT    /api/admin/mcp-tools/{tool_id}``                        — patch (partial)
  - ``DELETE /api/admin/mcp-tools/{tool_id}``                        — drop + grants
  - ``POST   /api/admin/mcp-tools/{tool_id}/grants``                 — add group grant
  - ``DELETE /api/admin/mcp-tools/{tool_id}/grants/{group_id}``      — revoke

The ``mcp-tools`` prefix (rather than ``tools``) avoids collision with any
future generic-tool admin surface. Every mutation writes an ``audit_log``
row mirroring the ``data_packages`` admin router pattern.

POC scope: no vault, no policy engine, no PII redaction. Plain CRUD plus
the four connector helpers (introspect/classify/test/materialize).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import unicodedata
import uuid
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import exc as sa_exc

from app.auth.access import require_admin, require_admin_not_agent_token
from app.auth.dependencies import _get_db
from app.auth.super_admin import require_super_admin
from app.cursor import MAX_INT4
from app.resource_types import ResourceType
from app.secrets_vault import (
    VaultKeyNotConfiguredError,
    can_store_secrets,
)
from app.switches import switch_value
from connectors.mcp import classifier as mcp_classifier
from connectors.mcp.google_oauth import uses_sign_in_client
from src import mcp_source_health
from src.agent_credentials import (
    McpSourceChanged,
    McpSourceGone,
    apply_mcp_source_update,
    drop_mcp_source_credentials,
)
from src.audit_helpers import log_safe
from src.identifier_validation import MAX_IDENTIFIER_CHARS, is_safe_identifier
from src.mcp_tool_shape import input_schema_problem, is_write_shaped, required_arguments, tool_name
from src.redaction import redact_secret

# ``connectors.mcp.extractor`` (pulls in pandas) and ``connectors.mcp.client``
# (pulls in the full ``mcp`` SDK) are import-time heavy — ~280ms / ~190ms
# respectively — and only ever touched inside the four connector-action
# handlers below (introspect/classify/test/materialize + OAuth register), so
# they're imported locally at each call site instead of here. Both are always
# imported as the MODULE (dotted access, e.g. ``mcp_extractor.introspect_
# source_async(...)``), never as unpacked names, so this is exactly as
# monkeypatch-friendly as the former top-level import — a test that does
# ``from connectors.mcp import extractor as mcp_extractor; monkeypatch.
# setattr(mcp_extractor, "_materialize_one_tool", ...)`` still patches the
# same cached module object ``sys.modules`` hands back here.
from src.repositories import (
    audit_repo,
    mcp_sources_repo,
    per_user_secrets_repo,
    resource_grants_repo,
    shared_secrets_repo,
    tool_registry_repo,
)
from src.repositories.mcp_source_oauth_clients import KEEP_STORED
from src.repositories.mcp_sources import (  # noqa: F401  # MCPSourceRepository kept for type-only imports + tests that monkeypatch the symbol
    MCPSourceRepository,
    validate_oauth_scope_coupling,
    validate_source_fields,
)
from src.repositories.tool_registry import (
    MATERIALIZE,
    PASSTHROUGH,
    ToolRegistryRepository,  # noqa: F401  # kept for type-only imports + tests that monkeypatch the symbol
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin-mcp"])


# ---------------------------------------------------------------------------
# Constants + small validators
# ---------------------------------------------------------------------------

_VALID_TRANSPORTS = ("stdio", "http", "sse")
_CATALOG_ICON_DIR = Path(__file__).resolve().parents[1] / "web" / "static" / "icons" / "mcp"
_VALID_MODES = (MATERIALIZE, PASSTHROUGH)


def _validate_transport(v: str) -> str:
    v = (v or "").strip().lower()
    if v not in _VALID_TRANSPORTS:
        raise ValueError(f"transport must be one of {list(_VALID_TRANSPORTS)}")
    return v


def _validate_mode(v: str) -> str:
    v = (v or "").strip().lower()
    if v not in _VALID_MODES:
        raise ValueError(f"mode must be one of {list(_VALID_MODES)}")
    return v


# ---------------------------------------------------------------------------
# Request / response models — sources
# ---------------------------------------------------------------------------


_VALID_SCOPES = ("shared", "per_user")


def _validate_scope(v: str | None) -> str:
    if v is None:
        return "shared"
    v = (v or "").strip().lower()
    if v not in _VALID_SCOPES:
        raise ValueError(f"scope must be one of {list(_VALID_SCOPES)}")
    return v


def _validate_auth_method(v: str | None) -> str | None:
    """Normalize ``auth_method`` at the API boundary, like ``transport`` and
    ``scope`` already are.

    Without this the column stored whatever the admin typed, and only SOME
    readers normalized: a pasted ``"oauth "`` passed the coupling validator
    and the repository guard (both strip), was persisted with the space, and
    then read as NOT-oauth by ``update_mcp_source``'s flip check — which
    purged every user's tokens and the client registration as if the admin
    had deliberately turned OAuth off. ``_require_oauth_source`` then refused
    to re-register the source, so a trailing space silently disconnected
    everyone and bricked the source (invariant sweep on #1124).

    Normalizing here means the column can only ever hold the canonical form,
    which keeps every downstream ``.lower()`` honest.
    """
    if v is None:
        return None
    return v.strip().lower() or None


#: Re-exported so the request models below 400 on a bad combo before the repo
#: ever sees it. The rule itself lives with the repository that enforces it —
#: it was a second copy here until it drifted (Devin Review on #1124).
_validate_oauth_scope_coupling = validate_oauth_scope_coupling


class MCPCatalogEndpointParam(BaseModel):
    key: str
    label: str
    placeholder: str
    help: str


class MCPCatalogEntryResponse(BaseModel):
    """One catalog entry (``src/mcp_catalog_data.json``) merged with live
    connection state — the shape ``GET /mcp-catalog`` returns per entry."""

    slug: str
    name: str
    description: str
    category: str
    endpoint: str
    endpoint_params: list[MCPCatalogEndpointParam] = []
    transport: str
    auth_type: str
    docs_url: str
    verified_note: str | None = None
    has_icon: bool
    connected: bool
    connected_source_id: str | None = None
    connected_enabled: bool | None = None


class MCPCatalogResponse(BaseModel):
    entries: list[MCPCatalogEntryResponse]


class MCPSourceCreated(BaseModel):
    id: str
    name: str | None = None


class IntrospectedTool(BaseModel):
    name: str
    description: str | None = None
    input_schema: dict[str, Any] | None = None
    read_only: bool | None = None


class MCPSourceIntrospection(BaseModel):
    tools: list[IntrospectedTool]


class MCPSourceGrantResult(BaseModel):
    granted: int
    already_granted: int
    total: int
    admin_only: int
    skipped_disabled: int


class MCPOAuthClient(BaseModel):
    source_id: str
    issuer: str | None = None
    client_id: str | None = None
    has_client_secret: bool = False
    authorization_endpoint: str | None = None
    token_endpoint: str | None = None
    scopes: str | None = None
    google_sign_in_client: bool = False
    redirect_uri: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class MCPToolCreated(BaseModel):
    tool_id: str
    exposed_name: str


_DISPLAY_NAME_MAX = 120
_DERIVED_NAME_ATTEMPTS = 5


def _clean_display_name(v: str | None) -> str | None:
    if v is None:
        return None
    text = " ".join(v.split())
    if not text:
        raise ValueError("display_name must not be empty")
    if len(text) > _DISPLAY_NAME_MAX:
        raise ValueError(f"display_name must be at most {_DISPLAY_NAME_MAX} characters")
    return text


class CreateMCPSourceRequest(BaseModel):
    name: str | None = None
    display_name: str | None = None
    transport: str
    command: str | None = None
    args: list[str] | None = None
    env: dict[str, str] | None = None
    url: str | None = None
    auth_method: str | None = None
    auth_secret_env: str | None = None
    enabled: bool = True
    scope: str | None = None  # 'shared' (default) | 'per_user'
    connect_hint: str | None = None
    member_access_group_ids: list[str] | None = Field(
        default=None,
        min_length=1,
        description=(
            "Give these groups Member Access from the moment the source exists, with write tools off. "
            "Omitted on an OAuth source, Everyone gets it."
        ),
    )

    @field_validator("display_name")
    @classmethod
    def _check_display_name(cls, v: str | None) -> str | None:
        return _clean_display_name(v)

    @field_validator("transport")
    @classmethod
    def _check_transport(cls, v: str) -> str:
        return _validate_transport(v)

    @field_validator("scope")
    @classmethod
    def _check_scope(cls, v: str | None) -> str | None:
        return _validate_scope(v) if v is not None else None

    @field_validator("auth_method")
    @classmethod
    def _check_auth_method(cls, v: str | None) -> str | None:
        return _validate_auth_method(v)

    @model_validator(mode="after")
    def _check_oauth_scope_coupling(self) -> CreateMCPSourceRequest:
        _validate_oauth_scope_coupling(self.auth_method, self.transport, self.scope or "shared")
        return self


class UpdateMCPSourceRequest(BaseModel):
    """Partial update — all fields optional. Omitted = leave unchanged.

    Because the underlying repository uses ``INSERT … ON CONFLICT DO UPDATE``
    with all columns, we merge the patch against the existing row in the
    handler before calling ``upsert``.
    """

    name: str | None = None
    display_name: str | None = None
    transport: str | None = None
    command: str | None = None
    args: list[str] | None = None
    env: dict[str, str] | None = None
    url: str | None = None
    auth_method: str | None = None
    auth_secret_env: str | None = None
    enabled: bool | None = None
    scope: str | None = None
    connect_hint: str | None = None

    @field_validator("display_name")
    @classmethod
    def _check_display_name(cls, v: str | None) -> str | None:
        return _clean_display_name(v)

    @field_validator("transport")
    @classmethod
    def _check_transport(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return _validate_transport(v)

    @field_validator("scope")
    @classmethod
    def _check_scope(cls, v: str | None) -> str | None:
        return _validate_scope(v) if v is not None else None

    @field_validator("auth_method")
    @classmethod
    def _check_auth_method(cls, v: str | None) -> str | None:
        return _validate_auth_method(v)


_LISTER_HINT = "Choose the tool that lists apps — usually one named get_/list_."
_LISTER_DISABLED_HINT = "Switch the tool on in the source's Tools section, then read again."


def _lister_refusal(tool: dict[str, Any] | None) -> tuple[str, str] | None:
    """Why ``tool`` cannot be the data-app lister, and what to do about it as a
    ``(message, hint)`` pair — ``None`` when it can.

    The client already ranks candidates and will not nominate a write tool
    (#2154), but that is not a guard: ``lister: true`` is what makes a run
    project rows into ``data_apps``, so a hand-rolled request could otherwise
    still invoke a mutating tool and catalogue whatever it wrote. The rules
    are the three the client DISQUALIFIES on, not the ones it merely ranks by:

      * a write-shaped verb in front of the name;
      * required arguments — the lister is invoked with no arguments, so a
        schema demanding one cannot answer that call. The one hard fact
        available here; the rest is a name;
      * a disabled row — the materialize step skips it, so the run would answer
        200 "no materialize tools to run" and the panel would report a source
        with no apps, which is not what is wrong.

    Both live in ``src/mcp_tool_shape.py`` rather than here, because the repair
    script for the rows the old heuristic already wrote (#2251) has to
    recognise exactly what this refuses.

    ``readOnlyHint`` is deliberately absent. It is a tri-state, most servers
    send nothing, and registration stores that as ``mutating=True`` — refusing
    an undeclared tool would make linked apps impossible on exactly the servers
    the feature exists for.

    The client additionally requires "data" and "app" in the name; that is a
    DISCOVERY rule, not a safety one, so it is not repeated here — it would
    only refuse setups that are already harmless.
    """
    if not tool:
        return None  # unknown id — the extractor answers for it, as before
    name = tool_name(tool)
    if tool.get("enabled") is False:
        # The remedy is in the MESSAGE too: the panel renders only `message`.
        return (
            f"'{name}' is disabled, so it cannot be the app lister. Switch it on in the source's Tools section first.",
            _LISTER_DISABLED_HINT,
        )
    if is_write_shaped(name):
        return f"'{name}' is named as a tool that changes data, so it cannot be the app lister.", _LISTER_HINT
    required = required_arguments(tool.get("input_schema"))
    if required:
        return (
            f"'{name}' requires the argument{'s' if len(required) > 1 else ''} "
            f"{', '.join(required)}. The app lister is called with none, "
            "so this tool cannot answer it.",
            _LISTER_HINT,
        )
    return None


class MaterializeRequest(BaseModel):
    tool_id: str | None = None
    # Linked data apps: ONLY when the caller explicitly designates the
    # targeted tool as the data-app lister (the /admin/linked-apps wizard
    # does) is its output table projected into `data_apps`. Without this,
    # every targeted run — e.g. the per-tool "Materialize now" button on the
    # source detail page — would be treated as the lister and could fabricate
    # linked rows from an unrelated table (Devin Review on #1116).
    lister: bool = False


# ---------------------------------------------------------------------------
# Request / response models — tools
# ---------------------------------------------------------------------------


def _validate_input_schema(v: dict[str, Any] | None) -> dict[str, Any] | None:
    if v is not None:
        problem = input_schema_problem(v)
        if problem:
            raise ValueError(problem)
    return v


class CreateToolRequest(BaseModel):
    tool_id: str | None = None  # auto-generated when omitted
    source_id: str
    original_name: str
    exposed_name: str | None = None
    mode: str
    table_id: str | None = None
    input_schema: dict[str, Any] | None = None
    description: str | None = None
    mutating: bool = False
    pii_fields: list[str] | None = None
    rate_limit_pm: int | None = Field(default=None, ge=0, le=MAX_INT4)
    schedule: str | None = None
    enabled: bool = True

    @field_validator("mode")
    @classmethod
    def _check_mode(cls, v: str) -> str:
        return _validate_mode(v)

    @field_validator("input_schema")
    @classmethod
    def _check_input_schema(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return _validate_input_schema(v)


class UpdateToolRequest(BaseModel):
    """Partial update — merge against existing row before re-upsert."""

    source_id: str | None = None
    original_name: str | None = None
    exposed_name: str | None = None
    mode: str | None = None
    table_id: str | None = None
    input_schema: dict[str, Any] | None = None
    description: str | None = None
    mutating: bool | None = None
    admin_read_only: bool | None = None
    pii_fields: list[str] | None = None
    rate_limit_pm: int | None = Field(default=None, ge=0, le=MAX_INT4)
    schedule: str | None = None
    enabled: bool | None = None

    @field_validator("source_id")
    @classmethod
    def _check_source_id(cls, v: str | None) -> str:
        if v is None or not v.strip():
            raise ValueError("source_id must be a non-empty string when provided")
        return v

    @field_validator("original_name", "exposed_name", "mutating", "admin_read_only", "enabled")
    @classmethod
    def _check_not_null(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("must not be null when provided")
        return v

    @field_validator("input_schema")
    @classmethod
    def _check_input_schema(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return _validate_input_schema(v)

    @field_validator("mode")
    @classmethod
    def _check_mode(cls, v: str | None) -> str | None:
        if v is None:
            raise ValueError("must not be null when provided")
        return _validate_mode(v)


class AddGrantRequest(BaseModel):
    group_id: str
    # v121: opt this group into the tool's MUTATING surface. Tri-state:
    # omitted (None) leaves an existing grant's flag unchanged (a new grant
    # lands read-only); an explicit true/false sets it — re-POSTing with a
    # value is the edit path. Consumed by the per-tool endpoint only; the
    # source-wide bulk grant is deliberately read-only (opting a group into
    # every write tool of an upstream in one action is too coarse an act to
    # be one flag away).
    allow_mutating: bool | None = None


class ToolGrantResponse(BaseModel):
    group_id: str
    allow_mutating: bool


class ToolGrantsListResponse(BaseModel):
    grants: list[ToolGrantResponse]


# ---------------------------------------------------------------------------
# Request / response models — outbound OAuth client (2026-07-30 spec §2)
# ---------------------------------------------------------------------------


class OAuthRegisterRequest(BaseModel):
    """Body for ``POST …/oauth/register`` — RFC 7591 dynamic registration.

    Everything else (issuer, endpoints, PKCE support) is discovered live
    from the source's own ``url``; ``scopes`` is the one admin override the
    spec calls out (default empty — AS/resource defaults apply)."""

    scopes: str | None = None


class OAuthClientConfigRequest(BaseModel):
    """Body for ``PUT …/oauth/client`` — the manual escape hatch for an AS
    without dynamic client registration.

    ``issuer`` is optional: when omitted it defaults to the
    ``authorization_endpoint``'s origin — the schema's ``issuer`` column is
    NOT NULL but the spec's manual-config shape doesn't call out a separate
    issuer field, so this keeps the escape hatch a 4-field form in the
    common case (same-origin AS) while still accepting an explicit value
    when the issuer differs from the endpoint host."""

    client_id: str
    client_secret: str | None = None
    authorization_endpoint: str
    token_endpoint: str
    issuer: str | None = None
    scopes: str | None = None


#: The tuple a stored user token is bound to. A token minted by one
#: authorization server, for one client, at one pair of endpoints is useless
#: — and dangerous to send — anywhere else, so a change to ANY of these
#: invalidates every user's tokens for the source (Devin Review on #1124).
_OAUTH_IDENTITY_FIELDS = ("issuer", "authorization_endpoint", "token_endpoint", "client_id")


def _oauth_identity_changed(existing: dict[str, Any], **written: str | None) -> bool:
    """True when the about-to-be-written client row addresses a different
    authorization-server identity than the stored one.

    Shared by the DCR re-register and the manual ``PUT …/oauth/client`` so the
    two cannot drift — the manual path silently keeping tokens across an
    endpoint repoint, while the DCR path dropped them, is exactly the
    asymmetry this collapses.
    """
    return any((existing.get(k) or "") != (written.get(k) or "") for k in _OAUTH_IDENTITY_FIELDS)


def _serialize_oauth_client(row: dict[str, Any]) -> dict[str, Any]:
    """Project an ``mcp_source_oauth_clients`` row to the API shape.

    Write-only fields (``client_secret``, ``registration_access_token``) are
    NEVER echoed back — same contract as the vault secret endpoints
    (``has_vault_secret`` flag, never the value). ``has_client_secret``
    mirrors that pattern here.
    """
    return {
        "source_id": row.get("source_id"),
        "issuer": row.get("issuer"),
        "client_id": row.get("client_id"),
        # Ciphertext presence, not decryptability: after a vault-key rotation
        # the secret is unreadable but still THERE, and reporting False would
        # tell an admin the registration is a public client when it is not
        # (Devin Review on #1124).
        "has_client_secret": bool(row.get("client_secret_present", row.get("client_secret"))),
        "authorization_endpoint": row.get("authorization_endpoint"),
        "token_endpoint": row.get("token_endpoint"),
        "scopes": row.get("scopes"),
        "google_sign_in_client": uses_sign_in_client(row),
        "redirect_uri": _oauth_redirect_uri_if_configured(),
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _audit(
    conn: duckdb.DuckDBPyConnection,
    actor_id: str,
    action: str,
    resource: str,
    params: dict[str, Any] | None = None,
    params_before: dict[str, Any] | None = None,
) -> None:
    """Best-effort audit row. Mirrors ``app/api/data_packages._audit``."""
    try:
        audit_repo().log(
            user_id=actor_id,
            action=action,
            resource=resource,
            params=params,
            params_before=params_before,
        )
    except Exception:  # noqa: BLE001
        logger.warning("audit log failed for %s/%s", action, resource)


def _url_policy_report(row: dict[str, Any]) -> dict[str, Any] | None:
    """A per-row url-policy verdict, DNS-free (#1216 part 1: the sweep/report).

    ``check_source_url`` gates a source's ``url`` at CONFIGURATION time only
    — a row registered before the guard existed, or before
    ``mcp.source_url_strict`` was turned on, can stay enabled and forward
    credentials to an address the CURRENT policy would refuse
    (``test_an_unrelated_edit_does_not_revalidate_an_already_live_url``).
    This surfaces that gap on the existing list/detail response so an admin
    can find and fix those rows without dialing anything.

    Judged with :func:`check_source_url_dns_free` — NOT the full,
    resolver-backed check :func:`_source_url_verdict` uses for the
    connectivity-test probe. A list endpoint iterating every registered
    source must stay cheap and deterministic, not fire a blocking
    ``getaddrinfo`` per row; the trade-off is that an ordinary hostname whose
    resolved address the full policy WOULD refuse reports ``ok`` here rather
    than ``would_refuse`` (see the module docstring in
    ``src/net/mcp_source_url.py`` on why an unresolved host is never treated
    as refused).

    ``None`` for ``stdio``, the same exemption every other caller of this
    policy applies: the secret rides the subprocess environment and ``url``
    is inert documentation nothing ever dials.
    """
    from app.api.mcp_policy import source_url_policy_verdict

    verdict = source_url_policy_verdict(row)
    if verdict is None:
        return None
    return {
        "verdict": "ok" if verdict.ok else "would_refuse",
        "reasons": [verdict.reason] if verdict.reason else [],
    }


class UrlPolicyVerdict(BaseModel):
    """``_url_policy_report``'s shape — ``None`` for a ``stdio`` source."""

    verdict: str
    reasons: list[str] = []


class MCPSourceLastCheckError(BaseModel):
    """The most recent failed check, kept after a later success."""

    model_config = ConfigDict(populate_by_name=True)

    at: str | None = None
    phase: str | None = None
    error_class: str | None = Field(default=None, alias="class")
    http_status: int | None = None
    message: str | None = None


class MCPSourceLastCheck(BaseModel):
    """What the latest real call to the source observed. ``available`` is false
    when the instance cannot keep this record (it needs Postgres)."""

    available: bool = False
    checked_at: str | None = None
    outcome: str | None = None
    ok_at: str | None = None
    error: MCPSourceLastCheckError | None = None


class MCPSourceFunder(BaseModel):
    """The user whose wallet paid for a purchased source."""

    id: str
    display: str | None = None


class MCPSourceCreator(BaseModel):
    """Who created the source: a user, an agent (with its funder) or Agnes itself."""

    kind: str
    id: str
    display: str | None = None
    label: str | None = None
    funded_by: MCPSourceFunder | None = None


class MCPSourceSummary(BaseModel):
    """``_serialize_source``'s shape, exactly — used as the list/update
    ``response_model``. Every field but ``id`` carries a default so the rare
    ``update_mcp_source`` fallback (``{"id": source_id}``, when the row
    vanished between the write and the re-read) still validates."""

    id: str
    name: str | None = None
    display_name: str | None = None
    transport: str | None = None
    command: str | None = None
    args: list[str] = []
    env: dict[str, str] = {}
    url: str | None = None
    auth_method: str | None = None
    auth_secret_env: str | None = None
    enabled: bool = True
    scope: str = "shared"
    connect_hint: str | None = None
    has_vault_secret: bool = False
    has_env_secret: bool = False
    vault_secret_updated_at: str | None = None
    url_policy_verdict: UrlPolicyVerdict | None = None
    tool_count: int = 0
    enabled_tool_count: int = 0
    has_credential: bool = False
    created_at: str | None = None
    updated_at: str | None = None
    purchased_access_id: str | None = None
    editable: bool = True
    possible_duplicate: bool = False
    catalog_slug: str | None = None
    catalog_icon_name: str | None = None
    last_check: MCPSourceLastCheck = Field(default_factory=MCPSourceLastCheck)
    created_by: MCPSourceCreator | None = None


def _env_secret_present(row: dict[str, Any]) -> bool:
    secret_env = row.get("auth_secret_env")
    return bool(secret_env) and bool(os.environ.get(secret_env))


def _has_credential(row: dict[str, Any], *, vault_secret_usable: bool) -> bool:
    if vault_secret_usable:
        return True
    return _env_secret_present(row)


def _vault_flags(secrets: Any, source_id: str) -> dict[str, bool]:
    usable = secrets.get(source_id) is not None
    return {
        "has_vault_secret": usable or secrets.has(source_id),
        "vault_secret_usable": usable,
    }


def _serialize_source(
    row: dict[str, Any],
    *,
    has_vault_secret: bool = False,
    vault_secret_usable: bool = False,
    vault_secret_updated_at: str | None = None,
    tool_count: int = 0,
    enabled_tool_count: int = 0,
    possible_duplicate: bool = False,
    catalog_match: dict[str, Any] | None = None,
    purchased_access_id: str | None = None,
    health: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Project a ``mcp_sources`` row to the API shape (timestamps as ISO).

    ``has_vault_secret`` is a write-only-secret status flag — True iff a
    vault-stored secret exists for this source (the value is never read
    back into the API). ``vault_secret_updated_at`` is that same secret's
    last-rotated timestamp (ISO-8601, or ``None`` when unset/not computed by
    the caller) — distinct from ``updated_at`` below, which is the SOURCE
    row's own last-edit time, not the secret's. ``tool_count`` is the number
    of ``tool_registry`` rows (materialize + passthrough) registered against
    this source; every caller passes it explicitly (default 0 is only for a
    caller that genuinely has none to count) — the legacy admin list page
    reads ``s.tool_count`` and, before this field existed, always rendered 0.
    """
    return {
        "id": row.get("id"),
        "name": row.get("name"),
        "display_name": row.get("display_name"),
        "transport": row.get("transport"),
        "command": row.get("command"),
        "args": row.get("args") or [],
        "env": row.get("env") or {},
        "url": row.get("url"),
        "auth_method": row.get("auth_method"),
        "auth_secret_env": row.get("auth_secret_env"),
        "enabled": bool(row.get("enabled")) if row.get("enabled") is not None else True,
        "scope": row.get("scope") or "shared",
        "connect_hint": row.get("connect_hint"),
        "has_vault_secret": has_vault_secret,
        "has_env_secret": _env_secret_present(row),
        "vault_secret_updated_at": vault_secret_updated_at,
        "tool_count": tool_count,
        "enabled_tool_count": enabled_tool_count,
        "has_credential": _has_credential(row, vault_secret_usable=vault_secret_usable),
        "possible_duplicate": possible_duplicate,
        "catalog_slug": catalog_match["slug"] if catalog_match else None,
        "catalog_icon_name": catalog_match["name"] if catalog_match else None,
        "url_policy_verdict": _url_policy_report(row),
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
        "purchased_access_id": purchased_access_id,
        "editable": purchased_access_id is None,
        "last_check": (health or {}).get("last_check") or {"available": False},
        "created_by": (health or {}).get("created_by"),
    }


class ToolGrantRow(BaseModel):
    """One ``tool_grants`` row, as ``grant_rows_for_tool`` returns it."""

    group_id: str
    allow_mutating: bool


class MCPToolDetail(BaseModel):
    """``_serialize_tool``'s shape plus the detail-only grant fields —
    used as ``get_mcp_tool``'s ``response_model``."""

    tool_id: str
    source_id: str | None = None
    original_name: str | None = None
    exposed_name: str | None = None
    mode: str | None = None
    table_id: str | None = None
    input_schema: dict[str, Any] | None = None
    description: str | None = None
    mutating: bool = False
    admin_read_only: bool = False
    pii_fields: list[str] = []
    rate_limit_pm: int | None = None
    schedule: str | None = None
    projection_map: dict[str, str] | None = None
    enabled: bool = True
    created_at: str | None = None
    updated_at: str | None = None
    grants: list[str] = []
    grant_rows: list[ToolGrantRow] = []


def _serialize_tool(row: dict[str, Any]) -> dict[str, Any]:
    """Project a ``tool_registry`` row to the API shape."""
    return {
        "tool_id": row.get("tool_id"),
        "source_id": row.get("source_id"),
        "original_name": row.get("original_name"),
        "exposed_name": row.get("exposed_name"),
        "mode": row.get("mode"),
        "table_id": row.get("table_id"),
        "input_schema": row.get("input_schema"),
        "description": row.get("description"),
        "mutating": bool(row.get("mutating")) if row.get("mutating") is not None else False,
        "admin_read_only": row.get("admin_read_only") is True,
        "pii_fields": row.get("pii_fields") or [],
        "rate_limit_pm": row.get("rate_limit_pm"),
        "schedule": row.get("schedule"),
        "projection_map": row.get("projection_map") or None,
        "enabled": bool(row.get("enabled")) if row.get("enabled") is not None else True,
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
    }


class MCPToolSummary(BaseModel):
    """``_serialize_tool``'s shape — the tool list and update ``response_model``."""

    tool_id: str
    source_id: str | None = None
    original_name: str | None = None
    exposed_name: str | None = None
    mode: str | None = None
    table_id: str | None = None
    input_schema: dict[str, Any] | None = None
    description: str | None = None
    mutating: bool = False
    admin_read_only: bool = False
    pii_fields: list[str] = []
    rate_limit_pm: int | None = None
    schedule: str | None = None
    projection_map: dict[str, str] | None = None
    enabled: bool = True
    created_at: str | None = None
    updated_at: str | None = None


class PerUserSecretCoverage(BaseModel):
    """One analyst who connected their own credential — identity and time only."""

    user_id: str
    email: str | None = None
    name: str | None = None
    updated_at: str | None = None


class MCPConnectResult(BaseModel):
    """The outcome of an OAuth connect round trip that redirected back to the
    detail page: ``error`` is the readable message for ``?connect_error=``,
    ``connected`` is true only when the caller now holds a token."""

    connected: bool = False
    error: str = ""


class MCPSourceInstructions(BaseModel):
    """What an MCP Source's server sent as its instructions at the last connection that changed them, and which
    text an admin approved for delivery to the model."""

    available: bool = True
    reason: str | None = None
    received: bool = False
    received_text: str = ""
    received_sha: str | None = None
    received_chars: int = 0
    truncated: bool = False
    received_at: str | None = None
    approved: bool = False
    approved_is_current: bool = False
    approved_text: str | None = None
    approved_at: str | None = None
    approved_by: str | None = None
    limit_chars: int = 0


class MCPSourceDetail(MCPSourceSummary):
    """``get_mcp_source``'s shape: the summary plus tools, per-user coverage,
    the OAuth client registration and the source-level grants."""

    tools: list[MCPToolSummary] = []
    read_only_marks_stored: bool = True
    per_user_secrets: list[PerUserSecretCoverage] = []
    oauth_client: MCPOAuthClient | None = None
    grants: list[str] = []
    partial_grants: list[str] = []
    connect_result: MCPConnectResult | None = None
    instructions: MCPSourceInstructions | None = None


class MCPToolProposal(BaseModel):
    """One introspected tool with the classifier's suggested mode."""

    name: str
    suggested_mode: str
    reason: str | None = None
    description: str | None = None
    input_schema: dict[str, Any] | None = None
    read_only: bool | None = None


class MCPClassifyResponse(BaseModel):
    proposals: list[MCPToolProposal] = []


class MaterializedTable(BaseModel):
    table: str
    rows: int = 0
    size_bytes: int | None = None
    empty_upstream: bool = False


class MaterializeError(BaseModel):
    tool: str | None = None
    error: str | None = None
    code: str | None = None


class LinkedProjectionSummary(BaseModel):
    created: int = 0
    updated: int = 0
    hidden: int = 0
    skipped: int = 0
    slug_conflicts: int = 0
    columns: list[str] = []
    projection_map: dict[str, str] | None = None


class MCPMaterializeResult(BaseModel):
    """The extractor's run summary, plus the linked-app projection when one ran."""

    source_id: str | None = None
    source_name: str | None = None
    extract_duckdb: str | None = None
    tables: list[MaterializedTable] = []
    carried_forward: list[str] = []
    errors: list[MaterializeError] = []
    note: str | None = None
    linked_projection: LinkedProjectionSummary | None = None


def _per_user_secret_coverage(source_id: str) -> list[dict[str, Any]]:
    """Who has connected their OWN credential for ``source_id``, and when.

    Read-only admin diagnostic for the detail page — never returns a secret
    value, only identity (``user_id`` / ``email`` / ``name``) + the ISO-8601
    timestamp of their last upsert. Ordered by ``user_id`` (what
    ``list_for_source`` already returns), so the result is deterministic.

    Built entirely from the two existing, already-parity-tested
    ``PerUserSecretsRepository`` methods — ``list_for_source`` (previously
    called only from the delete/purge cleanup paths in this module and in
    ``admin_source_connections.py``) and ``get_updated_at`` (added for the
    per-user connect status endpoint) — rather than a new repo method, so
    this diagnostic adds no new surface to keep in DuckDB/Postgres parity.
    """
    from src.repositories import users_repo

    pu_secrets = per_user_secrets_repo()
    user_ids = pu_secrets.list_for_source(source_id)
    if not user_ids:
        return []
    info = users_repo().get_info_by_ids(user_ids)
    return [
        {
            "user_id": uid,
            "email": info.get(uid, {}).get("email"),
            "name": info.get(uid, {}).get("name"),
            "updated_at": pu_secrets.get_updated_at(source_id, uid),
        }
        for uid in user_ids
    ]


def _merge_source_patch(existing: dict[str, Any], patch: UpdateMCPSourceRequest) -> dict[str, Any]:
    """Merge a partial source patch onto the existing row.

    Returns the kwargs dict to pass to ``MCPSourceRepository.upsert``.

    Fields with a non-nullable default (``scope``, ``enabled``) are normalized
    HERE rather than at the call sites. ``exclude_unset`` treats an explicit
    JSON ``null`` as set, so ``{"scope": null}`` used to survive the merge as
    ``None`` — and a caller that substituted a default while validating, but
    passed this dict verbatim to ``upsert``, would validate one value and write
    another. On the update path that divergence sat in front of the
    irreversible credential purge: the request validated as ``'shared'``,
    purged, and only then 400'd inside ``upsert`` on ``scope=None``. Normalizing
    the merged row makes the validated value and the written value the same
    object by construction, instead of by every call site remembering to use
    the same expression (Devin Review on #1124).
    """
    data = patch.model_dump(exclude_unset=True)
    merged = {
        "id": existing["id"],
        "name": data.get("name", existing.get("name")),
        "transport": data.get("transport", existing.get("transport")),
        "command": data.get("command", existing.get("command")),
        "args": data.get("args", existing.get("args")),
        "env": data.get("env", existing.get("env")),
        "url": data.get("url", existing.get("url")),
        "auth_method": data.get("auth_method", existing.get("auth_method")),
        "auth_secret_env": data.get("auth_secret_env", existing.get("auth_secret_env")),
        "enabled": data.get(
            "enabled",
            bool(existing.get("enabled")) if existing.get("enabled") is not None else True,
        ),
        "scope": data.get("scope", existing.get("scope")),
        "connect_hint": data.get("connect_hint", existing.get("connect_hint")),
        "display_name": data["display_name"] if "display_name" in data else existing.get("display_name"),
    }
    # Explicit-null semantics, and why they differ per field (asked on #1124):
    # null means CLEAR for the nullable columns (`url`, `command`, `args`,
    # `auth_method`, `auth_secret_env`, `connect_hint`) because it is the only
    # way to clear them, and the admin UI relies on exactly that — its save
    # handler sends `auth_method: <value> || null` and, on a transport switch,
    # `url: null` / `command: null` to mean "unset this". Taking that away
    # would leave no way to blank a field.
    #
    # `scope` and `enabled` are NOT nullable (`enabled BOOLEAN NOT NULL`;
    # `scope` is validated against a fixed set), so "clear" has no meaning for
    # them and null can only be noise from a client that serializes its unset
    # optionals — fall back to the stored value, then the type's default.
    # Coercing to the default instead silently re-enabled a source an admin had
    # disabled (Devin Review on #1124).
    if merged["enabled"] is None:
        merged["enabled"] = bool(existing["enabled"]) if existing.get("enabled") is not None else True
    merged["scope"] = merged["scope"] or existing.get("scope") or "shared"
    # `name` belongs to the same non-nullable group (`name VARCHAR NOT NULL
    # UNIQUE`). It was missed because the handler's own empty-name guard reads
    # the PATCH (`payload.name is not None and not new_name`) and an explicit
    # null never trips it, while `validate_source_fields` does not look at
    # `name` at all — so a `{"name": null}` rode all the way past the
    # irreversible credential purge and only died on the NOT NULL constraint,
    # surfacing as a bogus "name_exists" 409 (Devin Review on #1124).
    if merged["name"] is None:
        merged["name"] = existing.get("name")
    return merged


def _merge_tool_patch(existing: dict[str, Any], patch: UpdateToolRequest) -> dict[str, Any]:
    """Merge a partial tool patch onto the existing row → upsert kwargs."""
    data = patch.model_dump(exclude_unset=True)
    return {
        "tool_id": existing["tool_id"],
        "source_id": data.get("source_id", existing.get("source_id")),
        "original_name": data.get("original_name", existing.get("original_name")),
        "exposed_name": data.get("exposed_name", existing.get("exposed_name")),
        "mode": data.get("mode", existing.get("mode")),
        "table_id": data.get("table_id", existing.get("table_id")),
        "input_schema": data.get("input_schema", existing.get("input_schema")),
        "description": data.get("description", existing.get("description")),
        "mutating": data.get(
            "mutating",
            bool(existing.get("mutating")) if existing.get("mutating") is not None else False,
        ),
        "pii_fields": data.get("pii_fields", existing.get("pii_fields")),
        "rate_limit_pm": data.get("rate_limit_pm", existing.get("rate_limit_pm")),
        "schedule": data.get("schedule", existing.get("schedule")),
        "enabled": data.get(
            "enabled",
            bool(existing.get("enabled")) if existing.get("enabled") is not None else True,
        ),
        "read_only_hint": existing.get("read_only_hint"),
    }


def _probe_caller_or_refuse(src: dict[str, Any], user: dict) -> str | None:
    from app.api.mcp_policy import credential_read_refusal
    from connectors.mcp.client import PerUserCredentialUnavailable

    try:
        return _probe_caller_user_id(src, user)
    except PerUserCredentialUnavailable as exc:
        raise HTTPException(status_code=403, detail=credential_read_refusal(src)) from exc


def _probe_caller_user_id(src: dict[str, Any], user: dict) -> str | None:
    """Caller identity for the admin connect probes (introspect/classify/test).

    A ``per_user``-scoped source is probed under the calling admin's own
    connected secret when they have one; otherwise (and always for
    ``shared`` scope) the probe stays on the caller-less shared-vault path,
    preserving the pre-existing fallback behavior. The client's fail-closed
    rule (an identified caller never borrows the shared credential) is why
    this pre-check lives here rather than passing ``user["id"]`` blindly.

    ``auth_method='oauth'`` sources have no ``mcp_user_secrets`` row at all
    — the probe instead checks ``mcp_user_oauth_tokens`` for the calling
    admin's own OAuth connection (2026-07-30 outbound MCP OAuth sources spec
    §5), so an admin who has connected their own account gets probed under
    it; otherwise the probe stays caller-less exactly like every other
    per_user source with no stored credential.
    """
    if (src.get("scope") or "shared").strip().lower() != "per_user":
        return None
    from connectors.mcp.client import PerUserCredentialUnavailable

    try:
        if per_user_secrets_repo().get(src["id"], user["id"]):
            return user["id"]
    except Exception as exc:
        raise PerUserCredentialUnavailable(src["id"]) from exc
    try:
        from src.repositories import mcp_user_oauth_tokens_repo

        if mcp_user_oauth_tokens_repo().has(src["id"], user["id"]):
            return user["id"]
    except Exception as exc:
        raise PerUserCredentialUnavailable(src["id"]) from exc
    return None


# ---------------------------------------------------------------------------
# Source CRUD
# ---------------------------------------------------------------------------


def _require_safe_source_name(name: str) -> None:
    """Reject names the orchestrator's extract scan would refuse to ATTACH.

    The extractor writes ``/data/extracts/<name>/`` and the orchestrator
    validates that directory with the STRICT identifier rule before
    attaching — a name that fails it (hyphen, leading digit, >64 chars)
    materializes "successfully" but silently never reaches the catalog,
    with only a server-log WARNING. Same validator, no second regex.
    """
    if not is_safe_identifier(name):
        raise HTTPException(
            status_code=400,
            detail=(
                "source name must be a safe SQL identifier — letters, "
                "digits and underscores, not starting with a digit, max "
                f"64 chars (the sync engine refuses to attach anything "
                f"else); got {name!r}"
            ),
        )


def _identifier_from_display_name(display_name: str, taken: Callable[[str], bool]) -> str:
    ascii_text = "".join(c for c in unicodedata.normalize("NFKD", display_name) if not unicodedata.combining(c))
    base = re.sub(r"[^a-z0-9]+", "_", ascii_text.lower()).strip("_") or "mcp_source"
    if base[0].isdigit():
        base = f"mcp_{base}"
    base = base[:MAX_IDENTIFIER_CHARS].rstrip("_")
    candidate = base
    suffix = 2
    while taken(candidate):
        tail = f"_{suffix}"
        candidate = f"{base[: MAX_IDENTIFIER_CHARS - len(tail)].rstrip('_')}{tail}"
        suffix += 1
    return candidate


async def _source_url_verdict(row: dict):
    """The source-url verdict for a row, or ``None`` when the url is not live.

    Split out of :func:`_check_source_url_or_400` so a caller can *report* the
    verdict instead of refusing on it. The connectivity-test probe needs that:
    its contract is HTTP 200 with a diagnostic, so answering a refused url with
    a 400 would withhold the one answer the admin pressed the button for.

    ``None`` for ``stdio``: there the secret goes into the subprocess
    environment and ``url`` is never dialed — it is inert documentation, and
    refusing a note nobody connects to would be theatre. Mirrors the same
    transport test the credential purge uses, so the two agree about when a url
    is live.

    ``check_source_url`` does a BLOCKING ``getaddrinfo``; callers are ``async
    def`` handlers, so it goes through ``asyncio.to_thread`` rather than
    stalling the event loop for the resolver timeout — same hazard, and same
    remedy, as ``set_oauth_client_config``.
    """
    if (row.get("transport") or "") not in ("http", "sse"):
        return None
    from app.instance_config import get_mcp_source_url_strict, get_ssrf_allowed_hosts
    from src.net.mcp_source_url import check_source_url

    strict = get_mcp_source_url_strict()
    # The SAME allowlist every other admin-configured URL consults
    # (`_validate_url_not_private` in app/api/admin.py). A host an operator has
    # already declared trusted must not have to be declared twice.
    return await asyncio.to_thread(
        lambda: check_source_url(
            row.get("url") or "",
            strict=strict,
            allowed_hosts=get_ssrf_allowed_hosts(),
        )
    )


async def _check_source_url_or_400(row: dict) -> str:
    """Gate a source row's ``url`` (#1154). Returns the warning to audit, if any.

    No-op for ``stdio``: there the secret goes into the subprocess environment
    and ``url`` is never dialed — it is inert documentation, and refusing a
    note nobody connects to would be theatre. Mirrors the same transport test
    the credential purge uses, so the two agree about when a url is live.

    ``check_source_url`` does a BLOCKING ``getaddrinfo``; this is an ``async
    def`` handler, so it goes through ``asyncio.to_thread`` rather than
    stalling the event loop for the resolver timeout — same hazard, and same
    remedy, as ``set_oauth_client_config``.
    """
    verdict = await _source_url_verdict(row)
    if verdict is None:
        return ""
    from app.instance_config import get_mcp_source_url_strict

    strict = get_mcp_source_url_strict()
    if not verdict.ok:
        raise HTTPException(
            status_code=400,
            detail=(
                f"url failed validation: {verdict.reason}"
                + ("" if strict else " (set mcp.source_url_strict to also require https to a public address)")
            ),
        )
    return verdict.warning


def _resolve_member_access_groups(group_ids: list[str] | None) -> list[str] | None:
    if group_ids is None:
        return None
    from app.services import mcp_member_access

    mcp_member_access.require_repo()
    try:
        return mcp_member_access.resolve_groups(group_ids)
    except mcp_member_access.MemberAccessError as exc:
        status = 404 if exc.code == "user_group_not_found" else 400
        raise HTTPException(status_code=status, detail={"error": exc.code, "message": exc.message}) from None


_NETWORK_TRANSPORTS = ("http", "sse")


def _stdio_launch(row: dict[str, Any] | None) -> tuple[Any, ...] | None:
    if not row or (row.get("transport") or "") != "stdio":
        return None
    return (
        row.get("command") or None,
        tuple(row.get("args") or ()),
        tuple(sorted((row.get("env") or {}).items())),
        row.get("auth_secret_env") or None,
    )


def _refuse_secret_env_outside_allowlist(auth_secret_env: str | None) -> None:
    from app.api.admin import _validate_secret_env_names_in_patch

    _validate_secret_env_names_in_patch({"mcp_source": {"auth_secret_env": auth_secret_env}})


def require_new_source_authority(user: dict, conn: Any, *, transport: str | None, auth_secret_env: str | None) -> None:
    kind = str(transport or "").strip().lower()
    if kind == "stdio":
        require_super_admin(user, conn)
    elif kind in _NETWORK_TRANSPORTS:
        _refuse_secret_env_outside_allowlist(auth_secret_env)


def _mutable_source(source_id: str, user: dict = Depends(require_admin)) -> None:
    from app.api.mcp_policy import refuse_purchased_access_source

    refuse_purchased_access_source(source_id, user_id=user.get("id"), surface="admin_mcp_source")


def _mutable_tool(tool_id: str, user: dict = Depends(require_admin)) -> None:
    from app.api.mcp_policy import refuse_purchased_access_source

    tool = tool_registry_repo().get(tool_id)
    if tool is not None:
        refuse_purchased_access_source(tool.get("source_id"), user_id=user.get("id"), surface="admin_mcp_tool")


@router.post("/mcp-sources", status_code=201, response_model=MCPSourceCreated)
async def create_mcp_source(
    payload: CreateMCPSourceRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Register a new MCP source. Returns ``{"id": ...}``.

    ``name`` is unique (DB constraint); the repo's ``upsert`` keys on ``id``,
    so we generate one and translate UNIQUE-name collisions to 409.
    """
    await run_in_threadpool(
        partial(
            require_new_source_authority,
            user,
            conn,
            transport=payload.transport,
            auth_secret_env=payload.auth_secret_env,
        )
    )
    name = (payload.name or "").strip()
    repo = mcp_sources_repo()
    derived_from = payload.display_name if not name and switch_value("mcp_display_names") else None
    if derived_from:
        name = _identifier_from_display_name(derived_from, lambda n: repo.get_by_name(n) is not None)
    if not name:
        raise HTTPException(status_code=400, detail="name is required")
    _require_safe_source_name(name)
    if repo.get_by_name(name) is not None:
        raise HTTPException(status_code=409, detail="name_exists")
    # #1154 — see the same call in update_mcp_source. Runs before the row is
    # written so a refused url never reaches the registry at all.
    url_warning = await _check_source_url_or_400(
        {"transport": payload.transport, "url": payload.url},
    )
    member_access_groups = _resolve_member_access_groups(payload.member_access_group_ids)
    source_id = str(uuid.uuid4())
    attempts = _DERIVED_NAME_ATTEMPTS if derived_from else 1
    for attempt in range(attempts):
        try:
            repo.upsert(
                id=source_id,
                name=name,
                transport=payload.transport,
                command=payload.command,
                args=payload.args,
                env=payload.env,
                url=payload.url,
                auth_method=payload.auth_method,
                auth_secret_env=payload.auth_secret_env,
                enabled=payload.enabled,
                scope=payload.scope or "shared",
                connect_hint=payload.connect_hint,
                display_name=payload.display_name,
            )
            break
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (duckdb.ConstraintException, sa_exc.IntegrityError) as err:
            if not derived_from or attempt == attempts - 1:
                raise HTTPException(status_code=409, detail="name_exists") from err
            name = _identifier_from_display_name(derived_from, lambda n: repo.get_by_name(n) is not None)
    mcp_source_health.record_creator(source_id, "user", user["id"])
    # TCRD-236: a freshly registered source defaults to visible-to-everyone —
    # "works like today" — under the new ResourceType.MCP_SOURCE gate; an
    # admin narrows it afterwards on /admin/access. Best-effort: a failure
    # here must not undo the source registration that already succeeded.
    shared_with: list[str] | None = None
    if member_access_groups is not None or payload.auth_method == "oauth":
        try:
            from app.services.mcp_member_access import share_new_source

            shared_with = share_new_source(source_id, group_ids=member_access_groups, actor_id=user["id"])
        except Exception:
            logger.exception("could not set Member Access on new mcp_source %s", source_id)
    if shared_with is None:
        try:
            from src.mcp_source_grants import ensure_default_mcp_source_grant

            ensure_default_mcp_source_grant(source_id)
        except Exception:
            logger.exception("could not seed the default Everyone grant for mcp_source %s", source_id)
    _audit(
        conn,
        user["id"],
        "mcp_source.create",
        f"mcp_source:{source_id}",
        {
            "name": name,
            "transport": payload.transport,
            **({"url_warning": url_warning} if url_warning else {}),
            **({"member_access_group_ids": shared_with} if shared_with is not None else {}),
        },
    )
    return {"id": source_id, "name": name}


@router.get("/mcp-catalog", response_model=MCPCatalogResponse)
async def list_mcp_catalog(
    user: dict = Depends(require_admin),
):
    """The one-click catalog merged with live connection state."""
    from src import mcp_catalog

    sources = mcp_sources_repo().list_all()
    http_sources = [s for s in sources if s.get("transport") != "stdio"]

    entries = []
    for entry in mcp_catalog.load_catalog():
        matched = next((s for s in http_sources if mcp_catalog.endpoint_matches(entry, s.get("url"))), None)
        entries.append(
            {
                **entry,
                "endpoint_params": entry.get("endpoint_params") or [],
                "has_icon": (_CATALOG_ICON_DIR / f"{entry['slug']}.svg").is_file(),
                "connected": matched is not None,
                "connected_source_id": matched["id"] if matched else None,
                "connected_enabled": bool(matched.get("enabled")) if matched else None,
            }
        )
    return {"entries": entries}


@router.get("/mcp-sources", response_model=list[MCPSourceSummary])
async def list_mcp_sources(
    enabled_only: bool = False,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    from collections import Counter

    from src import mcp_catalog

    repo = mcp_sources_repo()
    rows = repo.list_all(enabled_only=enabled_only)
    secrets = shared_secrets_repo()
    tool_counts: dict[str, int] = {}
    enabled_tool_counts: dict[str, int] = {}
    for t in tool_registry_repo().list_all():
        tool_counts[t["source_id"]] = tool_counts.get(t["source_id"], 0) + 1
        if t.get("enabled", True):
            enabled_tool_counts[t["source_id"]] = enabled_tool_counts.get(t["source_id"], 0) + 1
    from src.wallet.access_classify import purchased_access_by_source

    purchased = purchased_access_by_source()
    normalized_urls = [mcp_catalog.normalize_endpoint(r.get("url")) for r in rows]
    dup_counts = Counter(u for u in (mcp_catalog.normalize_endpoint(r.get("url")) for r in repo.list_all()) if u)
    health = mcp_source_health.health_fields([r["id"] for r in rows])
    return [
        _serialize_source(
            r,
            **_vault_flags(secrets, r["id"]),
            tool_count=tool_counts.get(r["id"], 0),
            enabled_tool_count=enabled_tool_counts.get(r["id"], 0),
            possible_duplicate=dup_counts.get(normalized_urls[i], 0) > 1,
            catalog_match=mcp_catalog.match_catalog_entry(r.get("url")),
            purchased_access_id=purchased.get(r["id"]),
            health=health.get(r["id"]),
        )
        for i, r in enumerate(rows)
    ]


@router.get("/mcp-sources/{source_id}", response_model=MCPSourceDetail)
async def get_mcp_source(
    source_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    connect_error: str | None = Query(None),
    connected: str | None = Query(None),
):
    """Detail view — includes the list of tools registered against this
    source, the shared vault secret's last-rotated timestamp
    (``vault_secret_updated_at``), and per-user secret coverage
    (``per_user_secrets`` — who has connected their own credential, and
    when; never the secret value)."""
    from src import mcp_catalog

    repo = mcp_sources_repo()
    src = repo.get(source_id)
    if not src:
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    tools_repo = tool_registry_repo()
    tools = tools_repo.list_for_source(source_id)
    secrets = shared_secrets_repo()
    from src.wallet.access_classify import purchased_access_by_source

    this_normalized = mcp_catalog.normalize_endpoint(src.get("url"))
    possible_duplicate = False
    if this_normalized:
        possible_duplicate = any(
            r["id"] != source_id and mcp_catalog.normalize_endpoint(r.get("url")) == this_normalized
            for r in repo.list_all()
        )
    out = _serialize_source(
        src,
        **_vault_flags(secrets, source_id),
        vault_secret_updated_at=secrets.get_updated_at(source_id),
        tool_count=len(tools),
        enabled_tool_count=sum(1 for t in tools if t.get("enabled", True)),
        possible_duplicate=possible_duplicate,
        catalog_match=mcp_catalog.match_catalog_entry(src.get("url")),
        purchased_access_id=purchased_access_by_source().get(source_id),
        health=mcp_source_health.health_fields([source_id])[source_id],
    )
    out["tools"] = [_serialize_tool(t) for t in tools]
    from src.repositories import use_pg

    out["read_only_marks_stored"] = await run_in_threadpool(use_pg)
    out["per_user_secrets"] = _per_user_secret_coverage(source_id)
    if connect_error or connected:
        from app.api.mcp_oauth_connect import admin_connect_error_message
        from src.repositories import mcp_user_oauth_tokens_repo

        out["connect_result"] = {
            "error": admin_connect_error_message(connect_error or ""),
            "connected": bool(connected) and mcp_user_oauth_tokens_repo().get(source_id, user["id"]) is not None,
        }
    # Whether an OAuth client is already registered for this source — the
    # detail page's register-vs-connect gate reads this instead of making a
    # second round trip. `None` for a non-oauth source (nothing to show).
    if (src.get("auth_method") or "").lower() == "oauth":
        from src.repositories import mcp_source_oauth_clients_repo

        client_row = mcp_source_oauth_clients_repo().get(source_id)
        out["oauth_client"] = _serialize_oauth_client(client_row) if client_row else None
    else:
        out["oauth_client"] = None
    # Which groups this source is granted to, in the same units the grant and
    # revoke endpoints work in ("every tool of this source"). Derived here
    # because grants live per tool: an editing surface that wanted to show
    # the current access had no choice but a call per tool, so it either
    # skipped the section or made forty requests to draw it.
    # `grants` is the intersection — granted on EVERY tool, which is what the
    # bulk grant produces; `partial_grants` names the rest rather than
    # rounding them to "granted" (which would overstate access) or to
    # "not granted" (which would have a re-save silently revoke them).
    granted_sets = [set(tools_repo.grants_for_tool(t["tool_id"])) for t in tools]
    if granted_sets:
        every = set.intersection(*granted_sets)
        some = set.union(*granted_sets) - every
    else:
        every, some = set(), set()
    out["grants"] = sorted(every)
    out["partial_grants"] = sorted(some)
    from src import mcp_source_instructions

    out["instructions"] = mcp_source_instructions.admin_view(source_id)
    return out


@router.put("/mcp-sources/{source_id}", response_model=MCPSourceSummary, dependencies=[Depends(_mutable_source)])
async def update_mcp_source(
    source_id: str,
    payload: UpdateMCPSourceRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Partial update. Audit row carries before/after for the changed fields.

    **Changing ``url`` on an http/sse source discards every stored credential
    for it** — the shared vault secret, all per-user secrets, and (when the
    source is OAuth) its client registration, user tokens and in-flight flows.
    This is irreversible and happens without a separate confirmation, because
    a credential must never be forwarded to a host that did not issue it, and
    a path-only edit can still be a different protected resource. Users
    re-connect afterwards. The audit row records ``credentials_purged`` so the
    effect is traceable after the fact.

    Flipping a ``stdio`` source to http/sse purges too: it makes an already
    stored ``url`` live for the first time. Editing ``url`` on a row that stays
    ``stdio`` does not — there the secret goes into the subprocess environment
    and the url is never read.

    Every agent's own credential for the source is discarded in the same
    transaction as the write when the ``url`` an http/sse source is called at
    changes (a ``stdio`` source turned http/sse included) and when
    ``auth_method`` switches to or from ``oauth``. An OAuth source is always
    called with a person's own sign-in, so an agent then uses its owner's.
    The audit row lists ``agent_credentials`` in ``purged_kinds`` when any
    were removed.

    Answers ``404 mcp_source_not_found`` when the source was deleted while
    the request was in flight; the update never creates a source. Answers
    ``409 mcp_source_changed`` when another request changed the source after
    this one read it; nothing is written, so read the source and send the
    update again.
    """
    repo = mcp_sources_repo()
    existing = repo.get(source_id)
    if not existing:
        raise HTTPException(status_code=404, detail="mcp_source_not_found")

    # If renaming, ensure no collision against a different source.
    new_name = (payload.name or "").strip() if payload.name is not None else None
    if payload.name is not None and not new_name:
        raise HTTPException(status_code=400, detail="name is required")
    if new_name and new_name != existing.get("name"):
        _require_safe_source_name(new_name)
        collision = repo.get_by_name(new_name)
        if collision and collision["id"] != source_id:
            raise HTTPException(status_code=409, detail="name_exists")

    merged = _merge_source_patch(existing, payload)
    launch = _stdio_launch(merged)
    if launch is not None and launch != _stdio_launch(existing):
        await run_in_threadpool(require_super_admin, user, conn)
    if new_name is not None:
        # Store the STRIPPED name. _merge_source_patch passes the raw payload
        # value through, so a padded " valid_name" would validate above (on
        # the stripped form) yet be persisted with whitespace — which the
        # orchestrator's identifier check then rejects at attach time, the
        # exact silent failure this validation exists to prevent.
        merged["name"] = new_name
    before = {k: existing.get(k) for k in ("name", "display_name", "transport", "command", "url", "enabled")}
    # Validate the MERGED row against the repo's own rules before anything is
    # written or purged. A partial update can flip auth_method to 'oauth' (or
    # transport/scope away from what oauth requires) without ever mentioning
    # the other two fields, so the patch alone is not enough to judge. Running
    # the repo's validator — not a local restatement of it — is what keeps the
    # purge below from firing for a request that is about to 400 anyway.
    #
    # Every value below is read straight out of `merged`, with no defaulting:
    # substituting one here would validate a row that differs from the one
    # `upsert` is handed, and the purge sits between the two. Defaults belong
    # to _merge_source_patch, which applies them once.
    try:
        validate_source_fields(
            transport=merged.get("transport"),
            command=merged.get("command"),
            url=merged.get("url"),
            auth_method=merged.get("auth_method"),
            scope=merged["scope"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # #1154: the source's own url is dialed with a credential attached on EVERY
    # forward, so it earns the same configuration-time check the OAuth
    # endpoints get — with a policy that does not outlaw internal MCP servers
    # (see src/net/mcp_source_url.py for where the line falls and why).
    #
    # Placed here for the same reason `validate_source_fields` is: it must sit
    # AFTER the merge (a patch that only flips transport can make a stored url
    # live for the first time) and BEFORE the purge, so a request that is about
    # to 400 cannot destroy credentials on its way out.
    #
    # Skipped when the result is DISABLED. The check exists to stop a rejected
    # address becoming reachable, and enforcing it on a row being turned off
    # instead traps the operator: a source registered before this guard (or
    # before `mcp.source_url_strict` was turned on) would 400 on every update,
    # including the update that turns it OFF — the one action that reduces the
    # risk (Devin Review on #1204). Remediation is now coherent: disable, fix
    # the url, re-enable — and re-enabling validates, so nothing reaches a live
    # state unchecked.
    #
    # What `enabled=False` actually buys is the two RUNTIME forwards, which
    # re-fetch the row and refuse (`mcp/tools_generator.py`,
    # `mcp_passthrough.py`). It is NOT "never dialed": the admin probes do not
    # consult `enabled`, so they carry their own copy of this check rather than
    # leaning on the flag.
    #
    # Also skipped when this write does not touch what the check polices. The
    # guard resolves DNS, so running it on EVERY update makes an unrelated
    # edit — a rename, a `connect_hint` tweak — fail during a resolver blip;
    # on a strict instance that is a hard 400 on a field the admin never
    # touched. The module docstring rules that footgun out by design, and
    # re-running the check on an unchanged url quietly reintroduced it (Devin
    # on #1204).
    #
    # So the trigger is the same predicate the credential purge below uses —
    # `url_repointed`, "this write puts a (new) address in front of the
    # credentials": the url changed, or a stdio row went network and made a
    # stored url live for the first time. Plus off→on, which does not repoint
    # anything but does turn the forwards on. What is left over — an already
    # live row whose url this write does not touch — is the legacy-row case,
    # and re-validating it here would only ever fire on an edit that had
    # nothing to do with it; closing that gap is a sweep's job (see the reply
    # on the runtime-forwards thread), not this handler's.
    now_network = (merged.get("transport") or "") in ("http", "sse")
    was_network = (existing.get("transport") or "") in ("http", "sse")
    url_repointed = now_network and ((existing.get("url") or "") != (merged.get("url") or "") or not was_network)
    becoming_enabled = bool(merged.get("enabled")) and not bool(existing.get("enabled"))
    if now_network and (
        url_repointed or (merged.get("auth_secret_env") or None) != (existing.get("auth_secret_env") or None)
    ):
        _refuse_secret_env_outside_allowlist(merged.get("auth_secret_env"))
    if merged.get("enabled") and (url_repointed or becoming_enabled):
        url_warning = await _check_source_url_or_400(merged)
    else:
        url_warning = ""

    was_oauth = (existing.get("auth_method") or "").strip().lower() == "oauth"
    still_oauth = (merged.get("auth_method") or "").strip().lower() == "oauth"
    if still_oauth and not was_oauth:
        scheduled = sorted(
            t["exposed_name"] for t in tool_registry_repo().list_for_source(source_id) if t.get("mode") == "materialize"
        )
        if scheduled:
            raise HTTPException(
                status_code=409,
                detail=(
                    "materialize_needs_shared_credential: each person signs in to an OAuth source with their own "
                    "account, so a scheduled run has no token to call it with. Switch these tools to passthrough "
                    f"or delete them first: {', '.join(scheduled)}."
                ),
            )
    # Repointing `url` sends every stored credential for this source to a
    # host that did not issue it. That is true of ALL credential kinds, not
    # just OAuth: a `bearer` source's per-user token and a `shared` source's
    # vault secret are forwarded as `Authorization` headers by the same seam,
    # which reads the freshly-written url. Any change counts — a path-only
    # edit can still be a different protected resource (Devin Review on #1124
    # for the OAuth half; invariant sweep for the rest).
    #
    # It is only true where the url is LIVE, though. On a `stdio` row the
    # secret is injected into the subprocess environment under
    # `auth_secret_env` and `url` is never read at all — inert documentation.
    # Purging there is pure data loss: an admin filling in or correcting that
    # note would destroy the vault secret and every analyst's per-user secret
    # for a field the credential never travels to (Devin Review on #1124).
    #
    # The gate is the NEW transport, which also covers the case that is not a
    # url edit at all: flipping a stdio source to http/sse makes an already
    # stored url live for the first time, so a secret minted for a subprocess
    # starts being sent as an `Authorization` header to a host it was never
    # meant for. Same exposure, so the same purge.
    #
    # `url_repointed` is computed above, next to the url check, because that
    # check asks the same question this purge does — "does this write put a
    # (new) address in front of credentials?" — and two copies of that
    # predicate would be free to drift apart.
    # The purge runs BEFORE the row is repointed, deliberately. There is no
    # transaction spanning the sources row and the vault tables, so one of the
    # two orders has to lose on a mid-sequence failure — and they do not lose
    # equally. Purge-last leaves the source already pointing at the new host
    # with the old credentials still on file, i.e. exactly the state the purge
    # exists to prevent, and the very next forward ships them to that host.
    # Purge-first leaves credentials gone while the source still points at the
    # old host: nothing is disclosed, and the recovery is the one this endpoint
    # already documents — users re-connect. The failure modes an operator can
    # actually trigger (invalid oauth coupling, name collision) are ruled out
    # above so they cannot reach the purge (Devin Review on #1124).
    # What the audit records must be what actually RAN, not the predicate that
    # was expected to trigger it. Keying the flag off `url_repointed` alone
    # missed the second branch entirely: flipping `auth_method` off oauth
    # destroys every analyst's tokens and the client registration with
    # `url_repointed` False, so the row said nothing was purged while an
    # operator hunting "why did everyone lose access" saw an ordinary field
    # edit (Devin Review on #1124).
    purged: list[str] = []
    if url_repointed:
        # Per-user secrets go through the factory — a raw repo would write to
        # the always-DuckDB connection and orphan rows on a PG instance.
        shared_secrets_repo().delete(source_id)
        pu_secrets = per_user_secrets_repo()
        for uid in pu_secrets.list_for_source(source_id):
            pu_secrets.delete(source_id, uid)
        purged.append("vault_secrets")
    if (was_oauth and not still_oauth) or (was_oauth and still_oauth and url_repointed):
        # Flipping away from oauth strands the OAuth trio — the client
        # registration, every user's tokens, and in-flight flows are useless
        # under any other auth_method and must not linger as orphaned
        # credential material (Devin Review on #1124). Flipping BACK later
        # means re-registering + users re-connecting, same as a new source.
        from src.repositories import (
            mcp_oauth_flows_repo,
            mcp_source_oauth_clients_repo,
            mcp_user_oauth_tokens_repo,
        )

        mcp_user_oauth_tokens_repo().delete_for_source(source_id)
        mcp_oauth_flows_repo().delete_for_source(source_id)
        mcp_source_oauth_clients_repo().delete(source_id)
        purged.append("oauth_client_and_tokens")

    try:
        dropped_agent_credentials = await asyncio.to_thread(
            apply_mcp_source_update,
            merged,
            drop_credentials=url_repointed or was_oauth != still_oauth,
            expected_updated_at=existing.get("updated_at"),
        )
    except McpSourceGone as exc:
        raise HTTPException(status_code=404, detail="mcp_source_not_found") from exc
    except McpSourceChanged as exc:
        raise HTTPException(status_code=409, detail="mcp_source_changed") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (duckdb.ConstraintException, sa_exc.IntegrityError) as err:
        # The pre-check above rules this out for everything except a rename
        # racing a concurrent one, so it is the last narrow window where the
        # purge has already run. Both backends must land on the same 409 —
        # on Postgres the unique violation arrives as SQLAlchemy
        # IntegrityError, which fell through to a 500 and, now that the purge
        # runs first, would have reported an internal error for a request that
        # had already dropped the source's credentials (Devin Review on #1124).
        raise HTTPException(status_code=409, detail="name_exists") from err
    if dropped_agent_credentials:
        purged.append("agent_credentials")
    mcp_source_health.reset_for(source_id, previous=existing)
    fresh = repo.get(source_id)
    from src import mcp_source_instructions

    mcp_source_instructions.forget_if_repointed(source_id, existing, fresh)
    after = {k: (fresh or {}).get(k) for k in ("name", "display_name", "transport", "command", "url", "enabled")}
    _audit(
        conn,
        user["id"],
        "mcp_source.update",
        f"mcp_source:{source_id}",
        # credentials_purged is recorded because the purge is irreversible
        # and is a side effect of an ordinary field edit — without it the
        # audit trail shows a url change and no trace of what it destroyed
        # (review finding on #1124). purged_kinds names WHICH, since the two
        # branches fire independently and cost the operator different things.
        # url_warning: an accepted-but-notable url (a credentialed forward to an
        # internal address). Recorded rather than merely logged so "does this
        # instance talk to anything on the intranet" is answerable from the
        # audit trail instead of from a grep over server logs (#1154).
        {
            "after": after,
            "credentials_purged": bool(purged),
            "purged_kinds": purged,
            **({"url_warning": url_warning} if url_warning else {}),
        },
        params_before={"before": before},
    )
    fresh_tools = tool_registry_repo().list_for_source(source_id) if fresh else []
    return (
        _serialize_source(
            fresh,
            **_vault_flags(shared_secrets_repo(), source_id),
            tool_count=len(fresh_tools),
            enabled_tool_count=sum(1 for t in fresh_tools if t.get("enabled", True)),
            health=mcp_source_health.health_fields([source_id])[source_id],
        )
        if fresh
        else {"id": source_id}
    )


@router.delete("/mcp-sources/{source_id}", status_code=204, dependencies=[Depends(_mutable_source)])
async def delete_mcp_source(
    source_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Hard delete — cascades to ``tool_registry`` + ``tool_grants`` for this
    source via :py:meth:`ToolRegistryRepository.delete_for_source` (which
    deletes grants per tool before the registry row)."""
    src_repo = mcp_sources_repo()
    existing = src_repo.get(source_id)
    if not existing:
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    tool_repo = tool_registry_repo()
    tool_count = len(tool_repo.list_for_source(source_id))
    tool_repo.delete_for_source(source_id)
    src_repo.delete(source_id)
    resource_grants_repo().delete_by_resource(ResourceType.MCP_SOURCE.value, source_id)
    # Clean up vault secrets so a deleted source leaves no orphaned encrypted
    # blobs — the shared secret plus any per-user rows. (Devin Review on #530.)
    shared_secrets_repo().delete(source_id)
    # Per-user secrets were migrated to Postgres (#530), so they must be dropped
    # through the factory — a raw PerUserSecretsRepository(conn) deletes from the
    # always-DuckDB connection and leaves orphaned rows on a PG instance.
    pu_secrets = per_user_secrets_repo()
    for uid in pu_secrets.list_for_source(source_id):
        pu_secrets.delete(source_id, uid)
    # OAuth trio: every user's tokens, in-flight PKCE flows, and Agnes's own
    # client registration for this source — a deleted source must leave no
    # orphaned credential material (Devin Review on #1124).
    from src.repositories import (
        mcp_oauth_flows_repo,
        mcp_source_oauth_clients_repo,
        mcp_user_oauth_tokens_repo,
    )

    mcp_user_oauth_tokens_repo().delete_for_source(source_id)
    mcp_oauth_flows_repo().delete_for_source(source_id)
    mcp_source_oauth_clients_repo().delete(source_id)
    await asyncio.to_thread(drop_mcp_source_credentials, source_id)
    _audit(
        conn,
        user["id"],
        "mcp_source.delete",
        f"mcp_source:{source_id}",
        {"name": existing.get("name"), "tool_count": tool_count},
    )


# ---------------------------------------------------------------------------
# Source secret (server-wide vault) — RFC #461 §4
# ---------------------------------------------------------------------------


class SecretBody(BaseModel):
    value: str


@router.put("/mcp-sources/{source_id}/secret", status_code=204, dependencies=[Depends(_mutable_source)])
async def set_mcp_source_secret(
    source_id: str,
    body: SecretBody,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Store (or rotate) the server-wide vault secret for ``source_id``.

    The plaintext lives only in the request body — Fernet-encrypted at
    rest in ``mcp_secrets``. ``connectors/mcp/client._lookup_secret_for_source``
    pulls it on every call, falling back to the legacy
    ``auth_secret_env`` lookup if the vault has no row, so an operator
    can roll out the vault without a flag-day rewrite of source rows.
    """
    src_repo = mcp_sources_repo()
    if not src_repo.get(source_id):
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    if not body.value:
        raise HTTPException(status_code=400, detail="secret value required")
    try:
        shared_secrets_repo().upsert(source_id, body.value)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    mcp_source_health.reset_for(source_id)
    _audit(
        conn,
        user["id"],
        "mcp_source.secret.set",
        f"mcp_source:{source_id}",
        {},
    )


@router.delete("/mcp-sources/{source_id}/secret", status_code=204, dependencies=[Depends(_mutable_source)])
async def delete_mcp_source_secret(
    source_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Drop the vault row for ``source_id``. Source then falls back to
    its ``auth_secret_env`` env-var, or to anonymous if neither is set."""
    src_repo = mcp_sources_repo()
    if not src_repo.get(source_id):
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    shared_secrets_repo().delete(source_id)
    mcp_source_health.reset_for(source_id)
    _audit(
        conn,
        user["id"],
        "mcp_source.secret.delete",
        f"mcp_source:{source_id}",
        {},
    )


# ---------------------------------------------------------------------------
# Outbound OAuth client registration (2026-07-30 spec §2)
# ---------------------------------------------------------------------------


def _url_origin(url: str) -> str:
    """``scheme://netloc`` of ``url`` — used as the default ``issuer`` for a
    manually-configured OAuth client when the admin omits it."""
    from urllib.parse import urlparse

    parts = urlparse(url)
    return f"{parts.scheme}://{parts.netloc}"


def _is_oauth_source(src: dict[str, Any]) -> bool:
    return (src.get("auth_method") or "").lower() == "oauth"


def _require_oauth_source(src: dict[str, Any]) -> None:
    if not _is_oauth_source(src):
        raise HTTPException(
            status_code=400,
            detail="source is not configured with auth_method='oauth'",
        )


def _refuse_materialize_on_oauth_source(src: dict[str, Any], mode: str | None) -> None:
    if mode == "materialize" and _is_oauth_source(src):
        raise HTTPException(
            status_code=400,
            detail=(
                "materialize_needs_shared_credential: each person signs in to this source with their own "
                "account, so a scheduled run has no token to call it with. Register the tool as passthrough."
            ),
        )


def _oauth_redirect_uri_if_configured() -> str | None:
    from app.instance_config import get_public_url

    base = get_public_url()
    return f"{base}/api/mcp/oauth-client/callback" if base else None


def _oauth_redirect_uri() -> str:
    """``{server_url}/api/mcp/oauth-client/callback`` — the outbound
    client's callback path, deliberately distinct from the inbound issuer's
    ``/api/mcp/oauth/*`` (spec §3 routing note)."""
    from app.instance_config import get_public_url

    base = get_public_url()
    if not base:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "public_url_not_configured",
                "message": "no public URL is configured for this server — required to build the OAuth "
                "redirect_uri. Set one at /admin/server-config (Instance settings, server.public_url), "
                "then retry.",
            },
        )
    return f"{base}/api/mcp/oauth-client/callback"


@router.post(
    "/mcp-sources/{source_id}/oauth/register",
    response_model=MCPOAuthClient,
    dependencies=[Depends(_mutable_source)],
)
async def register_oauth_client(
    source_id: str,
    payload: OAuthRegisterRequest | None = None,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """RFC 9728 + RFC 8414 discovery, PKCE-S256 fail-closed check, RFC 7591
    dynamic client registration against the source's own authorization
    server. Idempotent — a second call replaces the row, best-effort
    revoking the OLD registration first (spec §2 step 5).
    """
    import httpx

    from connectors.mcp.client import exc_summary as _exc_summary
    from connectors.mcp.google_oauth import AgentClientRequired, published_scopes, require_agent_client
    from connectors.mcp.oauth_client import (
        ManualClientRequired,
        OAuthDiscoveryError,
        best_effort_revoke_registration,
        build_oauth_http_client,
        discover_as_metadata,
        discover_protected_resource_metadata,
        register_dynamic_client,
        require_https_endpoints,
        require_pkce_s256,
        resolve_issuer,
    )
    from src.net.ssrf_safe_client import SSRFRejected
    from src.repositories import mcp_source_oauth_clients_repo

    src_repo = mcp_sources_repo()
    src = src_repo.get(source_id)
    if not src:
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    _require_oauth_source(src)
    if not src.get("url"):
        raise HTTPException(status_code=400, detail="source has no 'url' to discover OAuth metadata from")

    redirect_uri = _oauth_redirect_uri()
    scopes = payload.scopes if payload else None
    clients_repo = mcp_source_oauth_clients_repo()
    existing = clients_repo.get(source_id)

    # This is the fifth path that dials the source's own url, and it
    # deliberately does NOT take `_check_source_url_or_400`. It does not need
    # it: `build_oauth_http_client()` is https-only and SSRF-safe, which is a
    # strictly tighter guard than the source-url policy — adding the policy on
    # top could only ever loosen nothing and refuse more.
    #
    # The two do disagree, in the opposite direction from #1154: the SSRF-safe
    # client refuses an intranet address that the source-url policy allows on
    # purpose (see src/net/mcp_source_url.py on why an internal MCP server is
    # an ordinary deployment). So an OAuth source on an internal address
    # cannot complete RFC 9728 discovery, whatever `mcp.source_url_strict`
    # says. That is intended: discovery negotiates with an authorization
    # server, and relaxing the client to reach one on the intranet would give
    # up the guard that makes every OAuth hop safe (Devin on #1204).
    as_metadata: dict[str, Any] | None = None
    resource_meta: dict[str, Any] | None = None
    try:
        async with build_oauth_http_client() as http_client:
            resource_meta = await discover_protected_resource_metadata(src["url"], client=http_client)
            issuer = resolve_issuer(resource_meta)
            as_metadata = await discover_as_metadata(issuer, client=http_client)
            require_https_endpoints(as_metadata)
            require_pkce_s256(as_metadata)

            # Register the NEW client first, revoke the OLD one only after
            # success — revoke-then-register left a failure window where the
            # stored row pointed at a cancelled registration and every user
            # silently lost access (Devin Review on #1124). A failed revoke
            # merely leaves a dangling upstream registration (harmless).
            require_agent_client(src["url"], as_metadata)
            registered = await register_dynamic_client(
                as_metadata,
                redirect_uri=redirect_uri,
                scopes=scopes,
                client=http_client,
            )

            # Only when the AS actually minted a DIFFERENT identity. RFC 7591
            # does not require a fresh client_id per registration — an AS that
            # dedupes on client_name/redirect_uris hands back the SAME one, and
            # revoking it would delete the registration just re-issued, leaving
            # the stored row pointing at nothing and every token call failing
            # with invalid_client (Devin Review on #1124). Same guard the user-
            # token purge below already carries.
            if existing and existing["client_id"] != registered.client_id:
                await best_effort_revoke_registration(
                    registration_endpoint=as_metadata.get("registration_endpoint"),
                    client_id=existing["client_id"],
                    registration_access_token=existing.get("registration_access_token"),
                    client=http_client,
                )
    except OAuthDiscoveryError as exc:
        detail: dict[str, Any] = {
            "error": "oauth_discovery_failed",
            "message": f"oauth_discovery_failed: {_exc_summary(exc)}",
            "redirect_uri": redirect_uri,
            "manual_client": isinstance(exc, ManualClientRequired),
            "agent_client": isinstance(exc, AgentClientRequired),
        }
        if as_metadata:
            for key in ("authorization_endpoint", "token_endpoint", "issuer"):
                value = as_metadata.get(key)
                if value:
                    detail[key] = value
        suggested_scopes = published_scopes(resource_meta) if resource_meta else None
        if suggested_scopes:
            detail["scopes"] = suggested_scopes
        raise HTTPException(status_code=502, detail=detail) from exc
    except SSRFRejected as exc:
        # The discovery target (or an endpoint it advertised) resolved to a
        # blocked address — an admin-actionable configuration problem, not an
        # internal error (Devin Review on #1124).
        raise HTTPException(status_code=400, detail=f"oauth_endpoint_rejected: {_exc_summary(exc)}") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"oauth_discovery_failed: {_exc_summary(exc)}") from exc

    # Same "keep what's on file" rule the manual PUT carries, for the same
    # reason: a write of this row must not drop a field just because the
    # inbound side had nothing to say about it. RFC 7591 does not require an
    # AS to re-issue anything on a deduped registration, so an AS that hands
    # back the SAME client_id may answer with no client_secret and no
    # registration access token — passing those through wipes both. Losing the
    # RAT silently disables upstream deregistration (best_effort_revoke_
    # registration no-ops without one); losing the secret is worse, demoting a
    # confidential registration to a public one so _post_token_request stops
    # sending Basic auth and every token call fails. A DIFFERENT client_id is
    # a new registration and replaces both wholesale (Devin Review on #1124
    # for the RAT; the secret has the same exposure).
    # Same predicate as the manual PUT and as the token purge below: discovery
    # can hand back new endpoints for an unchanged client_id, and a secret
    # minted by the old authorization server must not be paired with the new
    # one (Devin Review on #1124).
    same_client = bool(existing) and not _oauth_identity_changed(
        existing,
        issuer=registered.issuer,
        authorization_endpoint=registered.authorization_endpoint,
        token_endpoint=registered.token_endpoint,
        client_id=registered.client_id,
    )
    keep_secret = registered.client_secret
    if keep_secret is None and same_client:
        keep_secret = existing.get("client_secret")
        if keep_secret is None and existing.get("client_secret_present"):
            # Stored ciphertext we can no longer open (vault key rotated).
            # Unlike the manual PUT, refusing here is not an option — the DCR
            # call upstream has already happened, so a 409 would strand it.
            # Say so instead of demoting the registration in silence.
            logger.warning(
                "mcp oauth re-register: source %s keeps client_id %s but its stored client secret is "
                "undecryptable and the AS returned none — the registration is being written as a public "
                "client. Re-enter the secret via PUT .../oauth/client if it is a confidential one.",
                source_id,
                registered.client_id,
            )
    keep_rat = registered.registration_access_token
    if keep_rat is None and same_client:
        keep_rat = existing.get("registration_access_token")
        if keep_rat is None and existing.get("registration_access_token_present"):
            # Present but unreadable under the current vault key. `get()` cannot
            # distinguish that from "no token", so writing the decrypted None
            # back would destroy still-valid ciphertext and silently disable
            # upstream deregistration forever — best_effort_revoke_registration
            # returns early without a token. Preserve the column instead
            # (Devin Review on #1124).
            keep_rat = KEEP_STORED
    # The one operator-triggerable failure of the write below is a missing
    # vault key. Check it here so a request that is going to 409 cannot first
    # destroy everyone's tokens (the write itself still raises, for the race).
    # Two things the check must NOT do, both of which would refuse a request
    # that works: fire in local-dev mode, where encrypt_secret falls back to
    # the ephemeral key on purpose, and fire for a public PKCE client, which
    # stores no secret material and so never reaches encrypt_secret at all
    # (Devin Review on #1124).
    if (keep_secret or keep_rat) and not can_store_secrets():
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        )
    # Ordering, deliberately: the purge runs BEFORE the client row is written.
    # There is no transaction spanning mcp_source_oauth_clients and
    # mcp_user_oauth_tokens, so a failure between them has to land somewhere,
    # and purge-last lands it in the dangerous place — the client row already
    # addressing the NEW authorization server while the OLD server's refresh
    # tokens are still on file. connectors/mcp/client.py's refresh path reads
    # token_endpoint / client_id / client_secret straight off that fresh row,
    # so the next forward POSTs the old server's refresh token, and the client
    # secret via Basic auth, to the new host. Purge-first leaves the row
    # untouched instead: users re-connect, nothing is disclosed. Same rule and
    # same reasoning as the source `url` repoint in update_mcp_source
    # (Devin Review on #1124).
    # A stored token is only usable against the exact (issuer, endpoints,
    # client_id) it was minted for, so ANY change to that tuple strands it —
    # discovery can hand back new endpoints for the same client_id just as
    # easily as a new client_id. They keep working until they expire, then
    # refresh against whatever is now on the row: a spec-compliant AS answers
    # invalid_grant (clean reconnect prompt) but others answer invalid_client,
    # which is not classified as invalid_grant — the user would be stuck on an
    # opaque upstream 401 indefinitely. Drop them so the next call asks for a
    # reconnect straight away (Devin Review on #1124). Same predicate as the
    # manual PUT below; keep the two in step.
    if existing and _oauth_identity_changed(
        existing,
        issuer=registered.issuer,
        authorization_endpoint=registered.authorization_endpoint,
        token_endpoint=registered.token_endpoint,
        client_id=registered.client_id,
    ):
        from src.repositories import mcp_oauth_flows_repo, mcp_user_oauth_tokens_repo

        mcp_user_oauth_tokens_repo().delete_for_source(source_id)
        mcp_oauth_flows_repo().delete_for_source(source_id)
    try:
        clients_repo.upsert(
            source_id,
            issuer=registered.issuer,
            client_id=registered.client_id,
            authorization_endpoint=registered.authorization_endpoint,
            token_endpoint=registered.token_endpoint,
            client_secret=keep_secret,
            registration_access_token=keep_rat,
            scopes=registered.scopes,
        )
    except VaultKeyNotConfiguredError as exc:
        # The DCR registration already happened upstream; the next successful
        # register re-registers and best-effort revokes it. Same actionable
        # 409 the other credential endpoints give (Devin Review on #1124).
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    mcp_source_health.reset_for(source_id)
    _audit(
        conn,
        user["id"],
        "mcp_oauth.client_register",
        f"mcp_source:{source_id}",
        {
            "method": "dcr",
            "issuer": registered.issuer,
            "client_id": registered.client_id,
            "re_registered": bool(existing),
        },
    )
    fresh = clients_repo.get(source_id)
    return _serialize_oauth_client(fresh) if fresh else {"source_id": source_id}


@router.put(
    "/mcp-sources/{source_id}/oauth/client",
    response_model=MCPOAuthClient,
    dependencies=[Depends(_mutable_source)],
)
async def set_oauth_client_config(
    source_id: str,
    payload: OAuthClientConfigRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Manual OAuth client configuration — the escape hatch for an
    authorization server without dynamic client registration (spec §2).

    Same https + SSRF-safe validation as the discovered path, even though
    no outbound call happens here: these endpoint URLs get dialed for real
    at token exchange/refresh time, so a bad (internal/metadata) URL must
    be rejected at configuration time, not silently accepted and only
    caught when a real caller triggers a forward.
    """
    from src.net.ssrf_safe_client import resolve_safe
    from src.repositories import mcp_source_oauth_clients_repo

    src_repo = mcp_sources_repo()
    src = src_repo.get(source_id)
    if not src:
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    _require_oauth_source(src)

    for field, url in (
        ("authorization_endpoint", payload.authorization_endpoint),
        ("token_endpoint", payload.token_endpoint),
    ):
        # resolve_safe() does a BLOCKING socket.getaddrinfo(); this is an
        # `async def` handler, so calling it inline stalls the whole process's
        # event loop for the resolver timeout, twice per save. Same hazard —
        # and same remedy — as SSRFGuardAsyncTransport (Devin Review on #1124).
        ok, reason, _ip = await asyncio.to_thread(resolve_safe, url, https_only=True)
        if not ok:
            raise HTTPException(status_code=400, detail=f"{field} failed SSRF/https validation: {reason}")

    issuer = payload.issuer or _url_origin(payload.authorization_endpoint)

    clients_repo = mcp_source_oauth_clients_repo()
    # A PUT that leaves the registration's IDENTITY alone is a tweak (scopes,
    # a re-typed secret) — keep the stored secret and registration access
    # token, since a form re-save has nothing to resubmit for a write-only
    # field. Anything that moves the identity replaces the registration, and
    # the old credentials belong to the old one.
    #
    # "Identity" is the same four fields the token purge below uses, NOT
    # client_id alone. Keying retention on client_id let the two disagree for
    # the request where it matters most: repointing issuer/token_endpoint at a
    # DIFFERENT authorization server while re-typing the same client name
    # purged the user tokens (identity changed) yet kept the previous
    # provider's client secret — which _post_token_request then sends as HTTP
    # Basic to the new token_endpoint, and best_effort_revoke_registration
    # bearer-sends the retained registration token to the new provider too
    # (Devin Review on #1124).
    existing = clients_repo.get(source_id)
    same_client = bool(existing) and not _oauth_identity_changed(
        existing,
        issuer=issuer,
        authorization_endpoint=payload.authorization_endpoint,
        token_endpoint=payload.token_endpoint,
        client_id=payload.client_id,
    )
    keep_rat = existing.get("registration_access_token") if same_client else None
    if keep_rat is None and same_client and existing.get("registration_access_token_present"):
        # See register_oauth_client: a decrypted None cannot round-trip a
        # column the current vault key can no longer open, and overwriting it
        # loses the only means of deregistering upstream.
        keep_rat = KEEP_STORED
    # The secret is write-only over the API (GET never echoes it), so a form
    # re-saving scopes has nothing to resubmit and arrives with
    # client_secret=None. Treat that as "leave it alone" for an UNCHANGED
    # identity — passing it through wipes client_secret_enc and breaks every
    # user's refresh (Devin Review on #1124). An explicit "" still clears it
    # for a public PKCE-only client, and a changed identity replaces the
    # registration and its secret wholesale.
    client_secret = payload.client_secret
    if client_secret is None and same_client:
        client_secret = existing.get("client_secret")
        if client_secret is None and existing.get("client_secret_present"):
            # The column holds ciphertext we can no longer open (vault key
            # rotated). Carrying the decrypted None forward would write NULL
            # and silently demote a confidential registration to a public
            # PKCE-only one — _post_token_request would stop sending Basic
            # auth. Refusing is the honest move: the admin either re-enters
            # the secret or clears it deliberately (Devin Review on #1124).
            raise HTTPException(
                status_code=409,
                detail=(
                    "client_secret_undecryptable: a client secret is stored for this source but "
                    "cannot be decrypted with the current vault key. Re-send it explicitly to "
                    'replace it, or send "" to clear it and convert this to a public client.'
                ),
            )
    # See the same check in register_oauth_client: match the predicate
    # encrypt_secret actually guards on (a key, OR local dev), and skip it
    # entirely when there is no secret material to encrypt.
    if (client_secret or keep_rat) and not can_store_secrets():
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        )
    # Ordering, deliberately: the purge runs BEFORE the client row is written.
    # There is no transaction spanning mcp_source_oauth_clients and
    # mcp_user_oauth_tokens, so a failure between them has to land somewhere,
    # and purge-last lands it in the dangerous place — the client row already
    # addressing the NEW authorization server while the OLD server's refresh
    # tokens are still on file. connectors/mcp/client.py's refresh path reads
    # token_endpoint / client_id / client_secret straight off that fresh row,
    # so the next forward POSTs the old server's refresh token, and the client
    # secret via Basic auth, to the new host. Purge-first leaves the row
    # untouched instead: users re-connect, nothing is disclosed. Same rule and
    # same reasoning as the source `url` repoint in update_mcp_source
    # (Devin Review on #1124). ANY change to the (issuer, endpoints, client_id)
    # tuple strands the tokens, not just a client_id swap — repointing
    # token_endpoint while keeping client_id is the dangerous case.
    if existing and _oauth_identity_changed(
        existing,
        issuer=issuer,
        authorization_endpoint=payload.authorization_endpoint,
        token_endpoint=payload.token_endpoint,
        client_id=payload.client_id,
    ):
        from src.repositories import mcp_oauth_flows_repo, mcp_user_oauth_tokens_repo

        mcp_user_oauth_tokens_repo().delete_for_source(source_id)
        mcp_oauth_flows_repo().delete_for_source(source_id)
    try:
        clients_repo.upsert(
            source_id,
            issuer=issuer,
            client_id=payload.client_id,
            authorization_endpoint=payload.authorization_endpoint,
            token_endpoint=payload.token_endpoint,
            client_secret=client_secret,
            registration_access_token=keep_rat,
            scopes=payload.scopes,
        )
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    mcp_source_health.reset_for(source_id)
    _audit(
        conn,
        user["id"],
        "mcp_oauth.client_register",
        f"mcp_source:{source_id}",
        {"method": "manual", "issuer": issuer, "client_id": payload.client_id},
    )
    fresh = clients_repo.get(source_id)
    return _serialize_oauth_client(fresh) if fresh else {"source_id": source_id}


# ---------------------------------------------------------------------------
# Source actions — introspect / classify / test / materialize
# ---------------------------------------------------------------------------


class PreviewIntrospectRequest(BaseModel):
    """A connection the admin has typed but not yet registered."""

    transport: str
    url: str | None = None
    command: str | None = None
    args: list[str] | None = None
    env: dict[str, str] | None = None
    auth_method: str | None = None
    auth_secret_env: str | None = None
    secret_value: str | None = Field(default=None, repr=False)

    @field_validator("transport")
    @classmethod
    def _check_transport(cls, v: str) -> str:
        return _validate_transport(v)

    @field_validator("auth_method")
    @classmethod
    def _check_auth_method(cls, v: str | None) -> str | None:
        return _validate_auth_method(v) if v is not None else None


@router.post("/mcp-sources/preview-introspect", response_model=MCPSourceIntrospection)
async def preview_introspect_mcp_source(
    payload: PreviewIntrospectRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Dial a connection the admin has typed and list its tools. Writes nothing.

    The builder needs to show what a server exposes BEFORE the admin presses
    Save — you cannot sensibly choose which tools to grant, or name the source,
    without seeing them. The alternative was registering a disabled row first
    and introspecting that, which puts a source in the list that the admin
    never agreed to create.

    Same shape as ``POST /entities/preview``: the values that would be saved
    go in, a verdict comes back, and the temp state is gone before the response
    is. It builds a row-shaped dict and runs the SAME guard and the SAME
    introspection the registered path does — a probe dials with a credential
    attached, so it takes the configuration-time url check whether or not a row
    exists yet.

    The optional ``secret_value`` is the credential the admin typed and has not
    saved yet (Save is what stores it, and Save requires this check to pass).
    It rides in the JSON body, is attached to the one dial and then dropped —
    never persisted, logged, audited or echoed. Without it the credential
    resolves from the env var ``auth_secret_env`` names; a stored vault secret
    is never borrowed.

    Audited like its registered sibling above, and for the same reason rather
    than for symmetry: writing nothing is what would make this endpoint the
    exception. It dials a network endpoint with a credential attached, or — on
    ``stdio`` — launches a subprocess with a command the caller supplied. That
    is the same authority the registered path has, held by the same principal,
    but the registered path always leaves a row behind and this one leaves
    nothing, so the audit entry is the only trace that it happened.
    """
    from connectors.mcp import extractor as mcp_extractor
    from connectors.mcp.client import exc_summary as _exc_summary

    await run_in_threadpool(
        partial(
            require_new_source_authority,
            user,
            conn,
            transport=payload.transport,
            auth_secret_env=payload.auth_secret_env,
        )
    )
    row = {
        "id": "",
        "name": "(preview)",
        "transport": payload.transport,
        "url": payload.url or "",
        "command": payload.command or "",
        "args": payload.args or [],
        "env": payload.env or {},
        "auth_method": payload.auth_method or "",
        "auth_secret_env": payload.auth_secret_env or "",
        "scope": "shared",
        "enabled": True,
    }
    if payload.secret_value:
        row["_preview_secret"] = payload.secret_value
    await _check_source_url_or_400(row)
    # Audited BEFORE the dial, unlike the registered sibling, which records the
    # tool count it got back. A probe that hangs or crashes the upstream is
    # exactly the one worth having a trace of, and an entry written only on
    # success would not have it.
    _audit(
        conn,
        user["id"],
        "mcp_source.preview_introspect",
        "mcp_source:(preview)",
        {
            "transport": row["transport"],
            # The url/command, never the env dict: `env` carries non-secret
            # per-source values by contract, but it is caller-supplied and a
            # mistyped secret in it must not be copied into the audit trail.
            "target": row["url"] or row["command"],
        },
    )
    try:
        tools = await mcp_extractor.introspect_source_async(row, caller_user_id=user["id"])
    except Exception as exc:
        summary = redact_secret(_exc_summary(exc), payload.secret_value)
        logger.warning("preview introspect failed: %s", summary)
        raise HTTPException(status_code=502, detail=f"introspect_failed: {summary}") from exc
    return {"tools": tools}


@router.post(
    "/mcp-sources/{source_id}/introspect",
    response_model=MCPSourceIntrospection,
    dependencies=[Depends(_mutable_source)],
)
async def introspect_mcp_source(
    source_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Live-connect to the source and list its tools verbatim."""
    from connectors.mcp import extractor as mcp_extractor
    from connectors.mcp.client import exc_summary as _exc_summary

    src_repo = mcp_sources_repo()
    src = src_repo.get(source_id)
    if not src:
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    # A probe DIALS the source, with a credential attached, exactly as a
    # forward does — so it takes the same configuration-time check. Without
    # this the admin probes were the one path that could reach a url the
    # guard refuses: the two runtime forwards re-fetch the row and stop on
    # `enabled`, but these do not, so "a disabled source is never dialed"
    # held for the forwards and not for here (Devin Review on #1204).
    await _check_source_url_or_400(src)
    caller_user_id = _probe_caller_or_refuse(src, user)
    try:
        # introspect_source_async — async-safe; the sync variant calls
        # asyncio.run() which blows up inside FastAPI's running loop.
        tools = await mcp_extractor.introspect_source_async(src, caller_user_id=caller_user_id)
    except Exception as exc:
        logger.exception("introspect failed for source %s", source_id)
        raise HTTPException(status_code=502, detail=f"introspect_failed: {_exc_summary(exc)}") from exc
    _audit(
        conn,
        user["id"],
        "mcp_source.introspect",
        f"mcp_source:{source_id}",
        {"tool_count": len(tools)},
    )
    return {"tools": tools}


@router.post(
    "/mcp-sources/{source_id}/classify", response_model=MCPClassifyResponse, dependencies=[Depends(_mutable_source)]
)
async def classify_mcp_source(
    source_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Introspect + run heuristic classifier; return per-tool proposals."""
    from connectors.mcp.client import exc_summary as _exc_summary

    src_repo = mcp_sources_repo()
    src = src_repo.get(source_id)
    if not src:
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    # A probe DIALS the source, with a credential attached, exactly as a
    # forward does — so it takes the same configuration-time check. Without
    # this the admin probes were the one path that could reach a url the
    # guard refuses: the two runtime forwards re-fetch the row and stop on
    # `enabled`, but these do not, so "a disabled source is never dialed"
    # held for the forwards and not for here (Devin Review on #1204).
    await _check_source_url_or_400(src)
    caller_user_id = _probe_caller_or_refuse(src, user)
    try:
        from connectors.mcp.client import list_tools_async as _list_tools_async

        tool_infos = await _list_tools_async(src, caller_user_id=caller_user_id)
    except Exception as exc:
        logger.exception("classify (list_tools) failed for source %s", source_id)
        raise HTTPException(status_code=502, detail=f"introspect_failed: {_exc_summary(exc)}") from exc
    proposals = mcp_classifier.classify_all(tool_infos, live_only=_is_oauth_source(src))
    # The upstream's own `readOnlyHint`, per tool (None = it said nothing):
    # a registering client maps it onto `tool_registry.mutating` exactly as
    # the web builder does (`mutating = read_only is not True`). Without it
    # `agnes admin mcp source register-suggested` registered every tool —
    # writes included — as non-mutating.
    read_only_by_name = {t.name: getattr(t, "read_only", None) for t in tool_infos}
    _audit(
        conn,
        user["id"],
        "mcp_source.classify",
        f"mcp_source:{source_id}",
        {"tool_count": len(proposals)},
    )
    return {
        "proposals": [
            {
                "name": p.name,
                "suggested_mode": p.suggested_mode,
                "reason": p.reason,
                "description": p.description,
                "input_schema": p.input_schema,
                "read_only": read_only_by_name.get(p.name),
            }
            for p in proposals
        ]
    }


class MCPSourceTestResult(BaseModel):
    """``POST /mcp-sources/{id}/test`` — ``checked`` is false when the test was
    blocked before any connection was attempted (``blocked_reason`` says why)."""

    ok: bool
    tool_count: int = 0
    error: str | None = None
    checked: bool = False
    blocked_reason: str | None = None
    last_check: MCPSourceLastCheck = Field(default_factory=MCPSourceLastCheck)


def _test_blocked_reason(src: dict[str, Any], user: dict) -> str | None:
    if not src.get("enabled", True):
        return "disabled"
    from connectors.mcp.client import PerUserCredentialUnavailable

    try:
        caller_user_id = _probe_caller_user_id(src, user)
    except PerUserCredentialUnavailable:
        return "credential_unreadable"
    if (src.get("auth_method") or "").lower() == "oauth" and caller_user_id is None:
        return "missing_credential"
    return None


@router.post(
    "/mcp-sources/{source_id}/test",
    response_model=MCPSourceTestResult,
    dependencies=[Depends(_mutable_source)],
)
async def test_mcp_source(
    source_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Connectivity probe. Returns ``{ok, tool_count, error, checked,
    blocked_reason, last_check}``; HTTP 200 even on connect failure so the UI
    can render the diagnostic. A test blocked before dialing (``url_policy``,
    ``disabled``, ``missing_credential``, ``credential_unreadable``) records no
    observation."""
    from connectors.mcp import extractor as mcp_extractor
    from connectors.mcp.client import exc_summary as _exc_summary

    src_repo = mcp_sources_repo()
    src = src_repo.get(source_id)
    if not src:
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    verdict = await _source_url_verdict(src)
    blocked = _test_blocked_reason(src, user)
    if verdict is not None and not verdict.ok:
        result = {
            "ok": False,
            "tool_count": 0,
            "error": f"url failed validation: {verdict.reason}",
            "checked": False,
            "blocked_reason": "url_policy",
        }
    elif blocked is not None:
        result = {
            "ok": False,
            "tool_count": 0,
            "error": f"not checked: {blocked}",
            "checked": False,
            "blocked_reason": blocked,
        }
    else:
        try:
            tools = await mcp_extractor.introspect_source_async(src, caller_user_id=_probe_caller_user_id(src, user))
            result = {"ok": True, "tool_count": len(tools), "error": None}
        except Exception as exc:  # noqa: BLE001
            summary = _exc_summary(exc)
            logger.warning("test connection failed for source %s: %s", source_id, summary)
            result = {"ok": False, "tool_count": 0, "error": summary}
        result.update({"checked": True, "blocked_reason": None})
        await asyncio.to_thread(mcp_source_health.wait_for_pending)
        from src import mcp_source_instructions

        await asyncio.to_thread(mcp_source_instructions.wait_for_pending)
    result["last_check"] = mcp_source_health.health_fields([source_id])[source_id]["last_check"]
    _audit(
        conn,
        user["id"],
        "mcp_source.test",
        f"mcp_source:{source_id}",
        {"ok": result["ok"], "tool_count": result["tool_count"], "checked": result["checked"]},
    )
    return result


@router.post(
    "/mcp-sources/{source_id}/materialize", response_model=MCPMaterializeResult, dependencies=[Depends(_mutable_source)]
)
async def materialize_mcp_source(
    source_id: str,
    payload: MaterializeRequest | None = None,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Run the extractor for this source (optionally restricted to one tool).

    Returns the extractor's summary dict (source_name, extract_duckdb path,
    tables, errors). Use the SyncOrchestrator's next rebuild to attach.
    """
    from connectors.mcp import extractor as mcp_extractor

    src_repo = mcp_sources_repo()
    src = src_repo.get(source_id)
    if not src:
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    # The FOURTH connector helper, and it dials with the source's real
    # credential exactly as the other three do. The module header above names
    # the group — "introspect/classify/test/materialize" — and the first three
    # took this guard while this one did not, which is the whole failure mode:
    # the reasoning was written against a remembered list rather than the code
    # (/agnes-review rbac reviewer on #1204).
    #
    # `extract_source_async` refuses a DISABLED source on its own, so the
    # disabled-row exemption in `update_mcp_source` is covered. What was not is
    # an ENABLED legacy row carrying a url this policy refuses — registered
    # before the guard existed, unreachable through introspect/classify/test,
    # and still fully dialable here on every run.
    await _check_source_url_or_400(src)
    only_tool_id = payload.tool_id if payload else None
    # Refuse a bad lister designation BEFORE dialling: invoking the tool is
    # the harm, so a check that ran at projection time would be too late.
    if payload is not None and payload.lister and only_tool_id:
        refusal = _lister_refusal(tool_registry_repo().get(only_tool_id))
        if refusal:
            why, hint = refusal
            raise HTTPException(
                status_code=400,
                detail={"error": "not_a_lister_tool", "message": why, "hint": hint},
            )
    try:
        # extract_source_async — async-safe; the sync variant wraps
        # ``_materialize_one_tool`` with asyncio.run() which blows up
        # inside FastAPI's running event loop (same root cause as the
        # introspect/classify/test handlers above).
        result = await mcp_extractor.extract_source_async(
            system_conn=conn,
            source_id=source_id,
            only_tool_id=only_tool_id,
        )
    except ValueError as exc:
        # source disabled / not found / no list-of-dicts in response, etc.
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("materialize failed for source %s", source_id)
        raise HTTPException(status_code=500, detail=f"materialize_failed: {exc}") from exc
    # Linked data apps: project the lister's FRESHLY materialized table into
    # the data_apps registry as grantable `linked` rows. Two gates, both from
    # `result["tables"]` (what this run actually wrote) rather than mere table
    # presence in the persistent extract file — an `only_tool_id` run for an
    # unrelated tool would otherwise re-project an arbitrarily stale lister
    # table and re-activate rows a previous reconcile had hidden:
    #  * targeted run (`only_tool_id` — the wizard's path): the admin has
    #    explicitly designated THAT tool as the data-app lister, so project
    #    from the table it wrote under its own exposed_name (the extractor
    #    names tables by exposed_name, which is almost never the literal
    #    `keboola_data_apps` — Devin Review on #1116);
    #  * full-source run: no tool is designated, so keep the conservative
    #    documented contract — only a table literally named
    #    `keboola_data_apps` projects.
    # Best-effort — a projection failure must not fail the materialize call.
    try:
        from src.data_apps.keboola_adapter import MATERIALIZED_TABLE
        from src.data_apps.linked_projection import project_from_extract

        freshly_written = {t.get("table") for t in result.get("tables") or []}
        lister_table = None
        projection_map = None
        if only_tool_id and payload is not None and payload.lister:
            # Explicit designation only (the wizard's path) — see the
            # MaterializeRequest.lister comment. A targeted run WITHOUT the
            # flag (per-tool "Materialize now") never projects.
            tool = tool_registry_repo().get(only_tool_id)
            exposed = (tool or {}).get("exposed_name") or ""
            projection_map = (tool or {}).get("projection_map") or None
            if exposed in freshly_written:
                lister_table = exposed
        elif not only_tool_id and MATERIALIZED_TABLE in freshly_written:
            lister_table = MATERIALIZED_TABLE
        proj = None
        if lister_table:
            proj = project_from_extract(
                source_id,
                result.get("extract_duckdb"),
                table_name=lister_table,
                projection_map=projection_map,
            )
        if proj is not None:
            result["linked_projection"] = {
                "created": proj.created,
                "updated": proj.updated,
                "hidden": proj.hidden,
                # The wizard needs both to explain a zero: how many rows it
                # could not read, and which columns it had to choose from.
                "skipped": proj.skipped,
                "slug_conflicts": proj.slug_conflicts,
                "columns": list(proj.columns),
                "projection_map": projection_map,
            }
    except Exception:
        logger.exception("linked-app projection failed for source %s", source_id)

    # Counts alone hid the two outcomes an operator actually needs to see: a
    # table whose upstream went empty (its rows just left analytics) and a tool
    # that produced nothing because it has no rows AND no previous snapshot.
    # Record both by name, not just as a tally.
    run_tables = result.get("tables") or []
    run_errors = result.get("errors") or []
    _audit(
        conn,
        user["id"],
        "mcp_source.materialize",
        f"mcp_source:{source_id}",
        {
            "only_tool_id": only_tool_id,
            "table_count": len(run_tables),
            "emptied_tables": [t.get("table") for t in run_tables if t.get("empty_upstream")],
            "error_count": len(run_errors),
            "empty_upstream_tools": [e.get("tool") for e in run_errors if e.get("code") == "empty_upstream"],
        },
    )
    return result


# ---------------------------------------------------------------------------
# Tool CRUD
# ---------------------------------------------------------------------------


def _refuse_reserved_tool_name(exposed_name: str | None) -> None:
    from app.api.mcp.foundation_tools import is_reserved_tool_name

    if exposed_name and is_reserved_tool_name(exposed_name):
        raise HTTPException(status_code=409, detail="tool_name_reserved")


def _refuse_uncallable_passthrough_name(mode: str, exposed_name: str) -> None:
    from src.mcp_tool_shape import passthrough_name_problem

    if mode == PASSTHROUGH and (problem := passthrough_name_problem(exposed_name)):
        raise HTTPException(status_code=400, detail=problem)


def _exposed_name_for_new_tool(payload: CreateToolRequest, source: dict) -> str:
    if payload.exposed_name is not None:
        _refuse_uncallable_passthrough_name(payload.mode, payload.exposed_name)
        return payload.exposed_name
    if payload.mode != PASSTHROUGH:
        raise HTTPException(status_code=400, detail="exposed_name is required for a materialize tool")
    from app.services.mcp_member_access import free_passthrough_name

    return free_passthrough_name(str(source.get("name") or payload.source_id), payload.original_name)


@router.post("/mcp-tools", status_code=201, response_model=MCPToolCreated)
def create_mcp_tool(
    payload: CreateToolRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Register a tool row against an existing source.

    The repo enforces mode-specific rules (e.g. materialize requires
    ``schedule``); we surface those as 400s.
    """
    from app.api.mcp_policy import refuse_purchased_access_source

    refuse_purchased_access_source(payload.source_id, user_id=user.get("id"), surface="admin_mcp_tool_create")
    src_repo = mcp_sources_repo()
    src = src_repo.get(payload.source_id)
    if not src:
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    exposed_name = _exposed_name_for_new_tool(payload, src)
    _refuse_reserved_tool_name(exposed_name)
    _refuse_materialize_on_oauth_source(src, payload.mode)
    tool_id = payload.tool_id or str(uuid.uuid4())
    repo = tool_registry_repo()
    if repo.get(tool_id) is not None:
        raise HTTPException(status_code=409, detail="tool_id_exists")
    try:
        inserted = repo.create(
            tool_id=tool_id,
            source_id=payload.source_id,
            original_name=payload.original_name,
            exposed_name=exposed_name,
            mode=payload.mode,
            table_id=payload.table_id,
            input_schema=payload.input_schema,
            description=payload.description,
            mutating=payload.mutating,
            pii_fields=payload.pii_fields,
            rate_limit_pm=payload.rate_limit_pm,
            schedule=payload.schedule,
            enabled=payload.enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (duckdb.ConstraintException, sa_exc.IntegrityError) as exc:
        logger.warning("mcp tool create rejected by a database constraint: %s", exc)
        raise HTTPException(status_code=409, detail="mcp_tool_conflict") from exc
    if not inserted:
        raise HTTPException(status_code=409, detail="tool_id_exists")
    from app.services.mcp_member_access import grant_new_tool

    grant_new_tool(payload.source_id, tool_id)
    _audit(
        conn,
        user["id"],
        "mcp_tool.create",
        f"mcp_tool:{tool_id}",
        {
            "source_id": payload.source_id,
            "exposed_name": exposed_name,
            "mode": payload.mode,
        },
    )
    return {"tool_id": tool_id, "exposed_name": exposed_name}


@router.get("/mcp-tools", response_model=list[MCPToolSummary])
async def list_mcp_tools(
    source_id: str | None = None,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """List all tools, optionally restricted to one source."""
    repo = tool_registry_repo()
    rows = repo.list_for_source(source_id) if source_id else repo.list_all()
    return [_serialize_tool(r) for r in rows]


@router.get("/mcp-tools/{tool_id}", response_model=MCPToolDetail)
async def get_mcp_tool(
    tool_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Detail view — includes the list of group_ids granted access."""
    repo = tool_registry_repo()
    row = repo.get(tool_id)
    if not row:
        raise HTTPException(status_code=404, detail="mcp_tool_not_found")
    out = _serialize_tool(row)
    out["grants"] = repo.grants_for_tool(tool_id)
    # v121: same grants with their allow_mutating flags. `grants` (bare ids)
    # stays for existing consumers.
    out["grant_rows"] = repo.grant_rows_for_tool(tool_id)
    return out


@router.put("/mcp-tools/{tool_id}", response_model=MCPToolSummary, dependencies=[Depends(_mutable_tool)])
async def update_mcp_tool(
    tool_id: str,
    payload: UpdateToolRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Partial update. Audit row carries before/after for changed fields."""
    repo = tool_registry_repo()
    existing = repo.get(tool_id)
    if not existing:
        raise HTTPException(status_code=404, detail="mcp_tool_not_found")
    sets_mark = "admin_read_only" in payload.model_fields_set
    if sets_mark:
        from src.repositories import RequiresPostgresBackend, use_pg

        if not use_pg():
            raise RequiresPostgresBackend("mcp_tool.admin_read_only")

    # If source_id is being changed, validate the new source exists.
    if payload.source_id and payload.source_id != existing.get("source_id"):
        from app.api.mcp_policy import refuse_purchased_access_source

        refuse_purchased_access_source(payload.source_id, user_id=user.get("id"), surface="admin_mcp_tool_move")
        if not mcp_sources_repo().get(payload.source_id):
            raise HTTPException(status_code=404, detail="mcp_source_not_found")

    merged = _merge_tool_patch(existing, payload)
    if sets_mark:
        if payload.admin_read_only and merged["mutating"]:
            raise HTTPException(
                status_code=409,
                detail="A mutating tool cannot be marked read-only. Set mutating to false first, "
                "or in the same request.",
            )
        merged["admin_read_only"] = payload.admin_read_only
    elif "mutating" in payload.model_fields_set:
        merged["admin_read_only"] = not merged["mutating"]
    if merged["exposed_name"] != existing.get("exposed_name"):
        _refuse_reserved_tool_name(merged["exposed_name"])
    if merged["exposed_name"] != existing.get("exposed_name") or merged["mode"] != existing.get("mode"):
        _refuse_uncallable_passthrough_name(merged["mode"], merged["exposed_name"])
    if (
        merged["mode"] != existing.get("mode")
        or merged["source_id"] != existing.get("source_id")
        or (merged.get("enabled", True) and not existing.get("enabled", True))
    ):
        _refuse_materialize_on_oauth_source(mcp_sources_repo().get(merged["source_id"]) or {}, merged["mode"])
    audited = ("source_id", "exposed_name", "mode", "schedule", "enabled", "mutating", "admin_read_only")
    before = {k: existing.get(k) for k in audited}
    changed_fields = sorted(k for k in payload.model_fields_set if k in merged and merged[k] != existing.get(k))
    try:
        repo.upsert(**merged)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (duckdb.ConstraintException, sa_exc.IntegrityError) as exc:
        logger.warning("mcp tool update rejected by a database constraint: %s", exc)
        raise HTTPException(status_code=409, detail="mcp_tool_conflict") from exc
    fresh = repo.get(tool_id)
    newly_live = (
        fresh is not None
        and fresh.get("enabled", True)
        and (not existing.get("enabled", True) or fresh.get("source_id") != existing.get("source_id"))
    )
    if newly_live:
        from app.services.mcp_member_access import grant_new_tool

        grant_new_tool(fresh["source_id"], tool_id)
    after = {k: (fresh or {}).get(k) for k in audited}
    after["changed_fields"] = changed_fields
    log_safe(
        user_id=user["id"],
        action="mcp_tool.update",
        resource=f"mcp_tool:{tool_id}",
        params={"after": after},
        params_before={"before": before},
    )
    return _serialize_tool(fresh) if fresh else {"tool_id": tool_id}


_PROJECTION_FIELDS = ("id", "url", "name", "description")


class ProjectionMapRequest(BaseModel):
    """Which materialized columns carry a linked app's id / url / name.

    A separate endpoint from ``PUT /mcp-tools/{id}`` on purpose: the admin
    picks these AFTER a fetch, against the columns the tool actually emitted,
    and clearing the mapping has to be expressible — which the tool-update
    path cannot do (its upsert preserves the mapping precisely so a reclassify
    does not wipe it).
    """

    projection_map: dict[str, str] | None = None


@router.put("/mcp-tools/{tool_id}/projection-map", dependencies=[Depends(_mutable_tool)])
async def set_mcp_tool_projection_map(
    tool_id: str,
    payload: ProjectionMapRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Set (or clear, with a null map) the tool's projection column mapping."""
    repo = tool_registry_repo()
    existing = repo.get(tool_id)
    if not existing:
        raise HTTPException(status_code=404, detail="mcp_tool_not_found")

    mapping = payload.projection_map
    if mapping is not None:
        unknown = sorted(set(mapping) - set(_PROJECTION_FIELDS))
        if unknown:
            raise HTTPException(
                status_code=400,
                detail=f"unknown projection field(s): {', '.join(unknown)}; expected {', '.join(_PROJECTION_FIELDS)}",
            )
        # Drop blanks rather than storing them: an empty column name is a
        # choice nobody made, and `map_row` treats a named column as
        # authoritative — storing "" would pin a field to nothing.
        mapping = {k: v.strip() for k, v in mapping.items() if isinstance(v, str) and v.strip()}
        mapping = mapping or None

    repo.set_projection_map(tool_id, mapping)
    _audit(
        conn,
        user["id"],
        "mcp_tool.projection_map",
        f"mcp_tool:{tool_id}",
        {"after": mapping},
        params_before={"before": existing.get("projection_map")},
    )
    fresh = repo.get(tool_id)
    return _serialize_tool(fresh) if fresh else {"tool_id": tool_id}


@router.delete("/mcp-tools/{tool_id}", status_code=204, dependencies=[Depends(_mutable_tool)])
async def delete_mcp_tool(
    tool_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Hard delete — cascades grants via the repo."""
    repo = tool_registry_repo()
    existing = repo.get(tool_id)
    if not existing:
        raise HTTPException(status_code=404, detail="mcp_tool_not_found")
    grant_count = len(repo.grants_for_tool(tool_id))
    repo.delete(tool_id)
    _audit(
        conn,
        user["id"],
        "mcp_tool.delete",
        f"mcp_tool:{tool_id}",
        {
            "source_id": existing.get("source_id"),
            "exposed_name": existing.get("exposed_name"),
            "grant_count": grant_count,
        },
    )


# ---------------------------------------------------------------------------
# Tool grants
# ---------------------------------------------------------------------------


@router.post(
    "/mcp-sources/{source_id}/grants",
    response_model=MCPSourceGrantResult,
    dependencies=[Depends(_mutable_source)],
)
async def add_mcp_source_grant(
    source_id: str,
    payload: AddGrantRequest,
    user: dict = Depends(require_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Grant a user group every tool registered under one source.

    The per-tool grant is the right granularity for curating an upstream a
    handful of tools at a time. It is the wrong one for a source that arrives
    with its whole toolset at once — a connected Keboola project registers
    around forty, and granting them one page at a time is the friction the
    chat-tools switch exists to remove. This grants the set.

    Idempotent per tool, and it does NOT widen anything the source did not
    register: the set is exactly ``tool_registry`` rows for this source, so a
    tool that arrives later needs another call rather than being granted in
    advance. Returns what changed and what was already granted, because
    "granted 0 of 37" and "granted 37 of 37" mean very different things to an
    admin and both look like success otherwise.
    """
    src = mcp_sources_repo().get(source_id)
    if src is None:
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    if payload.allow_mutating is not None:
        # Shared body model with the per-tool endpoint — but the bulk grant is
        # deliberately read-only (see AddGrantRequest). Silently ignoring the
        # field would tell an admin they opened write access across a server
        # when nothing was opened; refuse loudly and point at the per-tool
        # opt-in instead.
        raise HTTPException(
            status_code=400,
            detail={
                "error": "allow_mutating_not_supported_here",
                "message": (
                    "The source-wide grant is read-only by design. Opt groups into "
                    "mutating tools one at a time: POST /api/admin/mcp-tools/{tool_id}/grants "
                    "with allow_mutating, or `agnes admin mcp tool grant <tool_id> "
                    "--group <g> --allow-mutating`."
                ),
            },
        )
    group_id = (payload.group_id or "").strip()
    if not group_id:
        raise HTTPException(status_code=400, detail="group_id is required")

    from src.repositories import user_groups_repo

    if not user_groups_repo().get(group_id):
        raise HTTPException(status_code=404, detail="user_group_not_found")

    repo = tool_registry_repo()
    # Only ENABLED tools. A disabled row is invisible to the agent today
    # (`list_by_mode(..., enabled_only=True)` builds the passthrough surface),
    # so granting it writes an access decision nobody can see the effect of —
    # and re-enabling the tool later makes it reachable for the granted group
    # without anyone granting again. Grant narrow. Revoking, below, stays wide
    # on purpose: taking access away must not skip a row because it happens to
    # be switched off. (Devin Review on this PR.)
    all_tools = repo.list_for_source(source_id)
    tools = [t for t in all_tools if t.get("enabled", True)]
    skipped_disabled = len(all_tools) - len(tools)
    if not tools:
        # Saying "granted" over an empty set would report success for a source
        # whose tools were never registered — the failure this whole feature
        # keeps running into.
        raise HTTPException(
            status_code=409,
            detail={
                "error": "no_tools_registered",
                "message": (
                    f"Source {source_id!r} has no enabled tools to grant"
                    + (f" ({skipped_disabled} are disabled)" if skipped_disabled else "")
                    + ". Register them first (for a connected project, turn chat "
                    "tools on), then grant."
                ),
            },
        )

    granted, already = [], []
    for tool in tools:
        tool_id = tool["tool_id"]
        if group_id in repo.grants_for_tool(tool_id):
            already.append(tool_id)
            continue
        repo.add_grant(tool_id, group_id)
        granted.append(tool_id)

    _audit(
        conn,
        user["id"],
        "mcp_source.grant.add",
        f"mcp_source:{source_id}",
        {
            "group_id": group_id,
            "granted": len(granted),
            "already_granted": len(already),
            "skipped_disabled": skipped_disabled,
        },
    )
    return {
        "granted": len(granted),
        "already_granted": len(already),
        "total": len(tools),
        # This bulk grant is deliberately read-only: a `mutating=True` tool
        # stays unreachable for the group until the admin opts it in per tool
        # (POST /mcp-tools/{id}/grants with allow_mutating=true — v121). On an
        # upstream that annotates nothing that is ALL of them, so reporting
        # only "granted 37 of 37" would promise the group an access they do
        # not have. Same reasoning as `tools_admin_only` on enable.
        "admin_only": sum(1 for t in tools if t.get("mutating")),
        # Said out loud rather than silently omitted: "granted 5 of 5" over a
        # source with three switched-off tools reads as complete coverage.
        "skipped_disabled": skipped_disabled,
    }


@router.delete("/mcp-sources/{source_id}/grants/{group_id}", status_code=204, dependencies=[Depends(_mutable_source)])
async def remove_mcp_source_grant(
    source_id: str,
    group_id: str,
    user: dict = Depends(require_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Revoke a group's access to every tool of one source (idempotent).

    The counterpart matters more than the convenience: an admin who granted a
    whole project in one action must be able to take it back in one action,
    rather than revoking forty tools by hand while access stays live.
    """
    if mcp_sources_repo().get(source_id) is None:
        raise HTTPException(status_code=404, detail="mcp_source_not_found")
    repo = tool_registry_repo()
    removed = 0
    for tool in repo.list_for_source(source_id):
        if group_id in repo.grants_for_tool(tool["tool_id"]):
            repo.remove_grant(tool["tool_id"], group_id)
            removed += 1
    _audit(
        conn,
        user["id"],
        "mcp_source.grant.remove",
        f"mcp_source:{source_id}",
        {"group_id": group_id, "removed": removed},
    )


@router.get("/mcp-tools/{tool_id}/grants", response_model=ToolGrantsListResponse)
async def list_mcp_tool_grants(
    tool_id: str,
    user: dict = Depends(require_admin),
):
    """Which groups already hold a grant on this tool."""
    repo = tool_registry_repo()
    if not repo.get(tool_id):
        raise HTTPException(status_code=404, detail="mcp_tool_not_found")
    return {"grants": repo.grant_rows_for_tool(tool_id)}


class MCPToolGrantResult(BaseModel):
    """``add_mcp_tool_grant``'s response shape — the STORED grant, not the
    request (an omitted ``allow_mutating`` leaves an existing grant's flag
    untouched, and this reports what ended up on the row)."""

    granted: bool
    tool_id: str
    group_id: str
    allow_mutating: bool


@router.post("/mcp-tools/{tool_id}/grants", response_model=MCPToolGrantResult, dependencies=[Depends(_mutable_tool)])
async def add_mcp_tool_grant(
    tool_id: str,
    payload: AddGrantRequest,
    user: dict = Depends(require_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Grant a user group access to the tool. Idempotent; re-POSTing an
    existing grant with an explicit ``allow_mutating`` updates the flag in
    place (the flag is part of the grant, so the re-POST is the edit path),
    while omitting it leaves an existing grant's flag untouched."""
    repo = tool_registry_repo()
    if not repo.get(tool_id):
        raise HTTPException(status_code=404, detail="mcp_tool_not_found")
    group_id = (payload.group_id or "").strip()
    if not group_id:
        raise HTTPException(status_code=400, detail="group_id is required")
    # Validate the group exists so we don't dangle FK-less rows. Backend-aware:
    # user_groups lives in the active backend (Postgres on a PG instance).
    from src.repositories import user_groups_repo

    if not user_groups_repo().get(group_id):
        raise HTTPException(status_code=404, detail="user_group_not_found")
    try:
        repo.add_grant(tool_id, group_id, allow_mutating=payload.allow_mutating)
    except (duckdb.ConstraintException, sa_exc.IntegrityError) as exc:
        logger.warning("mcp tool grant rejected by a database constraint: %s", exc)
        raise HTTPException(status_code=409, detail="mcp_tool_grant_conflict") from exc
    # Report the STORED flag, not the request's: with allow_mutating omitted
    # (None) an existing grant keeps whatever it had.
    stored = next(
        (g["allow_mutating"] for g in repo.grant_rows_for_tool(tool_id) if g["group_id"] == group_id),
        False,
    )
    _audit(
        conn,
        user["id"],
        "mcp_tool.grant.add",
        f"mcp_tool:{tool_id}",
        {"group_id": group_id, "allow_mutating": stored},
    )
    return {
        "granted": True,
        "tool_id": tool_id,
        "group_id": group_id,
        "allow_mutating": stored,
    }


@router.delete("/mcp-tools/{tool_id}/grants/{group_id}", status_code=204, dependencies=[Depends(_mutable_tool)])
async def remove_mcp_tool_grant(
    tool_id: str,
    group_id: str,
    user: dict = Depends(require_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Revoke a group grant. Idempotent (DELETE missing row is a no-op)."""
    repo = tool_registry_repo()
    if not repo.get(tool_id):
        raise HTTPException(status_code=404, detail="mcp_tool_not_found")
    repo.remove_grant(tool_id, group_id)
    _audit(
        conn,
        user["id"],
        "mcp_tool.grant.remove",
        f"mcp_tool:{tool_id}",
        {"group_id": group_id},
    )
