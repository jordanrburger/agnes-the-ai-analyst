from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth.dependencies import require_person_credential

router = APIRouter(prefix="/api/brain-pages", tags=["brain-pages"])

EventKind = Literal["learned", "changed", "removed", "refused", "settled"]


class BrainLearnedPageOut(BaseModel):
    url: str
    title: str


class BrainLearnedSourceOut(BaseModel):
    name: str | None = Field(None, description="Who said it; null when the person is unknown.")
    conversation_url: str | None = Field(
        None,
        description="Where the caller may open the conversation: their own chat, or the audited transcript for an "
        "admin who may read transcripts. Null otherwise, and always for a sensitive conversation.",
    )


class BrainLearnedEventOut(BaseModel):
    id: str
    kind: EventKind = Field(
        description="`learned` (a new fact), `changed` (its statement changed), `removed` (retired), `refused` "
        "(a proposal Agnes or a person rejected; admins only) or `settled` (a contradiction people settled)."
    )
    at: datetime
    fact: str = Field(description="The fact in one line: the stored statement, or the refused or settled one.")
    item_id: str | None
    reason: str | None = Field(None, description="Why: the decision note, the retire note or the decision's rationale.")
    decided_by: str | None = Field(None, description="Who decided: `Agnes` for the autopilot, else a person's name.")
    sources: list[BrainLearnedSourceOut] = Field(description="Who it came from.")
    page: BrainLearnedPageOut | None = Field(None, description="The Brain page it is on, when the caller may read it.")
    can_undo: bool = Field(
        description="The caller may retire the item (`POST /api/memory/items/{item_id}/retire`): a learned or "
        "changed fact that is still the item's current statement, for an admin or a curator of all its domains."
    )


class BrainLearnedContradictionOut(BaseModel):
    id: str
    question: str
    item_id: str | None
    current: str | None = Field(None, description="What the Brain says now.")
    requested_at: datetime | None
    settle_url: str | None = Field(None, description="The decide page, when the caller may open the request.")
    page: BrainLearnedPageOut | None = None


class BrainLearnedWeekOut(BaseModel):
    learned: int
    changed: int
    removed: int
    settled: int
    refused: int | None = Field(None, description="Null for a caller who is not an admin.")
    contradictions_open: int


class BrainLearnedOut(BaseModel):
    days: int
    week: BrainLearnedWeekOut = Field(description="Counts over the last seven days.")
    contradictions: list[BrainLearnedContradictionOut] = Field(description="Open contradictions, newest first.")
    events: list[BrainLearnedEventOut] = Field(description="What changed over `days`, newest first.")
    sees_refused: bool


def _require_learned_page(_user: dict = Depends(require_person_credential)) -> None:
    from src.brain_pages.learned import enabled

    if not enabled():
        raise HTTPException(status_code=404, detail="Not Found")


@router.get(
    "/learned",
    response_model=BrainLearnedOut,
    description="What the Brain learned: what changed in company memory and why, from recorded events. Facts "
    "learned, changed and removed, contradictions settled and still open, and for admins the proposals that were "
    "refused. Each event says the fact, the reason, who decided, who it came from and the Brain page it is on. A "
    "caller sees only the facts their sessions would receive, and a conversation link only where they may open "
    "it. Behind the `brain_learned_page` switch and Brain pages (404 while off).",
)
def brain_learned(
    days: int = Query(30, ge=1, le=90, description="How many days of events to list, at most 90."),
    _on: None = Depends(_require_learned_page),
    user: dict = Depends(require_person_credential),
) -> BrainLearnedOut:
    from src.brain_pages.learned import learned

    return BrainLearnedOut.model_validate(learned(user, days=days))
