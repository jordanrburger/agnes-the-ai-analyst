from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.api.data_apps import _feature_gate, _get_row_or_404, _reject_linked, _require_app_editor
from app.auth.dependencies import get_current_user
from src.data_apps import usage

router = APIRouter(prefix="/api/data-apps", tags=["data-apps"])


class DataAppUsageSummary(BaseModel):
    opens: int
    unique_viewers: int
    last_opened_at: datetime | None = None


class DataAppUsageDay(BaseModel):
    day: str
    opens: int
    unique_viewers: int


class DataAppUsageViewer(BaseModel):
    user_id: str
    name: str
    email: str | None = None
    opens: int
    last_opened_at: datetime | None = None


class DataAppUsagePath(BaseModel):
    path: str
    opens: int
    unique_viewers: int
    share: float
    last_opened_at: datetime | None = None


class DataAppUsageOut(BaseModel):
    slug: str
    usage_tracking: bool
    days: int
    summary: DataAppUsageSummary
    daily: list[DataAppUsageDay]
    viewers: list[DataAppUsageViewer]
    paths: list[DataAppUsagePath] | None = None


@router.get("/{slug}/usage", response_model=DataAppUsageOut, response_model_exclude_unset=True)
def get_data_app_usage(
    slug: str,
    days: int = Query(default=usage.DEFAULT_DAYS, ge=1, le=usage.MAX_DAYS),
    user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Opens, unique viewers, last opened, a daily series and the viewers of a hosted data app.

    Owner, collaborator or Admin only. Opens are counted for every app while the instance's
    ``open_counts`` switch is on, otherwise only while ``usage_tracking`` is on; ``viewers``
    lists only opens recorded with ``usage_tracking`` on. An open is one signed-in person
    loading the app's page, counted at most once per person per 15 minutes. While the
    ``open_counts`` switch is on, ``paths`` lists each page (normalized path) with its
    opens, distinct people, share of the app's people and last opened time.
    """
    _feature_gate()
    row = _get_row_or_404(slug, user=user)
    _require_app_editor(user, row)
    _reject_linked(row)
    return usage.build_report(row, days)
