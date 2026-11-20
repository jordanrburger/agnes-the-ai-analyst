from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.api.admin_directory_sources import main_source_http
from app.api.directory import require_directory
from app.api.people_gate import require_people
from app.auth.access import require_admin
from app.auth.super_admin import guard_unit_group_members
from app.cursor import decode_key_cursor, encode_key_cursor, raise_invalid_cursor
from src.audit_helpers import log_safe
from src.directory.derive import HELD_FIELD, HIDDEN_FIELD, IGNORED_FIELD
from src.directory.import_parse import ImportParseError, validate_columns
from src.directory.main_source import MainSourceError
from src.directory.unmatched import Kind as UnmatchedKind
from src.directory.unmatched import Provider as UnmatchedProvider
from src.directory.unmatched import Reason as UnmatchedReason
from src.people.corrections import is_email_address
from src.repositories import directory_imports_repo, directory_repo, users_repo
from src.repositories.directory_pg import reserved_source_error
from src.user_identity import normalize_email

router = APIRouter(
    prefix="/api/admin/directory",
    tags=["admin-directory"],
    dependencies=[Depends(require_admin), Depends(guard_unit_group_members)],
)

RESOURCE = "directory"

_MAX_ROWS = 100_000
_MAX_LISTED_EMAILS = 200
_ROW_FIELDS = ("unit", "unit_path", "manager_email", "title", "name")


