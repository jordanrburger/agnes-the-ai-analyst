"""User-facing REST surface for the inbound MCP passthrough tools.

Two endpoints, both gated by ``get_current_user`` (any authenticated user),
with per-tool RBAC enforced via ``tool_grants`` + ``user_group_members``
(admin short-circuits). They power three callers:

* ``cli/mcp/server.py`` — the stdio MCP server on an analyst laptop.
  At startup it ``GET``s ``/api/mcp/passthrough/tools``, dynamically
  registers a FastMCP tool per entry, and routes calls to
  ``POST /api/mcp/passthrough/tools/{tool_id}/call``.
* ``app/api/mcp_http.py`` — the SSE-mounted FastMCP server already
  registers passthrough tools statically at app startup, but the same
  REST surface here lets non-MCP clients (web UI, scripts) trigger a
  forward without going through SSE.
* External AI assistants connected to Agnes via a PAT can call
  ``/call`` directly to forward a single invocation.

The ``/call`` endpoint forwards to the upstream MCP source via
``connectors/mcp/client.call_tool_async``. What the upstream sees depends on
the source's ``scope``: a ``'shared'`` source forwards the shared vault
secret (``auth_method`` + ``auth_secret_env`` on ``mcp_sources``); a
``'per_user'`` source forwards the caller's OWN credential — their
``mcp_user_secrets`` row, or their ``mcp_user_oauth_tokens`` row for
``auth_method='oauth'`` — and ``enforce_per_user_credential`` fails closed
when that row is absent, never borrowing the shared secret (RFC #461 §4,
implemented; see ``app/api/mcp_policy.py`` and ``app/api/mcp_user_secrets.py``).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.api.mcp_policy import (
    ActionArgumentRefused,
    AgentIdentityUnavailable,
    CallerAuthority,
    GrantDenied,
    MutatingNotAllowed,
    OwnerLoginNotLent,
    PerUserCredentialMissing,
    RateLimited,
    ReaderSignInRequired,
    SignInUnavailable,
    SourceUrlRefused,
    agent_call_authority,
    caller_authority,
    check_mutating,
    connection_scope_ids,
    credential_agent_id,
    credential_read_refusal,
    driver_may_use_tool,
    enforce_agent_tool_arguments,
    enforce_driver_grant,
    enforce_passthrough_access,
    note_denial,
    enforce_per_user_credential,
    enforce_personal_sign_in,
    enforce_source_url_runtime_policy,
    filter_by_agent_tool_policy,
    forward_agent_id,
    redact_response,
    sign_in_plan,
    source_unavailable_text,
    upstream_failure_text,
    user_may_use_tool,
    uses_personal_login,
    visible_mcp_source_ids,
)
from app.auth.access import _user_group_ids
from app.auth.dependencies import get_current_user
from connectors.mcp.client import (
    PerUserCredentialUnavailable,
    ReaderCredentialRequired,
    call_tool_async,
    credential_origin,
)
from src.agent_credentials import AgentCredentialUnavailable
from src.artifacts.action_dispatch import DispatchRefused, action_recheck, forward_guarded, prepare_guard
from src.audit_helpers import log_safe
from src.mcp_catalog import match_catalog_entry, own_display_name
from src.mcp_tooling import cap_passthrough_result
from src.mcp_tool_shape import transport_schema_code
from src.repositories import mcp_sources_repo, tool_registry_repo
from src.repositories.tool_registry import PASSTHROUGH
from src.request_memo import memoized

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/mcp/passthrough", tags=["mcp-passthrough"])


# ---------------------------------------------------------------------------
# Response/request models
# ---------------------------------------------------------------------------


class PassthroughToolDTO(BaseModel):
    """Slimmed-down tool_registry row for the stdio client's tool list."""

    tool_id: str
    source_id: str
    source_name: str
    exposed_name: str
    description: str | None = None
    input_schema: dict[str, Any] | None = None
    #: The row's recorded write flag — the stdio mirror turns it into the
    #: tool's ``readOnlyHint`` (issue #2161), the same way the server
    #: transports do at registration.
    mutating: bool = False
    sign_in: Literal["shared", "personal", "personal_oauth"] = "shared"


class PassthroughInstructionsDTO(BaseModel):
    """The approved MCP Source instructions for the sources whose tools the caller sees, composed."""

    instructions: str = ""


class InvokeRequest(BaseModel):
    arguments: dict[str, Any] = {}
    for_model: bool = False


