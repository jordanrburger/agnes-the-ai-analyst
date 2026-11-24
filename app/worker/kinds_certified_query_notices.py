from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.worker.registry import Deferred

HELD_RETRY = timedelta(minutes=30)


def run_certified_query_recertified(payload: dict) -> dict[str, Any]:
    from app.instance_config import get_metric_governance_enabled
    from src.repositories import use_pg
    from src.semantic import certified_query_notices as notices

    if not get_metric_governance_enabled():
        return {"status": "skipped", "reason": "feature_disabled"}
    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    return notices.run(str(payload["certification_id"]))


def delivery_held() -> Deferred | None:
    from app.instance_config import get_metric_governance_enabled

    return None if get_metric_governance_enabled() else Deferred(run_after=datetime.now(UTC) + HELD_RETRY)
