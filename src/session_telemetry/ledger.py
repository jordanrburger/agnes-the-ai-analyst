from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from src import repositories
from src.repositories.telemetry_health_pg import HISTOGRAM_BUCKETS, PROCESSING_OUTCOMES

logger = logging.getLogger(__name__)

OUTCOMES = (
    "accepted",
    "busy",
    "db_unavailable",
    "inbox_full",
    "client_gone_stored",
    "client_gone_lost",
    "too_large",
    "undecodable",
    "unauthorized",
    "unknown_signal",
    "unsupported_media_type",
    "failed",
)
REFUSED_OUTCOMES = ("busy", "db_unavailable", "inbox_full", "client_gone_lost", "too_large", "undecodable")
SIGNAL_OTHER = "other"
KNOWN_SIGNALS = ("logs", "traces", "metrics")
BUCKET_UPPER_MS = (25, 100, 250, 500, 1000, 2500, 5000)
FLUSH_INTERVAL_SECONDS = 10.0
PRUNE_INTERVAL_SECONDS = 3600.0
RETENTION_DAYS = 30
MAX_CELLS = 4000
MAX_REJECTED_CELLS = 500
MAX_OVERFLOW_CELLS = 50
MAX_USER_AGENTS_PER_MINUTE = 20
OTHER_USER_AGENTS = "(other)"
OTHER_SCHEME = "other"
UNKNOWN = ""

assert len(BUCKET_UPPER_MS) + 1 == HISTOGRAM_BUCKETS


def _ms(seconds: float) -> int:
    return max(0, round(seconds * 1000))


class RequestTimings:
    __slots__ = ("_held_at", "_queued_at", "busy_ms", "ingest_ms", "wait_ms")

    def __init__(self) -> None:
        self.wait_ms: int | None = None
        self.busy_ms: int | None = None
        self.ingest_ms: int | None = None
        self._queued_at: float | None = None
        self._held_at: float | None = None

    def queueing(self) -> None:
        self._queued_at = time.monotonic()

    def slot_held(self) -> None:
        now = time.monotonic()
        if self._queued_at is not None:
            self.wait_ms = _ms(now - self._queued_at)
        self._held_at = now

    def slot_released(self) -> None:
        if self._held_at is not None and self.busy_ms is None:
            self.busy_ms = _ms(time.monotonic() - self._held_at)

    def timed(self, work: Callable[..., Any]) -> Callable[..., Any]:
        def run(*args: Any, **kwargs: Any) -> Any:
            started = time.monotonic()
            try:
                return work(*args, **kwargs)
            finally:
                self.ingest_ms = _ms(time.monotonic() - started)

        return run

    def settle(self) -> None:
        now = time.monotonic()
        if self.wait_ms is None and self._queued_at is not None and self._held_at is None:
            self.wait_ms = _ms(now - self._queued_at)
        if self.busy_ms is None and self._held_at is not None:
            self.busy_ms = _ms(now - self._held_at)


@dataclass
class _Cell:
    requests: int = 0
    wait_ms_sum: int = 0
    wait_ms_max: int = 0
    busy_ms_sum: int = 0
    ingest_ms_sum: int = 0
    ingest_ms_max: int = 0
    wait_histogram: list[int] = field(default_factory=lambda: [0] * HISTOGRAM_BUCKETS)
    ingest_histogram: list[int] = field(default_factory=lambda: [0] * HISTOGRAM_BUCKETS)

    def add(self, other: _Cell) -> None:
        self.requests += other.requests
        self.wait_ms_sum += other.wait_ms_sum
        self.wait_ms_max = max(self.wait_ms_max, other.wait_ms_max)
        self.busy_ms_sum += other.busy_ms_sum
        self.ingest_ms_sum += other.ingest_ms_sum
        self.ingest_ms_max = max(self.ingest_ms_max, other.ingest_ms_max)
        for i in range(HISTOGRAM_BUCKETS):
            self.wait_histogram[i] += other.wait_histogram[i]
            self.ingest_histogram[i] += other.ingest_histogram[i]


