from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field, StringConstraints

from app.api.directory import require_directory
from app.auth.access import require_admin
from app.cursor import decode_key_cursor, encode_key_cursor, raise_invalid_cursor
from src.audit_helpers import log_safe
from src.directory.derive import HIDDEN_FIELD
from src.people.corrections import is_email_address
from src.repositories import directory_repo, users_repo
from src.repositories.directory_pg import reserved_source_error
from src.user_identity import normalize_email

router = APIRouter(prefix="/api/admin/directory", tags=["admin-directory"])

RESOURCE = "directory"

_MAX_ROWS = 100_000
_MAX_LISTED_EMAILS = 200
_ROW_FIELDS = ("unit", "unit_path", "manager_email", "title", "name")


class DirectoryRowIn(BaseModel):
    """One person as a source has them. `unit_path` lists the units from the top of the company down to the person's own unit; `unit` alone names just that unit. A key you leave out of a row means the source says nothing about that field; a key sent as `null` or empty means the source says the field is empty."""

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
    rank: int | None = Field(
        default=None, description="Position in the source order, 1 first; only imported sources have one."
    )
    version: int = Field(default=0, description="How many times the source was imported.")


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


class DirectoryRecord(BaseModel):
    source: str
    unit: str | None = None
    unit_path: list[str] | None = None
    manager_email: str | None = None
    title: str | None = None
    name: str | None = None
    filled_from: dict[str, str] | None = Field(
        default=None,
        description="Per field, the source it came from when that is not `source`; `admin` for an admin edit.",
    )
    updated_at: datetime | None = None


class DirectoryEdit(BaseModel):
    field: Literal["unit", "manager_email", "title", "name", "hidden"]
    value: Any = Field(
        description="For `unit` an object with `unit` and `unit_path`; `null` means the admin says the field is empty; `true` for `hidden`."
    )
    set_by: str | None = None
    set_at: datetime
    reason: str | None = None
    report_id: str | None = Field(default=None, description="The correction report this edit applied, if any.")


class DirectoryPersonOut(BaseModel):
    person_id: str
    email: str
    user_id: str | None = None
    status: str
    hidden: bool
    record: DirectoryRecord | None = Field(
        description="What the directory shows for the person now; `null` while the person is hidden or no source knows them."
    )
    edits: list[DirectoryEdit]


class DirectoryPersonPatch(BaseModel):
    """The fields to set as admin edits. Only the fields present in the body are touched; a present `null` is an edit that says the field is empty."""

    unit: str | None = Field(default=None, max_length=200)
    unit_path: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] | None = (
        Field(default=None, max_length=16)
    )
    manager_email: str | None = Field(default=None, max_length=320)
    title: str | None = Field(default=None, max_length=200)
    name: str | None = Field(default=None, max_length=200)
    hidden: bool | None = Field(
        default=None, description="`true` removes the person from the directory; `false` releases that edit."
    )
    reason: str | None = Field(default=None, max_length=500)


class DirectoryDifference(BaseModel):
    person_id: str
    email: str
    field: Literal["unit", "manager_email", "title", "name"]
    admin_value: Any = Field(description="What the admin edit says; a unit is its path as a list.")
    source_value: Any = Field(description="What the sources alone would give; `null` when they give no value.")
    source: str | None = Field(
        description="The source that gives `source_value`, also when it says the field is empty; `null` when no source speaks for the field."
    )


class DirectoryDifferences(BaseModel):
    data: list[DirectoryDifference]
    has_more: bool
    next_cursor: str | None = None


