from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.session_sensitivity_models import RatingsPage, rating_out
from app.auth.dependencies import get_current_user
from app.cursor import MAX_OFFSET
from app.instance_config import get_session_sensitivity_config
from src.repositories import session_classification_repo
from src.source_access.principal import is_view_as

router = APIRouter(prefix="/api/me/sessions", tags=["me"])


@router.get("/ratings", response_model=RatingsPage)
def own_ratings(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    user: dict = Depends(get_current_user),
) -> RatingsPage:
    """The caller's own rated sessions with their scores, decisions, rating date, provider and versions."""
    if get_session_sensitivity_config() is None:
        raise HTTPException(status_code=404, detail={"error": "session_sensitivity_disabled"})
    if is_view_as(user):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "view_as_not_allowed",
                "message": "A person's session ratings are theirs alone; they are not shown while viewing as them.",
            },
        )
    total, rows = session_classification_repo().ratings_page(user_id=str(user["id"]), limit=limit, offset=offset)
    return RatingsPage(total=total, offset=offset, limit=limit, rows=[rating_out(row) for row in rows])
