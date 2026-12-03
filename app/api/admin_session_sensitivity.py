from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.admin_session_taxonomy_health import window_since
from app.auth.access import require_admin
from app.auth.session_sensitivity import actor_reaches_restricted
from app.api.session_sensitivity_models import (
    RatingHistoryPage,
    RatingsPage,
    history_after,
    rating_history_page,
    rating_out,
)
from app.auth.super_admin import SUPER_ADMIN_REQUIRED, require_super_admin, require_transcript_access
from app.cursor import MAX_OFFSET
from app.instance_config import get_session_sensitivity_config, get_session_sensitivity_hold_days
from src.audit_helpers import log_safe
from src.repositories import jobs_repo, session_classification_repo
from src.repositories.session_classification_pg import SessionAlreadyErased, SessionEraseInProgress
from src.session_sensitivity.policy import DECISIONS, SensitivityConfig, erase_delay, questions_version

router = APIRouter(prefix="/api/admin/session-analysis/sensitivity", tags=["admin-session-analysis"])

HELD_LIMIT = 100
MAX_BACKFILL_DAYS = 366
RATE_KIND = "session-sensitivity-rate"


class OverrideBody(BaseModel):
    decision: Literal["normal", "restrict", "erase"] | None = None


class HeldSession(BaseModel):
    source: str
    thread_id: str
    user_id: str | None = None
    decision: str
    categories: dict[str, dict[str, Any]] = {}
    classified_at: str | None = None
    override_decision: str | None = None
    override_by: str | None = None
    override_at: str | None = None
    owner_restricted: bool = False
    purged_at: str | None = None


class SensitivityReport(BaseModel):
    enabled: bool
    can_override: bool
    days: int
    thresholds_version: int | None = None
    counts: dict[str, int]
    overridden: int
    purged: int
    unclassified: int
    held: list[HeldSession]


class OverrideResult(BaseModel):
    source: str
    thread_id: str
    override_decision: str | None = None


