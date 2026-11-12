from __future__ import annotations

import logging
from datetime import UTC, datetime

from src.push.service import reconcile_stranded
from src.push.statuses import LEDGER_RETENTION, PRUNE_BATCH

logger = logging.getLogger(__name__)

MAX_PRUNE_BATCHES = 20


def run_push_maintenance(payload: dict) -> dict:
    from src.repositories import RequiresPostgresBackend, push_deliveries_repo

    try:
        deliveries = push_deliveries_repo()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    cutoff = datetime.now(UTC) - LEDGER_RETENTION
    pruned = 0
    for _ in range(MAX_PRUNE_BATCHES):
        removed = deliveries.prune_older_than(cutoff)
        pruned += removed
        if removed < PRUNE_BATCH:
            break
    requeued = reconcile_stranded()
    logger.info("push-maintenance: pruned %d ledger row(s), requeued %d stranded delivery(ies)", pruned, requeued)
    return {"status": "ok", "pruned": pruned, "requeued": requeued}
