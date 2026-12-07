from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta

from src.repositories import usage_days_repo, use_pg
from src.repositories.usage_days_pg import FAMILIES, split_coverage

BUDGET_SECONDS = 20.0
CHECK_DAYS = (7,)
logger = logging.getLogger(__name__)


def run_usage_days_apply(payload: dict) -> dict:
    if not use_pg():
        return {"skipped": "not_postgres"}
    repo = usage_days_repo()
    deadline = time.monotonic() + BUDGET_SECONDS
    totals = {"sessions": 0, "summary_days": 0, "event_deltas": 0, "runs": 0}
    while True:
        result = repo.apply_pending()
        if result.get("busy"):
            return {**totals, "busy": 1}
        totals["runs"] += 1
        for key in ("sessions", "summary_days", "event_deltas"):
            totals[key] += result[key]
        if result["left"] == 0 or time.monotonic() >= deadline:
            return {**totals, "left": result["left"]}


def run_usage_days_build(payload: dict) -> dict:
    if not use_pg():
        return {"skipped": "not_postgres"}
    return usage_days_repo().backfill_step(BUDGET_SECONDS)


def run_usage_days_check(payload: dict) -> dict:
    if not use_pg():
        return {"skipped": "not_postgres"}
    repo = usage_days_repo()
    repo.drain_pending()
    checked: dict = {}
    for family in FAMILIES:
        if not repo.ready(family):
            checked[family] = "not_ready"
            continue
        differences = repo.compare(family, days=CHECK_DAYS, until=datetime.now(UTC).date() - timedelta(days=1))
        real, coverage = split_coverage(differences)
        if real:
            repo.mark_incomplete(family)
            logger.warning("usage_days: %s differs from today's reads, rebuilding: %s", family, differences)
            checked[family] = differences
        elif coverage:
            logger.warning("usage_days: %s not checked tonight, %s", family, coverage)
            checked[family] = "pending"
        else:
            checked[family] = "equal"
    return checked
