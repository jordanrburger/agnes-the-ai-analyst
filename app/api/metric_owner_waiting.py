from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth.access import is_admin_session
from app.auth.dependencies import require_person_credential

router = APIRouter(tags=["metric-catalog"])


class WaitingFindingOut(BaseModel):
    id: str
    target_kind: str = Field(
        description="semantic_model for a proposed change to the metric's definition, source_gap for a fix someone "
        "must make to the data or documents behind it."
    )
    title: str
    address: str | None
    created_at: datetime | None


class WaitingReportOut(BaseModel):
    id: str
    question: str
    comment: str | None
    created_at: datetime | None


class MetricWaitingOut(BaseModel):
    metric_id: str
    owner_user_id: str | None
    findings: list[WaitingFindingOut]
    reports: list[WaitingReportOut]


def _waiting_repo() -> Any:
    from src.repositories import admin_queue_items_repo

    return admin_queue_items_repo()


@router.get("/api/metric-catalog/{metric_id:path}/waiting", response_model=MetricWaitingOut)
def get_metric_waiting(
    metric_id: str,
    user: dict = Depends(require_person_credential),
    repo: Any = Depends(_waiting_repo),
) -> MetricWaitingOut:
    """What waits on a metric's owner: open organisation-wide semantic-layer findings and open reports of a wrong answer.

    The metric's owner or an admin; 404 for anyone else, and while metric governance is off.
    """
    from src.corporate_memory.source_gaps import SOURCE_GAP
    from src.repositories import metric_repo
    from src.semantic.metric_owner_routes import (
        governance_on,
        live_owners,
        metric_id_for_finding,
        readable_memory_domain_ids,
    )

    if not governance_on() or metric_repo().get(metric_id) is None:
        raise _not_found(metric_id)
    owner = live_owners().get(metric_id)
    if not is_admin_session(user) and (owner is None or owner != user.get("id")):
        raise _not_found(metric_id)
    waiting = repo.owner_waiting(metric_id)
    models: dict[str, Any] = {}
    readable = None if is_admin_session(user) else readable_memory_domain_ids(user.get("id"))
    findings = [
        f
        for f in waiting["findings"]
        if (
            (readable is None or set(f["domain_ids"]) <= readable)
            if f["target_kind"] == SOURCE_GAP
            else metric_id_for_finding(f, models) == metric_id
        )
    ]
    return MetricWaitingOut.model_validate(
        {"metric_id": metric_id, "owner_user_id": owner, "findings": findings, "reports": waiting["reports"]}
    )


def _not_found(metric_id: str) -> HTTPException:
    return HTTPException(status_code=404, detail={"error": "metric_not_found", "metric_id": metric_id})
