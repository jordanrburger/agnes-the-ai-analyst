from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field, StringConstraints

from app.api.access import _reject_reserved_name, _reject_taken_name
from app.api.directory import require_directory
from app.api.people_gate import require_people
from app.auth.access import require_admin
from app.auth.group_names import GROUP_NAME_MAX_LENGTH
from app.auth.super_admin import guard_membership_change, refuse_unit_group_holding_protected_right
from src.audit_helpers import log_safe
from src.directory import unit_groups
from src.plain_text import has_visible_character
from src.repositories import unit_groups_repo, user_group_members_repo, user_groups_repo

router = APIRouter(prefix="/api/admin/unit-groups", tags=["access"])

RESOURCE = "unit_group"
UnitLevel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


def require_unit_groups() -> None:
    if not unit_groups.enabled_switch():
        raise HTTPException(
            status_code=409,
            detail={"error": "unit_groups_disabled", "message": "Unit groups are switched off on this instance."},
        )


_GATES = [Depends(require_admin), Depends(require_directory), Depends(require_people)]
_CHANGE_GATES = [*_GATES, Depends(require_unit_groups)]


class UnitGroupPreviewRequest(BaseModel):
    unit_path: list[UnitLevel] = Field(
        min_length=1, max_length=16, description="The unit as a path from the top of the company down."
    )
    include_below: bool = Field(
        default=True, description="`true`: the unit and every unit below it; `false`: that unit only."
    )


class UnitGroupPreview(BaseModel):
    unit_path: list[str]
    include_below: bool
    people: int = Field(description="People in that part of the tree who have not left.")
    would_join: int = Field(description="Accounts that would be members now.")
    without_account: int = Field(
        description="People in that part of the tree with no account yet; they join when their account pairs."
    )
    bare_unit_only: int = Field(
        default=0,
        description="People in the directory whose record names only this unit (the last level of the path) without the path above it; they are not members until the directory gives the full path.",
    )
    sample: list[str] = Field(description="At most 20 names of the accounts that would join.")


class CreateUnitGroupRequest(UnitGroupPreviewRequest):
    name: str = Field(min_length=1, max_length=GROUP_NAME_MAX_LENGTH)
    description: str | None = None


class UpdateUnitGroupRequest(BaseModel):
    unit_path: list[UnitLevel] | None = Field(default=None, min_length=1, max_length=16)
    include_below: bool | None = None
    dry_run: bool = Field(default=False, description="Answer the preview of the new unit and write nothing.")


class UnitGroupOut(BaseModel):
    id: str
    name: str
    description: str | None = None
    unit_path: list[str]
    include_below: bool
    member_count: int
    without_account: int = Field(
        default=0,
        description="People in that part of the tree with no account yet; they join when their account pairs.",
    )
    bare_unit_only: int = Field(
        default=0,
        description="People in the directory whose record names only this unit (the last level of the path) without the path above it; they are not members until the directory gives the full path.",
    )
    created_at: str | None = None
    created_by: str | None = None


class UnitGroupCreated(UnitGroupOut):
    joined: int = Field(description="Accounts that are members right after the create.")


class UnitGroupRepointed(UnitGroupOut):
    dry_run: bool = False
    preview: UnitGroupPreview | None = None
    joined: int = 0
    left: int = 0


def _preview(unit_path: list[str], include_below: bool) -> dict[str, Any]:
    found = unit_groups_repo().preview(unit_path, include_below)
    return {"unit_path": unit_path, "include_below": include_below, **found}


def _require_known_unit(preview: dict[str, Any]) -> None:
    if not preview["people"]:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "unit_group_unit_unknown",
                "message": "No person in the directory sits in that unit. Check the spelling and the path from the top.",
            },
        )


def _out(group: dict[str, Any], unit: dict[str, Any]) -> dict[str, Any]:
    found = unit_groups_repo().preview(unit["unit_path"], unit["include_below"])
    return {
        "id": group["id"],
        "name": group["name"],
        "description": group.get("description"),
        "unit_path": unit["unit_path"],
        "include_below": unit["include_below"],
        "member_count": user_group_members_repo().count_members(group["id"]),
        "without_account": found["without_account"],
        "bare_unit_only": found["bare_unit_only"],
        "created_at": str(unit["created_at"]) if unit.get("created_at") else None,
        "created_by": unit.get("created_by"),
    }


