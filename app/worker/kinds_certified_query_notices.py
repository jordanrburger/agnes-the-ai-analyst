from __future__ import annotations

from typing import Any


def run_certified_query_recertified(payload: dict) -> dict[str, Any]:
    from app.instance_config import get_metric_governance_enabled
    from src.repositories import use_pg
    from src.semantic import certified_query_notices as notices

    if not get_metric_governance_enabled():
        return {"status": "skipped", "reason": "feature_disabled"}
    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    return notices.run(str(payload["certification_id"]))