class DirectorySourceRank(BaseModel):
    rank: int = Field(ge=1, description="The new 1-based position among the imported sources.")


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
        spoken = row.model_fields_set
        normalized.append(
            {
                "present_fields": sorted({"unit" if f == "unit_path" else f for f in _ROW_FIELDS if f in spoken}),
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
    """Replace what `source` knows about people with `rows`: each person's unit, the path of units above it (whose last entry must be the unit itself, else `422 directory_rows_inconsistent` names the rows), their manager's email, their title and their name. Every row is stored, keyed by email, whether or not that person has an account yet; `unmatched_emails` lists the ones without an account today, so you can tell how much of the import is visible. The answer also says how many were added (`added_count`), kept (`kept_count`) and who left: `removed_count` and `removed_emails` (sorted, at most 200, `removed_truncated` when cut) name the people the source held before and the import no longer lists. An import that names nobody with an email is refused with `409 directory_import_empty`, because it would remove everyone the source holds; remove a source on purpose with `DELETE /api/admin/directory/sources/{source}`. With `dry_run: true` the import is validated exactly the same way and nothing is written; the answer is `would_add`, `would_remove`, `would_keep`, `unmatched_count` and the sorted emails (`would_add_emails`, `would_remove_emails`, at most 200 each, with `would_add_truncated` and `would_remove_truncated`). Each field of a person is decided on its own: an admin edit wins, then the first source in source order (`GET /api/admin/directory/sources`, reorder with `PATCH /api/admin/directory/sources/{source}`) that speaks for the field, then directory sync fills what is still empty. A source speaks for the fields whose key its rows carry, even when a row sends `null` for it (an empty value in a present column clears the field); a key left out of the rows says nothing, so a file with only `title` changes only titles. A new source goes last in the source order, and an import never removes or overwrites another source's data or an admin edit; the name `admin` and names starting with `sync:` are reserved (`422 directory_source_reserved`). Which unit the Activity center groups people by is decided by the `instance.activity_leaderboard_teams` setting, not by whether an import exists. While the directory is switched off on the instance it answers `409 directory_disabled`."""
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
    """Remove an imported source and the people it holds, with the same effect as an import that no longer lists any of them: each person leaves the directory unless another source, directory sync or an admin edit still holds them, and the fields the other sources speak for stay. Admin edits are never removed. The remaining sources close up the source order. Answers `removed_count` and `removed_emails` (sorted, at most 200, `removed_truncated` when cut). `404 directory_source_not_found` for a source that does not exist or is not an import; the name `admin` and names starting with `sync:` are reserved (`422 directory_source_reserved`). While the directory is switched off on the instance it answers `409 directory_disabled`."""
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
    """The sources the directory was imported from, one row each, imported sources first in source order (`rank` 1 wins a field first): when the source produced its rows, when they were imported, how many people it holds now and how many of them have an account today (counted at read time, so a person who signed in after the import counts as visible). `admin` counts the people with an admin edit. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    sources = [DirectorySource(**row) for row in directory_repo().sources_with_counts()]
    log_safe(user_id=user.get("id"), action="directory.sources_read", resource=RESOURCE)
    return DirectorySources(sources=sources)


def _person_not_found() -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={
            "error": "directory_person_not_found",
            "message": "No person in the directory has that email or id, and no account has that email.",
        },
    )


def _find_person(ref: str, *, create: bool) -> dict[str, Any]:
    repo = directory_repo()
    person = repo.resolve_person(ref)
    if person is None and create and "@" in ref and users_repo().get_by_email_ci(normalize_email(ref)) is not None:
        repo.ensure_person(ref)
        person = repo.resolve_person(ref)
    if person is None:
        raise _person_not_found()
    return person


def _person_out(person: dict[str, Any]) -> DirectoryPersonOut:
    repo = directory_repo()
    edits = repo.admin_edits([person["id"]])
    record = repo.derived_for_person(person["id"])
    return DirectoryPersonOut(
        person_id=person["id"],
        email=normalize_email(person["primary_email"]),
        user_id=person.get("user_id"),
        status=person["status"],
        hidden=any(e["field"] == HIDDEN_FIELD for e in edits),
        record=DirectoryRecord(**record) if record else None,
        edits=[DirectoryEdit(**{k: e[k] for k in DirectoryEdit.model_fields}) for e in edits],
    )


def _invalid(error: str, message: str) -> HTTPException:
    return HTTPException(status_code=422, detail={"error": error, "message": message})


def _edit_values(body: DirectoryPersonPatch) -> dict[str, Any]:
    spoken = body.model_fields_set
    values: dict[str, Any] = {}
    if {"unit", "unit_path"} & spoken:
        path = [p for p in (body.unit_path or []) if p]
        unit = _clean(body.unit) or (path[-1] if path else None)
        if path and unit != path[-1]:
            raise _invalid("directory_rows_inconsistent", "`unit` must be the last level of `unit_path`.")
        values["unit"] = {"unit": unit, "unit_path": path or None}
    if "manager_email" in spoken:
        manager = _clean(normalize_email(body.manager_email)) if body.manager_email is not None else None
        if manager is not None and not is_email_address(manager):
            raise _invalid("directory_manager_invalid", "`manager_email` must be an email address.")
        values["manager_email"] = manager
    for name in ("title", "name"):
        if name in spoken:
            values[name] = _clean(getattr(body, name))
    if body.hidden is not None:
        values[HIDDEN_FIELD] = body.hidden
    if not values:
        raise _invalid(
            "directory_person_nothing_to_set",
            "Send at least one of unit, unit_path, manager_email, title, name or hidden.",
        )
    return values


@router.patch("/people/{person}", response_model=DirectoryPersonOut)
def set_directory_person(
    body: DirectoryPersonPatch,
    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)] = Path(
        description="The person's email or directory person id."
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
) -> DirectoryPersonOut:
    """Set fields of one person directly as admin edits: `unit` and `unit_path` (the path from the top of the company down, whose last level is the unit), `manager_email`, `title`, `name`, and `hidden` (`true` removes the person from the directory, `false` releases that edit). Only the fields present in the body are set; a present `null` is an edit saying the field is empty. `reason` (at most 500 characters) is stored with each edit. Per field, an admin edit wins; otherwise the first source in source order that speaks for the field (a column present in its rows, even when a cell is empty) wins; otherwise directory sync fills what is still empty. An admin edit survives every import and sync, and stays until released with `DELETE /api/admin/directory/people/{person}/edits/{field}`. `{person}` is an email or a person id; an email nobody in the directory has is accepted when an account has it, otherwise `404 directory_person_not_found`. `422 directory_manager_invalid`, `422 directory_rows_inconsistent`, `422 directory_person_nothing_to_set`. Answers the person's `record` as the directory shows it now plus all their `edits`. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    found = _find_person(person, create=True)
    values = _edit_values(body)
    directory_repo().set_admin_edits(found["id"], values, set_by=user.get("id"), reason=_clean(body.reason))
    log_safe(
        user_id=user.get("id"),
        action="directory.person_set",
        resource=RESOURCE,
        params={"person_id": found["id"], "fields": sorted(values)},
    )
    return _person_out(found)


@router.delete("/people/{person}/edits/{field}", response_model=DirectoryPersonOut)
def release_directory_edit(
    field: Literal["unit", "manager_email", "title", "name", "hidden"],
    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)] = Path(
        description="The person's email or directory person id."
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
) -> DirectoryPersonOut:
    """Release one admin edit of a person, so the field follows the sources again: the first source in source order that speaks for it, then directory sync. `{person}` is an email or a person id (`404 directory_person_not_found`); `404 directory_edit_not_found` when the person has no admin edit of that field. Answers the person's `record` as the directory shows it now plus the `edits` that remain. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    found = _find_person(person, create=False)
    if not directory_repo().release_admin_edit(found["id"], field):
        raise HTTPException(
            status_code=404,
            detail={"error": "directory_edit_not_found", "message": f"This person has no admin edit of {field!r}."},
        )
    log_safe(
        user_id=user.get("id"),
        action="directory.edit_release",
        resource=RESOURCE,
        params={"person_id": found["id"], "field": field},
    )
    return _person_out(found)


@router.get("/differences", response_model=DirectoryDifferences)
def list_directory_differences(
    limit: int = Query(default=100, ge=1, le=200),
    cursor: str | None = Query(default=None, description="`next_cursor` of the previous page."),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
) -> DirectoryDifferences:
    """The admin edits whose value differs from what the sources alone would give, by email and field, a page of `limit` (at most 200) paged by `cursor` from `next_cursor`. Each item has the person, the `field`, the `admin_value`, the `source_value` the sources give without the edit (`null` when they give no value) and the `source` that gives it (`null` when no source speaks for the field). Release an edit with `DELETE /api/admin/directory/people/{person}/edits/{field}` to take the source value. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    try:
        after = decode_key_cursor(cursor, parts=2)
    except ValueError:
        raise_invalid_cursor()
    items, has_more = directory_repo().differences(limit, after)
    log_safe(user_id=user.get("id"), action="directory.differences_read", resource=RESOURCE)
    return DirectoryDifferences(
        data=[DirectoryDifference(**item) for item in items],
        has_more=has_more,
        next_cursor=encode_key_cursor([items[-1]["email"], items[-1]["field"]]) if has_more and items else None,
    )


@router.patch("/sources/{source}", response_model=DirectorySources)
def rank_directory_source(
    body: DirectorySourceRank,
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)] = Path(
        description="Name of the imported source to move."
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
) -> DirectorySources:
    """Move an imported source to a position in the source order (1 is first): the source in front wins a field before the ones behind it. Per field, an admin edit wins; otherwise the first source in source order that speaks for the field (a column present in its rows, even when a cell is empty) wins; otherwise directory sync fills what is still empty. The other sources close up around it; a position past the last one means last. `404 directory_source_not_found` for a source that does not exist or is not an import; the name `admin` and names starting with `sync:` are reserved (`422 directory_source_reserved`). Answers the sources in their new order. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    reserved = reserved_source_error(source)
    if reserved:
        raise HTTPException(
            status_code=422,
            detail={"error": "directory_source_reserved", "message": reserved},
        )
    if not directory_repo().set_source_rank(source, body.rank):
        raise HTTPException(
            status_code=404,
            detail={"error": "directory_source_not_found", "message": f"No imported source named {source!r}."},
        )
    log_safe(
        user_id=user.get("id"),
        action="directory.source_rank",
        resource=RESOURCE,
        params={"source": source, "rank": body.rank},
    )
    return DirectorySources(sources=[DirectorySource(**row) for row in directory_repo().sources_with_counts()])
