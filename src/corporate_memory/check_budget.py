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
STATE_TOO_SMALL = "too_small"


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


def attempt_estimate(now: datetime) -> float:
    from src.repositories import llm_calls_repo

    ceilings = llm_calls_repo().memory_check_cost_ceilings(
        since=now - ESTIMATE_WINDOW, grade_purpose=CHECK_GRADE_PURPOSE
    )
    if ceilings["attempt"] <= 0:
        return DEFAULT_ATTEMPT_ESTIMATE_USD
    return ceilings["attempt"] + ceilings["grade"]


def typical_attempt_cost(now: datetime) -> float:
    from src.repositories import llm_calls_repo

    mean = llm_calls_repo().memory_check_attempt_mean_cost(since=now - ESTIMATE_WINDOW)
    return mean if mean > 0 else DEFAULT_ATTEMPT_ESTIMATE_USD


def _unsettled(now: datetime, estimate: float) -> float:
    from src.repositories import llm_calls_repo
    from src.repositories.memory_checks_pg import SANDBOX_FULL

    costs = llm_calls_repo().memory_check_costs_finished_since(
        since=now - LEDGER_LAG, skip_reason=SANDBOX_FULL
    )
    return sum(max(0.0, estimate - cost) for cost in costs)


class CheckBudget:
    def __init__(self, config: Mapping, *, clock: Callable[[], datetime] | None = None) -> None:
        self._budget = budget_usd(config)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._running = 0
        self._estimate: float | None = None

    def _committed(self, now: datetime) -> float:
        if self._estimate is None:
            self._estimate = attempt_estimate(now)
        return spent_today(now) + self._running * self._estimate + _unsettled(now, self._estimate)

    def _room(self, now: datetime) -> bool:
        if self._budget <= 0:
            return False
        try:
            committed = self._committed(now)
        except Exception:
            logger.exception("memory checks: ledger unreadable; treating the budget as spent")
            return False
        return committed + (self._estimate or 0.0) <= self._budget

    def _waits(self, now: datetime, attempts: int) -> bool:
        if self._budget <= 0 or attempts <= 0:
            return False
        try:
            needed = attempts * typical_attempt_cost(now)
            return needed <= self._budget and self._committed(now) + needed > self._budget
        except Exception:
            logger.exception("memory checks: ledger unreadable; leaving the budget to the per-attempt gate")
            return False

    def _spent(self, now: datetime) -> bool:
        if self._budget <= 0:
            return True
        try:
            if self._estimate is None:
                self._estimate = attempt_estimate(now)
            return spent_today(now) + self._estimate > self._budget
        except Exception:
            logger.exception("memory checks: ledger unreadable; treating the budget as spent")
            return True

    def _left(self, now: datetime) -> float:
        if self._budget <= 0:
            return 0.0
        try:
            return max(0.0, self._budget - self._committed(now))
        except Exception:
            logger.exception("memory checks: ledger unreadable; treating the budget as spent")
            return 0.0

    def remaining(self) -> float:
        with self._lock:
            return self._left(self._clock())

    def has_room(self) -> bool:
        with self._lock:
            return self._room(self._clock())

    def spent(self) -> bool:
        with self._lock:
            return self._spent(self._clock())

    def waits_for_reset(self, attempts: int) -> bool:
        with self._lock:
            return self._waits(self._clock(), attempts)

    @contextmanager
    def attempt(self) -> Iterator[bool]:
        with self._lock:
            granted = self._room(self._clock())
            if granted:
                self._running += 1
        try:
            yield granted
        except BaseException:
            granted = False
            raise
        finally:
            if granted:
                with self._lock:
                    self._running -= 1


def fits_a_check(config: Mapping, now: datetime) -> bool:
    return attempt_estimate(now) <= budget_usd(config)


def budget_status(config: Mapping, now: datetime) -> dict:
    budget = budget_usd(config)
    spent = spent_today(now)
    resets_at = next_reset(now)
    too_small = budget > 0 and not fits_a_check(config, now)
    if budget <= 0:
        state = STATE_OFF
    elif spent > budget:
        state = STATE_OVER
    elif too_small:
        state = STATE_TOO_SMALL
    elif CheckBudget(config, clock=lambda: now).spent():
        state = STATE_SPENT
    elif spent >= NEAR_SHARE * budget:
        state = STATE_NEAR
    else:
        state = STATE_OK
    return {
        "budget_usd": budget,
        "spent_usd": spent,
        "state": state,
        "resets_at": resets_at,
        "check_estimate_usd": attempt_estimate(now),
        "too_small": too_small,
    }