_lock = threading.Lock()
_cells: dict[tuple[int, str, str], _Cell] = {}
_rejected: dict[tuple[int, str, str, str, str, str], int] = {}
_agents: dict[int, set[str]] = {}
_lock_waits: dict[int, tuple[int, int]] = {}
_dropped = 0
_last_warning = 0.0


def _minute(at: float) -> int:
    return int(at // 60) * 60


def normalise_signal(signal: str | None) -> str:
    return signal if signal in KNOWN_SIGNALS else SIGNAL_OTHER


def record_outcome(signal: str | None, outcome: str, timings: RequestTimings | None = None) -> None:
    global _dropped
    try:
        cell = _Cell(requests=1)
        if timings is not None:
            timings.settle()
            if timings.wait_ms is not None:
                cell.wait_ms_sum = cell.wait_ms_max = timings.wait_ms
                cell.wait_histogram[bisect_left(BUCKET_UPPER_MS, timings.wait_ms)] = 1
            if timings.busy_ms is not None:
                cell.busy_ms_sum = timings.busy_ms
            if timings.ingest_ms is not None:
                cell.ingest_ms_sum = cell.ingest_ms_max = timings.ingest_ms
                cell.ingest_histogram[bisect_left(BUCKET_UPPER_MS, timings.ingest_ms)] = 1
        key = (
            _minute(time.time()),
            normalise_signal(signal),
            outcome if outcome in OUTCOMES or outcome in PROCESSING_OUTCOMES else "failed",
        )
        with _lock:
            existing = _cells.get(key)
            if existing is not None:
                existing.add(cell)
            elif len(_cells) < MAX_CELLS:
                _cells[key] = cell
            else:
                _dropped += 1
    except Exception:
        logger.debug("otlp outcome ledger: could not count an answer", exc_info=True)


def _bounded_agent(minute: int, user_agent: str) -> str:
    for stale in [m for m in _agents if m < minute - 60]:
        del _agents[stale]
    seen = _agents.setdefault(minute, set())
    if user_agent in seen or len(seen) < MAX_USER_AGENTS_PER_MINUTE:
        seen.add(user_agent)
        return user_agent
    return OTHER_USER_AGENTS


def record_rejected_token(
    token_id: str | None, user_id: str | None, reason: str, *, scheme: str = "", user_agent: str = ""
) -> None:
    try:
        with _lock:
            minute = _minute(time.time())
            key = (minute, token_id or UNKNOWN, user_id or UNKNOWN, reason, scheme, _bounded_agent(minute, user_agent))
            if key not in _rejected and len(_rejected) >= MAX_REJECTED_CELLS:
                key = (minute, UNKNOWN, UNKNOWN, reason, UNKNOWN, OTHER_USER_AGENTS)
                if key not in _rejected and len(_rejected) >= MAX_REJECTED_CELLS + MAX_OVERFLOW_CELLS:
                    return
            _rejected[key] = _rejected.get(key, 0) + 1
    except Exception:
        logger.debug("otlp outcome ledger: could not count a rejected token", exc_info=True)


_LIFETIME = uuid.uuid4().hex[:8]


def _replica() -> str:
    from app.observability.metrics import replica_id

    return f"{replica_id()}:{_LIFETIME}"


def _rows(
    cells: dict[tuple[int, str, str], _Cell],
    rejected: dict[tuple[int, str, str, str, str, str], int],
    lock_waits: dict[int, tuple[int, int]],
):
    replica = _replica()
    outcomes = []
    for (minute, signal, outcome), cell in cells.items():
        row = {
            "minute": datetime.fromtimestamp(minute, UTC),
            "replica": replica,
            "signal": signal,
            "outcome": outcome,
            "requests": cell.requests,
            "wait_ms_sum": cell.wait_ms_sum,
            "wait_ms_max": cell.wait_ms_max,
            "busy_ms_sum": cell.busy_ms_sum,
            "ingest_ms_sum": cell.ingest_ms_sum,
            "ingest_ms_max": cell.ingest_ms_max,
        }
        for i in range(HISTOGRAM_BUCKETS):
            row[f"wait_h{i}"] = cell.wait_histogram[i]
            row[f"ingest_h{i}"] = cell.ingest_histogram[i]
        outcomes.append(row)
    tokens = [
        {
            "minute": datetime.fromtimestamp(minute, UTC),
            "replica": replica,
            "token_id": token_id,
            "user_id": user_id,
            "reason": reason,
            "scheme": scheme,
            "user_agent": user_agent,
            "requests": count,
        }
        for (minute, token_id, user_id, reason, scheme, user_agent), count in rejected.items()
    ]
    locks = [
        {
            "minute": datetime.fromtimestamp(minute, UTC),
            "replica": replica,
            "waiters_max": waiters,
            "longest_ms_max": longest_ms,
        }
        for minute, (waiters, longest_ms) in lock_waits.items()
    ]
    return outcomes, tokens, locks


def _should_warn() -> bool:
    global _last_warning
    now = time.monotonic()
    if now - _last_warning > 300:
        _last_warning = now
        return True
    return False


def sample_lock_waits() -> None:
    try:
        sample = repositories.telemetry_health_repo().sample_lock_waits()
    except repositories.RequiresPostgresBackend:
        return
    except Exception:
        logger.debug("otlp outcome ledger: could not sample lock waits", exc_info=True)
        return
    if sample["waiters"]:
        minute = _minute(time.time())
        with _lock:
            held = _lock_waits.get(minute, (0, 0))
            _lock_waits[minute] = (max(held[0], sample["waiters"]), max(held[1], sample["longest_ms"]))


def _key_minute(key: Any) -> int:
    return key if isinstance(key, int) else key[0]


def _forget_closed(taken_at: float, written: tuple[dict, dict, dict]) -> None:
    with _lock:
        for store, snapshot in zip((_cells, _rejected, _lock_waits), written, strict=True):
            for key in [k for k in store if _key_minute(k) + 60 <= taken_at and snapshot.get(k) == store[k]]:
                del store[key]


def flush() -> bool:
    global _cells, _rejected, _lock_waits
    sample_lock_waits()
    with _lock:
        taken_at = time.time()
        cells = {
            key: replace(cell, wait_histogram=list(cell.wait_histogram), ingest_histogram=list(cell.ingest_histogram))
            for key, cell in _cells.items()
        }
        rejected = dict(_rejected)
        lock_waits = dict(_lock_waits)
    if not cells and not rejected and not lock_waits:
        return True
    try:
        outcomes, tokens, locks = _rows(cells, rejected, lock_waits)
        repositories.telemetry_health_repo().add(outcomes, tokens, locks)
    except repositories.RequiresPostgresBackend:
        with _lock:
            _cells, _rejected, _lock_waits = {}, {}, {}
        return False
    except Exception:
        if _should_warn():
            logger.warning("otlp outcome ledger: flush failed; the counts are kept for the next one", exc_info=True)
        return False
    _forget_closed(taken_at, (cells, rejected, lock_waits))
    return True


def prune(now: datetime | None = None) -> int:
    try:
        cutoff = (now or datetime.now(UTC)).replace(second=0, microsecond=0) - timedelta(days=RETENTION_DAYS)
        return repositories.telemetry_health_repo().prune_before(cutoff)
    except repositories.RequiresPostgresBackend:
        return 0
    except Exception:
        if _should_warn():
            logger.warning("otlp outcome ledger: pruning old minutes failed", exc_info=True)
        return 0


async def flush_loop(interval: float = FLUSH_INTERVAL_SECONDS) -> None:
    last_prune: float | None = None
    try:
        while True:
            await asyncio.sleep(interval)
            await asyncio.to_thread(flush)
            if last_prune is None or time.monotonic() - last_prune > PRUNE_INTERVAL_SECONDS:
                last_prune = time.monotonic()
                await asyncio.to_thread(prune)
    except asyncio.CancelledError:
        await asyncio.to_thread(flush)
        raise


def reset() -> None:
    global _cells, _rejected, _lock_waits, _dropped
    with _lock:
        _cells, _rejected, _lock_waits, _dropped = {}, {}, {}, 0
        _agents.clear()


def pending() -> dict[str, int]:
    with _lock:
        return {"cells": len(_cells), "rejected": len(_rejected), "locks": len(_lock_waits), "dropped": _dropped}
