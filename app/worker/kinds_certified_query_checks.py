from __future__ import annotations

from typing import Any


def run_certified_queries_check(payload: dict) -> dict[str, Any]:
    from src.repositories import use_pg
    from src.semantic import certified_query_checks as checks

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    certification_id = payload.get("certification_id")
    if certification_id:
        return checks.run_check(str(certification_id))
    queued = [checks.enqueue_check(cid).get("id") for cid in checks.checkable_certification_ids()]
    return {"status": "queued", "checks": len(queued)}
