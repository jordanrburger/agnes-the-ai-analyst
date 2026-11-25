from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.auth.super_admin import require_transcript_access
from app.switches import switch_value
from src.repositories import session_taxonomy_repo

TaxonomyLevel = Literal["topic", "category", "theme"]


def window_since(days: int, now: datetime | None = None) -> datetime:
    start_of_today = (now or datetime.now(UTC)).replace(hour=0, minute=0, second=0, microsecond=0)
    return start_of_today - timedelta(days=days - 1)


def hierarchy_enabled() -> bool:
    return bool(switch_value("session_analysis_hierarchy"))


def refuse_unless_hierarchy(**params: object) -> None:
    used = sorted(name for name, value in params.items() if value not in (None, False, ""))
    if used and not hierarchy_enabled():
        raise HTTPException(
            status_code=404,
            detail={
                "code": "session_analysis_hierarchy_disabled",
                "message": f"{', '.join(used)} needs the session_analysis_hierarchy switch on",
            },
        )


def require_hierarchy(_user: dict = Depends(require_transcript_access)) -> None:
    if not hierarchy_enabled():
        raise HTTPException(
            status_code=404,
            detail={
                "code": "session_analysis_hierarchy_disabled",
                "message": "the Conversation Taxonomy needs the session_analysis_hierarchy switch on",
            },
        )


router = APIRouter(
    prefix="/api/admin/session-analysis/taxonomy",
    tags=["admin-session-analysis"],
    dependencies=[Depends(require_hierarchy)],
)


class TaxonomyHealthMetrics(BaseModel):
    conversations: int
    users: int
    succeeded: int
    success_rate: float | None
    failures: int
    behavioral_failures: int
    behavioral_share: float | None
    failure_types: dict[str, int]
    signals: dict[str, int]
    signals_per_conversation: dict[str, float | None]
    knowledge_missing: int
    attributed_conversations: int
    attributed_share: float | None


class TaxonomyNodeHealth(TaxonomyHealthMetrics):
    node_id: str
    name: str | None
    parent_id: str | None
    status: str


class TaxonomyHealth(BaseModel):
    level: TaxonomyLevel
    days: int
    since: datetime
    until: datetime
    nodes: list[TaxonomyNodeHealth]
    unplaced: TaxonomyHealthMetrics | None = None


@router.get("/health", response_model=TaxonomyHealth)
def get_taxonomy_health(
    level: TaxonomyLevel = Query(default="topic"),
    days: int = Query(default=30, ge=1, le=365),
    _user: dict = Depends(require_transcript_access),
) -> dict:
    """Per-node health of the conversation taxonomy over a trailing window.

    One row per live Conversation Theme, Category or Topic at `level`: conversations and
    distinct users, success rate, the behavioural share of failures and the failure-type mix,
    memory signals per conversation by kind, and the share of conversations an attributed
    memory item reached. A conversation counts toward the node its current path places it
    in; probes and conversations outside every Topic count toward none.

    At `category` and `theme` level, `unplaced` carries the same health for the conversations
    in a Topic that has no Conversation Category, so the Category rows plus `unplaced` add up to
    the Topic rows. A Category with no live Theme counts toward no Theme. `unplaced` is `null`
    at `topic` level.
    """
    until = datetime.now(UTC)
    since = window_since(days)
    repo = session_taxonomy_repo()
    nodes = repo.node_health(level=level, since=since, until=until, window_on="conversation_start")
    unplaced = (
        None if level == "topic" else repo.unplaced_health(since=since, until=until, window_on="conversation_start")
    )
    return {"level": level, "days": days, "since": since, "until": until, "nodes": nodes, "unplaced": unplaced}
