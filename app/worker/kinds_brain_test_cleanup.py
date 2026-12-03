from __future__ import annotations

import logging
from datetime import UTC, datetime

from src.brain_testing.cleanup import delete_expired_runs
from src.repositories import RequiresPostgresBackend

logger = logging.getLogger(__name__)


def run_brain_test_cleanup(payload: dict) -> dict:
    try:
        deleted = delete_expired_runs(now=datetime.now(UTC))
    except RequiresPostgresBackend:
        return {"deleted_runs": 0, "skipped": "not_postgres"}
    return {"deleted_runs": len(deleted), "runs": deleted}