class DirectoryRowIn(BaseModel):
    """One person as a source has them. `unit_path` lists the units from the top of the company down to the person's own unit; `unit` alone names just that unit. A key you leave out of a row means the source says nothing about that field; a key sent as `null` or empty means the source says the field is empty. Other keys, such as `department` or a header you map with `columns`, are kept and read by the same column mapping as a CSV file."""

    model_config = ConfigDict(extra="allow")

    email: str | None = Field(default=None, min_length=1, max_length=320)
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
    """Every person one source knows. In the default mode `replace` it replaces what an earlier import from the same source stored."""

    generated_at: datetime | None = Field(
        default=None,
        description="When the source produced the rows, read as UTC when it has no offset; the time of the request when left out.",
    )
    rows: list[DirectoryRowIn] | None = Field(
        default=None, max_length=_MAX_ROWS, description="The rows. Send `rows` or `csv`, not both."
    )
    csv: str | None = Field(
        default=None, description="The text of a CSV file with a header row, read on the server like `rows`."
    )
    columns: dict[str, str | None] | None = Field(
        default=None,
        description="Map from a CSV header to a field, or to `null` to leave the column out; the source's saved map when left out.",
    )
    unit_path_separator: str | None = Field(
        default=None, max_length=8, description="Splits a `unit_path` cell of the CSV into levels; `/` when left out."
    )
    dry_run: bool = Field(
        default=False,
        description="Plan the import exactly as a real one would, write nothing and answer who would be added and removed.",
    )
    mode: Literal["replace", "upsert", "delete"] = Field(
        default="replace",
        description="`replace`: the rows are everyone the source holds. `upsert`: add or update these people, keep the rest. `delete`: remove the people these rows name from this source only.",
    )
    accept: list[str] = Field(
        default_factory=list,
        max_length=8,
        description="Guard codes to accept, for example `mass_removal`; a guard that trips and is not listed refuses the import.",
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
    columns: dict[str, str | None] | None = Field(
        default=None,
        description="The saved map from a file header to a field (`null`: left out), used when an upload names none.",
    )
    stale_after_hours: int | None = Field(
        default=None, description="Hours after the last import when the source counts as stale; `null` means never."
    )
    stale: bool = Field(
        default=False, description="Whether the source was last imported longer ago than `stale_after_hours`."
    )
    mass_removal_threshold: int | None = Field(
        default=None,
        description="Percent of the source's people an import may remove before the `mass_removal` guard trips; `null` means 20.",
    )
    main: bool = Field(default=False, description="Whether this is the main source.")
    held_empty: list[str] = Field(
        default_factory=list, description="Fields the source holds even when it sends them empty."
    )


class ImportGuard(BaseModel):
    code: str
    message: str
    accept: str = Field(description="The value to pass in `accept` to import anyway.")
    detail: dict[str, Any] = Field(default_factory=dict)


class ImportNotice(BaseModel):
    code: str
    message: str
    detail: dict[str, Any] = Field(default_factory=dict)


class DirectoryImportResult(DirectorySource):
    plan_id: str = Field(description="The import plan this import applied; see `GET /sources/{source}/imports/{id}`.")
    no_change: bool = Field(default=False, description="True when the import changed nothing and wrote nothing.")
    notices: list[ImportNotice] = Field(default_factory=list)
    unmatched_emails: list[str]
    added_count: int = Field(description="People the source did not hold before and holds now.")
    kept_count: int = Field(description="People the source held before and still holds.")
    removed_count: int = Field(description="People the source held before and no longer holds.")
    removed_emails: list[str] = Field(description="Their emails, sorted, at most 200.")
    removed_truncated: bool = Field(description="True when more than 200 people left and the list is cut.")
    dry_run: Literal[False] = False


class DirectoryJobImportResult(DirectorySource):
    plan_id: str
    no_change: bool = False
    added_count: int
    kept_count: int
    removed_count: int


class DirectoryImportDryRun(BaseModel):
    source: str
    dry_run: Literal[True] = True
    plan_id: str = Field(
        description="The plan this dry run made; apply it with `POST /sources/{source}/imports/{id}/apply`."
    )
    guards: list[ImportGuard] = Field(default_factory=list, description="Guards that would refuse the import.")
    notices: list[ImportNotice] = Field(default_factory=list)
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
    plan_id: str | None = Field(
        default=None,
        description="The removal plan, applied at once; revert it with `POST /sources/{source}/imports/{id}/revert`. `null` for a SCIM source, whose removal cannot be reverted.",
    )
    removed_count: int
    removed_emails: list[str] = Field(description="Sorted, at most 200.")
    removed_truncated: bool


class RemovedDirectorySource(BaseModel):
    source: str
    plan_id: str = Field(description="The import that removed the source; revert it to bring the source back.")
    removed_at: datetime | None = None


class DirectorySources(BaseModel):
    sources: list[DirectorySource]
    removed: list[RemovedDirectorySource] = Field(
        default_factory=list,
        description="Sources that were removed and whose removal can still be reverted from their history.",
    )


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
    field: Literal["unit", "manager_email", "title", "name", "hidden", "included", "ignored"]
    value: Any = Field(
        description="For `unit` an object with `unit` and `unit_path`; `null` means the admin says the field is empty; `true` for `hidden`."
    )
    set_by: str | None = None
    set_at: datetime
    reason: str | None = None
    report_id: str | None = Field(default=None, description="The correction report this edit applied, if any.")


class DirectoryLinkedRecord(BaseModel):
    id: str = Field(description="The `id` the unmatched list gave this record; pass it as `unmatched_id` to unlink.")
    source: str
    external_id: str
    email: str


class DirectoryPersonOut(BaseModel):
    person_id: str
    email: str
    user_id: str | None = None
    status: str
    hidden: bool
    included: bool = Field(
        default=False, description="Whether an admin added this person to the directory from Only in Okta."
    )
    ignored: bool = Field(default=False, description="Whether an admin ignored this person in Only in Okta.")
    record: DirectoryRecord | None = Field(
        description="What the directory shows for the person now; `null` while the person is hidden or no source knows them."
    )
    edits: list[DirectoryEdit]
    aliases: list[str] = Field(
        default_factory=list, description="Other addresses that reach this person: a former email, a provider's alias."
    )
    linked: list[DirectoryLinkedRecord] = Field(
        default_factory=list, description="Provider records an admin linked to this person from the unmatched list."
    )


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
    included: bool | None = Field(
        default=None,
        description="`true` adds a person only an identity provider lists to the directory; `false` releases that.",
    )
    ignored: bool | None = Field(
        default=None,
        description="`true` ignores a person only an identity provider lists, until the provider changes what it says; `false` releases that.",
    )
    left: bool | None = Field(
        default=None,
        description="`true` marks a person an admin keeps in the directory as having left; `false` takes the mark back.",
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


class DirectorySourcePatch(BaseModel):
    """Settings of one imported source. Only the fields present in the body are changed; a present `null` clears `columns`, `stale_after_hours` or `mass_removal_threshold`."""

    rank: int | None = Field(default=None, ge=1, description="The new 1-based position among the imported sources.")
    columns: dict[str, str | None] | None = Field(
        default=None,
        description="Map from a file header (any case) to `email`, `unit`, `unit_path`, `manager_email`, `title` or `name`, or `null` to leave the column out.",
    )
    stale_after_hours: int | None = Field(default=None, ge=1, le=2160)
    mass_removal_threshold: int | None = Field(
        default=None,
        ge=1,
        le=100,
        description="Percent of the source's people an import may remove before it is refused.",
    )
    held_empty: list[Literal["unit", "manager_email", "title", "name"]] | None = Field(
        default=None,
        max_length=4,
        description="Fields the source holds even when it sends them empty, so an empty value does not fall through to the next source.",
    )


def _capped(emails: list[str]) -> tuple[list[str], bool]:
    ordered = sorted(emails)
    return ordered[:_MAX_LISTED_EMAILS], len(ordered) > _MAX_LISTED_EMAILS


@router.get("/sources", response_model=DirectorySources)
def list_directory_sources(
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
) -> DirectorySources:
    """The sources the directory was imported from, one row each, imported sources first in source order (`rank` 1 wins a field first): when the source produced its rows, when they were imported, how many people it holds now and how many of them have an account today (counted at read time, so a person who signed in after the import counts as visible). `admin` counts the people with an admin edit. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    sources = current_sources()
    log_safe(user_id=user.get("id"), action="directory.sources_read", resource=RESOURCE)
    removed = [RemovedDirectorySource(**r) for r in directory_imports_repo().removed_sources()]
    return DirectorySources(sources=sources, removed=removed)


def _stale(row: dict[str, Any]) -> bool:
    hours = row.get("stale_after_hours")
    imported_at = row.get("imported_at")
    if not hours or row.get("kind") != "import" or not isinstance(imported_at, datetime):
        return False
    stamp = imported_at if imported_at.tzinfo else imported_at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - stamp > timedelta(hours=hours)


def current_sources() -> list[DirectorySource]:
    return [DirectorySource(**{**row, "stale": _stale(row)}) for row in directory_repo().sources_with_counts()]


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
    all_edits = repo.admin_edits([person["id"]])
    edits = [e for e in all_edits if e["field"] not in (HELD_FIELD, IGNORED_FIELD)]
    record = repo.derived_for_person(person["id"])
    return DirectoryPersonOut(
        person_id=person["id"],
        email=normalize_email(person["primary_email"]),
        user_id=person.get("user_id"),
        status=person["status"],
        hidden=any(e["field"] == HIDDEN_FIELD for e in edits),
        included=any(e["field"] == HELD_FIELD for e in all_edits),
        ignored=any(e["field"] == IGNORED_FIELD for e in all_edits),
        record=DirectoryRecord(**record) if record else None,
        edits=[DirectoryEdit(**{k: e[k] for k in DirectoryEdit.model_fields}) for e in edits],
        aliases=repo.aliases(person["id"]),
        linked=[DirectoryLinkedRecord(**row) for row in repo.linked_unmatched(person["id"])],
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
    return values


@router.get("/people/{person}", response_model=DirectoryPersonOut)
def get_directory_person_record(
    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)] = Path(
        description="The person's email or directory person id."
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
    _people: None = Depends(require_people),
) -> DirectoryPersonOut:
    """One person's directory record as an admin sees it: the `record` the directory shows now, all their admin `edits`, their `aliases` and the provider records linked to them (`linked`: `id`, `source`, `external_id`, `email`), in the same shape `PATCH /api/admin/directory/people/{person}` and the link and alias routes answer. `{person}` is an email or a person id; `404 directory_person_not_found` when nobody in the directory has it. While the directory is switched off on the instance it answers `409 directory_disabled`. While the People section is off it answers `409 people_disabled`."""
    found = _find_person(person, create=False)
    log_safe(
        user_id=user.get("id"),
        action="directory.person_record_read",
        resource=RESOURCE,
        params={"person_id": found["id"]},
    )
    return _person_out(found)


@router.patch("/people/{person}", response_model=DirectoryPersonOut)
def set_directory_person(
    body: DirectoryPersonPatch,
    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)] = Path(
        description="The person's email or directory person id."
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
) -> DirectoryPersonOut:
    """Set fields of one person directly as admin edits: `unit` and `unit_path` (the path from the top of the company down, whose last level is the unit), `manager_email`, `title`, `name`, and `hidden` (`true` removes the person from the directory, `false` releases that edit). Three more fields act on the Review lists instead of setting a value and need the People section on (`409 people_disabled` otherwise): `included: true` adds a person only an identity provider lists to the directory (`false` releases that; `409 directory_person_not_only_in_provider` unless a main source is set and only identity providers list the person, at least one of them as active; a person ignored earlier can still be added), `ignored: true` hides such a person from Only in the identity provider until the provider says something different about them (`false` releases that; `409 directory_person_not_only_in_provider` for a person the list does not hold), and `left: true` marks a person an admin keeps in the directory as having left (`false` takes the mark back; `409 directory_person_not_admin_held` for a person nobody added, `409 directory_person_held_by_main_source` while a source above the admin decides). When the main source or another import or SCIM source starts listing a person an admin added, that source decides from then on: the admin's hold is released and audited as `directory.review_include` with `included: false` and the `source`. Only the fields present in the body are set; a present `null` is an edit saying the field is empty. `reason` (at most 500 characters) is stored with each edit. Per field, an admin edit wins; otherwise the first source in source order that has a value for the field wins (an empty value means unknown and the next source fills it, unless the source holds that field even when empty); otherwise directory sync fills what is still empty. An admin edit survives every import and sync, and stays until released with `DELETE /api/admin/directory/people/{person}/edits/{field}`. `{person}` is an email or a person id; an email nobody in the directory has is accepted when an account has it, otherwise `404 directory_person_not_found`. `422 directory_manager_invalid`, `422 directory_rows_inconsistent`, `422 directory_person_nothing_to_set`. A request is audited as `directory.review_include`, `directory.review_ignore` and `directory.review_left` for the Review fields and `directory.person_set` when it sets values. Answers the person's `record` as the directory shows it now plus their `edits`, with `included` and `ignored` saying what Review decided. With super admin mode on, a change that would add or remove members of a unit group holding rights only a super admin grants is refused unless a super admin makes it (`403 super_admin_required`). While the directory is switched off on the instance it answers `409 directory_disabled`."""
    values = _edit_values(body)
    review = {name: getattr(body, name) for name in ("included", "ignored", "left") if getattr(body, name) is not None}
    if not values and not review:
        raise _invalid(
            "directory_person_nothing_to_set",
            "Send at least one of unit, unit_path, manager_email, title, name, hidden, included, ignored or left.",
        )
    if review:
        require_people()
    found = _find_person(person, create=True)
    repo = directory_repo()
    set_by = user.get("id")
    person_id = found["id"]
    if "included" in review:
        if review["included"]:
            if repo.include_person(person_id, set_by=set_by) == "not_only_in_provider":
                raise HTTPException(
                    status_code=409,
                    detail={
                        "error": "directory_person_not_only_in_provider",
                        "message": "Only a person listed under Only in the identity provider can be added to the directory.",
                    },
                )
        else:
            repo.release_admin_edit(person_id, HELD_FIELD)
        log_safe(
            user_id=set_by,
            action="directory.review_include",
            resource=RESOURCE,
            params={"person_id": person_id, "included": review["included"]},
        )
    if "ignored" in review:
        if review["ignored"]:
            if not repo.ignore_person(person_id, set_by=set_by):
                raise HTTPException(
                    status_code=409,
                    detail={
                        "error": "directory_person_not_only_in_provider",
                        "message": "Only a person that is listed under Only in the identity provider can be ignored.",
                    },
                )
        else:
            repo.release_admin_edit(person_id, IGNORED_FIELD)
        log_safe(
            user_id=set_by,
            action="directory.review_ignore",
            resource=RESOURCE,
            params={"person_id": person_id, "ignored": review["ignored"]},
        )
    if "left" in review:
        outcome = repo.mark_left(person_id, left=review["left"], set_by=set_by)
        if outcome == "held_by_main_source":
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "directory_person_held_by_main_source",
                    "message": "The main source lists this person, so it decides whether they have left.",
                },
            )
        if outcome == "not_admin_held":
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "directory_person_not_admin_held",
                    "message": "Only a person an admin added to the directory can be marked as left.",
                },
            )
        log_safe(
            user_id=set_by,
            action="directory.review_left",
            resource=RESOURCE,
            params={"person_id": person_id, "left": review["left"]},
        )
    if values:
        repo.set_admin_edits(person_id, values, set_by=set_by, reason=_clean(body.reason))
        log_safe(
            user_id=set_by,
            action="directory.person_set",
            resource=RESOURCE,
            params={"person_id": person_id, "fields": sorted(values)},
        )
    return _person_out(repo.resolve_person(person_id) or found)