class InvokeResponse(BaseModel):
    is_error: bool
    text: str
    data: Any | None = None


class SourceToolDTO(BaseModel):
    name: str
    description: str
    mutating: bool
    allowed: bool
    agents_allowed: bool
    agents_refusal: Literal["no_grant", "mutating_not_allowed"] | None = None


class SourceDetailDTO(BaseModel):
    id: str
    name: str
    display_name: str | None = None
    scope: str
    auth_kind: str | None = None
    catalog_slug: str | None = None
    catalog_name: str | None = None
    state: str | None = None
    tools: list[SourceToolDTO]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def source_sign_in(source: dict[str, Any] | None) -> str:
    if not source or not uses_personal_login(source):
        return "shared"
    return "personal_oauth" if (source.get("auth_method") or "").lower() == "oauth" else "personal"


def _to_dto(tool: dict[str, Any], source_name: str, sign_in: str = "shared") -> PassthroughToolDTO:
    input_schema = tool.get("input_schema") if isinstance(tool.get("input_schema"), dict) else None
    return PassthroughToolDTO(
        tool_id=tool["tool_id"],
        source_id=tool["source_id"],
        source_name=source_name,
        exposed_name=tool["exposed_name"],
        description=tool.get("description"),
        input_schema=input_schema,
        mutating=bool(tool.get("mutating")),
        sign_in=sign_in,
    )


@dataclass(frozen=True)
class DockerListing:
    entries: list[PassthroughToolDTO] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)


def _listing_order(tool: dict[str, Any]) -> tuple[str, str]:
    return (str(tool.get("created_at") or ""), str(tool.get("tool_id") or ""))


def docker_listing(authority: CallerAuthority) -> DockerListing:
    sources: dict[str, dict[str, Any]] = {s["id"]: s for s in mcp_sources_repo().list_all(enabled_only=True)}
    entries: list[PassthroughToolDTO] = []
    skipped: dict[str, str] = {}
    taken: set[str] = set()
    for tool in sorted(_visible_passthrough_tools(authority), key=_listing_order):
        source = sources.get(tool["source_id"])
        if source is None:
            continue
        schema_code = transport_schema_code(tool.get("input_schema"))
        if schema_code:
            logger.warning(
                "passthrough tool %s omitted from catalog: %s",
                tool.get("tool_id"),
                schema_code,
            )
            skipped[tool["tool_id"]] = schema_code
            continue
        client_name = f"{source['name']}.{tool['exposed_name']}"
        if client_name in taken:
            skipped[tool["tool_id"]] = "name_collision"
            continue
        taken.add(client_name)
        entries.append(_to_dto(tool, source["name"], source_sign_in(source)))
    return DockerListing(entries=entries, skipped=skipped)


def _driver_may_see(tool: dict[str, Any], source: dict[str, Any], authority: CallerAuthority) -> bool:
    try:
        user_id, _ = sign_in_plan(source, authority)
    except AgentCredentialUnavailable:
        return False
    return user_id is not None and driver_may_use_tool(tool, authority)


def _all_sources_by_id() -> dict[str, dict[str, Any]]:
    return memoized(("mcp_sources_by_id",), lambda: {s["id"]: s for s in mcp_sources_repo().list_all()})


