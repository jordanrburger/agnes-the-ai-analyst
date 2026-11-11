from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.admin_session_taxonomy_health import window_since
from app.auth.access import require_admin
from app.auth.super_admin import guard_super_admin_change, require_transcript_access
from app.instance_config import get_session_sensitivity_config
from src.audit_helpers import log_safe
from src.repositories import session_classification_repo
from src.session_analysis.sensitivity import DECISIONS

router = APIRouter(prefix="/api/admin/session-analysis/sensitivity", tags=["admin-session-analysis"])

HELD_LIMIT = 100


class OverrideBody(BaseModel):
    decision: Literal["normal", "restricted", "not_saved"] | None = None


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


@router.get("")
def sensitivity_report(
    days: int = Query(default=30, ge=1, le=365),
    _user: dict = Depends(require_transcript_access),
) -> dict:
    config = get_session_sensitivity_config()
    data = session_classification_repo().report(window_since(days), HELD_LIMIT)
    held = [
        {**row, **{key: _iso(row[key]) for key in ("classified_at", "override_at", "purged_at")}}
        for row in data["held"]
    ]
    return {
        "enabled": config is not None,
        "days": days,
        "thresholds_version": config.version if config else None,
        "counts": {decision: int(data["counts"].get(decision, 0)) for decision in DECISIONS},
        "overridden": int(data["overridden"]),
        "purged": int(data["purged"]),
        "unclassified": int(data["unclassified"]),
        "held": held,
    }


@router.put("/{source}/{thread_id}/override")
def set_override(
    source: str,
    thread_id: str,
    body: OverrideBody,
    user: dict = Depends(require_admin),
) -> dict:
    guard_super_admin_change(user)
    if source != "analyst":
        raise HTTPException(status_code=400, detail="only analyst sessions are classified")
    if not session_classification_repo().set_override(source, thread_id, body.decision, str(user["id"])):
        raise HTTPException(status_code=404, detail="no classification stored for this session")
    log_safe(
        user_id=user.get("id"),
        action="session_analysis.sensitivity_override",
        resource=f"{source}/{thread_id}",
        params={"decision": body.decision},
    )
    return {"source": source, "thread_id": thread_id, "override_decision": body.decision}