@router.delete("/people/{person}/edits/{field}", response_model=DirectoryPersonOut)
def release_directory_edit(
    field: Literal["unit", "manager_email", "title", "name", "hidden", "included", "ignored"],
    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)] = Path(
        description="The person's email or directory person id."
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
) -> DirectoryPersonOut:
    """Release one admin edit of a person, so the field follows the sources again: the first source in source order that has a value for it, then directory sync. `included` and `ignored` release a Review decision and need the People section on (`409 people_disabled` otherwise). `{person}` is an email or a person id (`404 directory_person_not_found`); `404 directory_edit_not_found` when the person has no admin edit of that field. Answers the person's `record` as the directory shows it now plus the `edits` that remain. With super admin mode on, a change that would add or remove members of a unit group holding rights only a super admin grants is refused unless a super admin makes it (`403 super_admin_required`). While the directory is switched off on the instance it answers `409 directory_disabled`."""
    if field in (HELD_FIELD, IGNORED_FIELD):
        require_people()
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


class UnmatchedCandidate(BaseModel):
    person_id: str
    email: str
    user_id: str | None = None


class UnmatchedRecord(BaseModel):
    id: str = Field(description="Pass it as `unmatched_id` to link this record to a person.")
    provider: UnmatchedProvider
    kind: UnmatchedKind = Field(
        description="What the record comes from: an identity provider (`sync`) or a SCIM push (`scim`)."
    )
    source: str
    external_id: str = Field(description="The provider's own id for this record.")
    email: str
    name: str | None = None
    reason: UnmatchedReason = Field(
        description="Why it was not paired: another person already holds this email under a different id of the same provider (`duplicate_email`), several people match (`ambiguous`), the new email of a known person belongs to someone else (`email_taken`), the record has no email (`no_email`) or a SCIM record carries an employee number that another record of the same source already holds (`duplicate_employee_id`)."
    )
    title: str | None = None
    unit_path: list[str] | None = None
    manager_email: str | None = None
    aliases: list[str] = Field(default_factory=list)
    account_status: Literal["active", "suspended", "disabled", "deleted"] = "active"
    candidates: list[UnmatchedCandidate] = Field(description="The people it could be, empty when none.")
    first_seen_at: datetime
    last_seen_at: datetime