def _visible_passthrough_tools(
    user: Any,
    *,
    catalog_rows: list[dict[str, Any]] | None = None,
    sources: dict[str, dict[str, Any]] | None = None,
    ignore_agent_policy: bool = False,
) -> list[dict[str, Any]]:
    """List of passthrough tool rows the caller is allowed to see.

    Admin sees every enabled passthrough tool. Non-admin sees the
    intersection of ``tool_grants`` with their ``user_group_members``,
    further ANDed with ``ResourceType.MCP_SOURCE`` visibility (TCRD-236) —
    a coarser, source-wide knob that never widens the tool-level grant, only
    narrows it once an admin explicitly restricts a specific server (see
    ``app/api/mcp_policy.py::visible_mcp_source_ids``).

    An ``AgentPrincipal`` (V1d) sees its OWNER's set — with the admin
    short-circuit forced off, so an admin-owned agent never inherits the full
    surface — further narrowed to the MCP sources in its ``connection`` scope
    when its ``connections_mode`` is ``'selected'``. A co-session principal
    has no single owner to resolve credentials or grants from and sees
    nothing. The same ``caller_authority`` / ``connection_scope_ids`` pair
    drives ``enforce_passthrough_access``, so this listing can never advertise
    a tool the call seam would refuse (or hide one it would allow).

    Backend-aware: reads tool_registry through the factory and resolves RBAC
    via ``is_user_admin`` / ``_user_group_ids`` without a connection, so it hits
    the active backend (was a raw DuckDB-conn read that returned nothing on a
    Postgres instance — empty tool list / failed passthrough calls).
    """
    authority = caller_authority(user)
    if not authority.user_id:
        return []
    tools_repo = tool_registry_repo()
    if authority.is_admin and catalog_rows is not None:
        rows = list(catalog_rows)
    elif authority.is_admin:
        from src.wallet.access_classify import without_purchased

        rows = without_purchased(tools_repo.list_by_mode(PASSTHROUGH, enabled_only=True), key="source_id")
    else:
        groups = tuple(sorted(_user_group_ids(authority.user_id)))
        rows = memoized(
            ("passthrough_for_groups", groups), lambda: tools_repo.list_passthrough_for_groups(list(groups))
        )
        # TCRD-236: the tool's MCP source must ALSO be visible under
        # ResourceType.MCP_SOURCE — ANDed with the tool_grants intersection
        # above, never widening it. A source with no mcp_source grant at all
        # counts as visible (backward-compat default; see
        # visible_mcp_source_ids), so an admin never sees this filter drop
        # anything until they deliberately narrow a specific source.
        visible_sources = visible_mcp_source_ids(authority.user_id, {t.get("source_id") for t in rows})
        rows = [t for t in rows if t.get("source_id") in visible_sources]
    if authority.driven_by_non_owner:
        by_id = sources if sources is not None else _all_sources_by_id()
        rows = [t for t in rows if _driver_may_see(t, by_id.get(t.get("source_id")) or {}, authority)]
    allowed_sources = connection_scope_ids(authority)
    if allowed_sources is not None:
        rows = [t for t in rows if t.get("source_id") in allowed_sources]
    if authority.action_mode:
        by_id = sources if sources is not None else _all_sources_by_id()
        rows = [t for t in rows if uses_personal_login(by_id.get(t.get("source_id")) or {})]
    if ignore_agent_policy:
        return rows
    return filter_by_agent_tool_policy(rows, authority)


def _may_call(tool: dict[str, Any], authority: CallerAuthority, group_ids: list[str]) -> bool:
    try:
        check_mutating(tool, is_admin=authority.is_admin, group_ids=group_ids)
        enforce_driver_grant(tool, authority)
    except (MutatingNotAllowed, GrantDenied):
        return False
    return True


def _agents_refusal(tool: dict[str, Any], authority: CallerAuthority, group_ids: list[str]) -> str | None:
    if not user_may_use_tool(tool, authority.user_id):
        return "no_grant"
    try:
        check_mutating(tool, is_admin=False, group_ids=group_ids)
    except MutatingNotAllowed:
        return "mutating_not_allowed"
    return None


def visible_passthrough_sources(user: Any) -> list[dict[str, Any]]:
    from app.switches import switch_value

    authority = caller_authority(user)
    group_ids = list(_user_group_ids(authority.user_id)) if authority.user_id and not authority.is_admin else []
    agents_differ = authority.is_admin and bool(switch_value("connection_agent_tool_grants"))
    agent_group_ids = list(_user_group_ids(authority.user_id)) if agents_differ else []
    tools_by_source: dict[str, list[dict[str, Any]]] = {}
    for tool in _visible_passthrough_tools(authority):
        allowed = _may_call(tool, authority, group_ids)
        refusal = _agents_refusal(tool, authority, agent_group_ids) if allowed and agents_differ else None
        entry = {
            "name": tool["exposed_name"],
            "description": tool.get("description") or "",
            "mutating": bool(tool.get("mutating")),
            "allowed": allowed,
            "agents_allowed": allowed and refusal is None,
            "agents_refusal": refusal,
        }
        tools_by_source.setdefault(tool["source_id"], []).append(entry)
    if not tools_by_source:
        return []
    sources: list[dict[str, Any]] = []
    for row in mcp_sources_repo().list_all(enabled_only=True):
        tools = tools_by_source.get(row["id"]) or []
        if not any(tool["allowed"] for tool in tools):
            continue
        per_user = (row.get("scope") or "shared").lower() == "per_user"
        catalog = match_catalog_entry(row.get("url"))
        auth_kind = None
        if per_user:
            auth_kind = "oauth" if (row.get("auth_method") or "").lower() == "oauth" else "secret"
        sources.append(
            {
                "id": row["id"],
                "name": row.get("name") or row["id"],
                "display_name": own_display_name(row),
                "scope": "per_user" if per_user else "shared",
                "auth_kind": auth_kind,
                "catalog_slug": catalog["slug"] if catalog else None,
                "catalog_name": catalog["name"] if catalog else None,
                "created_at": row.get("created_at"),
                "tools": sorted(tools, key=lambda tool: tool["name"]),
            }
        )
    return sources


