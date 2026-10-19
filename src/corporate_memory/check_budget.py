from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

logger = logging.getLogger(__name__)

CHECK_WORKLOAD = "corporate_memory"
CHECK_RUN_PURPOSE = "memory_check_run"
CHECK_DRAFT_PURPOSE = "memory_check_draft"
CHECK_GRADE_PURPOSE = "memory_check_grade"
CHECK_PURPOSES = (CHECK_RUN_PURPOSE, CHECK_DRAFT_PURPOSE, CHECK_GRADE_PURPOSE)

DEFAULT_ATTEMPT_ESTIMATE_USD = 0.5
ESTIMATE_WINDOW = timedelta(days=7)
LEDGER_LAG = timedelta(seconds=90)
NEAR_SHARE = 0.8

STATE_OFF = "off"
STATE_OK = "ok"
STATE_NEAR = "near"
STATE_SPENT = "spent"
STATE_OVER = "over"


def day_start(now: datetime) -> datetime:
    moment = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def next_reset(now: datetime) -> datetime:
    return day_start(now) + timedelta(days=1)


def _cost_since(*, since: datetime) -> float:
    from src.repositories import llm_calls_repo

    return llm_calls_repo().cost_usd_for_memory_checks_since(purposes=CHECK_PURPOSES, since=since)


def spent_today(now: datetime | None = None) -> float:
    return _cost_since(since=day_start(now or datetime.now(UTC)))


def budget_usd(config: Mapping) -> float:
    return float(config.get("check_daily_budget_usd") or 0.0)


def budget_left(config: Mapping, now: datetime | None = None) -> float:
    budget = budget_usd(config)
    if budget <= 0:
        return 0.0
    try:
        return max(0.0, budget - spent_today(now))
    except Exception:
        logger.exception("memory checks: ledger unreadable; treating the budget as spent")
        return 0.0


def attempt_estimate(now: datetime) -> float:
    from src.repositories import llm_calls_repo

    ceilings = llm_calls_repo().memory_check_cost_ceilings(
        since=now - ESTIMATE_WINDOW, grade_purpose=CHECK_GRADE_PURPOSE
    )
    if ceilings["attempt"] <= 0:
        return DEFAULT_ATTEMPT_ESTIMATE_USD
    return ceilings["attempt"] + ceilings["grade"]


def _recently_finished(now: datetime) -> list[datetime]:
    from src.repositories import memory_checks_repo

    return memory_checks_repo().attempts_finished_since(now - LEDGER_LAG)


class CheckBudget:
    def __init__(self, config: Mapping, *, clock: Callable[[], datetime] | None = None) -> None:
        self._budget = budget_usd(config)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._running = 0
        self._settling: list[datetime] | None = None
        self._estimate: float | None = None

    def _pending(self, now: datetime) -> int:
        if self._settling is None:
            self._settling = list(_recently_finished(now))
        self._settling = [moment for moment in self._settling if now - moment < LEDGER_LAG]
        return self._running + len(self._settling)

    def _room(self, now: datetime) -> bool:
        if self._budget <= 0:
            return False
        try:
            if self._estimate is None:
                self._estimate = attempt_estimate(now)
            committed = spent_today(now) + self._pending(now) * self._estimate
        except Exception:
            logger.exception("memory checks: ledger unreadable; treating the budget as spent")
            return False
        return committed + self._estimate <= self._budget

    def has_room(self) -> bool:
        with self._lock:
            return self._room(self._clock())

    @contextmanager
    def attempt(self) -> Iterator[bool]:
        with self._lock:
            granted = self._room(self._clock())
            if granted:
                self._running += 1
        try:
            yield granted
        finally:
            if granted:
                with self._lock:
                    self._running -= 1
                    if self._settling is not None:
                        self._settling.append(self._clock())


def budget_status(config: Mapping, now: datetime) -> dict:
    budget = budget_usd(config)
    spent = spent_today(now)
    resets_at = next_reset(now)
    if budget <= 0:
        state = STATE_OFF
    elif spent > budget:
        state = STATE_OVER
    elif not CheckBudget(config, clock=lambda: now).has_room():
        state = STATE_SPENT
    elif spent >= NEAR_SHARE * budget:
        state = STATE_NEAR
    else:
        state = STATE_OK
    return {"budget_usd": budget, "spent_usd": spent, "state": state, "resets_at": resets_at}
