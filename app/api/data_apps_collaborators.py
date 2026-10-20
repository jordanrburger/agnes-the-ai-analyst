from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.data_apps import (
    _feature_gate,
    _get_row_or_404,
    _require_app_editor,
)
from app.auth.access import can_access
from app.auth.dependencies import get_current_user, reject_keboola_header_credential
from app.auth.session_principal import PRINCIPAL_TYPES
from src.audit_helpers import log_safe
from src.data_apps.identity import data_identity_of
from src.grant_scopes import EVERYONE_TARGET_ID, group_ids_for_resource
from src.repositories import data_app_collaborators_repo, user_groups_repo, users_repo
from src.service_accounts import HUMAN_KIND

router = APIRouter(prefix="/api/data-apps", tags=["data-apps"])


class CollaboratorPrincipal(BaseModel):
    type: Literal["user", "group"]
    id: str = Field(min_length=1, max_length=320)


class SetCollaboratorsRequest(BaseModel):
    principals: list[CollaboratorPrincipal] = Field(default_factory=list, max_length=200)
    confirm_owner_data_access: bool = False


class CollaboratorOut(BaseModel):
    type: Literal["user", "group"]
    id: str
    email: str | None = None
    name: str | None = None
    role: str
    granted_by: str
    granted_at: str | None = None


class CollaboratorsOut(BaseModel):
    collaborators: list[CollaboratorOut]


def _refuse_restricted(user: Any) -> None:
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail="forbidden")


def _resolve_user(raw: str, owner_id: str) -> str:
    ref = raw.strip()
    row = users_repo().get_by_email_ci(ref) if "@" in ref else users_repo().get_by_id(ref)
    if row is None or (row.get("kind") or HUMAN_KIND) != HUMAN_KIND or row.get("active") is False:
        raise HTTPException(status_code=422, detail={"error": "unknown_user", "email": ref})
    if str(row["id"]) == str(owner_id):
        raise HTTPException(status_code=422, detail={"error": "owner_cannot_collaborate", "email": ref})
    return str(row["id"])


def _principal_holds_authoring(principal_type: str, principal_id: str) -> bool:
    resource = "data_app_authoring"
    if principal_type == "user":
        return can_access(principal_id, resource, resource)
    holders = group_ids_for_resource(resource, resource)
    return principal_id in holders or EVERYONE_TARGET_ID in holders


def _resolve_group(raw: str) -> str:
    ref = raw.strip()
    repo = user_groups_repo()
    row = repo.get(ref) or repo.get_by_name(ref)
    if row is None:
        raise HTTPException(status_code=422, detail={"error": "unknown_group", "group": ref})
    if row.get("is_system"):
        raise HTTPException(status_code=422, detail={"error": "group_not_allowed", "group": row["name"]})
    return str(row["id"])


def _serialize(rows: list[dict]) -> list[dict]:
    user_ids = [r["principal_id"] for r in rows if r["principal_type"] == "user"]
    users = {uid: users_repo().get_by_id(uid) or {} for uid in user_ids}
    out = []
    for r in rows:
        if r["principal_type"] == "user":
            u = users.get(r["principal_id"], {})
            email, name = u.get("email"), u.get("name")
        else:
            g = user_groups_repo().get(r["principal_id"]) or {}
            email, name = None, g.get("name")
        granted_at = r.get("granted_at")
        out.append(
            {
                "type": r["principal_type"],
                "id": r["principal_id"],
                "email": email,
                "name": name,
                "role": r["role"],
                "granted_by": r["granted_by"],
                "granted_at": granted_at.isoformat() if granted_at is not None else None,
            }
        )
    return out


@router.get("/{slug}/collaborators", response_model=CollaboratorsOut)
def list_data_app_collaborators(slug: str, user: dict = Depends(get_current_user)):
    """The people and groups who can change this app (owner, Admin or a collaborator may read)."""
    _feature_gate()
    _refuse_restricted(user)
    row = _get_row_or_404(slug)
    _require_app_editor(user, row)
    return {"collaborators": _serialize(data_app_collaborators_repo().list_for_app(row["id"]))}


@router.put(
    "/{slug}/collaborators",
    response_model=CollaboratorsOut,
    dependencies=[Depends(reject_keboola_header_credential)],
)
def set_data_app_collaborators(slug: str, payload: SetCollaboratorsRequest, user: dict = Depends(get_current_user)):
    """Replace the app's collaborators with the listed users and groups — owner, Admin or a collaborator.

    A collaborator can change the app (deploy, settings, secrets, files, tables), share it and manage
    collaborators, but never delete it. On an app whose data identity is ``owner`` its
    code runs with the owner's data access, so adding a collaborator needs ``confirm_owner_data_access``
    (409 ``collaborator_needs_confirmation`` otherwise).
    """
    _feature_gate()
    _refuse_restricted(user)
    row = _get_row_or_404(slug)
    _require_app_editor(user, row)
    if row.get("is_draft"):
        raise HTTPException(status_code=400, detail="draft_has_no_collaborators")
    wanted: list[tuple[str, str]] = []
    for principal in payload.principals:
        resolved = (
            _resolve_user(principal.id, row["owner_user_id"])
            if principal.type == "user"
            else _resolve_group(principal.id)
        )
        if (principal.type, resolved) not in wanted:
            wanted.append((principal.type, resolved))
    repo = data_app_collaborators_repo()
    current = {(r["principal_type"], r["principal_id"]) for r in repo.list_for_app(row["id"])}
    newly_added = [p for p in wanted if p not in current]
    if row.get("repo_mode") == "linked":
        lacking = [(t, i) for t, i in newly_added if not _principal_holds_authoring(t, i)]
        if lacking:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "collaborator_needs_authoring",
                    "message": (
                        "A collaborator on a linked app must be able to build apps. Grant the "
                        "app-authoring capability to these people or groups first."
                    ),
                    "principals": [{"type": t, "id": i} for t, i in lacking],
                },
            )
    owner_mode_exposed = row.get("repo_mode") != "linked" and data_identity_of(row) == "owner" and bool(newly_added)
    if owner_mode_exposed and not payload.confirm_owner_data_access:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "collaborator_needs_confirmation",
                "message": (
                    "This app runs with its owner's data access. A collaborator can deploy their own code "
                    "to it and so read, and publish to its viewers, any data the owner can reach. "
                    "Resend with confirm_owner_data_access=true to add them, or switch the app to "
                    "data_identity='viewer' first."
                ),
                "new_principals": [{"type": t, "id": i} for t, i in newly_added],
            },
        )
    added, removed = repo.replace_for_app(row["id"], wanted, user["id"])
    if added:
        log_safe(
            user_id=user["id"],
            action="data_app.collaborator_add",
            resource=f"data_app:{slug}",
            params={
                "principals": [{"type": t, "id": i} for t, i in added],
                "confirm_owner_data_access": bool(owner_mode_exposed and payload.confirm_owner_data_access),
            },
        )
    if removed:
        log_safe(
            user_id=user["id"],
            action="data_app.collaborator_remove",
            resource=f"data_app:{slug}",
            params={"principals": [{"type": t, "id": i} for t, i in removed]},
        )
    return {"collaborators": _serialize(repo.list_for_app(row["id"]))}