def _load(group_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    unit = unit_groups_repo().get(group_id)
    group = user_groups_repo().get(group_id) if unit else None
    if not unit or not group:
        raise HTTPException(
            status_code=404, detail={"error": "unit_group_not_found", "message": "No unit group has that id."}
        )
    return group, unit


@router.get("", response_model=list[UnitGroupOut], dependencies=_GATES)
def list_unit_groups(user: dict = Depends(require_admin)) -> list[dict[str, Any]]:
    """List the unit groups: access groups whose members follow a unit of the directory, each with its `unit_path`, `include_below` and `member_count`. While the unit groups switch is off it answers `409 unit_groups_disabled`; while the People section is off, `409 people_disabled`."""
    units = unit_groups_repo().list_all()
    groups = {g["id"]: g for g in user_groups_repo().list_all() if g["id"] in units}
    return sorted(
        (_out(groups[gid], unit) for gid, unit in units.items() if gid in groups),
        key=lambda g: (g["name"].casefold(), g["id"]),
    )


@router.get("/{group_id}", response_model=UnitGroupOut, dependencies=_GATES)
def get_unit_group(
    group_id: str = Path(description="The group id."), user: dict = Depends(require_admin)
) -> dict[str, Any]:
    """One unit group with its unit, whether units below count, and the number of accounts in it. `404 unit_group_not_found` for a group that does not follow a unit."""
    group, unit = _load(group_id)
    return _out(group, unit)


@router.post("/preview", response_model=UnitGroupPreview, dependencies=_GATES)
def preview_unit_group(body: UnitGroupPreviewRequest, user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Show who a unit group for this unit would hold, and write nothing: how many accounts would join now, a sample of at most 20 names, how many people in that part of the tree have no account yet (they join when their account pairs with the directory person), and `bare_unit_only`: how many people's records name only this unit without the path above it, so they do not join until the directory gives the full path. Only a person whose own directory record gives the unit's full path is in that part of the tree. `include_below` `true` (the default) takes the unit and every unit below it, `false` that unit only. `422 unit_group_unit_unknown` when nobody in the directory sits there."""
    preview = _preview(list(body.unit_path), body.include_below)
    _require_known_unit(preview)
    log_safe(
        user_id=user.get("id"),
        action="unit_group.previewed",
        resource=RESOURCE,
        params={
            "levels": len(body.unit_path),
            "include_below": body.include_below,
            "would_join": preview["would_join"],
        },
    )
    return preview


@router.post("", response_model=UnitGroupCreated, status_code=201, dependencies=_CHANGE_GATES)
def create_unit_group(body: CreateUnitGroupRequest, user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Create an access group from a unit of the directory. Its members are the accounts of the people whose own directory record gives a unit path in that part of the tree (the unit and every unit below it, or with `include_below` `false` that unit only); a record that names only the unit, without the path above it, does not join. They are kept in step with the directory on every import, sync, edit, departure and account pairing; a person who has left is not a member from the moment they leave, and a person without an account joins when their account pairs. Grant the group access like any other group. Its members cannot be added or removed by hand (`409 unit_group_members_managed`). `409` when the name is taken or reserved, `422 unit_group_unit_unknown` when nobody sits in that unit. Audited as `unit_group.created`."""
    name = body.name.strip()
    if not has_visible_character(name):
        raise HTTPException(status_code=400, detail="Group name is required")
    _reject_reserved_name(name)
    _reject_taken_name(name)
    unit_path = list(body.unit_path)
    preview = _preview(unit_path, body.include_below)
    _require_known_unit(preview)
    created = unit_groups_repo().create(name, body.description, unit_path, body.include_below, user.get("email"))
    group, unit = _load(created["group_id"])
    log_safe(
        user_id=user.get("id"),
        action="unit_group.created",
        resource=f"group:{group['id']}",
        params={"levels": len(unit_path), "include_below": body.include_below, "joined": created["joined"]},
    )
    return {**_out(group, unit), "without_account": preview["without_account"], "joined": created["joined"]}


@router.patch("/{group_id}", response_model=UnitGroupRepointed, dependencies=_GATES)
def repoint_unit_group(
    body: UpdateUnitGroupRequest,
    group_id: str = Path(description="The group id."),
    user: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Point a unit group at another unit, or change whether units below count, for example after the directory renamed the unit. Members are recomputed at once: people in the new part of the tree join, the others leave, and each change is recorded in `GET /api/directory/changes` (admins only). With `dry_run` it answers the `preview` of the new unit and writes nothing. Name and description change through `PATCH /api/admin/groups/{group_id}`. With super admin mode on, only a super admin re-points a group that holds rights only a super admin grants (`403 super_admin_required`), as for adding or removing its members. A unit group never holds those rights; one that does anyway is not re-pointed (`409 unit_group_protected_right`). `422 unit_group_unit_unknown`, `404 unit_group_not_found`. Audited as `unit_group.repointed`."""
    group, unit = _load(group_id)
    unit_path = list(body.unit_path) if body.unit_path is not None else unit["unit_path"]
    include_below = body.include_below if body.include_below is not None else unit["include_below"]
    preview = _preview(unit_path, include_below)
    _require_known_unit(preview)
    if body.dry_run:
        return {**_out(group, unit), "dry_run": True, "preview": preview}
    require_unit_groups()
    guard_membership_change(group, user)
    refuse_unit_group_holding_protected_right(group_id)
    moved = unit_groups_repo().repoint(group_id, unit_path, include_below)
    group, unit = _load(group_id)
    log_safe(
        user_id=user.get("id"),
        action="unit_group.repointed",
        resource=f"group:{group_id}",
        params={
            "levels": len(unit_path),
            "include_below": include_below,
            "joined": (moved or {}).get("joined", 0),
            "left": (moved or {}).get("left", 0),
        },
    )
    return {**_out(group, unit), "without_account": preview["without_account"], **(moved or {})}