class DirectoryUnmatched(BaseModel):
    data: list[UnmatchedRecord]
    has_more: bool
    next_cursor: str | None = None


class DirectoryLinkIn(BaseModel):
    """What to link to the person. Send `user_id`, `unmatched_id` or both."""

    user_id: str | None = Field(
        default=None, max_length=320, description="The Agnes account that is this person, by account id or email."
    )
    unmatched_id: str | None = Field(
        default=None,
        max_length=64,
        description="An unmatched provider record (`id` in `GET /unmatched`) that is this person.",
    )


class DirectoryAliasIn(BaseModel):
    email: str = Field(min_length=3, max_length=320, description="An address that should reach this person.")


class DepartedProvider(BaseModel):
    source: str
    account_status: Literal["active", "suspended", "disabled", "deleted"]


class DepartedSource(BaseModel):
    source: str
    state: Literal["removed", "terminated", "left"] = Field(
        description="`removed`: the source dropped the person; `terminated`: the source's own row says the person's employment ended (a SCIM user the pusher deactivated); `left`: an admin marked the person as having left."
    )


class DepartedPerson(BaseModel):
    person_id: str
    email: str
    name: str | None = None
    user_id: str | None = None
    departed_at: datetime
    grace_ends_at: datetime = Field(description="When the person drops out of the chart, counts and search.")
    past_grace: bool = Field(description="True once the grace period is over and the person is out of the chart.")
    providers: list[DepartedProvider]
    sources: list[DepartedSource] = Field(
        default_factory=list, description="The sources that no longer list the person, and how."
    )


