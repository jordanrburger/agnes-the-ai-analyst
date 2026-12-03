from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request

from app.api.issues import _issues_repo, _public_base_url, _reporter, _server_context, _surface, file_report
from app.api.session_sensitivity_models import (
    RatingHistoryPage,
    RatingReportBody,
    RatingReported,
    RatingsPage,
    history_after,
    rating_history_page,
    rating_out,
)
from app.auth.dependencies import get_current_user
from app.auth.session_sensitivity import effective_decision
from app.cursor import MAX_OFFSET
from app.instance_config import get_session_sensitivity_config
from src.repositories import session_classification_repo
from src.source_access.principal import is_view_as

router = APIRouter(prefix="/api/me/sessions", tags=["me"])


def _refuse_view_as(user: dict) -> None:
    if is_view_as(user):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "view_as_not_allowed",
                "message": "A person's session ratings are theirs alone; they are not shown while viewing as them.",
            },
        )


def _require_own_ratings(user: dict) -> None:
    if get_session_sensitivity_config() is None:
        raise HTTPException(status_code=404, detail={"error": "session_sensitivity_disabled"})
    _refuse_view_as(user)


def _own_rated_row(source: str, thread_id: str, user_id: str) -> dict[str, Any]:
    row = session_classification_repo().get(source, thread_id)
    if row is None or row.get("rated_at") is None or row.get("user_id") != user_id:
        raise HTTPException(status_code=404, detail={"error": "rating_not_found"})
    return row


@router.get("/ratings", response_model=RatingsPage)
def own_ratings(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    q: str | None = Query(None, max_length=200, description="Only thread ids that contain this text."),
    user: dict = Depends(get_current_user),
) -> RatingsPage:
    """The caller's own rated sessions with their scores, decisions, rating date, provider and versions."""
    _require_own_ratings(user)
    total, rows = session_classification_repo().ratings_page(user_id=str(user["id"]), limit=limit, offset=offset, q=q)
    return RatingsPage(total=total, offset=offset, limit=limit, rows=[rating_out(row) for row in rows])


@router.get("/ratings/history", response_model=RatingHistoryPage)
def own_rating_history(
    source: Literal["analyst", "chat"] | None = Query(None),
    thread_id: str | None = Query(None, min_length=1),
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(None, description="`next_cursor` of the previous page."),
    user: dict = Depends(get_current_user),
) -> RatingHistoryPage:
    """Earlier ratings of the caller's own sessions, newest first. The current rating is in `/ratings`."""
    _require_own_ratings(user)
    if thread_id is not None and source is None:
        raise HTTPException(status_code=422, detail="thread_id needs source")
    if thread_id is not None:
        _own_rated_row(source, thread_id, str(user["id"]))
    after = history_after(cursor)
    rows, more = session_classification_repo().history_page(
        source=source, thread_id=thread_id, limit=limit, after=after, user_id=str(user["id"])
    )
    return rating_history_page(rows, more, limit)


@router.post("/ratings/{source}/{thread_id}/report", response_model=RatingReported, status_code=201)
def report_rating(
    source: Literal["analyst", "chat"],
    thread_id: str,
    body: RatingReportBody,
    request: Request,
    background: BackgroundTasks,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
) -> RatingReported:
    """File an issue that says one of the caller's own ratings is wrong. Administrators with transcript access read it."""
    _require_own_ratings(user)
    reporter_id, reporter_email = _reporter(user)
    row = _own_rated_row(source, thread_id, reporter_id)
    base_url = _public_base_url(request)
    issue = file_report(
        repo,
        background,
        base_url=base_url,
        title=f"Wrong session rating: {source}/{thread_id}",
        body=body.reason,
        kind="wrong_answer",
        created_by=reporter_id,
        created_by_email=reporter_email,
        source_surface=_surface(request),
        page_url=f"{base_url}/admin/session-analysis?view=sensitivity",
        context={
            "session_rating": {
                "source": source,
                "thread_id": thread_id,
                "decision": effective_decision(row),
                "rated_at": row["rated_at"].isoformat(),
            },
            **{k: v for k, v in _server_context(request).items() if v},
        },
    )

    from src.audit_helpers import log_safe

    log_safe(
        user_id=reporter_id,
        action="issue.report",
        resource=issue["id"],
        params={"kind": issue["kind"], "surface": issue["source_surface"]},
    )
    return RatingReported(id=issue["id"], number=issue["number"], source=source, thread_id=thread_id)
