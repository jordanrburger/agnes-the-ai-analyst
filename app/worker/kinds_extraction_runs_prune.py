from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import OperationalError

from app.instance_config import get_extraction_runs_retention_days
from src.repositories import RequiresPostgresBackend, extraction_runs_repo, source_connections_repo

BATCH_SIZE = 1000
BUDGET_SECONDS = 20.0
logger = logging.getLogger(__name__)


def _scope_ids(connection_id: str) -> list[str]:
    connection = source_connections_repo().get(connection_id) or {}
    scopes = (connection.get("config") or {}).get("scopes")
    if not isinstance(scopes, list):
        return []
    return [str(s["source_scope_id"]) for s in scopes if isinstance(s, dict) and s.get("source_scope_id")]


def run_extraction_runs_prune(payload: dict) -> dict:
    days = get_extraction_runs_retention_days()
    if days <= 0:
        return {"pruned": 0, "skipped": "keep_forever"}
    try:
        repo = extraction_runs_repo()
    except RequiresPostgresBackend:
        return {"pruned": 0, "skipped": "not_postgres"}
    before = datetime.now(UTC) - timedelta(days=days)
    deadline = time.monotonic() + BUDGET_SECONDS
    pruned = 0
    drained = True
    for connection_id in repo.history_connections():
        if not repo.has_history_before(connection_id, before):
            continue
        try:
            keep = repo.history_keepers(connection_id, before=before, scope_ids=_scope_ids(connection_id))
        except OperationalError:
            logger.warning(
                "extraction runs prune: connection %s skipped, its keepers could not be read",
                connection_id,
                exc_info=True,
            )
            drained = False
            continue
        while True:
            if time.monotonic() >= deadline:
                drained = False
                break
            deleted = repo.prune_history_batch(connection_id, before=before, keep=keep, limit=BATCH_SIZE)
            pruned += deleted
            if deleted < BATCH_SIZE:
                break
        if not drained:
            break
    if pruned:
        logger.info("extraction runs prune: deleted %d runs older than %d days, drained=%s", pruned, days, drained)
    return {"pruned": pruned, "days": days, "drained": drained}