class DirectoryDeparted(BaseModel):
    data: list[DepartedPerson]
    has_more: bool
    next_cursor: str | None = None


@router.get("/unmatched", response_model=DirectoryUnmatched)
def list_unmatched_people(
    limit: int = Query(default=100, ge=1, le=200),
    cursor: str | None = Query(default=None, description="`next_cursor` of the previous page."),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
    _people: None = Depends(require_people),
) -> DirectoryUnmatched:
    """The records directory sync could not pair with exactly one person, from an identity provider or a SCIM push (`kind`), by email, a page of `limit` (at most 200) paged by `cursor` from `next_cursor`. A record is paired by the provider's own id, then its primary email, then an alias; when two people could be meant, or the email belongs to a person the provider already knows under another id, nothing is merged and the record waits here. Each item says why (`reason`), what the provider reported and who it might be (`candidates`). Decide with `POST /api/admin/directory/people/{person}/link` and the item's `id` as `unmatched_id`; undo with `DELETE` on the same path. A record that is paired by a later sweep leaves the list by itself. While the directory is switched off on the instance it answers `409 directory_disabled`. While the People section is off it answers `409 people_disabled`."""
    try:
        after = decode_key_cursor(cursor, parts=2)
    except ValueError:
        raise_invalid_cursor()
    items, has_more = directory_repo().unmatched(limit, after)
    log_safe(user_id=user.get("id"), action="directory.unmatched_read", resource=RESOURCE)
    return DirectoryUnmatched(
        data=[UnmatchedRecord(**item) for item in items],
        has_more=has_more,
        next_cursor=encode_key_cursor([items[-1]["email"].lower(), items[-1]["id"]]) if has_more and items else None,
    )


