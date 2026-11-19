from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field, StringConstraints

from app.api.directory import require_directory
from app.auth.access import require_admin
from src.audit_helpers import log_safe
from src.repositories import directory_repo, users_repo
from src.repositories.directory_pg import ADMIN_SOURCE, reserved_source_error
from src.user_identity import normalize_email

router = APIRouter(prefix="/api/admin/directory", tags=["admin-directory"])

RESOURCE = "directory"

_MAX_ROWS = 100_000
_MAX_LISTED_EMAILS = 200


class DirectoryRowIn(BaseModel):
    """One person as the directory has them. `unit_path` lists the units from the top of the company down to the person's own unit; `unit` alone names just that unit."""

    email: str = Field(min_length=1, max_length=320)
    unit: str | None = Field(default=None, max_length=200)
    unit_path: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] | None = (
        Field(default=None, max_length=16)
    )
    manager_email: str | None = Field(default=None, max_length=320)
    title: str | None = Field(default=None, max_length=200)
    name: str | None = Field(
        default=None,
        max_length=200,
        description="The person's name as the source has it, shown for someone whose account has no name or who has no account.",
    )


class DirectoryImport(BaseModel):
    """Every person one source knows. It replaces what an earlier import from the same source stored."""

    generated_at: datetime = Field(description="When the source produced the rows.")
    rows: list[DirectoryRowIn] = Field(max_length=_MAX_ROWS)
    dry_run: bool = Field(
        default=False,
        description="Validate the import exactly as a real one would, write nothing and answer who would be added and removed.",
    )


class DirectorySource(BaseModel):
    source: str
    generated_at: datetime
    imported_at: datetime
    imported_by: str | None
    row_count: int
    matched_count: int
    unmatched_count: int
    kind: str = "import"
    renamed_from: str | None = Field(
        default=None,
        description="The name this source had before the migration renamed it because that name became reserved.",
    )


class DirectoryImportResult(DirectorySource):
    unmatched_emails: list[str]
    added_count: int = Field(description="People the source did not hold before and holds now.")
    kept_count: int = Field(description="People the source held before and still holds.")
    removed_count: int = Field(description="People the source held before and no longer holds.")
    removed_emails: list[str] = Field(description="Their emails, sorted, at most 200.")
    removed_truncated: bool = Field(description="True when more than 200 people left and the list is cut.")
    dry_run: Literal[False] = False


class DirectoryImportDryRun(BaseModel):
    source: str
    dry_run: Literal[True] = True
    would_add: int = Field(description="People the source does not hold today and the import names.")
    would_remove: int = Field(description="People the source holds today and the import leaves out.")
    would_keep: int = Field(description="People the source holds today and the import names again.")
    unmatched_count: int = Field(description="People the import names who have no account today.")
    would_add_emails: list[str] = Field(description="Sorted, at most 200.")
    would_add_truncated: bool
    would_remove_emails: list[str] = Field(description="Sorted, at most 200.")
    would_remove_truncated: bool


class DirectorySourceRemoved(BaseModel):
    source: str
    removed_count: int
    removed_emails: list[str] = Field(description="Sorted, at most 200.")
    removed_truncated: bool


class DirectorySources(BaseModel):
    sources: list[DirectorySource]


def _clean(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


def _account_emails() -> set[str]:
    return {normalize_email(u.get("email")) for u in users_repo().list_all() if normalize_email(u.get("email"))}


def _normalized_rows(rows: list[DirectoryRowIn]) -> list[dict]:
    last_by_email: dict[str, DirectoryRowIn] = {}
    for row in rows:
        email = normalize_email(row.email)
        if email:
            last_by_email[email] = row
    normalized: list[dict] = []
    inconsistent: list[str] = []
    for email, row in last_by_email.items():
        path = [p for p in (row.unit_path or []) if p]
        unit = _clean(row.unit) or (path[-1] if path else None)
        if path and unit != path[-1]:
            inconsistent.append(email)
            continue
        normalized.append(
            {
                "email": email,
                "unit": unit,
                "unit_path": path or None,
                "manager_email": _clean(normalize_email(row.manager_email)),
                "title": _clean(row.title),
                "name": _clean(row.name),
            }
        )
    if inconsistent:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "directory_rows_inconsistent",
                "message": "For some rows `unit` is not the last level of `unit_path`; fix those rows and import again.",
                "emails": sorted(inconsistent)[:50],
            },
        )
    return normalized


def _sources_with_current_counts() -> list[dict]:
    accounts = _account_emails()
    sources, attributes = directory_repo().sources_with_attributes()
    by_source: dict[str, list[str]] = {}
    for email, attrs in attributes.items():
        by_source.setdefault(attrs["source"], []).append(email)
        if attrs["source"] != ADMIN_SOURCE and ADMIN_SOURCE in (attrs.get("filled_from") or {}).values():
            by_source.setdefault(ADMIN_SOURCE, []).append(email)
    current = []
    for row in sources:
        emails = by_source.get(row["source"], [])
        matched = sum(1 for e in emails if e in accounts)
        current.append(
            {**row, "row_count": len(emails), "matched_count": matched, "unmatched_count": len(emails) - matched}
        )
    return current


def _capped(emails: list[str]) -> tuple[list[str], bool]:
    ordered = sorted(emails)
    return ordered[:_MAX_LISTED_EMAILS], len(ordered) > _MAX_LISTED_EMAILS


