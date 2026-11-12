from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator

from app.auth.access import require_admin
from app.switches import switch_value
from src.audit_helpers import log_safe
from src.corporate_memory.sensitive_note_screen import NoLabelModel, archive_flagged, screen

router = APIRouter(prefix="/api/admin/memory/notes", tags=["admin-user-memory"])

SWITCH = "personal_notes_sensitive_screen"


class ScreenRequest(BaseModel):
    before: datetime = Field(description="Screen notes captured automatically before this time (ISO 8601, with zone).")
    label: bool = Field(default=False, description="Label every screened note with the model; spends model calls.")
    archive: bool = Field(
        default=False, description="Take every note the model labelled sensitive out of use; needs label."
    )
    dry_run: bool = Field(default=False, description="Archive nothing, even with archive set.")

    @field_validator("before")
    @classmethod
    def _zoned(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("before needs a time zone, for example 2026-10-28T22:40:49Z")
        return value

    @model_validator(mode="after")
    def _archive_needs_label(self) -> ScreenRequest:
        if self.archive and not self.label:
            raise ValueError("archive needs label: only a note the model labels sensitive is archived")
        return self


class LabellingReport(BaseModel):
    notes: int
    model: str | None = None
    estimated_usd: float | None = None
    ran: bool
    failed: int


class ScreenReport(BaseModel):
    """Counts only: the text of a note is never returned."""

    run_id: str
    before: str
    screened: int
    term_hits: dict[str, int]
    flagged: int
    categories: dict[str, int]
    owners: dict[str, int]
    labelling: LabellingReport
    archived: int
    notified_owners: int
    dry_run: bool


@router.post("/screen", response_model=ScreenReport)
def screen_sensitive_notes(body: ScreenRequest, admin: dict = Depends(require_admin)) -> ScreenReport:
    """Screen the notes personal capture saved automatically before a time for sensitive topics, and optionally take the ones the model labels sensitive out of use. Notes people typed themselves are never screened. The term screens' hits are counted but never archive a note on their own. Answers counts by category and by owner, never a note's text."""
    if not switch_value(SWITCH):
        raise HTTPException(status_code=404, detail={"code": "sensitive_screen_disabled", "message": "Not found"})
    try:
        result = screen(body.before, label=body.label)
    except NoLabelModel:
        raise HTTPException(
            status_code=409,
            detail={"code": "no_label_model", "message": "No model is configured to label notes on this instance."},
        ) from None
    archive = body.archive and not body.dry_run
    if archive:
        archive_flagged(result, actor_id=str(admin["id"]))
    report = result.report()
    log_safe(
        user_id=str(admin["id"]),
        action="memory.sensitive_notes_screen",
        resource="memory_notes",
        params={
            "run_id": result.run_id,
            "before": report["before"],
            "label": body.label,
            "archive": archive,
            "screened": report["screened"],
            "term_hits": report["term_hits"],
            "flagged": report["flagged"],
            "categories": report["categories"],
            "owners": len(report["owners"]),
            "labelled": report["labelling"]["ran"],
            "label_failed": report["labelling"]["failed"],
            "archived": report["archived"],
        },
        result="success",
    )
    return ScreenReport(**report, dry_run=body.dry_run)
