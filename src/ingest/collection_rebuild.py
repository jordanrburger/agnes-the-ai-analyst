from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

REBUILD_JOB_KIND = "collections-rebuild"
AWAITING_REBUILD = "awaiting_rebuild"
BURST_WINDOW = timedelta(seconds=10)

_state_lock = threading.Lock()
_running: set[str] = set()
_owed: set[str] = set()
_deferring: Counter[str] = Counter()


def rebuild_job_key(corpus_id: str) -> str:
    return f"{REBUILD_JOB_KIND}:{corpus_id}"


def is_awaiting_rebuild(row: dict) -> bool:
    return row.get("processing_status") == "processing" and bool(
        (row.get("processing_detail") or {}).get(AWAITING_REBUILD)
    )


def schedule_collection_rebuild(corpus_id: str) -> None:
    from src.repositories import jobs_repo

    key = rebuild_job_key(corpus_id)
    payload = {"corpus_id": corpus_id}
    run_after = datetime.now(UTC) + BURST_WINDOW
    row = jobs_repo().enqueue(REBUILD_JOB_KIND, payload=payload, idempotency_key=key, run_after=run_after)
    if row and row.get("deduped") and row.get("status") == "running":
        jobs_repo().enqueue(
            REBUILD_JOB_KIND, payload=payload, idempotency_key=f"{key}:after:{row['id']}", run_after=run_after
        )


@contextmanager
def deferring_rebuild(corpus_id: str) -> Iterator[None]:
    with _state_lock:
        _deferring[corpus_id] += 1
    try:
        yield
    finally:
        with _state_lock:
            _deferring[corpus_id] -= 1
            if not _deferring[corpus_id]:
                del _deferring[corpus_id]


def collection_rebuild_live(corpus_id: str) -> bool:
    with _state_lock:
        if corpus_id in _running or corpus_id in _deferring:
            return True
    from src.repositories import jobs_repo

    key = rebuild_job_key(corpus_id)
    live = jobs_repo().list_by_idempotency_prefix(key, statuses=("queued", "running"))
    keys = (job.get("idempotency_key") or "" for job in live)
    return any(k == key or k.startswith(f"{key}:") for k in keys)


def awaiting_rows(corpus_id: str) -> list[dict]:
    from src.repositories import corpus_files_repo

    return [
        row for row in corpus_files_repo().list_for_corpus(corpus_id, status="processing") if is_awaiting_rebuild(row)
    ]


def rebuild_collection(corpus_id: str) -> None:
    with _state_lock:
        if corpus_id in _running:
            _owed.add(corpus_id)
            return
        _running.add(corpus_id)
    try:
        waiting = awaiting_rows(corpus_id)
        while True:
            with _state_lock:
                _owed.discard(corpus_id)
            _rebuild_and_finish(corpus_id, waiting)
            waiting = awaiting_rows(corpus_id)
            with _state_lock:
                if corpus_id not in _owed and not waiting:
                    _running.discard(corpus_id)
                    return
    except BaseException:
        with _state_lock:
            _running.discard(corpus_id)
            _owed.discard(corpus_id)
        raise


def _rebuild_and_finish(corpus_id: str, waiting: list[dict]) -> None:
    from src.ingest.runner import finish_awaiting_rows
    from src.orchestrator import SyncOrchestrator

    try:
        SyncOrchestrator().rebuild_source(f"collection_{corpus_id}")
    finally:
        finish_awaiting_rows(corpus_id, waiting)