@router.put("/sources/{source}", response_model=DirectoryImportResult | DirectoryImportDryRun)
def replace_directory_source(
    body: DirectoryImport,
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)] = Path(
        description="Name of the directory the rows come from, such as `hr` or `workspace`."
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
) -> DirectoryImportResult | DirectoryImportDryRun:
    """Replace what `source` knows about people with `rows`: each person's unit, the path of units above it (whose last entry must be the unit itself, else `422 directory_rows_inconsistent` names the rows), their manager's email, their title and their name. Every row is stored, keyed by email, whether or not that person has an account yet; `unmatched_emails` lists the ones without an account today, so you can tell how much of the import is visible. The answer also says how many were added (`added_count`), kept (`kept_count`) and who left: `removed_count` and `removed_emails` (sorted, at most 200, `removed_truncated` when cut) name the people the source held before and the import no longer lists. An import that names nobody with an email is refused with `409 directory_import_empty`, because it would remove everyone the source holds; remove a source on purpose with `DELETE /api/admin/directory/sources/{source}`. With `dry_run: true` the import is validated exactly the same way and nothing is written; the answer is `would_add`, `would_remove`, `would_keep`, `unmatched_count` and the sorted emails (`would_add_emails`, `would_remove_emails`, at most 200 each, with `would_add_truncated` and `would_remove_truncated`). A person appears once across all sources: the latest import that names them wins, except a person an admin corrected (source `admin`), whom no import overwrites; the name `admin` and names starting with `sync:` are reserved (`422 directory_source_reserved`). Which unit the Activity center groups people by is decided by the `instance.activity_leaderboard_teams` setting, not by whether an import exists. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    rows = _normalized_rows(body.rows)
    reserved = reserved_source_error(source)
    if reserved:
        raise HTTPException(
            status_code=422,
            detail={"error": "directory_source_reserved", "message": reserved},
        )
    if not rows:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "directory_import_empty",
                "message": (
                    f"No row names a person with an email, so importing would remove everyone {source!r} holds. "
                    f"To remove the source on purpose, use: agnes admin directory remove-source {source}"
                ),
            },
        )
    accounts = _account_emails()
    unmatched = sorted(r["email"] for r in rows if r["email"] not in accounts)
    if body.dry_run:
        incoming = {r["email"] for r in rows}
        held = set(directory_repo().source_emails(source))
        added, added_truncated = _capped(list(incoming - held))
        removed, removed_truncated = _capped(list(held - incoming))
        result = DirectoryImportDryRun(
            source=source,
            would_add=len(incoming - held),
            would_remove=len(held - incoming),
            would_keep=len(incoming & held),
            unmatched_count=len(unmatched),
            would_add_emails=added,
            would_add_truncated=added_truncated,
            would_remove_emails=removed,
            would_remove_truncated=removed_truncated,
        )
        log_safe(
            user_id=user.get("id"),
            action="directory.import_dry_run",
            resource=RESOURCE,
            params={
                "source": source,
                "would_add": result.would_add,
                "would_remove": result.would_remove,
                "would_keep": result.would_keep,
                "unmatched_count": result.unmatched_count,
            },
        )
        return result
    header = directory_repo().replace_source(
        source=source,
        generated_at=body.generated_at,
        rows=rows,
        matched_count=len(rows) - len(unmatched),
        unmatched_count=len(unmatched),
        imported_by=user.get("id"),
    )
    removed_all = header.pop("removed_emails")
    removed, removed_truncated = _capped(removed_all)
    log_safe(
        user_id=user.get("id"),
        action="directory.import",
        resource=RESOURCE,
        params={
            "source": source,
            "row_count": header["row_count"],
            "matched_count": header["matched_count"],
            "unmatched_count": header["unmatched_count"],
            "added_count": header["added_count"],
            "kept_count": header["kept_count"],
            "removed_count": len(removed_all),
        },
    )
    return DirectoryImportResult(
        **header,
        unmatched_emails=unmatched,
        removed_count=len(removed_all),
        removed_emails=removed,
        removed_truncated=removed_truncated,
    )


@router.delete("/sources/{source}", response_model=DirectorySourceRemoved)
def remove_directory_source(
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)] = Path(
        description="Name of the imported source to remove."
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
) -> DirectorySourceRemoved:
    """Remove an imported source and the people it holds, with the same effect as an import that no longer lists any of them: each person leaves the directory unless directory sync still reports them, and a field an admin corrected leaves with them. Answers `removed_count` and `removed_emails` (sorted, at most 200, `removed_truncated` when cut). `404 directory_source_not_found` for a source that does not exist or is not an import; the name `admin` and names starting with `sync:` are reserved (`422 directory_source_reserved`). While the directory is switched off on the instance it answers `409 directory_disabled`."""
    reserved = reserved_source_error(source)
    if reserved:
        raise HTTPException(
            status_code=422,
            detail={"error": "directory_source_reserved", "message": reserved},
        )
    removed = directory_repo().remove_source(source)
    if removed is None:
        raise HTTPException(
            status_code=404,
            detail={"error": "directory_source_not_found", "message": f"No imported source named {source!r}."},
        )
    emails, truncated = _capped(removed["removed_emails"])
    log_safe(
        user_id=user.get("id"),
        action="directory.source_remove",
        resource=RESOURCE,
        params={"source": source, "removed_count": len(removed["removed_emails"])},
    )
    return DirectorySourceRemoved(
        source=source,
        removed_count=len(removed["removed_emails"]),
        removed_emails=emails,
        removed_truncated=truncated,
    )


@router.get("/sources", response_model=DirectorySources)
def list_directory_sources(
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
) -> DirectorySources:
    """The sources the directory was imported from, one row each: when the source produced its rows, when they were imported, how many people it holds now and how many of them have an account today (counted at read time, so a person who signed in after the import counts as visible). While the directory is switched off on the instance it answers `409 directory_disabled`."""
    sources = [DirectorySource(**row) for row in _sources_with_current_counts()]
    log_safe(user_id=user.get("id"), action="directory.sources_read", resource=RESOURCE)
    return DirectorySources(sources=sources)
