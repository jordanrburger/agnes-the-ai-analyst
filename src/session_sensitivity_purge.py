from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)

PURGE_PAGE = 200
ANALYST_SOURCE = "analyst"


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
    for row in repo.due_for_purge(cutoff, PURGE_PAGE):
        thread_id = row["thread_id"]
        if row["source"] != ANALYST_SOURCE or not row["user_id"]:
            continue
        if _purge_one(thread_id, row["user_id"], result["failed"]):
            repo.mark_purged(row["source"], thread_id)
            result["purged"] += 1
    return result


def _purge_one(thread_id: str, user_id: str, failed: list[str]) -> bool:
    from src.repositories import client_sessions_repo
    from src.session_purge import purge_session_analysis, purge_session_files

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
    files = purge_session_files(_uploaded_files(thread_id), keep_files_on_failure=True, thread_ids_from_content=False)
    if analysis.failed or files.failed:
        failed.append(thread_id)
        return False
    return True


def _uploaded_files(thread_id: str) -> list[str]:
    from src.repositories import usage_repo

    rows = usage_repo().sessions_list(
        {"since": datetime(1970, 1, 1, tzinfo=UTC), "q": thread_id},
        sort_col="started_at",
        direction="DESC",
        limit=20,
        offset=0,
    )
    return [str(row["session_file"]) for row in rows if row.get("session_id") == thread_id and row.get("session_file")]
