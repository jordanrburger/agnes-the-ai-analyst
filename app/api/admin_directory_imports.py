from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Path, Query
from pydantic import BaseModel, Field, StringConstraints

from app.api.admin_directory import (
    RESOURCE,
    DirectoryImport,
    DirectoryImportDryRun,
    DirectoryImportResult,
    DirectoryJobImportResult,
    DirectorySource,
    DirectorySourceRemoved,
    ImportGuard,
    ImportNotice,
    _capped,
    current_sources,
)
from app.api.directory import require_directory
from app.auth.access import require_admin
from app.auth.super_admin import guard_unit_group_members
from app.auth.token_scopes import directory_import_scope, require_directory_import_scope
from app.cursor import decode_key_cursor, encode_key_cursor, raise_invalid_cursor
from src.audit_helpers import client_kind_from_user, log_safe
from src.directory.import_parse import ImportParseError, ParsedImport, parse_csv, parse_json_rows, validate_columns
from src.directory.import_plan import matches_terms
from src.directory.import_service import effective_columns, plan_import, plan_removal, plan_revert, saved_columns
from src.repositories import directory_imports_repo, directory_repo
from src.repositories.directory_imports_pg import DirectoryImportError
from src.repositories.directory_pg import reserved_source_error

router = APIRouter(
    prefix="/api/admin/directory",
    tags=["admin-directory"],
    dependencies=[Depends(require_admin), Depends(guard_unit_group_members)],
)
job_router = APIRouter(prefix="/api/directory", tags=["directory"], dependencies=[Depends(guard_unit_group_members)])

_CHANNELS = ("web", "cli", "mcp")
_ERROR_STATUS = {
    "import_plan_not_found": 404,
    "directory_source_not_found": 404,
    "import_plan_expired": 409,
    "import_plan_stale": 409,
    "import_guard_not_accepted": 409,
    "import_not_revertable": 409,
}
_PAGE = 100

SourceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class ImportFieldChange(BaseModel):
    before: Any = None
    after: Any = None
    speaks: bool | None = Field(
        default=None, description="Set when only whether the source speaks for the field changed."
    )


class ImportChange(BaseModel):
    email: str
    kind: Literal["added", "changed", "removed"]
    has_account: bool
    fields: dict[str, ImportFieldChange] | None = None


class ImportSummary(BaseModel):
    mode: str
    rows_received: int = 0
    rows_valid: int = 0
    added: int = 0
    changed: int = 0
    removed: int = 0
    unchanged: int = Field(default=0, description="People the source holds before and after with nothing changed.")
    no_change: bool = False
    without_account: int = Field(default=0, description="People the source holds after the import who have no account.")
    changes_without_account: int = Field(
        default=0, description="Added or changed people without an account: what `kind=without_account` lists."
    )
    duplicates: int = 0
    invalid_email: int = 0
    not_held: int = Field(default=0, description="In mode `delete`: named people the source did not hold.")
    joins_directory: int = Field(default=0, description="Added people no other source, sync or admin edit holds.")
    leaves_directory: int = Field(default=0, description="Removed people no other source, sync or admin edit holds.")
    source_rows_before: int = 0
    discards: int = Field(
        default=0, description="On a revert plan: the later applied imports of the source that applying it discards."
    )
    columns: dict[str, str] | None = None
    unmapped_columns: list[str] = Field(default_factory=list)
    accepted: list[str] = Field(default_factory=list)
    result: dict[str, Any] | None = Field(default=None, description="After apply: the source's `version` and counts.")


class ImportPlanOut(BaseModel):
    plan_id: str
    source: str
    mode: Literal["replace", "upsert", "delete"]
    status: Literal["planned", "applied", "refused", "expired", "reverted", "superseded"]
    base_version: int
    generated_at: datetime | None = None
    created_at: datetime
    expires_at: datetime
    created_by: str | None = None
    channel: Literal["web", "cli", "mcp", "job"]
    applied_by: str | None = None
    applied_at: datetime | None = None
    reverts: str | None = Field(default=None, description="The import this plan undoes.")
    superseded_by: str | None = Field(
        default=None, description="For a `superseded` import: the revert plan that discarded it."
    )
    no_change: bool
    summary: ImportSummary
    guards: list[ImportGuard]
    notices: list[ImportNotice]
    changes: list[ImportChange] = Field(default_factory=list)
    has_more_changes: bool = False
    changes_cursor: str | None = Field(default=None, description="Pass as `cursor` to read the next page of changes.")


