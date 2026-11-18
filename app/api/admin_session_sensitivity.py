from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.admin_session_taxonomy_health import window_since
from app.auth.access import require_admin
from app.auth.session_sensitivity import actor_reaches_restricted
from app.auth.super_admin import SUPER_ADMIN_REQUIRED, require_transcript_access
from app.instance_config import get_session_sensitivity_config, get_session_sensitivity_hold_days
from src.audit_helpers import log_safe
from src.repositories import session_classification_repo
from src.session_sensitivity.policy import DECISIONS, SensitivityConfig, erase_delay

router = APIRouter(prefix="/api/admin/session-analysis/sensitivity", tags=["admin-session-analysis"])

HELD_LIMIT = 100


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


@router.put("/{source}/{thread_id}/override", response_model=OverrideResult)
def set_override(
    source: str,
    thread_id: str,
    body: OverrideBody,
    user: dict = Depends(require_admin),
) -> OverrideResult:
    if not actor_reaches_restricted(user):
        raise HTTPException(status_code=403, detail=SUPER_ADMIN_REQUIRED)
    if source != "analyst":
        raise HTTPException(status_code=400, detail="only analyst sessions are classified")
    config = get_session_sensitivity_config()
    erase_after = erase_delay(config or SensitivityConfig(erase_hold_days=get_session_sensitivity_hold_days()))
    if not session_classification_repo().set_override(
        source, thread_id, body.decision, str(user["id"]), erase_after=erase_after
    ):
        raise HTTPException(status_code=404, detail="no classification stored for this session")
    if body.decision in ("restrict", "erase"):
        from src.session_purge import withdraw_held_signals

        withdraw_held_signals([thread_id])
    log_safe(
        user_id=user.get("id"),
        action="session_analysis.sensitivity_override",
        resource=f"{source}/{thread_id}",
        params={"decision": body.decision},
    )
    return OverrideResult(source=source, thread_id=thread_id, override_decision=body.decision)