@router.post("/people/{person}/link", response_model=DirectoryPersonOut)
def link_directory_person(
    body: DirectoryLinkIn,
    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)] = Path(
        description="The person's email or directory person id."
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
    _people: None = Depends(require_people),
) -> DirectoryPersonOut:
    """Tell the directory who someone is. `user_id` (an account id or its email) links the Agnes account to this person, whatever email it has; the account's address becomes an alias of the person when nobody holds it. `unmatched_id` pairs a provider record from `GET /unmatched` with this person: the provider's id is bound to the person from now on, its values fill what imports and admin edits leave empty, and a different email of the record becomes an alias instead of renaming the person. Send either or both. `{person}` is an email or a person id (an email nobody in the directory has is accepted when an account has it, otherwise `404 directory_person_not_found`). `404 directory_user_not_found`, `409 directory_user_already_linked` (another person holds that account), `404 directory_unmatched_not_found`, `409 directory_identity_taken` (the provider id belongs to another person), `409 directory_person_has_record` (the person already has a record from that source), `409 directory_user_name_taken` (another SCIM user of the source has that user name), `422 directory_link_nothing_to_set`. Answers the person with their `aliases` and `linked` records. Undo with `DELETE /api/admin/directory/people/{person}/link`. With super admin mode on, a change that would add or remove members of a unit group holding rights only a super admin grants is refused unless a super admin makes it (`403 super_admin_required`). While the directory is switched off on the instance it answers `409 directory_disabled`. While the People section is off it answers `409 people_disabled`."""
    if not body.user_id and not body.unmatched_id:
        raise _invalid("directory_link_nothing_to_set", "Send user_id, unmatched_id or both.")
    found = _find_person(person, create=True)
    repo = directory_repo()
    account_ref = None
    if body.user_id:
        account_ref = body.user_id.strip()
        if "@" in account_ref:
            account = users_repo().get_by_email_ci(normalize_email(account_ref))
            account_ref = str(account["id"]) if account else account_ref
    outcome = repo.link(found["id"], account_ref, body.unmatched_id)
    if outcome == "user_not_found":
        raise HTTPException(
            status_code=404,
            detail={"error": "directory_user_not_found", "message": f"No account has the id {body.user_id!r}."},
        )
    if outcome == "user_already_linked":
        raise HTTPException(
            status_code=409,
            detail={
                "error": "directory_user_already_linked",
                "message": "Another person in the directory already has that account.",
            },
        )
    if outcome == "unmatched_not_found":
        raise HTTPException(
            status_code=404,
            detail={
                "error": "directory_unmatched_not_found",
                "message": "That record is not waiting in the unmatched list.",
            },
        )
    if outcome == "person_has_record":
        raise HTTPException(
            status_code=409,
            detail={
                "error": "directory_person_has_record",
                "message": "That person already has a record from this source; unlink it first.",
            },
        )
    if outcome == "user_name_taken":
        raise HTTPException(
            status_code=409,
            detail={
                "error": "directory_user_name_taken",
                "message": "Another SCIM user of this source already has that user name.",
            },
        )
    if outcome == "identity_taken":
        raise HTTPException(
            status_code=409,
            detail={
                "error": "directory_identity_taken",
                "message": "The provider's id already belongs to another person.",
            },
        )
    log_safe(
        user_id=user.get("id"),
        action="directory.link",
        resource=RESOURCE,
        params={
            "person_id": found["id"],
            "account": bool(body.user_id),
            "unmatched_id": body.unmatched_id,
        },
    )
    return _person_out(repo.resolve_person(found["id"]) or found)


@router.delete("/people/{person}/link", response_model=DirectoryPersonOut)
def unlink_directory_person(
    unmatched_id: str | None = Query(
        default=None,
        max_length=64,
        description="Unlink this provider record instead of the account; it returns to the unmatched list.",
    ),
    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)] = Path(
        description="The person's email or directory person id."
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
    _people: None = Depends(require_people),
) -> DirectoryPersonOut:
    """Undo a link. Without `unmatched_id` the Agnes account is unlinked from the person (an alias that came from it stays; remove it with `DELETE /api/admin/directory/people/{person}/aliases/{email}`). With `unmatched_id` the provider record is unbound from the person, the values it supplied are dropped from them and the record goes back to `GET /unmatched`. `404 directory_person_not_found`, `404 directory_link_not_found` when there is nothing of that kind linked. Answers the person. With super admin mode on, a change that would add or remove members of a unit group holding rights only a super admin grants is refused unless a super admin makes it (`403 super_admin_required`). While the directory is switched off on the instance it answers `409 directory_disabled`. While the People section is off it answers `409 people_disabled`."""
    found = _find_person(person, create=False)
    repo = directory_repo()
    done = repo.unlink_unmatched(found["id"], unmatched_id) if unmatched_id else repo.unlink_account(found["id"])
    if not done:
        raise HTTPException(
            status_code=404,
            detail={"error": "directory_link_not_found", "message": "Nothing of that kind is linked to this person."},
        )
    log_safe(
        user_id=user.get("id"),
        action="directory.unlink",
        resource=RESOURCE,
        params={"person_id": found["id"], "unmatched_id": unmatched_id},
    )
    return _person_out(repo.resolve_person(found["id"]) or found)


