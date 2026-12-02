from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import switches
from app.auth import sso_presets
from app.auth.group_names import GROUP_NAME_MAX_LENGTH, find_name_clash
from app.auth.super_admin import is_reserved_group_name
from app.auth.token_scopes import OWN_GROUPS_SCOPE, USER_LOOKUP_SCOPE, job_audit_context, require_token_scope
from src import owned_groups
from src.audit_helpers import log_safe
from src.plain_text import has_visible_character
from src.repositories import user_lookup_repo
from src.service_accounts import SERVICE_ACCOUNTS_V2_SWITCH

MAX_LOOKUP_VALUES = 1000

router = APIRouter(tags=["own-groups"])


class OwnGroupCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=GROUP_NAME_MAX_LENGTH)
    description: str | None = Field(None, max_length=500)


class OwnGroup(BaseModel):
    id: str
    name: str
    description: str | None
    member_count: int = 0


class OwnGroupMembers(BaseModel):
    user_ids: list[str] = Field(default_factory=list, max_length=owned_groups.MAX_MEMBERS_PER_CALL)


class OwnGroupMemberList(BaseModel):
    user_ids: list[str] = Field(default_factory=list)


class OwnGroupMembersResult(BaseModel):
    added: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list, description="Ids that are not an active person's account.")


class UserLookup(BaseModel):
    by: Literal["id", "email", "identity"]
    identity: str | None = Field(
        None,
        description="With by=identity: the linked identity, <provider type>:<the SSO provider's tenant or issuer>.",
    )
    values: list[str] = Field(..., max_length=MAX_LOOKUP_VALUES)


class UserLookupResult(BaseModel):
    matches: dict[str, str] = Field(..., description="Each value that matched one active person, to that user's id.")


def _linked_identity(value: str | None) -> tuple[str, str]:
    provider_type, sep, realm = str(value or "").strip().partition(":")
    error = sso_presets.realm_error(provider_type, realm) if sep else "the separator ':' is missing"
    if error:
        message = f"identity must be '<provider type>:<the SSO provider's tenant or issuer>': {error}"
        raise HTTPException(status_code=422, detail={"code": "identity_invalid", "message": message})
    return provider_type, sso_presets.normalize_realm(provider_type, realm)


def _guard_switch() -> None:
    if not switches.switch_value(owned_groups.SWITCH):
        raise HTTPException(
            status_code=409,
            detail={"code": "owned_groups_disabled", "message": "Owned groups are switched off."},
        )


def _not_found(group_id: str) -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "group_not_found", "message": f"No group {group_id!r}."})


manage_own_groups = require_token_scope(OWN_GROUPS_SCOPE)
look_up_users = require_token_scope(USER_LOOKUP_SCOPE)


@router.get("/api/own-groups", response_model=list[OwnGroup])
def list_own_groups(user: dict = Depends(manage_own_groups)):
    """The owned groups this service account owns, with member counts."""
    _guard_switch()
    return owned_groups.list_owned(user["id"])


@router.post("/api/own-groups", response_model=OwnGroup, status_code=201)
def create_own_group(payload: OwnGroupCreate, user: dict = Depends(manage_own_groups)):
    """Create an owned group this service account owns; 409 when a group of that name exists."""
    _guard_switch()
    name = payload.name.strip()
    if not has_visible_character(name):
        raise HTTPException(status_code=422, detail={"code": "group_name_blank", "message": "The group name is blank."})
    if is_reserved_group_name(name):
        raise HTTPException(
            status_code=409, detail={"code": "group_name_reserved", "message": f"The name {name!r} is reserved."}
        )
    taken = HTTPException(
        status_code=409, detail={"code": "group_name_taken", "message": f"A group named {name!r} exists."}
    )
    if find_name_clash(name):
        raise taken
    try:
        group = owned_groups.create(name, payload.description, user["id"], user, job_audit_context(user))
    except owned_groups.GroupNameTaken as exc:
        raise taken from exc
    return OwnGroup(id=group["id"], name=group["name"], description=group.get("description"))


@router.get("/api/own-groups/{group_id}/members", response_model=OwnGroupMemberList)
def list_own_group_members(group_id: str, user: dict = Depends(manage_own_groups)):
    """The user ids in one of this account's groups."""
    _guard_switch()
    try:
        return OwnGroupMemberList(user_ids=owned_groups.members(group_id, user["id"]))
    except owned_groups.OwnedGroupNotFound as exc:
        raise _not_found(group_id) from exc


@router.post("/api/own-groups/{group_id}/members/add", response_model=OwnGroupMembersResult)
def add_own_group_members(group_id: str, payload: OwnGroupMembers, user: dict = Depends(manage_own_groups)):
    """Add people by user id; never removes. Ids of service accounts, deactivated or unknown accounts are skipped."""
    _guard_switch()
    try:
        outcome = owned_groups.add_members(group_id, user["id"], payload.user_ids, job_audit_context(user))
    except owned_groups.OwnedGroupNotFound as exc:
        raise _not_found(group_id) from exc
    return OwnGroupMembersResult(added=outcome.added, skipped=outcome.skipped)


@router.post("/api/own-groups/{group_id}/members/remove", response_model=OwnGroupMembersResult)
def remove_own_group_members(group_id: str, payload: OwnGroupMembers, user: dict = Depends(manage_own_groups)):
    """Remove people by user id; never adds."""
    _guard_switch()
    try:
        outcome = owned_groups.remove_members(group_id, user["id"], payload.user_ids, job_audit_context(user))
    except owned_groups.OwnedGroupNotFound as exc:
        raise _not_found(group_id) from exc
    return OwnGroupMembersResult(removed=outcome.removed)


@router.delete("/api/own-groups/{group_id}", status_code=204)
def delete_own_group(group_id: str, user: dict = Depends(manage_own_groups)):
    """Delete one of this account's groups with its members and grants. Rules that name it stay."""
    _guard_switch()
    try:
        owned_groups.delete(group_id, user["id"], job_audit_context(user))
    except owned_groups.OwnedGroupNotFound as exc:
        raise _not_found(group_id) from exc


@router.post("/api/users/lookup", response_model=UserLookupResult)
def lookup_users(payload: UserLookup, user: dict = Depends(look_up_users)):
    """Find active people by exact id, email or linked identity; returns their user ids only."""
    if not switches.switch_value(SERVICE_ACCOUNTS_V2_SWITCH):
        raise HTTPException(
            status_code=409,
            detail={"code": "service_accounts_v2_disabled", "message": "Service accounts v2 are switched off."},
        )
    repo = user_lookup_repo()
    if payload.by == "id":
        matches = repo.by_id(payload.values)
    elif payload.by == "email":
        matches = repo.by_email(payload.values)
    else:
        provider_type, realm = _linked_identity(payload.identity)
        ignore_case = sso_presets.realm_ignores_case(provider_type)
        matches = repo.by_identity(provider_type, realm, payload.values, ignore_case=ignore_case)
    log_safe(
        user_id=user["id"],
        action="user.lookup",
        resource=f"user:{user['id']}",
        params={"by": payload.by, "count": len(payload.values), "matched": len(matches), **job_audit_context(user)},
    )
    return UserLookupResult(matches=matches)