class ImportHistoryItem(BaseModel):
    plan_id: str
    mode: Literal["replace", "upsert", "delete"]
    status: Literal["planned", "applied", "refused", "expired", "reverted", "superseded"]
    channel: Literal["web", "cli", "mcp", "job"]
    created_at: datetime
    created_by: str | None = None
    applied_at: datetime | None = None
    applied_by: str | None = None
    reverts: str | None = None
    superseded_by: str | None = Field(
        default=None, description="For a `superseded` import: the revert plan that discarded it."
    )
    revertable: bool
    summary: ImportSummary
    guards: list[ImportGuard]


class ImportHistory(BaseModel):
    source: str
    data: list[ImportHistoryItem]
    has_more: bool
    next_cursor: str | None = None


class ImportPlanRequest(BaseModel):
    """What to plan. Send `rows` (a list of row objects) or `csv` (the text of a CSV file with a header row), not both."""

    mode: Literal["replace", "upsert", "delete"] = Field(
        default="replace",
        description="`replace`: the rows are everyone the source holds. `upsert`: add or update these people, keep the rest. `delete`: remove the people these rows name from this source only.",
    )
    generated_at: datetime | None = Field(
        default=None,
        description="When the source produced the rows, read as UTC when it has no offset; the time of the request when left out.",
    )
    rows: list[dict[str, Any]] | None = Field(default=None, max_length=100_000)
    csv: str | None = Field(default=None, description="The CSV text; the header is matched case-insensitively.")
    columns: dict[str, str | None] | None = Field(
        default=None,
        description="Map from a file header to `email`, `unit`, `unit_path`, `manager_email`, `title` or `name`, or to `null` to leave that column out; the source's saved map, then the header names, when left out. The map used is saved on the source when the plan is applied.",
    )
    unit_path_separator: str | None = Field(
        default=None,
        max_length=8,
        description="Splits a `unit_path` cell into levels; `/` when left out. Never applied to `unit`.",
    )


class ImportApplyRequest(BaseModel):
    accept: list[str] = Field(
        default_factory=list, max_length=8, description="Guard codes to accept, each as the plan's `accept` says."
    )


def _error(exc: DirectoryImportError) -> HTTPException:
    return HTTPException(
        status_code=_ERROR_STATUS.get(exc.code, 409),
        detail={"error": exc.code, "message": exc.message, **exc.detail},
    )


def _reserved(source: str) -> None:
    from app.auth.directory_sync import source_admin

    reserved = reserved_source_error(source)
    if reserved is None and source_admin.kind_of(source) is not None:
        reserved = f"the source {source!r} is a SCIM source, not an import"
    if reserved:
        raise HTTPException(status_code=422, detail={"error": "directory_source_reserved", "message": reserved})


def _channel(user: Any, header: str | None) -> str:
    if header in _CHANNELS:
        return str(header)
    kind = client_kind_from_user(user)
    return kind if kind in _CHANNELS else "web"


def _parse_input(
    source: str,
    *,
    rows: list[dict[str, Any]] | None,
    csv: str | None,
    columns: dict[str, str] | None,
    separator: str | None,
) -> tuple[ParsedImport, dict[str, str | None] | None]:
    if (rows is None) == (csv is None):
        raise HTTPException(
            status_code=422,
            detail={
                "error": "import_body_invalid",
                "message": "Send either `rows` or `csv`, not both and not neither.",
            },
        )
    try:
        explicit = validate_columns(columns) if columns else None
        mapping = effective_columns(source, explicit)
        if csv is not None:
            parsed = parse_csv(csv, columns=mapping, unit_path_separator=separator, strict_columns=explicit is not None)
            return parsed, saved_columns(parsed)
        parsed = parse_json_rows(
            rows or [], columns=mapping, unit_path_separator=separator, strict_columns=explicit is not None
        )
        return parsed, explicit
    except ImportParseError as exc:
        status = 413 if exc.code == "import_too_large" else 422
        raise HTTPException(
            status_code=status, detail={"error": exc.code, "message": exc.message, **exc.detail}
        ) from exc


