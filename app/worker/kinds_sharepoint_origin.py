from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.worker.registry import Deferred
from src.repository_errors import RequiresPostgresBackend

KIND = "sharepoint-origin-classify"
BATCH_SIZE = 5000
RERUN_AFTER = timedelta(seconds=5)


def run_sharepoint_origin_classify(payload: dict) -> dict | Deferred:
    from src.repositories import sp_origin_repo

    try:
        repo = sp_origin_repo()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires the Postgres app-state backend"}
    anchored = repo.classify_graph_anchored(BATCH_SIZE)
    children = repo.classify_sharepoint_children(BATCH_SIZE - anchored) if anchored < BATCH_SIZE else 0
    classified = anchored + children
    if classified >= BATCH_SIZE or (classified and repo.pending_count()):
        return Deferred(run_after=datetime.now(UTC) + RERUN_AFTER)
    return {"status": "ok", "classified": classified}
