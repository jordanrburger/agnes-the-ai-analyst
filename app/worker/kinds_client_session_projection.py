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
_NOT_QUEUED = (
    "NOT EXISTS (SELECT 1 FROM jobs WHERE kind = :projection_kind AND status = 'queued' "
    "AND payload_json = :projection_payload)"
)


def enqueue_projection(session_id: str) -> bool:
    payload = {"session_id": session_id}
    row = jobs_repo().enqueue(
        KIND,
        payload,
        run_after=datetime.now(UTC) + DELAY,
        max_attempts=job_max_attempts(KIND),
        require_sql=_NOT_QUEUED,
        require_params={"projection_kind": KIND, "projection_payload": json.dumps(payload)},
        lock_key=f"{KIND}:{session_id}",
    )
    return row is not None


def enqueue_projections_counted(session_ids: Iterable[str]) -> tuple[int, int]:
    queued = failed = 0
    for session_id in dict.fromkeys(session_ids):
        try:
            queued += enqueue_projection(session_id)
        except Exception:
            failed += 1
            logger.warning("session projection: could not queue %s", session_id, exc_info=True)
    return queued, failed


def enqueue_projections(session_ids: Iterable[str]) -> int:
    return enqueue_projections_counted(session_ids)[0]


def run_client_session_projection(payload: dict) -> dict:
    session_id = payload.get("session_id")
    if not session_id:
        return {"skipped": "no_session_id"}
    from src.session_telemetry.projection import project_session

    try:
        return project_session(str(session_id))
    except RequiresPostgresBackend:
        return {"skipped": "requires_postgres_backend"}
