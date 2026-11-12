from __future__ import annotations

from typing import Any


def run_certified_queries_check(payload: dict) -> dict[str, Any]:
    from app.instance_config import get_metric_governance_enabled
    from src.repositories import use_pg
    from src.semantic import certified_query_checks as checks

    if not get_metric_governance_enabled():
        return {"status": "skipped", "reason": "feature_disabled"}
    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    certification_id = payload.get("certification_id")
    if certification_id:
        return checks.run_check(str(certification_id))
    queued = [checks.enqueue_check(cid).get("id") for cid in checks.checkable_certification_ids()]
    return {"status": "queued", "checks": len(queued)}
