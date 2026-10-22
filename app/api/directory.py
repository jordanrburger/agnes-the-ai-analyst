from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth.dependencies import get_current_user
from src.audit_helpers import log_safe
from src.directory import resolve
from src.repositories import RequiresPostgresBackend, use_pg

router = APIRouter(prefix="/api/directory", tags=["directory"])


def require_directory() -> None:
    if not use_pg():
        raise RequiresPostgresBackend("directory")
    if not resolve.directory_enabled():
        raise HTTPException(
            status_code=409,
            detail={"error": "directory_disabled", "message": "the directory is switched off on this instance"},
        )


class DirectoryPersonCard(BaseModel):
    email: str
    user_id: str | None = None
    name: str | None = None
    in_directory: bool = Field(description="Whether an imported source knows this person.")
    unit: str | None = None
    unit_path: list[str] | None = Field(
        default=None, description="The units from the top of the company down to the person's own."
    )
    manager_email: str | None = None
    title: str | None = None
    source: str | None = None
    updated_at: datetime | None = None


class DirectoryPerson(DirectoryPersonCard):
    manager: DirectoryPersonCard | None = None
    reports: list[DirectoryPersonCard] = Field(
        default_factory=list, description="The people whose manager this person is."
    )


class DirectoryUnit(BaseModel):
    unit: str
    unit_path: list[str]
    sub_units: list[str] = Field(description="The units directly below this one, from the paths of its members.")
    member_count: int = Field(description="Everyone in this unit or below it.")
    members: list[DirectoryPersonCard] = Field(description="The people whose own unit this is.")


def _caller_email(user: Any) -> str:
    return str((user or {}).get("email") or "") if isinstance(user, dict) else ""


@router.get("/person", response_model=DirectoryPerson)
def get_directory_person(
    email: str | None = Query(default=None, max_length=320, description="Whose card; your own when left out."),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_directory),
) -> dict:
    """Where one person sits in the company, as the imported directory has it: their unit and the units above it, their manager, their title, and the people who report to them. Without `email` it is your own card. Someone with an account but no directory row answers with `in_directory: false` and empty fields; an email nobody has answers 404. Use it to tell whom to escalate to or who is in the same unit; it says nothing about what anyone may access. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    wanted = (email or "").strip() or _caller_email(user)
    found = resolve.person(wanted)
    if found is None:
        raise HTTPException(status_code=404, detail={"error": "directory_person_not_found"})
    log_safe(
        user_id=(user or {}).get("id") if isinstance(user, dict) else None,
        action="directory.person_read",
        resource="directory",
    )
    return found


@router.get("/unit", response_model=DirectoryUnit)
def get_directory_unit(
    name: str = Query(
        min_length=1,
        max_length=4000,
        description="The unit's name as the directory spells it, or its path with ` / ` between the levels.",
    ),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_directory),
) -> dict:
    """One unit of the company: its place in the tree, the units directly below it, how many people sit in it or below it, and the people whose own unit it is. `name` is the unit's name, or its path from the top with ` / ` between the levels (`Engineering / Operations`) when the same name exists in more than one branch; a bare name that matches several branches answers `409 directory_unit_ambiguous` with the paths to choose from. A name that itself contains ` / ` is tried as a literal unit name first. People imported with the unit but no path are listed under the name's only branch; a path lookup lists only the people whose path matches. A name no imported row carries answers 404. It describes the organization; it grants nothing. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    found = resolve.unit(name)
    if found is None:
        raise HTTPException(status_code=404, detail={"error": "directory_unit_not_found"})
    if "ambiguous" in found:
        raise HTTPException(status_code=409, detail={"error": "directory_unit_ambiguous", "paths": found["ambiguous"]})
    log_safe(
        user_id=(user or {}).get("id") if isinstance(user, dict) else None,
        action="directory.unit_read",
        resource="directory",
    )
    return found