class BackfillWindow(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    start: datetime = Field(alias="from", description="Rate sessions whose conversation ended at or after this time.")
    end: datetime = Field(alias="to", description="Rate sessions whose conversation ended at or before this time.")

    @model_validator(mode="after")
    def _bounded(self) -> BackfillWindow:
        self.start = _aware(self.start)
        self.end = _aware(self.end)
        if self.start >= self.end:
            raise ValueError("from must be before to")
        if self.end - self.start > timedelta(days=MAX_BACKFILL_DAYS):
            raise ValueError(f"a backfill window spans at most {MAX_BACKFILL_DAYS} days")
        return self

    def payload(self) -> dict[str, str]:
        return {"from": self.start.isoformat(), "to": self.end.isoformat()}


class BackfillEstimateOut(BaseModel):
    sessions: int
    chunks_estimate: int
    estimated_usd: float | None = None
    provider: str


class BackfillResult(BaseModel):
    status: Literal["enqueued", "already_queued"]
    job_id: str | None = None


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


@router.get("", response_model=SensitivityReport)
def sensitivity_report(
    days: int = Query(default=30, ge=1, le=365),
    user: dict = Depends(require_transcript_access),
) -> SensitivityReport:
    config = get_session_sensitivity_config()
    data = session_classification_repo().report(window_since(days), HELD_LIMIT)
    reaches = actor_reaches_restricted(user)
    held = [
        {
            **row,
            **{key: _iso(row[key]) for key in ("classified_at", "override_at", "purged_at")},
            "categories": row.get("categories") if reaches else {},
        }
        for row in data["held"]
    ]
    return SensitivityReport(
        enabled=config is not None,
        can_override=reaches,
        days=days,
        thresholds_version=config.builtin_questions_version if config else None,
        counts={decision: int(data["counts"].get(decision, 0)) for decision in DECISIONS},
        overridden=int(data["overridden"]),
        purged=int(data["purged"]),
        unclassified=int(data["unclassified"]),
        held=[HeldSession(**row) for row in held],
    )


RATED_SOURCES = ("analyst", "chat")


@router.put("/{source}/{thread_id}/override", response_model=OverrideResult)
def set_override(
    source: str,
    thread_id: str,
    body: OverrideBody,
    user: dict = Depends(require_admin),
) -> OverrideResult:
    if not actor_reaches_restricted(user):
        raise HTTPException(status_code=403, detail=SUPER_ADMIN_REQUIRED)
    if source not in RATED_SOURCES:
        raise HTTPException(status_code=400, detail="only analyst sessions and chats are rated")
    config = get_session_sensitivity_config() or SensitivityConfig(erase_hold_days=get_session_sensitivity_hold_days())
    try:
        stored = session_classification_repo().set_override(
            source,
            thread_id,
            body.decision,
            str(user["id"]),
            erase_after=erase_delay(config),
            hold=timedelta(days=config.erase_hold_days),
        )
    except SessionAlreadyErased:
        raise HTTPException(status_code=409, detail={"error": "session_already_erased"}) from None
    except SessionEraseInProgress:
        raise HTTPException(status_code=409, detail={"error": "session_erase_in_progress"}) from None
    if not stored:
        raise HTTPException(status_code=404, detail="no classification stored for this session")
    if body.decision in ("restrict", "erase"):
        from src.session_purge import withdraw_held_signals

        withdraw_held_signals([thread_id], source)
    log_safe(
        user_id=user.get("id"),
        action="session_analysis.sensitivity_override",
        resource=f"{source}/{thread_id}",
        params={"decision": body.decision},
    )
    return OverrideResult(source=source, thread_id=thread_id, override_decision=body.decision)


def sensitivity_config() -> SensitivityConfig:
    config = get_session_sensitivity_config()
    if config is None:
        raise HTTPException(status_code=404, detail={"error": "session_sensitivity_disabled"})
    return config


def require_rating_store() -> Any:
    return session_classification_repo()


def ratings_page(user_id: str | None, limit: int, offset: int, q: str | None = None) -> RatingsPage:
    total, rows = session_classification_repo().ratings_page(user_id=user_id, limit=limit, offset=offset, q=q)
    return RatingsPage(total=total, offset=offset, limit=limit, rows=[rating_out(row) for row in rows])


def _require_restricted_reach(user: dict) -> None:
    if not actor_reaches_restricted(user):
        raise HTTPException(status_code=403, detail=SUPER_ADMIN_REQUIRED)


@router.get("/ratings", response_model=RatingsPage)
def all_ratings(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    q: str | None = Query(None, max_length=200, description="Only thread ids that contain this text."),
    user: dict = Depends(require_super_admin),
) -> RatingsPage:
    """Every stored rating with its scores, newest first. Super admins only, in super admin mode."""
    _require_restricted_reach(user)
    sensitivity_config()
    return ratings_page(None, limit, offset, q)


@router.get("/history", response_model=RatingHistoryPage)
def rating_history(
    source: Literal["analyst", "chat"] | None = Query(None),
    thread_id: str | None = Query(None, min_length=1),
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(None, description="`next_cursor` of the previous page."),
    user: dict = Depends(require_super_admin),
) -> RatingHistoryPage:
    """Earlier ratings of sessions, newest first. The current rating is in `/ratings`. Super admins only, in super admin mode."""
    _require_restricted_reach(user)
    sensitivity_config()
    if thread_id is not None and source is None:
        raise HTTPException(status_code=422, detail="thread_id needs source")
    after = history_after(cursor)
    rows, more = session_classification_repo().history_page(
        source=source, thread_id=thread_id, limit=limit, after=after
    )
    return rating_history_page(rows, more, limit)


@router.post("/backfill/estimate", response_model=BackfillEstimateOut)
def backfill_estimate(body: BackfillWindow, user: dict = Depends(require_super_admin)) -> BackfillEstimateOut:
    """How many sessions that ended in the window a backfill would rate, and what it would cost. Spends nothing."""
    _require_restricted_reach(user)
    config = sensitivity_config()
    scope = session_classification_repo().backfill_scope((body.start, body.end), questions_version(config))
    chunks = math.ceil(scope["sessions"] * scope["chunks_per_session"])
    estimated_usd = None
    if config.provider == "builtin":
        from src.session_sensitivity.builtin import chunk_cost_usd

        estimated_usd = round(chunk_cost_usd(config) * chunks, 2)
    return BackfillEstimateOut(
        sessions=scope["sessions"], chunks_estimate=chunks, estimated_usd=estimated_usd, provider=config.provider
    )


@router.post("/backfill", response_model=BackfillResult)
def backfill(body: BackfillWindow, user: dict = Depends(require_super_admin)) -> BackfillResult:
    """Queue rating of the sessions whose conversation ended in the window."""
    _require_restricted_reach(user)
    sensitivity_config()
    require_rating_store()
    payload = body.payload()
    job = jobs_repo().enqueue(
        RATE_KIND, payload, idempotency_key=f"{RATE_KIND}:backfill:{payload['from']}:{payload['to']}"
    )
    deduped = bool(job and job.get("deduped"))
    job_id = str(job["id"]) if job else None
    log_safe(
        user_id=user.get("id"),
        action="session_analysis.sensitivity_backfill",
        resource="session_analysis.sensitivity",
        params={**payload, "job_id": job_id, "deduped": deduped},
    )
    return BackfillResult(status="already_queued" if deduped else "enqueued", job_id=job_id)
