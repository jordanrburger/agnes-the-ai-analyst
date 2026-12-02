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
from pydantic import BaseModel, Field

from app.api.mcp_policy import (
    AgentIdentityUnavailable,
    CallerAuthority,
    GrantDenied,
    MutatingNotAllowed,
    agent_call_authority,
    caller_authority,
    check_mutating,
    connection_scope_ids,
    credential_agent_id,
    driver_may_use_tool,
    enforce_driver_grant,
    filter_by_agent_tool_policy,
    sign_in_plan,
    user_may_use_tool,
    uses_personal_login,
    visible_mcp_source_ids,
)
from app.auth.access import tool_grant_group_ids
from app.auth.dependencies import credential_chat_session_id, get_current_user
from app.services.passthrough_call import PassthroughContext, PassthroughOutcome, call_passthrough
from connectors.mcp.client import call_tool_async
from src.agent_credentials import AgentCredentialUnavailable
from src.mcp_catalog import match_catalog_entry, own_display_name
from src.mcp_images import with_image_summary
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


class InvokeImage(BaseModel):
    mime_type: str
    data: str = Field(repr=False)


class InvokeResponse(BaseModel):
    is_error: bool
    text: str
    data: Any | None = None
    images: list[InvokeImage] = Field(default_factory=list)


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


