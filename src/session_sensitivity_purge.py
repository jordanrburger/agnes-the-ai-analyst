from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)

PURGE_PAGE = 200
ANALYST_SOURCE = "analyst"


def retention_days() -> int:
    from app.instance_config import get_session_sensitivity_config, get_session_sensitivity_hold_days
    from src.repositories import session_classification_repo

    days = get_session_sensitivity_hold_days()
    if get_session_sensitivity_config() is not None:
        return days
    try:
        return days if session_classification_repo().has_pending_not_saved() else 0
    except RequiresPostgresBackend:
        return 0


def purge_not_saved(hold_days: int, *, now: datetime | None = None) -> dict[str, Any]:
    from src.repositories import session_classification_repo

    result: dict[str, Any] = {"purged": 0, "failed": []}
    if hold_days <= 0:
        return result
    try:
        repo = session_classification_repo()
    except RequiresPostgresBackend:
        return result
    cutoff = (now or datetime.now(UTC)) - timedelta(days=hold_days)
    after = None
    while True:
        rows = repo.due_for_purge(cutoff, PURGE_PAGE, after)
        for row in rows:
            thread_id = row["thread_id"]
            if row["source"] == ANALYST_SOURCE and _purge_one(thread_id, row["user_id"], result["failed"]):
                repo.mark_purged(row["source"], thread_id)
                result["purged"] += 1
        if len(rows) < PURGE_PAGE:
            return result
        after = (rows[-1]["due_at"], rows[-1]["thread_id"])


def _purge_one(thread_id: str, user_id: str, failed: list[str]) -> bool:
    from src.repositories import client_sessions_repo
    from src.session_purge import purge_session_analysis, purge_transcript_files

    mark = client_sessions_repo().mark_private(thread_id, user_id)
    if mark is None:
        failed.append(thread_id)
        return False
    if mark.batches_since is not None:
        from app.worker.kinds_private_batch_purge import enqueue_batch_purge

        try:
            enqueue_batch_purge(thread_id, user_id, mark.batches_since)
        except Exception:
            logger.warning("not_saved purge %s: could not queue the raw-batch purge", thread_id, exc_info=True)
            failed.append(thread_id)
            return False
    analysis = purge_session_analysis([thread_id, *mark.legacy_keys])
    files = purge_transcript_files(_uploaded_files(thread_id, user_id))
    if analysis.failed or files.failed:
        failed.append(thread_id)
        return False
    return True


def _uploaded_files(thread_id: str, user_id: str) -> list[str]:
    from src.repositories import usage_repo

    rows = usage_repo().sessions_list(
        {"since": datetime(1970, 1, 1, tzinfo=UTC), "q": thread_id},
        sort_col="started_at",
        direction="DESC",
        limit=20,
        offset=0,
    )
    return [
        str(row["session_file"])
        for row in rows
        if row.get("session_id") == thread_id and row.get("session_file") and row.get("user_id") == user_id
    ]
