from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

INSTANCE_DEFAULT_DAYS = 30


def prune_workflow_runs(now: datetime | None = None) -> dict[str, Any]:
    from app.instance_config import get_audit_retention_days, get_workflow_runs_retention_days
    from src.repositories import use_pg, workflow_retention_repo
    from src.workflows.exposure import instance_owner_id

    from app.instance_config import get_agent_workflows_works

    if not use_pg() or not get_agent_workflows_works():
        return {"pruned": 0, "skipped": True}
    moment = now or datetime.now(UTC)
    days = get_workflow_runs_retention_days()
    if days == 0:
        return {"pruned": 0, "skipped": True, "days": 0}
    all_before = moment - timedelta(days=days) if days is not None else None
    instance_before = moment - timedelta(days=INSTANCE_DEFAULT_DAYS) if days is None else None
    audit_days = get_audit_retention_days()
    pruned = workflow_retention_repo().prune_finished_runs(
        all_before=all_before,
        instance_before=instance_before,
        instance_owner_id=instance_owner_id() if instance_before is not None else None,
        audit_before=moment - timedelta(days=audit_days) if audit_days > 0 else None,
    )
    return {
        "pruned": pruned,
        "skipped": False,
        "days": days if days is not None else f"instance:{INSTANCE_DEFAULT_DAYS}",
    }
