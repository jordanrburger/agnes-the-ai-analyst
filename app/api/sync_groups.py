from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import switches
from app.auth.token_scopes import SYNC_GROUPS_SCOPE, job_audit_context, require_token_scope
from src.powerbi_sync import groups as sync_groups
from src.powerbi_sync.groups import GroupMembers, GroupOutcome, SyncGroupRefused

SWITCH = "synced_row_rules"
MAX_GROUPS = 2000
MAX_MEMBERS = 20000

router = APIRouter(prefix="/api/sync/groups", tags=["sync-groups"])


class SyncGroupMembers(BaseModel):
    name: str = Field(
        ..., max_length=300, description="pbi:<model GUID>, pbi:<model GUID>::all or pbi:<model GUID>:<role>."
    )
    members: list[str] = Field(
        default_factory=list,
        max_length=MAX_MEMBERS,
        description="Entra object IDs of the people who should be in the group.",
    )
    description: str | None = Field(
        None, max_length=500, description="Shown to admins; used only when the group is created."
    )


class SyncGroupsWrite(BaseModel):
    read_at: datetime = Field(
        ..., description="When the sync read Power BI, with a time zone. Older than the last write: 409."
    )
    identity: str = Field(..., description="The linked identity the members are matched by: entra_oidc:<tenant GUID>.")
    groups: list[SyncGroupMembers] = Field(..., max_length=MAX_GROUPS)


class SyncGroupsDelete(BaseModel):
    read_at: datetime = Field(
        ..., description="When the sync read Power BI, with a time zone. Older than the last write: 409."
    )
    names: list[str] = Field(..., max_length=MAX_GROUPS)


class SyncGroupOutcome(BaseModel):
    name: str
    group_id: str | None
    created: bool
    deleted: bool
    added: int
    removed: int
    unmatched: int


class SyncGroupsResult(BaseModel):
    groups: list[SyncGroupOutcome]


class SyncGroupSummary(BaseModel):
    id: str
    name: str
    description: str | None
    model_id: str
    member_count: int


def _guard_switch() -> None:
    if not switches.switch_value(SWITCH):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "synced_row_rules_disabled",
                "message": "Groups managed by the Power BI sync are switched off.",
            },
        )


def _refusal(exc: SyncGroupRefused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"error": exc.code, "message": exc.message, **exc.extra})


def _result(outcomes: list[GroupOutcome]) -> SyncGroupsResult:
    return SyncGroupsResult(
        groups=[
            SyncGroupOutcome(
                name=o.name,
                group_id=o.group_id,
                created=o.created,
                deleted=o.deleted,
                added=len(o.added),
                removed=len(o.removed),
                unmatched=o.unmatched,
            )
            for o in outcomes
        ]
    )


def _members(payload: SyncGroupsWrite) -> list[GroupMembers]:
    return [GroupMembers(g.name, g.members, g.description) for g in payload.groups]


@router.get("", response_model=list[SyncGroupSummary])
def list_sync_groups(user: dict = Depends(require_token_scope(SYNC_GROUPS_SCOPE))):
    """The groups this service account manages for the Power BI sync, with member counts."""
    _guard_switch()
    return sync_groups.list_groups(user["id"])


@router.post("/remove-members", response_model=SyncGroupsResult)
def remove_sync_group_members(payload: SyncGroupsWrite, user: dict = Depends(require_token_scope(SYNC_GROUPS_SCOPE))):
    """Phase 1 of a sync run: remove every current member not in `members`. Never adds. One transaction."""
    _guard_switch()
    try:
        return _result(
            sync_groups.remove_members(
                user["id"], payload.read_at, payload.identity, _members(payload), job_audit_context(user)
            )
        )
    except SyncGroupRefused as exc:
        raise _refusal(exc) from exc


@router.post("/add-members", response_model=SyncGroupsResult)
def add_sync_group_members(payload: SyncGroupsWrite, user: dict = Depends(require_token_scope(SYNC_GROUPS_SCOPE))):
    """Phase 3 of a sync run, after the rules: create missing groups and add missing members. Never removes."""
    _guard_switch()
    try:
        return _result(
            sync_groups.add_members(
                user["id"], payload.read_at, payload.identity, _members(payload), job_audit_context(user)
            )
        )
    except SyncGroupRefused as exc:
        raise _refusal(exc) from exc


@router.post("/delete", response_model=SyncGroupsResult)
def delete_sync_groups(payload: SyncGroupsDelete, user: dict = Depends(require_token_scope(SYNC_GROUPS_SCOPE))):
    """Last phase of a sync run: delete groups of roles or models that are gone, with their members and grants."""
    _guard_switch()
    try:
        return _result(sync_groups.delete_groups(user["id"], payload.read_at, payload.names, job_audit_context(user)))
    except SyncGroupRefused as exc:
        raise _refusal(exc) from exc
