from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from app.instance_config import get_jobs_retention_days
from app.switches import switch_value
from src.repositories import jobs_repo

SWITCH = "jobs_retention"
BATCH_SIZE = 5000
BUDGET_SECONDS = 20.0
RECORD_KINDS = (
    "agent_run",
    "agent_response",
    "agent-schedule-result-post",
    "sp-acl-refresh",
    "sharepoint-folder-reindex",
)


def run_jobs_prune(payload: dict) -> dict:
    if not switch_value(SWITCH):
        return {"pruned": 0, "skipped": "switch_off"}
    days = get_jobs_retention_days()
    if days <= 0:
        return {"pruned": 0, "skipped": "keep_forever"}
    before = datetime.now(UTC) - timedelta(days=days)
    deadline = time.monotonic() + BUDGET_SECONDS
    repo = jobs_repo()
    pruned = 0
    drained = False
    while not drained and time.monotonic() < deadline:
        deleted = repo.prune_finished(before=before, limit=BATCH_SIZE, keep_kinds=RECORD_KINDS)
        pruned += deleted
        drained = deleted < BATCH_SIZE
    return {"pruned": pruned, "days": days, "drained": drained}
