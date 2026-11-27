from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from src import disk_guard
from src.ingest import search_mirror

logger = logging.getLogger(__name__)

KIND = "collections-search-mirror"
WRITE_KINDS = frozenset({"corpus-extraction", "corpus-extraction-shard", "sharepoint-folder-reindex"})
TIME_BUDGET_SECONDS = 60.0
COARSE_SECONDS = 2.0
PROBE_SECONDS = 3.0
REST_RATIO = 1.0
BUSY_REST_SECONDS = 60.0
FAILURE_REST_SECONDS = 300.0
LOW_DISK_REST_SECONDS = 1800.0
CHUNK_BYTES_ESTIMATE = 8 * 1024
CONTINUATION_PRIORITY = -1

_CURSOR_LOCK = threading.Lock()
_coarse_after = ""
_deep_after = ""


def _positions() -> tuple[str, str]:
    with _CURSOR_LOCK:
        return _coarse_after, _deep_after


def _move_coarse(position: str | None) -> None:
    global _coarse_after
    with _CURSOR_LOCK:
        _coarse_after = position or ""


def _move_deep(position: str | None) -> None:
    global _deep_after
    with _CURSOR_LOCK:
        _deep_after = position or ""


def _low_disk() -> disk_guard.LowDisk | None:
    from src.db import _get_data_dir

    reading = disk_guard.reading(_get_data_dir())
    if reading is None:
        return None
    budget = disk_guard.DiskBudget(reading.free_bytes, reading.floor_bytes, (), 0)
    return budget.admit(disk_guard.DiskNeed(output_bytes=search_mirror.BATCH * CHUNK_BYTES_ESTIMATE))


def _result(
    status: str,
    started: float,
    synced: int,
    after: str | None,
    remaining: bool,
    rest: float | None = None,
    **extra: Any,
) -> dict[str, Any]:
    busy = time.monotonic() - started
    return {
        "status": status,
        "synced": synced,
        "after": after,
        "remaining": remaining,
        "rest_seconds": busy * REST_RATIO if rest is None else rest,
        **extra,
    }


def _coarse_probe(engine: Any) -> str | None:
    cursor, _ = _positions()
    deadline = time.monotonic() + COARSE_SECONDS
    while time.monotonic() < deadline:
        block = search_mirror.scan_block(engine, cursor)
        if not block.clean:
            return cursor
        cursor = block.upper or ""
        _move_coarse(cursor)
        if block.upper is None:
            break
    return None


def _sweep(engine: Any, started: float, cursor: str, probing_deep: bool) -> dict[str, Any]:
    repairing = False
    synced = 0
    while True:
        try:
            window = search_mirror.scan(engine, cursor)
            if window.drifted:
                repairing = True
                low = _low_disk()
                if low is not None:
                    logger.warning(
                        "collections search mirror: stopped after %d chunks, %s; it continues once space is free",
                        synced,
                        low.reason,
                    )
                    return _result(
                        "low_disk",
                        started,
                        synced,
                        cursor,
                        True,
                        LOW_DISK_REST_SECONDS,
                        reason=low.reason,
                        free_bytes=low.free_bytes,
                        floor_bytes=low.floor_bytes,
                    )
                if not search_mirror.repair(engine, window.drifted):
                    return _result("busy", started, synced, cursor, True, BUSY_REST_SECONDS)
                synced += len(window.drifted)
        except Exception as exc:
            logger.exception("collections search mirror: the batch after %s failed", cursor or "the start")
            return _result("failed", started, synced, cursor or None, True, FAILURE_REST_SECONDS, error=str(exc))
        if probing_deep and not repairing:
            _move_deep(window.upper)
        if window.upper is None or (repairing and not window.drifted):
            return _result("ok", started, synced, None, False)
        cursor = window.upper
        if time.monotonic() - started >= (TIME_BUDGET_SECONDS if repairing else COARSE_SECONDS + PROBE_SECONDS):
            return _result("ok", started, synced, cursor if repairing else None, repairing)


def run_mirror_job(payload: dict | None) -> dict[str, Any]:
    from src.repositories import use_pg

    if not use_pg():
        return {"status": "skipped", "reason": "app state is not on Postgres", "synced": 0, "remaining": False}
    from src.db_pg import get_engine

    engine = get_engine()
    started = time.monotonic()
    cursor = (payload or {}).get("after") or None
    probing_deep = False
    if cursor is None:
        try:
            cursor = _coarse_probe(engine)
        except Exception as exc:
            logger.exception("collections search mirror: the probe failed")
            return _result("failed", started, 0, None, True, FAILURE_REST_SECONDS, error=str(exc))
        if cursor is None:
            cursor, probing_deep = _positions()[1], True
    return _sweep(engine, started, cursor, probing_deep)


def enqueue_mirror(*, after: str | None = None, rest_seconds: float = 0.0) -> bool:
    from src.repositories import jobs_repo, use_pg

    if not use_pg():
        return False
    row = jobs_repo().enqueue(
        KIND,
        {"after": after} if after else {},
        priority=CONTINUATION_PRIORITY if after else 0,
        idempotency_key=KIND,
        run_after=datetime.now(UTC) + timedelta(seconds=rest_seconds) if rest_seconds > 0 else None,
    )
    return bool(row) and not row.get("deduped")


def continue_mirror(result: dict[str, Any] | None) -> bool:
    if not result or not result.get("remaining"):
        return False
    return enqueue_mirror(after=result.get("after"), rest_seconds=float(result.get("rest_seconds") or 0.0))
