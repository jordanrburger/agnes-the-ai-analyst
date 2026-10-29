from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from app.worker.registry import job_max_attempts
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


def requeue_all_projections(*, paced: bool = False) -> tuple[int, int]:
    from src.repositories import client_sessions_repo

    return enqueue_projections_counted(client_sessions_repo().forget_projections(), paced=paced)


def enqueue_projections(session_ids: Iterable[str], *, paced: bool = False) -> int:
    return enqueue_projections_counted(session_ids, paced=paced)[0]


def run_client_session_projection(payload: dict) -> dict:
    session_id = payload.get("session_id")
    if not session_id:
        return {"skipped": "no_session_id"}
    from src.session_telemetry.projection import project_session

    try:
        return project_session(str(session_id))
    except RequiresPostgresBackend:
        return {"skipped": "requires_postgres_backend"}
