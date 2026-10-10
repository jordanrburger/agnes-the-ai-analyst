from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.admin_mcp import _mutable_source, _probe_caller_user_id
from app.auth.access import require_admin
from app.services import mcp_member_access as member_access
from connectors.mcp.client import PerUserCredentialUnavailable
from src.audit_helpers import log_safe
from src.repositories import mcp_sources_repo

router = APIRouter(prefix="/api/admin", tags=["admin-mcp"])

_ERROR_STATUS = {
    "mcp_source_not_found": 404,
    "user_group_not_found": 404,
    "group_ids_required": 400,
    "purchased_access_managed": 409,
}


class MemberAccessRequest(BaseModel):
    group_ids: list[str] = Field(min_length=1)
    allow_writes: bool = False


class MemberAccess(BaseModel):
    source_id: str
    enabled: bool
    group_ids: list[str]
    allow_writes: bool
    updated_by: str | None = None
    updated_at: str | None = None


class MemberAccessGrantChanges(BaseModel):
    added: int
    updated: int
    removed: int


class MemberAccessDiscovery(BaseModel):
    attempted: bool
    listed: int
    registered: int
    error: str | None = None


class MemberAccessResult(BaseModel):
    access: MemberAccess
    grants: MemberAccessGrantChanges
    discovery: MemberAccessDiscovery


def _http_error(exc: member_access.MemberAccessError) -> HTTPException:
    return HTTPException(
        status_code=_ERROR_STATUS.get(exc.code, 400),
        detail={"error": exc.code, "message": exc.message},
    )


def _existing_source(source_id: str) -> dict:
    src = mcp_sources_repo().get(source_id)
    if src is None:
        raise HTTPException(status_code=404, detail={"error": "mcp_source_not_found", "message": "Not found"})
    return src


def _view(source_id: str, row: dict | None) -> MemberAccess:
    return MemberAccess(
        source_id=source_id,
        enabled=row is not None,
        group_ids=member_access.member_access_group_ids(source_id) if row is not None else [],
        allow_writes=bool(row and row.get("allow_writes")),
        updated_by=row.get("updated_by") if row else None,
        updated_at=row.get("updated_at") if row else None,
    )


@router.get("/mcp-sources/{source_id}/member-access", response_model=MemberAccess)
async def get_mcp_source_member_access(source_id: str, user: dict = Depends(require_admin)):
    """Who an MCP source is enabled for. Groups with Member Access get every tool the source offers, including tools found when a member connects; write tools only when `allow_writes` is on."""
    _existing_source(source_id)
    return _view(source_id, member_access.require_repo().get(source_id))


@router.put(
    "/mcp-sources/{source_id}/member-access",
    response_model=MemberAccessResult,
    dependencies=[Depends(_mutable_source)],
)
async def set_mcp_source_member_access(
    source_id: str,
    payload: MemberAccessRequest,
    user: dict = Depends(require_admin),
):
    """Enable an MCP source for groups. Replaces the source's group grants with exactly `group_ids`, grants every enabled tool to them (write tools only with `allow_writes`), and lists the source's tools now if a credential is available. Members of those groups can connect before any tool exists; their first connect finds the tools."""
    src = _existing_source(source_id)
    member_access.require_repo()
    try:
        row, grants = member_access.set_member_access(
            source_id,
            group_ids=payload.group_ids,
            allow_writes=payload.allow_writes,
            actor_id=user["id"],
        )
    except member_access.MemberAccessError as exc:
        raise _http_error(exc) from None
    log_safe(
        user_id=user["id"],
        action="mcp_source.member_access.set",
        resource=f"mcp_source:{source_id}",
        params={
            "group_ids": row["group_ids"],
            "allow_writes": bool(row["allow_writes"]),
            "grants_added": grants.added,
            "grants_updated": grants.updated,
            "grants_removed": grants.removed,
        },
    )
    per_user = (src.get("scope") or "shared").lower() == "per_user"
    discovery = member_access.Discovery()
    try:
        caller_user_id = _probe_caller_user_id(src, user)
    except PerUserCredentialUnavailable as exc:
        discovery = member_access.Discovery(error=str(exc))
    else:
        if caller_user_id is not None or not per_user:
            discovery = await member_access.discover_tools(
                source_id, caller_user_id=caller_user_id, actor_id=user["id"]
            )
    return MemberAccessResult(
        access=_view(source_id, row),
        grants=MemberAccessGrantChanges(added=grants.added, updated=grants.updated, removed=grants.removed),
        discovery=MemberAccessDiscovery(
            attempted=discovery.attempted,
            listed=discovery.listed,
            registered=len(discovery.registered),
            error=discovery.error,
        ),
    )


@router.delete(
    "/mcp-sources/{source_id}/member-access",
    status_code=204,
    dependencies=[Depends(_mutable_source)],
)
async def clear_mcp_source_member_access(source_id: str, user: dict = Depends(require_admin)):
    """Stop granting this source's future tools automatically. Grants already written stay; remove them per group with the source-grant endpoints."""
    _existing_source(source_id)
    member_access.require_repo()
    try:
        removed = member_access.clear_member_access(source_id)
    except member_access.MemberAccessError as exc:
        raise _http_error(exc) from None
    log_safe(
        user_id=user["id"],
        action="mcp_source.member_access.clear",
        resource=f"mcp_source:{source_id}",
        params={"existed": removed},
    )
