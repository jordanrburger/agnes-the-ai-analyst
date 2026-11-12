from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

from app.worker.registry import Deferred, job_max_attempts
from src.repositories import RequiresPostgresBackend, client_sessions_repo, jobs_repo

KIND = "private-session-batch-purge"
BUSY_RETRY = timedelta(seconds=60)
_NOT_QUEUED = (
    "NOT EXISTS (SELECT 1 FROM jobs WHERE kind = :purge_kind AND status = 'queued' AND payload_json = :purge_payload)"
)


def enqueue_batch_purge(client_session_id: str, user_id: str, since: date) -> bool:
    payload = {"client_session_id": client_session_id, "user_id": user_id, "since": since.isoformat()}
    row = jobs_repo().enqueue(
        KIND,
        payload,
        max_attempts=job_max_attempts(KIND),
        require_sql=_NOT_QUEUED,
        require_params={"purge_kind": KIND, "purge_payload": json.dumps(payload)},
        lock_key=f"{KIND}:{user_id}:{client_session_id}",
    )
    return row is not None


def run_private_batch_purge(payload: dict) -> dict | Deferred:
    client_session_id = payload.get("client_session_id")
    user_id = payload.get("user_id")
    since = payload.get("since")
    if not client_session_id or not user_id or not since:
        return {"skipped": "incomplete_payload"}
    try:
        deleted = client_sessions_repo().purge_private_batches(
            str(client_session_id), str(user_id), date.fromisoformat(str(since))
        )
    except RequiresPostgresBackend:
        return {"skipped": "requires_postgres_backend"}
    if deleted is None:
        return Deferred(run_after=datetime.now(UTC) + BUSY_RETRY)
    return {"deleted": deleted}