def _parse(source: str, body: ImportPlanRequest) -> tuple[ParsedImport, dict[str, str | None] | None]:
    return _parse_input(source, rows=body.rows, csv=body.csv, columns=body.columns, separator=body.unit_path_separator)


def _summary(record: dict[str, Any]) -> ImportSummary:
    return ImportSummary(**{k: v for k, v in record["summary"].items() if k in ImportSummary.model_fields})


def _page(
    record: dict[str, Any], kind: str | None, limit: int, offset: int, query: str | None = None
) -> tuple[list[ImportChange], bool, str | None]:
    items = [
        c
        for c in record.get("changes", [])
        if (
            kind is None
            or c["kind"] == kind
            or (kind == "without_account" and c["kind"] != "removed" and not c["has_account"])
        )
        and matches_terms(c["email"], query)
    ]
    page = items[offset : offset + limit]
    more = offset + limit < len(items)
    return (
        [ImportChange(**c) for c in page],
        more,
        encode_key_cursor([str(offset + limit)]) if more else None,
    )


def plan_out(
    record: dict[str, Any],
    *,
    with_changes: bool = True,
    kind: str | None = None,
    limit: int = _PAGE,
    offset: int = 0,
    query: str | None = None,
) -> ImportPlanOut:
    summary = record["summary"]
    changes, more, cursor = _page(record, kind, limit, offset, query) if with_changes else ([], False, None)
    return ImportPlanOut(
        plan_id=record["id"],
        source=record["source"],
        mode=record["mode"],
        status=record["status"],
        base_version=record["base_version"],
        generated_at=record["generated_at"],
        created_at=record["created_at"],
        expires_at=record["expires_at"],
        created_by=record["created_by"],
        channel=record["channel"],
        applied_by=record["applied_by"],
        applied_at=record["applied_at"],
        reverts=record["reverts"],
        superseded_by=record.get("superseded_by"),
        no_change=bool(summary.get("no_change")),
        summary=_summary(record),
        guards=[ImportGuard(**g) for g in record["guards"]],
        notices=[ImportNotice(**n) for n in summary.get("notices", [])],
        changes=changes,
        has_more_changes=more,
        changes_cursor=cursor,
    )


def _counts(record: dict[str, Any]) -> dict[str, Any]:
    s = record["summary"]
    return {
        "added": s.get("added", 0),
        "changed": s.get("changed", 0),
        "removed": s.get("removed", 0),
        "kept": s.get("unchanged", 0),
    }


def _audit_plan(user: dict, record: dict[str, Any], action: str = "directory.import_plan", **extra: Any) -> None:
    log_safe(
        user_id=user.get("id"),
        action=action,
        resource=RESOURCE,
        params={
            "source": record["source"],
            "plan_id": record["id"],
            "channel": record["channel"],
            "mode": record["mode"],
            **_counts(record),
            "guards": [g["code"] for g in record["guards"]],
            **extra,
        },
    )


def _audit_apply(user: dict, record: dict[str, Any]) -> None:
    _audit_plan(user, record, "directory.import_apply", accepted=record["summary"].get("accepted", []))


def _audit_refuse(user: dict, record: dict[str, Any], pending: list[dict[str, Any]]) -> None:
    _audit_plan(user, record, "directory.import_refuse", refused=[g["code"] for g in pending])


def _apply(
    import_id: str, user: dict, *, accept: list[str], idempotency_key: str | None, with_changes: bool = True
) -> dict[str, Any]:
    repo = directory_imports_repo()
    try:
        record = repo.apply(
            import_id,
            applied_by=user.get("id"),
            accept=accept,
            idempotency_key=idempotency_key,
            with_changes=with_changes,
        )
    except DirectoryImportError as exc:
        if exc.code == "import_guard_not_accepted":
            repo.mark_refused(import_id)
            before = repo.get(import_id, with_changes=False)
            if before is not None:
                _audit_refuse(user, before, exc.detail.get("guards", []))
        raise _error(exc) from exc
    if record.pop("applied_now", False):
        _audit_apply(user, record)
    return record


