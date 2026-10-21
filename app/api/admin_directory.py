from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field, StringConstraints

from app.auth.access import require_admin
from src.audit_helpers import log_safe
from src.repositories import RequiresPostgresBackend, directory_repo, use_pg, users_repo
from src.user_identity import normalize_email

router = APIRouter(prefix="/api/admin/directory", tags=["admin-directory"])

RESOURCE = "directory"

_MAX_ROWS = 100_000


def _directory_pg_gate() -> None:
    if not use_pg():
        raise RequiresPostgresBackend("directory")


class DirectoryRowIn(BaseModel):
    """One person as the directory has them. `unit_path` lists the units from the top of the company down to the person's own unit; `unit` alone names just that unit."""

    email: str = Field(min_length=1, max_length=320)
    unit: str | None = Field(default=None, max_length=200)
    unit_path: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] | None = (
        Field(default=None, max_length=16)
    )
    manager_email: str | None = Field(default=None, max_length=320)
    title: str | None = Field(default=None, max_length=200)


class DirectoryImport(BaseModel):
    """Every person one source knows. It replaces what an earlier import from the same source stored."""

    generated_at: datetime = Field(description="When the source produced the rows.")
    rows: list[DirectoryRowIn] = Field(max_length=_MAX_ROWS)


class DirectorySource(BaseModel):
    source: str
    generated_at: datetime
    imported_at: datetime
    imported_by: str | None
    row_count: int
    matched_count: int
    unmatched_count: int


class DirectoryImportResult(DirectorySource):
    unmatched_emails: list[str]


class DirectorySources(BaseModel):
    sources: list[DirectorySource]


def _clean(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


def _account_emails() -> set[str]:
    return {normalize_email(u.get("email")) for u in users_repo().list_all() if normalize_email(u.get("email"))}


def _normalized_rows(rows: list[DirectoryRowIn]) -> list[dict]:
    by_email: dict[str, dict] = {}
    for row in rows:
        email = normalize_email(row.email)
        if not email:
            continue
        path = [p for p in (row.unit_path or []) if p]
        by_email[email] = {
            "email": email,
            "unit": _clean(row.unit) or (path[-1] if path else None),
            "unit_path": path or None,
            "manager_email": _clean(normalize_email(row.manager_email)),
            "title": _clean(row.title),
        }
    return list(by_email.values())


@router.put("/sources/{source}", response_model=DirectoryImportResult)
def replace_directory_source(
    body: DirectoryImport,
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)] = Path(
        description="Name of the directory the rows come from, such as `hr` or `workspace`."
    ),
    user: dict = Depends(require_admin),
    _pg: None = Depends(_directory_pg_gate),
) -> DirectoryImportResult:
    """Replace what `source` knows about people with `rows`: each person's unit, the path of units above it, their manager's email and their title. Every row is stored, keyed by email, whether or not that person has an account yet; `unmatched_emails` lists the ones without an account today, so you can tell how much of the import is visible. A person appears once across all sources: the latest import that names them wins. Which unit the Activity center groups people by is decided by the `instance.activity_leaderboard_teams` setting, not by whether an import exists."""
    rows = _normalized_rows(body.rows)
    accounts = _account_emails()
    unmatched = sorted(r["email"] for r in rows if r["email"] not in accounts)
    header = directory_repo().replace_source(
        source=source,
        generated_at=body.generated_at,
        rows=rows,
        matched_count=len(rows) - len(unmatched),
        unmatched_count=len(unmatched),
        imported_by=user.get("id"),
    )
    log_safe(
        user_id=user.get("id"),
        action="directory.import",
        resource=RESOURCE,
        params={
            "source": source,
            "row_count": header["row_count"],
            "matched_count": header["matched_count"],
            "unmatched_count": header["unmatched_count"],
        },
    )
    return DirectoryImportResult(**header, unmatched_emails=unmatched)


@router.get("/sources", response_model=DirectorySources)
def list_directory_sources(
    user: dict = Depends(require_admin),
    _pg: None = Depends(_directory_pg_gate),
) -> DirectorySources:
    """The sources the directory was imported from, one row each: when the source produced its rows, when they were imported, how many there are and how many belong to a person with an account."""
    sources = [DirectorySource(**row) for row in directory_repo().list_sources()]
    log_safe(user_id=user.get("id"), action="directory.sources_read", resource=RESOURCE)
    return DirectorySources(sources=sources)
