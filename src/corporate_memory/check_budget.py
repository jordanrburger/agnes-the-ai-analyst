from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import UTC, datetime

logger = logging.getLogger(__name__)

CHECK_WORKLOAD = "corporate_memory"
CHECK_RUN_PURPOSE = "memory_check_run"
CHECK_DRAFT_PURPOSE = "memory_check_draft"
CHECK_GRADE_PURPOSE = "memory_check_grade"
CHECK_PURPOSES = (CHECK_RUN_PURPOSE, CHECK_DRAFT_PURPOSE, CHECK_GRADE_PURPOSE)


def day_start(now: datetime) -> datetime:
    moment = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def _cost_since(*, since: datetime) -> float:
    from src.repositories import llm_calls_repo

    return llm_calls_repo().cost_usd_for_memory_checks_since(purposes=CHECK_PURPOSES, since=since)


def spent_today(now: datetime | None = None) -> float:
    return _cost_since(since=day_start(now or datetime.now(UTC)))


def budget_left(config: Mapping, now: datetime | None = None) -> float:
    budget = float(config.get("check_daily_budget_usd") or 0.0)
    if budget <= 0:
        return 0.0
    try:
        return max(0.0, budget - spent_today(now))
    except Exception:
        logger.exception("memory checks: ledger unreadable; treating the budget as spent")
        return 0.0
