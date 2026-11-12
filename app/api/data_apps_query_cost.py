from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.data_apps import _feature_gate, _get_row_or_404, _reject_linked, _require_app_editor
from app.auth.dependencies import get_current_user
from src.data_apps import query_cost

router = APIRouter(prefix="/api/data-apps", tags=["data-apps"])

QueryCostPeriod = Literal["today", "yesterday", "last_7_days", "last_30_days", "last_90_days"]


class DataAppQueryCostSummary(BaseModel):
    queries: int
    failed: int
    bytes_scanned: int
    bytes_billed: int
    duration_ms: int
    people: int


class DataAppQueryCostDay(BaseModel):
    day: str
    queries: int
    bytes_billed: int
    duration_ms: int


class DataAppQueryCostPerson(BaseModel):
    user_id: str
    name: str
    email: str | None = None
    queries: int
    bytes_scanned: int
    bytes_billed: int
    duration_ms: int
    share: float


class DataAppQueryCostOut(BaseModel):
    slug: str
    period: QueryCostPeriod
    since: str
    until: str
    data_identity: Literal["owner", "viewer", "service_account"]
    summary: DataAppQueryCostSummary
    daily: list[DataAppQueryCostDay]
    by_user: list[DataAppQueryCostPerson]


@router.get("/{slug}/query-cost", response_model=DataAppQueryCostOut)
def get_data_app_query_cost(
    slug: str,
    period: QueryCostPeriod = Query(default=query_cost.DEFAULT_PERIOD),
    user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Queries a hosted data app sent, the data they scanned and billed, how long they ran and who ran them.

    Owner, collaborator or Admin only, and ``404 query_cost_disabled`` until an admin turns on the
    ``data_app_query_cost`` switch. Counts only queries stamped with the app's slug. Only BigQuery reports
    billed bytes.
    """
    _feature_gate()
    if not query_cost.enabled():
        raise HTTPException(status_code=404, detail="query_cost_disabled")
    row = _get_row_or_404(slug, user=user)
    _require_app_editor(user, row)
    _reject_linked(row)
    return query_cost.build_report(row, period)
