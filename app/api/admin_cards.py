from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.auth.access import require_admin
from src.push.statuses import LEDGER_RETENTION

router = APIRouter(prefix="/api/admin/cards", tags=["admin-cards"])

DEFAULT_DAYS = 7
MAX_DAYS = 365


class CardKindSummary(BaseModel):
    kind: str
    raised: int
    answered_by_people: int
    pending: int
    unknown: int
    median_seconds: float | None
    p90_seconds: float | None


class CardOutcome(BaseModel):
    kind: str
    outcome: str
    surface: str | None
    cards: int
    median_seconds: float | None
    p90_seconds: float | None


class CardPushes(BaseModel):
    kind: str
    sent: int
    opened: int


class CardsReport(BaseModel):
    days: int
    since: datetime
    generated_at: datetime
    pushes_since: datetime
    kinds: list[CardKindSummary]
    outcomes: list[CardOutcome]
    pushes: list[CardPushes]


@router.get("/report", response_model=CardsReport)
def cards_report(
    days: Annotated[int, Query(ge=1, le=MAX_DAYS)] = DEFAULT_DAYS,
    _admin: dict = Depends(require_admin),
) -> dict:
    """How chat cards that waited on a person were answered, for the cards raised in the last `days` days.

    `kinds` has one entry per card kind (approval, question) with how many were raised, answered by a person, still
    pending or of unknown outcome, and the median and 90th percentile seconds until a person answered. `outcomes`
    splits them by outcome and by the surface the winning answer says it came from (`iphone`, `macos`, `web`, `cli`
    or `unknown`; `null` when no person answered). A surface is what the client reported about itself. `pushes`
    counts, per kind and device, the notifications Apple accepted from `pushes_since` on and how many of those a person
    opened: the delivery ledger keeps 30 days, and only of phones that are still registered, because removing a phone
    removes its history. A question answered through an engine that confirms it only in its own response is timed until
    that confirmation. No prompt, title, command or answer is recorded.
    """
    from src.repositories import chat_card_facts_repo

    now = datetime.now(UTC)
    since = now - timedelta(days=days)
    pushes_since = max(since, now - LEDGER_RETENTION)
    return {
        "days": days,
        "since": since,
        "generated_at": now,
        "pushes_since": pushes_since,
        **chat_card_facts_repo().report(since, pushes_since),
    }