@router.post("/sources/{source}/imports", response_model=ImportPlanOut, status_code=201)
def create_import_plan(
    body: ImportPlanRequest,
    source: SourceName = Path(description="Name of the directory the rows come from, such as `hr` or `workspace`."),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
    channel_header: Annotated[str | None, Header(alias="X-Agnes-Channel")] = None,
) -> ImportPlanOut:
    """Plan an import of `source` and write nothing. Send JSON: `mode` (`replace`, the default, makes the rows everyone the source holds; `upsert` adds or updates the people named and keeps the rest; `delete` removes the people named from this source only), `generated_at` (when the source produced the rows; now when left out), and either `rows` (row objects) or `csv` (the text of a CSV file with a header row, matched case-insensitively, a byte order mark ignored). `columns` maps file headers to `email`, `unit`, `unit_path`, `manager_email`, `title` and `name`; left out, the source's saved map and then the usual header names apply, and the map used is saved on the source when the plan is applied. `unit_path_separator` (default `/`) splits a `unit_path` cell into levels and is never applied to `unit`, so `Sales/Marketing` in `unit` stays one unit. A source speaks for the columns present in the file: an empty cell in a present column means the value is unknown, so the next source in source order fills that field, unless the source holds the field even when empty (`held_empty` on `PATCH /api/admin/directory/sources/{source}`). The answer is `201` with a plan: a `summary` (added, changed, removed, unchanged, how many have no account, duplicates, rows with no valid email), `changes` per person and per field (a page of 100, more with `changes_cursor` or `GET /sources/{source}/imports/{id}`), `guards` that refuse the import until accepted (`empty`, `mass_removal`, `older_snapshot`, `invalid_email`, each with the `accept` value to send), `notices` that do not block (`agent_owner_removed`, `manager_unknown`), and `plan_id`. A plan whose `no_change` is true changes nothing when applied. A plan expires after 24 hours. Only an admin plans; an agent run gets `403`. Apply with `POST /sources/{source}/imports/{id}/apply`. `422 directory_rows_inconsistent`, `422 import_columns_invalid`, `422 import_email_column_missing`, `422 import_body_invalid`; the name `admin` and names starting with `sync:` are reserved (`422 directory_source_reserved`); `404 directory_source_not_found` for mode `delete` on a source that does not exist. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    _reserved(source)
    parsed, save = _parse(source, body)
    try:
        record = plan_import(
            source=source,
            mode=body.mode,
            parsed=parsed,
            generated_at=body.generated_at or datetime.now(UTC),
            created_by=user.get("id"),
            channel=_channel(user, channel_header),
            save_columns=save,
            unit_path_separator=body.unit_path_separator,
        )
    except DirectoryImportError as exc:
        raise _error(exc) from exc
    _audit_plan(user, record)
    return plan_out(record)


def _revertable(record: dict[str, Any], source_exists: bool, removal_id: str | None) -> bool:
    if record["status"] != "applied" or not record["has_before"] or record["summary"].get("no_change"):
        return False
    return source_exists or record["id"] == removal_id


@router.get("/sources/{source}/imports", response_model=ImportHistory)
def list_imports(
    source: SourceName = Path(description="Name of the imported source."),
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = Query(default=None, description="`next_cursor` of the previous page."),
    q: str | None = Query(
        default=None,
        max_length=200,
        description="Only imports whose mode, channel, status or creation date contain every word; case and accents are ignored.",
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
) -> ImportHistory:
    """The history of imports of `source`, newest first: each plan with its status (`planned`, `applied`, `refused`, `expired`, `reverted`, or `superseded` for an applied import that a later revert of an older import discarded, with `superseded_by` naming that revert plan), the channel it came by (`web`, `cli`, `mcp`, `job`), who made and applied it, its summary and guards, and whether it can be reverted. The last 20 applied imports of a source are kept. A removed source keeps its history, so its removal can be reverted. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    try:
        after = decode_key_cursor(cursor, parts=2)
    except ValueError:
        raise_invalid_cursor()
    items, has_more = directory_imports_repo().history(source, limit, after, q)
    log_safe(
        user_id=user.get("id"), action="directory.import_history_read", resource=RESOURCE, params={"source": source}
    )
    repo = directory_imports_repo()
    source_exists = repo.source_state(source).exists
    removal_id = None if source_exists else repo.latest_removal(source)
    data = [
        ImportHistoryItem(
            plan_id=r["id"],
            mode=r["mode"],
            status=r["status"],
            channel=r["channel"],
            created_at=r["created_at"],
            created_by=r["created_by"],
            applied_at=r["applied_at"],
            applied_by=r["applied_by"],
            reverts=r["reverts"],
            superseded_by=r.get("superseded_by"),
            revertable=_revertable(r, source_exists, removal_id),
            summary=_summary(r),
            guards=[ImportGuard(**g) for g in r["guards"]],
        )
        for r in items
    ]
    return ImportHistory(
        source=source,
        data=data,
        has_more=has_more,
        next_cursor=encode_key_cursor([items[-1]["created_at"].isoformat(), items[-1]["id"]])
        if has_more and items
        else None,
    )


