from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.worker.registry import Deferred, job_max_attempts
from src.job_priority import BACKFILL, BACKGROUND
from src.repositories import RequiresPostgresBackend, jobs_repo

logger = logging.getLogger(__name__)

KIND = "client-session-projection"
DELAY = timedelta(seconds=30)
PACED_EVENTS = 2000
MAX_PACED_DELAY = timedelta(minutes=15)
_NOT_QUEUED = (
    "NOT EXISTS (SELECT 1 FROM jobs WHERE kind = :projection_kind AND status = 'queued' "
    "AND payload_json = :projection_payload)"
)
_NOT_QUEUED_SOONER = (
    "NOT EXISTS (SELECT 1 FROM jobs WHERE kind = :projection_kind AND status = 'queued' "
    "AND payload_json = :projection_payload AND run_after <= :projection_due)"
)
REPROJECTION_KIND = "client-session-reprojection"
REPROJECTION_PRIORITY = BACKFILL
REPROJECTION_STEP = timedelta(seconds=30)
REPROJECTION_BATCH = 200
_REPROJECTION_START = {"after": "", "total": 0, "projected": 0, "skipped": 0, "failed": 0}


def projection_delay(events: int) -> timedelta:
    return min(MAX_PACED_DELAY, DELAY * max(1, events // PACED_EVENTS))


def _session_events(session_id: str) -> int:
    from src.repositories import client_sessions_repo

    session = client_sessions_repo().get(session_id)
    return int((session or {}).get("events") or 0)


def enqueue_projection(session_id: str, *, paced: bool = False) -> bool:
    payload = {"session_id": session_id}
    run_after = datetime.now(UTC) + (projection_delay(_session_events(session_id)) if paced else DELAY)
    params: dict[str, object] = {"projection_kind": KIND, "projection_payload": json.dumps(payload)}
    if not paced:
        params["projection_due"] = run_after
    row = jobs_repo().enqueue(
        KIND,
        payload,
        priority=BACKGROUND,
        run_after=run_after,
        max_attempts=job_max_attempts(KIND),
        require_sql=_NOT_QUEUED if paced else _NOT_QUEUED_SOONER,
        require_params=params,
        lock_key=f"{KIND}:{session_id}",
    )
    return row is not None


def enqueue_projections_counted(session_ids: Iterable[str], *, paced: bool = False) -> tuple[int, int]:
    queued = failed = 0
    for session_id in dict.fromkeys(session_ids):
        try:
            queued += enqueue_projection(session_id, paced=paced)
        except Exception:
            failed += 1
            logger.warning("session projection: could not queue %s", session_id, exc_info=True)
    return queued, failed


def requeue_all_projections() -> tuple[int, int]:
    from src.repositories import client_sessions_repo

    return enqueue_projections_counted(client_sessions_repo().forget_projections())


def enqueue_projections(session_ids: Iterable[str], *, paced: bool = False) -> int:
    return enqueue_projections_counted(session_ids, paced=paced)[0]


def reprojection_job() -> dict | None:
    rows = jobs_repo().list(kind=REPROJECTION_KIND, limit=1)
    return rows[0] if rows else None


def start_reprojection() -> tuple[str, dict]:
    from src.repositories import client_sessions_repo

    store = client_sessions_repo()
    with store.exclusive_reprojection_start() as acquired:
        job = reprojection_job() or {}
        status = job.get("status")
        if not acquired or status in ("queued", "running"):
            return "running", job
        if status == "failed":
            state, payload = "resumed", job["payload_json"]
        else:
            state, payload = "started", {**_REPROJECTION_START, "total": len(store.forget_projections())}
        row = jobs_repo().enqueue(
            REPROJECTION_KIND,
            payload,
            priority=REPROJECTION_PRIORITY,
            max_attempts=job_max_attempts(REPROJECTION_KIND),
            idempotency_key=REPROJECTION_KIND,
        )
    return ("running" if row["deduped"] else state), row


def stop_reprojection() -> bool:
    job = reprojection_job()
    return job is not None and jobs_repo().cancel(job["id"], error="stopped_by_operator")


def run_client_session_reprojection(payload: dict) -> dict | Deferred:
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    try:
        store = client_sessions_repo()
    except RequiresPostgresBackend:
        return {"skipped": "requires_postgres_backend"}
    progress: dict[str, Any] = {**_REPROJECTION_START, **payload}
    deadline = time.monotonic() + REPROJECTION_STEP.total_seconds()
    while batch := store.sessions_behind_after(progress["after"], REPROJECTION_BATCH):
        for session_id in batch:
            progress["after"] = session_id
            try:
                result = project_session(session_id)
            except Exception:
                progress["failed"] += 1
                logger.warning("session re-projection: could not project %s", session_id, exc_info=True)
            else:
                progress["projected" if result.get("skipped") is None else "skipped"] += 1
            if time.monotonic() >= deadline:
                return Deferred(run_after=datetime.now(UTC), payload=progress)
    return {**progress, "drained": True}


def run_client_session_projection(payload: dict) -> dict:
    session_id = payload.get("session_id")
    if not session_id:
        return {"skipped": "no_session_id"}
    from src.session_telemetry.projection import project_session

    try:
        return project_session(str(session_id))
    except RequiresPostgresBackend:
        return {"skipped": "requires_postgres_backend"}
