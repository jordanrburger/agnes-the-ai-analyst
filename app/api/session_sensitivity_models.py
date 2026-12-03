from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class CategoryScore(BaseModel):
    score: float | None = None
    decision: str


class RatingOut(BaseModel):
    source: str
    thread_id: str
    user_id: str | None = None
    rated_at: str | None = None
    provider: str | None = None
    status: str
    decision: str
    categories: dict[str, CategoryScore] = {}
    versions: dict[str, Any] = {}


class RatingsPage(BaseModel):
    total: int
    offset: int
    limit: int
    rows: list[RatingOut]


class RatingReportBody(BaseModel):
    reason: str = Field(min_length=1, max_length=8000)


class RatingReported(BaseModel):
    id: str
    number: int
    source: str
    thread_id: str


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def rating_out(row: dict[str, Any]) -> RatingOut:
    categories = row.get("categories") if isinstance(row.get("categories"), dict) else {}
    return RatingOut(
        source=row["source"],
        thread_id=row["thread_id"],
        user_id=row.get("user_id"),
        rated_at=_iso(row.get("rated_at")),
        provider=row.get("provider"),
        status=row.get("status") or "pending",
        decision=row.get("decision") or "pending",
        categories={
            name: CategoryScore(
                score=entry.get("score") if isinstance(entry.get("score"), (int, float)) else None,
                decision=str(entry.get("decision") or ""),
            )
            for name, entry in (categories or {}).items()
            if isinstance(entry, dict)
        },
        versions=row.get("versions") if isinstance(row.get("versions"), dict) else {},
    )


class RatingHistoryRow(RatingOut):
    id: int


class RatingHistoryPage(BaseModel):
    total: int
    offset: int
    limit: int
    rows: list[RatingHistoryRow]


def rating_history_out(row: dict[str, Any]) -> RatingHistoryRow:
    return RatingHistoryRow(**rating_out(row).model_dump(), id=row["id"])
