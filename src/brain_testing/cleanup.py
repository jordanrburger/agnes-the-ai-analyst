from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from src.repositories import brain_test_data_repo

SYSTEM_ACTOR = "agnes-brain-test-cleanup"
logger = logging.getLogger(__name__)


class TestDataNotFound(LookupError):
    __test__ = False


def delete_run_data(run_id: str, *, deleted_by: str, now: datetime) -> dict[str, Any]:
    repo = brain_test_data_repo()
    data = repo.get(run_id)
    if data is None:
        raise TestDataNotFound(run_id)
    removed = repo.delete_data(run_id, deleted_by=deleted_by, now=now)
    logger.info("brain test run %s: deleted %d hidden rows", run_id, sum(removed.values()))
    return {"run_id": run_id, "deleted_rows": removed, "already_deleted": data.get("deleted_at") is not None}


def delete_expired_runs(*, now: datetime) -> list[str]:
    repo = brain_test_data_repo()
    done: list[str] = []
    for run_id in repo.expired(now=now):
        repo.delete_data(run_id, deleted_by=SYSTEM_ACTOR, now=now)
        done.append(run_id)
    return done
