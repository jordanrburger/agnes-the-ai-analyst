from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.worker.registry import Deferred
from src.repository_errors import RequiresPostgresBackend

KIND = "sharepoint-origin-classify"
BATCH_SIZE = 5000
RERUN_AFTER = timedelta(seconds=5)


def run_sharepoint_origin_classify(payload: dict) -> dict | Deferred:
    from src.repositories import sp_origin_repo

    from src.sharepoint_access import read_model

    if not payload.get("requested") and read_model.current() != "document":
        return {"status": "skipped", "reason": "sharepoint read model is not document"}
    try:
        repo = sp_origin_repo()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires the Postgres app-state backend"}
    anchored = repo.classify_graph_anchored(BATCH_SIZE)
    in_scope = repo.classify_scope_collection_files(BATCH_SIZE - anchored) if anchored < BATCH_SIZE else 0
    room = BATCH_SIZE - anchored - in_scope
    children = repo.classify_sharepoint_children(room) if room > 0 else 0
    classified = anchored + in_scope + children
    if classified >= BATCH_SIZE or (classified and repo.pending_count()):
        return Deferred(run_after=datetime.now(UTC) + RERUN_AFTER)
    return {"status": "ok", "classified": classified}
