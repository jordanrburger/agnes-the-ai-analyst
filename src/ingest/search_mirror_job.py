from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa

from src.ingest import search_mirror_disk
from src.search import collection_copy
from src.search.index_mirror import mirror_enabled

logger = logging.getLogger(__name__)

KIND = "collections-search-mirror"
WRITE_KINDS = frozenset({"corpus-extraction", "corpus-extraction-shard", "sharepoint-folder-reindex"})
TIME_BUDGET_SECONDS = 60.0
COARSE_SECONDS = 2.0
PROBE_SECONDS = 3.0
REST_RATIO = 1.0
BUSY_REST_SECONDS = 60.0
TIMEOUT_REST_SECONDS = 300.0
LOW_DISK_REST_SECONDS = 1800.0
RETRY_STATES = {
    "55P03": ("busy", BUSY_REST_SECONDS),
    "40P01": ("busy", BUSY_REST_SECONDS),
    "57014": ("timeout", TIMEOUT_REST_SECONDS),
}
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
        block = collection_copy.scan_block(engine, cursor)
        if not block.clean:
            return cursor
        cursor = block.upper or ""
        _move_coarse(cursor)
        if block.upper is None:
            break
    return None


def _sweep_removals(engine: Any, started: float, cursor: str) -> dict[str, Any]:
    removed = 0
    while True:
        try:
            window = collection_copy.scan_removals(engine, cursor)
            if window.drifted:
                collection_copy.repair_removals(engine, window.drifted)
                removed += len(window.drifted)
        except Exception as exc:
            return {**_retry_result(exc, started, removed, cursor, "in the removals"), "removals_only": True}
        if window.upper is None:
            return _result("ok", started, removed, None, False, removals_only=True)
        cursor = window.upper
        if time.monotonic() - started >= TIME_BUDGET_SECONDS:
            return _result("ok", started, removed, cursor, True, removals_only=True)


def _retry(exc: Exception) -> tuple[str, float] | None:
    if isinstance(exc, sa.exc.OperationalError):
        return RETRY_STATES.get(getattr(exc.orig, "sqlstate", None))
    return None


def _retry_result(exc: Exception, started: float, synced: int, cursor: str | None, where: str) -> dict[str, Any]:
    retry = _retry(exc)
    if retry is None:
        raise exc
    status, rest = retry
    logger.warning("collections search mirror: %s after %d chunks %s, retrying: %s", status, synced, where, exc.orig)
    return _result(status, started, synced, cursor or None, True, rest, error=str(exc.orig))


def _refused(
    verdict: search_mirror_disk.Verdict, started: float, synced: int, cursor: str, first: bool
) -> dict[str, Any]:
    logger.warning(
        "collections search mirror: not %s after %d chunks, %s; it retries in %d min",
        "started" if first else "continued",
        synced,
        verdict.reason,
        LOW_DISK_REST_SECONDS // 60,
    )
    return _result(
        verdict.status,
        started,
        synced,
        cursor or None,
        True,
        LOW_DISK_REST_SECONDS,
        reason=verdict.reason,
        free_bytes=verdict.free_bytes,
        floor_bytes=verdict.floor_bytes,
        needed_bytes=verdict.needed_bytes,
        preflight=first,
    )


def _sweep(engine: Any, started: float, cursor: str, probing_deep: bool) -> dict[str, Any]:
    repairing = False
    synced = 0
    disk = None
    while True:
        try:
            window = collection_copy.scan(engine, cursor)
            if window.drifted:
                repairing = True
                first = disk is None
                disk = disk or search_mirror_disk.open_disk(engine)
                batch_bytes = collection_copy.BATCH * search_mirror_disk.BYTES_PER_CHUNK_ESTIMATE
                verdict = disk.verdict(max(disk.estimate_bytes, batch_bytes) if first else batch_bytes)
                if verdict is not None:
                    return _refused(verdict, started, synced, cursor, first)
                collection_copy.repair(engine, window.drifted)
                synced += len(window.drifted)
        except Exception as exc:
            return _retry_result(exc, started, synced, cursor, f"at {cursor or 'the start'}")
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
    if not mirror_enabled():
        if not collection_copy.has_documents(engine):
            return {"status": "skipped", "reason": "search_index_mirror is off", "synced": 0, "remaining": False}
        return _sweep_removals(engine, started, cursor or "")
    probing_deep = False
    if cursor is None:
        try:
            cursor = _coarse_probe(engine)
        except Exception as exc:
            return _retry_result(exc, started, 0, None, "in the probe")
        if cursor is None:
            cursor, probing_deep = _positions()[1], True
    return _sweep(engine, started, cursor, probing_deep)


def enqueue_mirror(*, after: str | None = None, rest_seconds: float = 0.0, removals_only: bool = False) -> bool:
    from src.repositories import jobs_repo, use_pg

    if not use_pg() or not (removals_only or mirror_enabled()):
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
    return enqueue_mirror(
        after=result.get("after"),
        rest_seconds=float(result.get("rest_seconds") or 0.0),
        removals_only=bool(result.get("removals_only")),
    )
