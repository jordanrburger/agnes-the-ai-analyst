"""Opt-in UI previews: visits and thumbs feedback. Postgres-only (A3)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.artifacts.access import artifacts_enabled, human_id
from app.auth.access import require_admin
from app.auth.dependencies import get_current_user
from app.auth.session_principal import PRINCIPAL_TYPES
from app.switches import switch_value
from src.audit_helpers import log_safe
from src.repositories import use_pg

router = APIRouter(tags=["ui-previews"])

PREVIEW_SWITCHES: dict[str, str] = {"artifacts-list": "artifacts_list_preview"}
MAX_COMMENT_LENGTH = 2000


def preview_enabled(key: str) -> bool:
    switch = PREVIEW_SWITCHES.get(key)
    if switch is None:
        return False
    return bool(switch_value(switch)) and artifacts_enabled() and use_pg()


class MyFeedback(BaseModel):
    vote: int | None = None
    comment: str | None = None


class UiPreviewState(BaseModel):
    key: str
    enabled: bool
    my_feedback: MyFeedback | None = None


class FeedbackRequest(BaseModel):
    vote: Literal[-1, 1]
    comment: str | None = Field(default=None, max_length=MAX_COMMENT_LENGTH)


class UiPreviewFeedbackRow(BaseModel):
    preview_key: str
    user_id: str
    first_seen_at: str | None = None
    last_seen_at: str | None = None
    visit_days: int
    vote: int | None = None
    comment: str | None = None
    voted_at: str | None = None


class FeedbackComment(BaseModel):
    user_id: str
    name: str | None = None
    vote: int | None = None
    comment: str
    voted_at: str | None = None


class UiPreviewSummary(BaseModel):
    visitors: int
    returning: int
    up: int
    down: int
    comments: list[FeedbackComment]


def _person(user: Any = Depends(get_current_user)) -> str:
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(
            status_code=403,
            detail={"error": "person_required", "message": "UI previews are for a person's own credential"},
        )
    return human_id(user)


def _known_key(key: str) -> None:
    if key not in PREVIEW_SWITCHES:
        raise HTTPException(status_code=404, detail={"error": "unknown_preview"})


def _repo() -> Any:
    from src.repositories import ui_preview_feedback_repo

    return ui_preview_feedback_repo()


def _require_enabled(key: str) -> None:
    if not preview_enabled(key):
        raise HTTPException(status_code=404, detail={"error": "preview_disabled"})


def _state(key: str, row: dict[str, Any] | None) -> UiPreviewState:
    mine = MyFeedback(vote=row["vote"], comment=row["comment"]) if row and row["vote"] is not None else None
    return UiPreviewState(key=key, enabled=True, my_feedback=mine)


@router.get("/api/ui-previews/{key}", response_model=UiPreviewState)
def get_ui_preview(key: str, user_id: str = Depends(_person)):
    """Return this person's own feedback for the preview, if any. Read-only."""
    _known_key(key)
    repo = _repo()
    _require_enabled(key)
    return _state(key, repo.get(key, user_id))


@router.post("/api/ui-previews/{key}/visit", response_model=UiPreviewState)
def post_ui_preview_visit(key: str, user_id: str = Depends(_person)):
    """Record this person's visit (one more day only when the UTC date changed)."""
    _known_key(key)
    repo = _repo()
    _require_enabled(key)
    return _state(key, repo.record_visit(key, user_id))


@router.put("/api/ui-previews/{key}/feedback", response_model=UiPreviewFeedbackRow)
def put_ui_preview_feedback(key: str, body: FeedbackRequest, user_id: str = Depends(_person)):
    """Store this person's thumbs vote and optional comment."""
    _known_key(key)
    repo = _repo()
    _require_enabled(key)
    comment = (body.comment or "").strip() or None
    row = repo.set_feedback(key, user_id, body.vote, comment)
    log_safe(
        user_id=user_id,
        action="ui_preview.feedback_submitted",
        resource=key,
        params={"preview_key": key, "vote": body.vote},
    )
    return UiPreviewFeedbackRow(**row)


@router.get("/api/admin/ui-previews/{key}/feedback", response_model=UiPreviewSummary)
def get_ui_preview_feedback_summary(
    key: str,
    limit: int = Query(200, ge=1, le=1000),
    _pid: str = Depends(_person),
    _admin: dict = Depends(require_admin),
):
    """Visitors, returning visitors, votes and comments for one preview."""
    _known_key(key)
    return UiPreviewSummary(**_repo().summary(key, limit=limit))