def _existing(source: str, import_id: str, *, with_changes: bool = True, as_read: bool = False) -> dict[str, Any]:
    record = directory_imports_repo().get(import_id, with_changes=with_changes, as_read=as_read)
    if record is None or record["source"] != source:
        raise _error(
            DirectoryImportError("import_plan_not_found", f"No import plan {import_id} for source {source!r}.")
        )
    return record


@router.get("/sources/{source}/imports/{import_id}", response_model=ImportPlanOut)
def get_import(
    source: SourceName = Path(description="Name of the imported source."),
    import_id: str = Path(description="The import plan's id."),
    kind: Literal["added", "changed", "removed", "without_account"] | None = Query(
        default=None,
        description="Only the changes of this kind; `without_account` lists the added and changed people without an account.",
    ),
    limit: int = Query(default=_PAGE, ge=1, le=500),
    cursor: str | None = Query(default=None, description="`changes_cursor` of the previous page."),
    q: str | None = Query(
        default=None,
        max_length=200,
        description="Only the people whose email contains every word; case and accents are ignored.",
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
) -> ImportPlanOut:
    """One import plan or applied import with its summary, guards, notices and a page of per-person, per-field `changes`, optionally only one `kind`, paged by `changes_cursor`. A plan that was not applied within 24 hours reads as `expired`. `404 import_plan_not_found`. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    try:
        offset = int(decode_key_cursor(cursor, parts=1)[0]) if cursor else 0
    except (ValueError, TypeError):
        raise_invalid_cursor()
    record = _existing(source, import_id, as_read=True)
    log_safe(
        user_id=user.get("id"),
        action="directory.import_history_read",
        resource=RESOURCE,
        params={"source": source, "plan_id": import_id},
    )
    return plan_out(record, kind=kind, limit=limit, offset=offset, query=q)


@router.post("/sources/{source}/imports/{import_id}/apply", response_model=ImportPlanOut)
def apply_import(
    body: ImportApplyRequest | None = Body(default=None),
    source: SourceName = Path(description="Name of the imported source."),
    import_id: str = Path(description="The import plan's id."),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", max_length=200)] = None,
) -> ImportPlanOut:
    """Apply an import plan: write the rows, derive the directory and bump the source's version. `accept` lists the guard codes to accept; a guard the plan lists and `accept` does not is `409 import_guard_not_accepted` with the guards still unaccepted, and nothing changes. `409 import_plan_stale` when the source changed since the plan was made, `409 import_plan_expired` after 24 hours; plan again. Applying a plan that is already applied answers it unchanged, and a repeated `Idempotency-Key` returns the first result, so a retry never applies twice. Only a person who is an admin can apply; an agent run gets `403`. `404 import_plan_not_found`. With super admin mode on, a change that would add or remove members of a unit group holding rights only a super admin grants is refused unless a super admin makes it (`403 super_admin_required`). While the directory is switched off on the instance it answers `409 directory_disabled`."""
    _existing(source, import_id, with_changes=False)
    record = _apply(import_id, user, accept=(body.accept if body else []), idempotency_key=idempotency_key)
    return plan_out(record)


@router.post("/sources/{source}/imports/{import_id}/revert", response_model=ImportPlanOut, status_code=201)
def revert_import(
    source: SourceName = Path(description="Name of the imported source."),
    import_id: str = Path(description="The applied import to undo."),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
    channel_header: Annotated[str | None, Header(alias="X-Agnes-Channel")] = None,
) -> ImportPlanOut:
    """Make a new plan that brings `source` back to the state before an applied import: the rows it held then, as a `replace`. Nothing is written until the new plan is applied with `POST /sources/{source}/imports/{id}/apply`; the guards apply to it as to any plan, and applying it marks the original import `reverted`. Reverting the first import of a source plans the removal of the source, and reverting a source's removal plans bringing it back with its settings and place in the source order. `409 import_not_revertable` for an import that is not applied, was reverted already, was discarded by the revert of an older import (revert that revert first), or belongs to a removed source whose removal is not reverted yet; `404 import_plan_not_found`. While the directory is switched off on the instance it answers `409 directory_disabled`."""
    _existing(source, import_id, with_changes=False)
    try:
        record = plan_revert(
            import_id=import_id,
            created_by=user.get("id"),
            channel=_channel(user, channel_header),
        )
    except DirectoryImportError as exc:
        raise _error(exc) from exc
    _audit_plan(user, record, "directory.import_revert", reverts=import_id)
    return plan_out(record)


def _held_emails(record: dict[str, Any], kind: str) -> list[str]:
    return [c["email"] for c in record.get("changes", []) if c["kind"] == kind]


def _header(source: str) -> dict[str, Any]:
    found = next((s for s in current_sources() if s.source == source), None)
    if found is None:
        raise _error(DirectoryImportError("directory_source_not_found", f"No imported source named {source!r}."))
    return found.model_dump()


def _notices_out(summary: dict[str, Any], *, counts_only: bool) -> list[ImportNotice]:
    return [
        ImportNotice(
            **{**n, "detail": {k: v for k, v in n.get("detail", {}).items() if k != "emails"}} if counts_only else n
        )
        for n in summary.get("notices", [])
    ]


def run_shorthand(
    body: DirectoryImport,
    source: str,
    user: dict,
    *,
    channel: str,
    counts_only: bool,
) -> DirectoryImportResult | DirectoryJobImportResult | DirectoryImportDryRun:
    _reserved(source)
    parsed, save = _parse_input(
        source,
        rows=[row.model_dump(exclude_unset=True) for row in body.rows] if body.rows is not None else None,
        csv=body.csv,
        columns=body.columns,
        separator=body.unit_path_separator,
    )
    try:
        record = plan_import(
            source=source,
            mode=body.mode,
            parsed=parsed,
            generated_at=body.generated_at or datetime.now(UTC),
            created_by=user.get("id"),
            channel=channel,
            save_columns=save,
            unit_path_separator=body.unit_path_separator,
        )
    except DirectoryImportError as exc:
        raise _error(exc) from exc
    summary = record["summary"]
    if body.dry_run:
        _audit_plan(user, record)
        added = [] if counts_only else _held_emails(record, "added")
        removed = [] if counts_only else _held_emails(record, "removed")
        shown_added, added_cut = _capped(added)
        shown_removed, removed_cut = _capped(removed)
        return DirectoryImportDryRun(
            source=source,
            plan_id=record["id"],
            would_add=summary["added"],
            would_remove=summary["removed"],
            would_keep=summary["changed"] + summary["unchanged"],
            unmatched_count=summary["without_account"],
            would_add_emails=shown_added,
            would_add_truncated=added_cut or (counts_only and summary["added"] > 0),
            would_remove_emails=shown_removed,
            would_remove_truncated=removed_cut or (counts_only and summary["removed"] > 0),
            guards=[ImportGuard(**g) for g in record["guards"]],
            notices=_notices_out(summary, counts_only=counts_only),
        )
    pending = [g for g in record["guards"] if g["code"] not in set(body.accept)]
    if pending:
        directory_imports_repo().mark_refused(record["id"])
        _audit_refuse(user, record, pending)
        raise HTTPException(
            status_code=409,
            detail={
                "error": "import_guard_not_accepted",
                "message": " ".join(g["message"] for g in pending),
                "plan_id": record["id"],
                "guards": pending,
            },
        )
    applied = _apply(record["id"], user, accept=body.accept, idempotency_key=None, with_changes=False)
    header = _header(source)
    summary = applied["summary"]
    counts = {
        "added_count": summary["added"],
        "kept_count": summary["changed"] + summary["unchanged"],
        "removed_count": summary["removed"],
    }
    if counts_only:
        return DirectoryJobImportResult(
            **header, plan_id=applied["id"], no_change=bool(summary.get("no_change")), **counts
        )
    removed, cut = _capped(_held_emails(record, "removed"))
    return DirectoryImportResult(
        **header,
        plan_id=applied["id"],
        no_change=bool(summary.get("no_change")),
        notices=[ImportNotice(**n) for n in summary.get("notices", [])],
        unmatched_emails=directory_imports_repo().unmatched_emails(source),
        removed_count=summary["removed"],
        removed_emails=removed,
        removed_truncated=cut,
        added_count=counts["added_count"],
        kept_count=counts["kept_count"],
    )


@router.put("/sources/{source}", response_model=DirectoryImportResult | DirectoryImportDryRun)
def replace_directory_source(
    body: DirectoryImport,
    source: SourceName = Path(description="Name of the directory the rows come from, such as `hr` or `workspace`."),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
    channel_header: Annotated[str | None, Header(alias="X-Agnes-Channel")] = None,
) -> DirectoryImportResult | DirectoryImportDryRun:
    """Plan and apply an import of `source` in one call, the shorthand for `POST /sources/{source}/imports` followed by `POST /sources/{source}/imports/{id}/apply`. `rows` give each person's unit, the path of units above it (whose last entry must be the unit itself, else `422 directory_rows_inconsistent` names the rows), their manager's email, their title and their name; every row is stored, keyed by email, whether or not that person has an account yet, and `unmatched_emails` lists the ones without an account today. `mode` is `replace` (default: the rows are everyone the source holds), `upsert` or `delete` (see the plan route). The answer says how many people were added (`added_count`), kept (`kept_count`) and who the source dropped (`removed_count`, `removed_emails` sorted and at most 200, `removed_truncated` when cut; a dropped person leaves the directory after the grace period and shows in the Departed list until then, unless another source or an admin keeps them), and carries `plan_id`, `no_change` and `notices`. Guards are always on: an import that names nobody with an email, removes more than 20 percent of the source's people (more than 10; the source's `mass_removal_threshold` replaces the 20), carries an older `generated_at` than the stored one, or has rows with no valid email is refused with `409 import_guard_not_accepted`, which lists the guards and the `plan_id`; nothing changes. Send the guard codes in `accept` to import anyway, or apply the kept plan with `POST /sources/{source}/imports/{id}/apply`. With `dry_run: true` the import is planned and nothing is written; the answer is `would_add`, `would_remove`, `would_keep`, `unmatched_count`, the sorted emails (`would_add_emails`, `would_remove_emails`, at most 200 each, with `would_add_truncated` and `would_remove_truncated`), the `guards` that would refuse it and the `plan_id`. Each field of a person is decided on its own: an admin edit wins, then the first source in source order (`GET /api/admin/directory/sources`, reorder with `PATCH /api/admin/directory/sources/{source}`) that speaks for the field, then directory sync fills what is still empty. A source speaks for the fields whose key its rows carry: a row that sends `null` or an empty value for one says the value is unknown, so the next source in source order fills it unless the source holds that field even when empty (`held_empty`); a key left out says nothing, so a file with only `title` changes only titles. A new source goes last in the source order, and an import never removes or overwrites another source's data or an admin edit; the name `admin` and names starting with `sync:` are reserved (`422 directory_source_reserved`). Which unit the Activity center groups people by is decided by the `instance.activity_leaderboard_teams` setting, not by whether an import exists. With super admin mode on, a change that would add or remove members of a unit group holding rights only a super admin grants is refused unless a super admin makes it (`403 super_admin_required`). While the directory is switched off on the instance it answers `409 directory_disabled`."""
    return run_shorthand(body, source, user, channel=_channel(user, channel_header), counts_only=False)


@router.delete("/sources/{source}", response_model=DirectorySourceRemoved)
def remove_directory_source(
    source: SourceName = Path(description="Name of the imported source to remove."),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
    channel_header: Annotated[str | None, Header(alias="X-Agnes-Channel")] = None,
) -> DirectorySourceRemoved:
    """Remove an imported source and the people it holds as an import plan that applies at once. The source disappears at once and its people depart the way a person an import stops listing does: a person no other source, directory sync or admin edit holds departs with the grace period and shows in the Departed list, a person another source still holds stays active, and the fields the other sources give stay. Adding the source again or reverting the removal within the grace period brings them back. Admin edits are never removed. The remaining sources close up the source order. Removing the main source leaves the directory without one, so the identity providers add people again. The removal is explicit, so the `mass_removal` guard does not apply, and it can be reverted with `POST /sources/{source}/imports/{plan_id}/revert` (which brings back the people, the settings and the place in the order; the main-source flag is not restored by a revert, it changes only through preview and confirm). Audited as `directory.source_remove`, with `was_main` saying whether it was the main source. Answers `plan_id`, `removed_count` and `removed_emails` (sorted, at most 200, `removed_truncated` when cut). `404 directory_source_not_found` for a source that does not exist or is not an import; the name `admin` and names starting with `sync:` are reserved (`422 directory_source_reserved`). A SCIM source goes the same way for its people (they depart with the grace period and show in the Departed list, and adding the source again within it brings them back), but it cannot be reverted: its SCIM token, SCIM users and settings go at once, the answer carries `plan_id: null`, and it needs the People section on (`409 people_disabled` otherwise). With super admin mode on, a change that would add or remove members of a unit group holding rights only a super admin grants is refused unless a super admin makes it (`403 super_admin_required`). While the directory is switched off on the instance it answers `409 directory_disabled`."""
    from app.auth.directory_sync import source_admin

    if source_admin.kind_of(source) is not None:
        from app.api.people_gate import require_people

        require_people()
        gone = source_admin.remove_source(source)
        emails, truncated = _capped(gone["removed_emails"])
        log_safe(
            user_id=user.get("id"),
            action="directory.source_remove",
            resource=RESOURCE,
            params={
                "source": source,
                "kind": gone.get("kind"),
                "removed_count": len(gone["removed_emails"]),
                "was_main": bool(gone.get("was_main")),
            },
        )
        return DirectorySourceRemoved(
            source=source,
            plan_id=None,
            removed_count=len(gone["removed_emails"]),
            removed_emails=emails,
            removed_truncated=truncated,
        )
    _reserved(source)
    channel = _channel(user, channel_header)
    was_main = (directory_repo().main_source() or {}).get("source") == source
    try:
        record = plan_removal(source=source, created_by=user.get("id"), channel=channel)
        applied = _apply(record["id"], user, accept=[], idempotency_key=None)
    except DirectoryImportError as exc:
        raise _error(exc) from exc
    removed_all = _held_emails(record, "removed")
    emails, truncated = _capped(removed_all)
    log_safe(
        user_id=user.get("id"),
        action="directory.source_remove",
        resource=RESOURCE,
        params={
            "source": source,
            "plan_id": applied["id"],
            "channel": channel,
            "removed_count": len(removed_all),
            "was_main": was_main,
        },
    )
    return DirectorySourceRemoved(
        source=source,
        plan_id=applied["id"],
        removed_count=len(removed_all),
        removed_emails=emails,
        removed_truncated=truncated,
    )


@job_router.put("/sources/{source}", response_model=DirectoryJobImportResult | DirectoryImportDryRun)
def replace_directory_source_from_job(
    body: DirectoryImport,
    source: SourceName = Path(
        description="Name of the directory the rows come from; the token must carry `directory-import:<source>` for it."
    ),
    user: dict = Depends(require_directory_import_scope),
    _gate: None = Depends(require_directory),
) -> DirectoryJobImportResult | DirectoryImportDryRun:
    """Refresh one directory source from a scheduled job. Only a service account token carrying the token scope `directory-import:<source>` for exactly this source may call it; any other caller, source or route is refused, and a person, an admin included, is `403 token_scope_required` and uses `PUT /api/admin/directory/sources/{source}`. The body, the plan and the always-on guards are the admin shorthand's (`mode`, `accept`, `dry_run`; `409 import_guard_not_accepted` lists the guards that refused it), recorded in the source's history as channel `job`, but the answer carries counts only, never emails. Grants and access policies never change; unit groups follow the directory. With super admin mode on, a change that would add or remove members of a unit group holding rights only a super admin grants is refused unless a super admin makes it (`403 super_admin_required`). While the directory is switched off on the instance it answers `409 directory_disabled`."""
    return run_shorthand(body, source, user, channel="job", counts_only=True)


__all__ = ["DirectorySource", "directory_import_scope", "job_router", "router"]
