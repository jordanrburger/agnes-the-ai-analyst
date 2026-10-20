from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta

from app.worker.registry import job_max_attempts
from src.repositories import RequiresPostgresBackend, client_sessions_repo, jobs_repo

KIND = "private-session-batch-purge"
BUSY_RETRY = timedelta(seconds=60)
_NOT_QUEUED = (
    "NOT EXISTS (SELECT 1 FROM jobs WHERE kind = :purge_kind AND status = 'queued' AND payload_json = :purge_payload)"
)


def _payload(client_session_id: str, user_id: str, since: date, session_ids: Sequence[str]) -> dict:
    return {
        "client_session_id": client_session_id,
        "user_id": user_id,
        "since": since.isoformat(),
        "session_ids": sorted(session_ids),
    }


def _enqueue(payload: dict, run_after: datetime | None = None) -> bool:
    row = jobs_repo().enqueue(
        KIND,
        payload,
        run_after=run_after,
        max_attempts=job_max_attempts(KIND),
        require_sql=_NOT_QUEUED,
        require_params={"purge_kind": KIND, "purge_payload": json.dumps(payload)},
        lock_key=f"{KIND}:{payload['user_id']}:{payload['client_session_id']}",
    )
    return row is not None


def enqueue_batch_purge(client_session_id: str, user_id: str, since: date, session_ids: Sequence[str]) -> bool:
    return _enqueue(_payload(client_session_id, user_id, since, session_ids))


def run_private_batch_purge(payload: dict) -> dict:
    client_session_id = payload.get("client_session_id")
    user_id = payload.get("user_id")
    since = payload.get("since")
    session_ids = payload.get("session_ids") or []
    if not client_session_id or not user_id or not since or not session_ids:
        return {"skipped": "incomplete_payload"}
    try:
        deleted = client_sessions_repo().purge_private_batches(
            str(client_session_id), str(user_id), date.fromisoformat(str(since)), [str(s) for s in session_ids]
        )
    except RequiresPostgresBackend:
        return {"skipped": "requires_postgres_backend"}
    if deleted is None:
        _enqueue(
            _payload(str(client_session_id), str(user_id), date.fromisoformat(str(since)), session_ids),
            run_after=datetime.now(UTC) + BUSY_RETRY,
        )
        return {"deferred": "purge_slot_busy"}
    return {"deleted": deleted}