@router.post("/people/{person}/aliases", response_model=DirectoryPersonOut)
def add_directory_alias(
    body: DirectoryAliasIn,
    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)] = Path(
        description="The person's email or directory person id."
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
    _people: None = Depends(require_people),
) -> DirectoryPersonOut:
    """Add an address that reaches this person: a former email, or a second address an HR file or a provider uses. Pairing falls back to aliases after the provider id and the primary email, a manager given by an alias resolves to the person, and `GET /api/directory/person` accepts the alias. `{person}` is an email or a person id. `422 directory_alias_invalid` when it is not an email, `409 directory_alias_taken` when the address already belongs to another person; adding an address the person already has is not an error. Answers the person with their `aliases`. While the directory is switched off on the instance it answers `409 directory_disabled`. While the People section is off it answers `409 people_disabled`."""
    found = _find_person(person, create=True)
    address = normalize_email(body.email)
    if not is_email_address(address):
        raise _invalid("directory_alias_invalid", "`email` must be an email address.")
    outcome = directory_repo().add_alias(found["id"], address)
    if outcome == "alias_taken":
        raise HTTPException(
            status_code=409,
            detail={"error": "directory_alias_taken", "message": "That address already belongs to another person."},
        )
    log_safe(
        user_id=user.get("id"),
        action="directory.alias",
        resource=RESOURCE,
        params={"person_id": found["id"], "change": "added"},
    )
    return _person_out(found)


@router.delete("/people/{person}/aliases/{email}", response_model=DirectoryPersonOut)
def remove_directory_alias(
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=320)] = Path(
        description="The alias to remove."
    ),
    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)] = Path(
        description="The person's email or directory person id."
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
    _people: None = Depends(require_people),
) -> DirectoryPersonOut:
    """Remove one alias of a person. The primary email is not an alias and stays. `404 directory_person_not_found`, `404 directory_alias_not_found` when the person has no such alias. Answers the person with their remaining `aliases`. While the directory is switched off on the instance it answers `409 directory_disabled`. While the People section is off it answers `409 people_disabled`."""
    found = _find_person(person, create=False)
    if not directory_repo().remove_alias(found["id"], email):
        raise HTTPException(
            status_code=404,
            detail={"error": "directory_alias_not_found", "message": "This person has no such alias."},
        )
    log_safe(
        user_id=user.get("id"),
        action="directory.alias",
        resource=RESOURCE,
        params={"person_id": found["id"], "change": "removed"},
    )
    return _person_out(found)