def _to_dto(tool: dict[str, Any], source: dict[str, Any]) -> PassthroughToolDTO:
    from app.services.slack_mcp import description

    input_schema = tool.get("input_schema") if isinstance(tool.get("input_schema"), dict) else None
    return PassthroughToolDTO(
        tool_id=tool["tool_id"],
        source_id=tool["source_id"],
        source_name=source["name"],
        exposed_name=tool["exposed_name"],
        description=description(source, tool, tool.get("description")),
        input_schema=input_schema,
        mutating=bool(tool.get("mutating")),
        sign_in=source_sign_in(source),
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
        entries.append(_to_dto(tool, source))
    return DockerListing(entries=entries, skipped=skipped)


def _driver_may_see(tool: dict[str, Any], source: dict[str, Any], authority: CallerAuthority) -> bool:
    try:
        user_id, _ = memoized(
            ("mcp_listing_sign_in", authority, str(tool.get("source_id") or source.get("id") or "")),
            lambda: sign_in_plan(source, authority),
        )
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
    when its ``connections_mode`` is ``'selected'``. A principal with no
    owner has no credentials or grants to resolve and sees nothing. The same ``caller_authority`` / ``connection_scope_ids`` pair
    drives ``enforce_passthrough_access``, so this listing can never advertise
    a tool the call seam would refuse (or hide one it would allow).
    """
    authority = caller_authority(user)
    if not authority.user_id:
        return []
    allowed_sources = connection_scope_ids(authority)
    if allowed_sources == frozenset():
        return []
    tools_repo = tool_registry_repo()
    if authority.is_admin and catalog_rows is not None:
        rows = list(catalog_rows)
    elif authority.is_admin:
        from src.wallet.access_classify import without_purchased

        rows = without_purchased(tools_repo.list_by_mode(PASSTHROUGH, enabled_only=True), key="source_id")
    else:
        groups = tuple(sorted(tool_grant_group_ids(authority.user_id)))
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
    if allowed_sources is not None:
        rows = [t for t in rows if t.get("source_id") in allowed_sources]
    if authority.driven_by_non_owner:
        by_id = sources if sources is not None else _all_sources_by_id()
        rows = [t for t in rows if _driver_may_see(t, by_id.get(t.get("source_id")) or {}, authority)]
    if authority.action_mode:
        by_id = sources if sources is not None else _all_sources_by_id()
        rows = [t for t in rows if uses_personal_login(by_id.get(t.get("source_id")) or {})]
    if authority.channel_answer:
        from src.source_access.channel_reach import everyone_tool_ids

        everyone_tools = everyone_tool_ids()
        by_id = sources if sources is not None else _all_sources_by_id()
        rows = [
            t
            for t in rows
            if t.get("tool_id") in everyone_tools and not uses_personal_login(by_id.get(t.get("source_id")) or {})
        ]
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


def callable_passthrough_tools(user: Any) -> list[tuple[dict[str, Any], bool]]:
    authority = caller_authority(user)
    group_ids = list(tool_grant_group_ids(authority.user_id)) if authority.user_id and not authority.is_admin else []
    return [(tool, _may_call(tool, authority, group_ids)) for tool in _visible_passthrough_tools(authority)]


def visible_passthrough_sources(user: Any) -> list[dict[str, Any]]:
    from app.switches import switch_value

    authority = caller_authority(user)
    group_ids = list(tool_grant_group_ids(authority.user_id)) if authority.user_id and not authority.is_admin else []
    agents_differ = authority.is_admin and bool(switch_value("connection_agent_tool_grants"))
    agent_group_ids = list(tool_grant_group_ids(authority.user_id)) if agents_differ else []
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


def _listing_as_a_call_sees_it(user: dict, request: Request) -> list:
    from app.auth.admin_gate import run_with_gate_state
    from app.auth.dependencies import bearer_token
    from app.middleware.admin_gate_closed import closed_subject_of

    agent_id = _resolve_agent_or_503(user, request)
    token = bearer_token(request.headers.get("authorization", ""))
    subject = closed_subject_of(token) if token and token.count(".") == 2 else None

    def listing() -> list:
        from app.chat.tool_approvals import unattended_refused_tool_ids

        entries = docker_listing(agent_call_authority(user, agent_id)).entries
        refused = unattended_refused_tool_ids(entries, agent_id, getattr(request.state, "chat_session_id", None))
        return [entry for entry in entries if entry.tool_id not in refused]

    return listing() if subject is None else run_with_gate_state(subject, listing)


@router.get("/tools", response_model=list[PassthroughToolDTO])
def list_passthrough_tools(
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
    return _listing_as_a_call_sees_it(user, request)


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
    entries = _listing_as_a_call_sees_it(user, request)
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


_REST_STATUS = {
    "tool_not_found": 404,
    "rate_limited": 429,
    "source_unavailable": 409,
    "source_url_refused": 409,
    "upstream_failed": 502,
    "upstream_rate_limited": 502,
    "upstream_auth_rejected": 502,
    "response_too_large": 502,
}


def _rest_refusal(outcome: PassthroughOutcome) -> HTTPException:
    status = _REST_STATUS.get(outcome.reason, 403)
    if outcome.reason == "rate_limited":
        return HTTPException(
            status_code=status,
            detail=outcome.detail,
            headers={"Retry-After": str(int(outcome.retry_after or 0) + 1)},
        )
    return HTTPException(status_code=status, detail=outcome.detail)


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
    agent_id = _resolve_agent_or_503(user, request)
    authority = agent_call_authority(user, agent_id)
    context = PassthroughContext(
        authority=authority,
        agent_id=agent_id,
        reader_credential_only=authority.action_mode,
        chat_session_id=credential_chat_session_id(request),
    )
    outcome = await call_passthrough(tool_id, body.arguments, context, call=call_tool_async)
    if not outcome.ok and not (outcome.reason == "tool_error" and outcome.is_error):
        raise _rest_refusal(outcome)
    text, data = outcome.text, outcome.data
    if body.for_model and not outcome.is_error:
        text, data = await asyncio.to_thread(
            cap_passthrough_result, text, data, tool_name=outcome.tool["original_name"]
        )
        text = with_image_summary(text, outcome.images, tool_name=outcome.tool["original_name"])
    return InvokeResponse(
        is_error=outcome.is_error,
        text=text,
        data=data,
        images=[InvokeImage(**image) for image in outcome.images.wire()],
    )