def source_detail_payload(
    source_id: str, user: Any, conn: Any = None, *, authority: CallerAuthority | None = None
) -> dict[str, Any] | None:
    from app.services.per_user_connections import connection_state_by_source

    visible = visible_passthrough_sources(authority or user)
    source = next((s for s in visible if s["id"] == source_id), None)
    if source is None:
        return None
    state = connection_state_by_source(user).get(source_id) if source["scope"] == "per_user" else None
    return {
        "id": source["id"],
        "name": source["name"],
        "display_name": source["display_name"],
        "scope": source["scope"],
        "auth_kind": source["auth_kind"],
        "catalog_slug": source["catalog_slug"],
        "catalog_name": source["catalog_name"],
        "state": state,
        "tools": source["tools"],
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


def _resolve_agent_or_503(user: dict, request: Request) -> str | None:
    """The agent a passthrough call runs for (see ``credential_agent_id``).
    A lookup failure is a retryable 503 — never a silent fall back to the
    owner's authority."""
    try:
        return credential_agent_id(user, chat_session_id=getattr(request.state, "chat_session_id", None))
    except AgentIdentityUnavailable:
        raise HTTPException(status_code=503, detail="agent_identity_unavailable") from None


@router.get("/tools", response_model=list[PassthroughToolDTO])
async def list_passthrough_tools(
    request: Request,
    user: dict = Depends(get_current_user),
) -> list[PassthroughToolDTO]:
    """List passthrough MCP tools visible to the caller.

    Used by the stdio MCP server (``agnes mcp``) at startup so analyst
    workspaces dynamically gain access to upstream MCP tools their admin
    has curated and granted to their groups. A call made for an agent (the
    passthrough agent's owner JWT with a ``chat_session_id`` claim) lists
    under the same restricted authority the call seam gates with.
    """
    agent_id = _resolve_agent_or_503(user, request)
    authority = agent_call_authority(user, agent_id)
    return docker_listing(authority).entries


@router.get("/instructions", response_model=PassthroughInstructionsDTO)
def list_passthrough_instructions(
    request: Request,
    user: dict = Depends(get_current_user),
) -> PassthroughInstructionsDTO:
    """The instructions admins approved for the MCP Sources whose tools ``GET /tools`` lists to this caller, as
    one block the stdio MCP server (``agnes mcp``) adds to its own server instructions."""
    from src import mcp_source_instructions

    if not mcp_source_instructions.enabled():
        raise HTTPException(status_code=404, detail="not_found")
    authority = agent_call_authority(user, _resolve_agent_or_503(user, request))
    entries = docker_listing(authority).entries
    names = {entry.source_id: entry.source_name for entry in entries}
    rows = [{"source_id": entry.source_id, "exposed_name": entry.exposed_name} for entry in entries]
    visible = mcp_source_instructions.visible_sources(rows, names, prefixed=True)
    block = mcp_source_instructions.block_for(visible)
    return PassthroughInstructionsDTO(instructions=block)


@router.get("/sources/{source_id}", response_model=SourceDetailDTO)
async def get_passthrough_source(
    source_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
) -> SourceDetailDTO:
    """One MCP source the caller's agents can reach: its tools and, for a personal connection, whether the caller is signed in."""
    authority = agent_call_authority(user, _resolve_agent_or_503(user, request))
    detail = source_detail_payload(source_id, user, authority=authority)
    if detail is None:
        raise HTTPException(status_code=404, detail="connection_not_found")
    return SourceDetailDTO(**detail)


def _source_url_refused(exc: SourceUrlRefused, source: dict[str, Any], authority: CallerAuthority) -> HTTPException:
    logger.warning(
        "mcp passthrough refused for source %s: url failed the runtime policy (%s)",
        source.get("id"),
        exc.reason,
    )
    detail: dict[str, Any] = {
        "error": "mcp_source_url_refused",
        "message": (
            str(exc)
            if authority.is_admin
            else f"{source.get('name') or source.get('id')} is not configured correctly. Ask an admin to check it."
        ),
    }
    if authority.is_admin:
        detail["reason"] = exc.reason
        detail["admin_report"] = exc.admin_report_hint
        detail["switch"] = exc.switch
    return HTTPException(status_code=409, detail=detail)


@router.post("/tools/{tool_id}/call", response_model=InvokeResponse)
async def invoke_passthrough_tool(
    tool_id: str,
    body: InvokeRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> InvokeResponse:
    """Forward a tool call to the upstream MCP source and return its content.

    RBAC: admin short-circuit; otherwise the caller must be in a group
    listed in ``tool_grants`` for this tool. An agent-session caller (V1d)
    runs on its owner's grants minus the admin short-circuit, and only on the
    MCP sources in its ``connection`` scope — enforced HERE, at the call seam,
    not merely by omission from ``/tools``.
    """
    # The agent this forward runs for, if any — an AgentPrincipal's own, or
    # the session's agent behind a passthrough agent's plain owner JWT
    # (``chat_session_id`` claim). One helper shared with the Streamable MCP
    # transport so both seams agree on whose credential rides. Resolved
    # BEFORE the gate: once an agent is known the call is gated as that agent
    # (restricted, never the owner's admin short-circuit).
    agent_id = _resolve_agent_or_503(user, request)
    authority = agent_call_authority(user, agent_id)
    if not authority.user_id:
        # A restricted principal with no single owner (co-session) — nothing
        # to resolve grants or per-user credentials from. Fail closed.
        raise HTTPException(status_code=403, detail="not available to this token")
    tools_repo = tool_registry_repo()
    tool = tools_repo.get(tool_id)
    if tool is None or tool.get("mode") != PASSTHROUGH or not tool.get("enabled", True):
        note_denial(authority, {"tool_id": tool_id}, "tool_unavailable")
        raise HTTPException(status_code=404, detail="passthrough tool not found")

    # Authorization + policy gates (RFC #461 §3), via the one gate stack shared
    # with the SSE / Streamable-HTTP transport closures (app/api/mcp/
    # tools_generator) so the interactive-forward paths can't drift: grant →
    # mutating → connection scope → rate-limit. PII redaction is applied
    # *after* a successful forward, below.
    try:
        enforce_passthrough_access(tool, authority)
    except (GrantDenied, MutatingNotAllowed) as exc:
        log_safe(
            user_id=authority.user_id,
            action="mcp.passthrough_denied",
            resource=f"mcp_tool:{tool_id}",
            result="denied",
            params={"reason": type(exc).__name__},
        )
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except RateLimited as exc:
        log_safe(
            user_id=authority.user_id,
            action="mcp.passthrough_denied",
            resource=f"mcp_tool:{tool_id}",
            result="denied",
            params={"reason": "rate_limited"},
        )
        raise HTTPException(
            status_code=429,
            detail=str(exc),
            headers={"Retry-After": str(int(exc.retry_after_seconds) + 1)},
        ) from exc

    sources_repo = mcp_sources_repo()
    source = sources_repo.get(tool["source_id"])
    if source is None or not source.get("enabled", True):
        note_denial(authority, tool, "source_unavailable")
        raise HTTPException(
            status_code=409,
            detail=source_unavailable_text(source, tool.get("original_name") or tool_id, tool["source_id"]),
        )

    try:
        enforce_source_url_runtime_policy(source)
    except SourceUrlRefused as exc:
        note_denial(authority, tool, "SourceUrlRefused")
        raise _source_url_refused(exc, source, authority) from exc

    # Fail-closed guard for per-user sources — shared with the SSE / Streamable
    # transport closures (app/api/mcp/tools_generator) so the pre-forward guard
    # can't drift: an identified caller on a per_user source must have their own
    # stored credential, else the forward would connect anonymously and degrade
    # to an opaque upstream auth error.
    try:
        sign_in_user = enforce_personal_sign_in(tool, source, authority)
    except (OwnerLoginNotLent, ReaderSignInRequired, GrantDenied, MutatingNotAllowed) as exc:
        log_safe(
            user_id=authority.user_id,
            action="mcp.passthrough_denied",
            resource=f"mcp_tool:{tool_id}",
            result="denied",
            params={"reason": type(exc).__name__},
        )
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    forwarded_agent_id = forward_agent_id(authority, agent_id)
    try:
        enforce_per_user_credential(source, sign_in_user, agent_id=forwarded_agent_id)
    except PerUserCredentialMissing as exc:
        note_denial(authority, tool, "PerUserCredentialMissing")
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except AgentCredentialUnavailable as exc:
        note_denial(authority, tool, "AgentCredentialUnavailable")
        raise HTTPException(status_code=403, detail=str(SignInUnavailable(source.get("name") or source["id"]))) from exc
    except PerUserCredentialUnavailable as exc:
        note_denial(authority, tool, "PerUserCredentialUnavailable")
        raise HTTPException(status_code=403, detail=credential_read_refusal(source)) from exc

    try:
        enforce_agent_tool_arguments(tool, authority, body.arguments)
    except GrantDenied as exc:
        log_safe(
            user_id=authority.user_id,
            action="mcp.passthrough_denied",
            resource=f"mcp_tool:{tool_id}",
            result="denied",
            params={"reason": type(exc).__name__},
        )
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    arguments = body.arguments
    try:
        guard = await asyncio.to_thread(
            prepare_guard, authority, tool, source, body.arguments, action_recheck(authority)
        )
    except DispatchRefused as exc:
        log_safe(
            user_id=authority.user_id,
            action="mcp.passthrough_denied",
            resource=f"mcp_tool:{tool_id}",
            result="denied",
            params={"reason": exc.code},
        )
        raise HTTPException(status_code=403, detail=exc.message) from exc
    if guard is not None:
        arguments = guard.arguments

    try:
        result = await forward_guarded(
            guard,
            lambda before_call: call_tool_async(
                source,
                tool["original_name"],
                arguments=arguments,
                caller_user_id=sign_in_user,
                caller_agent_id=forwarded_agent_id,
                **({"before_call": before_call} if before_call is not None else {}),
                **({"reader_credential_only": True} if authority.action_mode else {}),
            ),
        )
    except DispatchRefused as exc:
        log_safe(
            user_id=authority.user_id,
            action="mcp.passthrough_denied",
            resource=f"mcp_tool:{tool_id}",
            result="denied",
            params={"reason": exc.code},
        )
        raise HTTPException(status_code=403, detail=exc.message) from exc
    except SourceUrlRefused as exc:
        raise _source_url_refused(exc, source, authority) from exc
    except PerUserCredentialUnavailable as exc:
        raise HTTPException(status_code=403, detail=credential_read_refusal(source)) from exc
    except ReaderCredentialRequired as exc:
        raise HTTPException(
            status_code=403,
            detail=str(
                PerUserCredentialMissing(
                    source_label=source.get("name") or source["id"],
                    source_id=source["id"],
                    oauth=(source.get("auth_method") or "").lower() == "oauth",
                )
            ),
        ) from exc
    except Exception as exc:
        logger.exception("passthrough call to %s failed", tool_id)
        raise HTTPException(
            status_code=502,
            detail=upstream_failure_text(exc, source, is_admin=authority.is_admin),
        ) from exc

    redacted_text, redacted_data = redact_response(
        text=result.text,
        data=result.data,
        pii_fields=tool.get("pii_fields") if isinstance(tool.get("pii_fields"), list) else None,
    )
    if body.for_model and not result.is_error:
        redacted_text, redacted_data = cap_passthrough_result(
            redacted_text, redacted_data, tool_name=tool["original_name"]
        )
    rode = credential_origin(source, caller_user_id=sign_in_user, caller_agent_id=forwarded_agent_id)
    log_safe(
        user_id=authority.user_id,
        action="mcp.passthrough_call",
        resource=f"mcp_source:{tool['source_id']}",
        params={
            "tool_id": tool_id,
            "is_error": result.is_error,
            # Which credential rode — agent|user|shared|env|none, never the value.
            "credential": rode,
            **({"signed_in_as": sign_in_user} if rode == "user" and sign_in_user != authority.user_id else {}),
            **(
                {"driven_by": authority.driver_user_id}
                if authority.driven_by_non_owner and authority.driver_user_id
                else {}
            ),
            **({"agent_id": agent_id} if agent_id else {}),
        },
    )
    return InvokeResponse(is_error=result.is_error, text=redacted_text, data=redacted_data)