@router.get("/departed", response_model=DirectoryDeparted)
def list_departed_people(
    limit: int = Query(default=100, ge=1, le=200),
    cursor: str | None = Query(default=None, description="`next_cursor` of the previous page."),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
    _people: None = Depends(require_people),
) -> DirectoryDeparted:
    """The people who left the directory, newest first: those their sources dropped after the grace period or a provider reports as having left, and those an admin marked as having left, a page of `limit` (at most 200) paged by `cursor` from `next_cursor`: those still inside the grace period (`past_grace: false`, still in the chart) and those past it (`past_grace: true`, out of the chart, counts and search). `grace_ends_at` is `departed_at` plus `directory.sync.departure_grace_days`. `providers` lists what each provider says about the person and `sources` says which sources dropped them and how (`removed`, `terminated`, `left`). Nothing is deleted: the records, admin edits and Job Description stay, and a person who comes back is the same person. While the directory is switched off on the instance it answers `409 directory_disabled`. While the People section is off it answers `409 people_disabled`."""
    try:
        after = decode_key_cursor(cursor, parts=2)
    except ValueError:
        raise_invalid_cursor()
    items, has_more = directory_repo().departed(limit, after)
    log_safe(user_id=user.get("id"), action="directory.departed_read", resource=RESOURCE)
    return DirectoryDeparted(
        data=[DepartedPerson(**item) for item in items],
        has_more=has_more,
        next_cursor=(
            encode_key_cursor([items[-1]["departed_at"].isoformat(), items[-1]["person_id"]])
            if has_more and items
            else None
        ),
    )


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
    body: DirectorySourcePatch,
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)] = Path(
        description="Name of the source to change."
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
) -> DirectorySources:
    """Change one source. `rank` moves it to a position in the one source order (1 is first) that covers imports, SCIM sources and the identity providers (`sync:entra`, `sync:okta`, `sync:google`): the source in front wins a field before the ones behind it, and the other sources close up around it; a position past the last one means last. The main source stays first and answers `409 directory_source_main_pinned`. `held_empty` lists the fields (`unit`, `manager_email`, `title`, `name`; at most four, an empty list clears it) the source holds even when it sends them empty, so an empty value does not fall through to the next source. Per field, an admin edit wins; otherwise the first source in source order that has a value for the field, or holds it even when empty, wins (an empty value from any other source means unknown, so the next source fills it); otherwise directory sync fills what is still empty. `columns` saves the map from a file header to a field that uploads without their own map use. `stale_after_hours` (1 to 2160) sets when the source shows as stale in the list, and `mass_removal_threshold` (1 to 100) the percent of the source's people an import may remove before the `mass_removal` guard refuses it (20 when unset). Only the fields present in the body change; a present `null` clears `columns`, `stale_after_hours` or `mass_removal_threshold`. `columns`, `stale_after_hours` and `mass_removal_threshold` apply to imported sources only. `404 directory_source_not_found` for a source that does not exist; the name `admin` and other names starting with `sync:` are reserved (`422 directory_source_reserved`); `422 import_columns_invalid`, `422 directory_source_nothing_to_set`. A change of settings is audited as `directory.source_settings` with the changed fields, a move as `directory.source_rank`, a change of `held_empty` as `directory.source_held_empty`; a request that does several writes each row. Answers the sources in their new order. With super admin mode on, a change that would add or remove members of a unit group holding rights only a super admin grants is refused unless a super admin makes it (`403 super_admin_required`). While the directory is switched off on the instance it answers `409 directory_disabled`; the settings of a SCIM source or an identity provider also need the People section on (`409 people_disabled` otherwise)."""
    from app.api.people_gate import require_people
    from app.auth.directory_sync import source_admin
    from src.directory.sync import SYNC_SOURCES

    repo = directory_repo()
    scim = source_admin.kind_of(source) is not None
    provider = source in SYNC_SOURCES
    if scim or provider:
        require_people()
    reserved = None if scim or provider else reserved_source_error(source)
    if reserved:
        raise HTTPException(status_code=422, detail={"error": "directory_source_reserved", "message": reserved})
    spoken = body.model_fields_set & {"rank", "columns", "stale_after_hours", "mass_removal_threshold", "held_empty"}
    if (scim or provider) and spoken & {"columns", "stale_after_hours", "mass_removal_threshold"}:
        raise _invalid(
            "directory_source_nothing_to_set",
            "Only rank and held_empty can be set on a SCIM source or an identity provider.",
        )
    if not spoken or (spoken <= {"rank", "held_empty"} and body.rank is None and body.held_empty is None):
        raise _invalid(
            "directory_source_nothing_to_set",
            "Send at least one of rank, held_empty, columns, stale_after_hours or mass_removal_threshold.",
        )
    settings: dict[str, Any] = {}
    if "columns" in spoken:
        try:
            settings["columns"] = validate_columns(body.columns) if body.columns is not None else None
        except ImportParseError as exc:
            raise _invalid(exc.code, exc.message) from exc
    for name in ("stale_after_hours", "mass_removal_threshold"):
        if name in spoken:
            settings[name] = getattr(body, name)
    main = repo.main_source()
    if body.rank is not None and main is not None and main["source"] == source:
        raise main_source_http(
            MainSourceError(
                "directory_source_main_pinned",
                f"{source!r} is the main source; it stays first in the source order.",
                409,
            )
        )
    try:
        if settings and not repo.set_source_settings(source, settings):
            raise _source_not_found(source)
        if body.held_empty is not None and not repo.set_source_held_empty(source, body.held_empty):
            raise _source_not_found(source)
        if body.rank is not None and not repo.set_source_rank(source, body.rank):
            raise _source_not_found(source)
    except MainSourceError as exc:
        raise main_source_http(exc) from exc
    if settings:
        log_safe(
            user_id=user.get("id"),
            action="directory.source_settings",
            resource=RESOURCE,
            params={"source": source, "fields": sorted(settings)},
        )
    if body.held_empty is not None:
        log_safe(
            user_id=user.get("id"),
            action="directory.source_held_empty",
            resource=RESOURCE,
            params={"source": source, "fields": list(body.held_empty)},
        )
    if body.rank is not None:
        log_safe(
            user_id=user.get("id"),
            action="directory.source_rank",
            resource=RESOURCE,
            params={"source": source, "rank": body.rank},
        )
    return DirectorySources(sources=current_sources())


def _source_not_found(source: str) -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={"error": "directory_source_not_found", "message": f"No source named {source!r}."},
    )
