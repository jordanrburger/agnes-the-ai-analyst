from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.api.admin_directory import RESOURCE
from app.api.directory import require_directory
from app.auth.access import require_admin
from src.audit_helpers import log_safe
from src.directory.absences import UNMATCHED_SHOWN, WINDOW_DAYS, import_absences
from src.repositories.directory_pg import reserved_source_error

router = APIRouter(prefix="/api/admin/directory", tags=["admin-directory"])

SourceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class AbsenceRow(BaseModel):
    """One approved absence of one person. Any other field of the row is ignored and never stored."""

    email: str = Field(
        min_length=1,
        max_length=320,
        description="The person's email, matched case-insensitively against the emails and aliases the directory holds.",
    )
    start_date: date = Field(description="The first day of the absence.")
    end_date: date = Field(description="The last day of the absence; not before `start_date`.")
    start_half_day: bool | None = Field(
        default=False, description="The absence starts at midday on `start_date`: the person works that morning."
    )
    end_half_day: bool | None = Field(
        default=False, description="The absence ends at midday on `end_date`: the person is back that afternoon."
    )
    status: str | None = Field(
        default=None,
        max_length=40,
        description="Optional. A row whose status is anything but `approved` is skipped and counted in `not_approved`; the status is never stored.",
    )

    @model_validator(mode="after")
    def _ordered(self) -> AbsenceRow:
        if self.end_date < self.start_date:
            raise ValueError("end_date is before start_date")
        return self


class AbsencesImport(BaseModel):
    rows: list[AbsenceRow] = Field(
        max_length=100_000,
        description="The source's approved absences. They replace what the source held inside the window; an empty list clears it.",
    )
    dry_run: bool = Field(default=False, description="Count what the import would do and write nothing.")


class AbsencesImportResult(BaseModel):
    source: str
    dry_run: bool
    window_start: date = Field(description=f"Today minus {WINDOW_DAYS} days: the first day Agnes keeps.")
    window_end: date = Field(description=f"Today plus {WINDOW_DAYS} days: the last day Agnes keeps.")
    received: int = Field(description="Rows in the request.")
    stored: int = Field(description="Absences the source holds in the window after the import.")
    outside_window: int = Field(description="Rows wholly outside the window, dropped.")
    not_approved: int = Field(description="Rows with a status other than `approved`, skipped.")
    unmatched: int = Field(description="Emails the directory does not know, skipped.")
    unmatched_emails: list[str] = Field(
        description=f"Those emails, sorted, at most {UNMATCHED_SHOWN}; match them with an alias or import the person first."
    )
    removed: int = Field(description="Absences of this source in the window that the import no longer lists, deleted.")
    expired: int = Field(description="Absences of any source that ended before the window, deleted on every import.")


@router.put("/sources/{source}/absences", response_model=AbsencesImportResult)
def import_directory_absences(
    body: AbsencesImport,
    source: SourceName = Path(
        description="Where the absences come from, such as `hr`; it need not be a source that imports people."
    ),
    user: dict = Depends(require_admin),
    _gate: None = Depends(require_directory),
) -> AbsencesImportResult:
    """Replace the approved absences of `source` inside the window from today minus 30 days to today plus 30 days, so People can show who is away. Each row names a person by `email` (matched case-insensitively against the emails and aliases of the directory, the way an import pairs people), `start_date` and `end_date` (the first and last day), and optionally `start_half_day` (the absence starts at midday) and `end_half_day` (it ends at midday). Agnes stores only the person, the source, the days and the half-day marks: never a reason, a type of leave, a comment or an approval status. Export approved absences only; a row with a `status` other than `approved` is skipped (`not_approved`), and any other field is ignored. Rows wholly outside the window are dropped (`outside_window`), emails the directory does not know are skipped (`unmatched`, listed in `unmatched_emails`), and the source's absences in the window that the rows no longer list are deleted (`removed`); an empty `rows` clears the source. Every import also deletes the absences of every source that ended before the window (`expired`). With `dry_run` it answers the same counts and writes nothing. The names `admin` and `sync:…` are reserved (`422 directory_source_reserved`). While the directory is switched off on the instance it answers `409 directory_disabled`."""
    reserved = reserved_source_error(source)
    if reserved:
        raise HTTPException(status_code=422, detail={"error": "directory_source_reserved", "message": reserved})
    result = import_absences(source, [row.model_dump() for row in body.rows], dry_run=body.dry_run)
    log_safe(
        user_id=user.get("id"),
        action="directory.absences_import",
        resource=RESOURCE,
        params={
            "source": source,
            "dry_run": body.dry_run,
            **{
                key: result[key]
                for key in ("received", "stored", "outside_window", "not_approved", "unmatched", "removed", "expired")
            },
        },
    )
    return AbsencesImportResult(**result)
