from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from src.repositories import RequiresPostgresBackend, jobs_repo, sharepoint_drive_sync_repo

ACL_DELTA_KIND = "sp-delta"
CONTENT_DELTA_KIND = "sp-content-delta"
_CONTENT_DEBOUNCE_SECONDS = 60


def _managed_drive_ids(connection_id: str) -> set[str]:
    try:
        return {d["drive_id"] for d in sharepoint_drive_sync_repo().managed_drives(connection_id)}
    except RequiresPostgresBackend:
        return set()


def partition_by_management(connection_id: str, drive_ids: list[str]) -> tuple[list[str], list[str]]:
    managed_ids = _managed_drive_ids(connection_id) if drive_ids else set()
    managed = [d for d in drive_ids if d in managed_ids]
    legacy = [d for d in drive_ids if d not in managed_ids]
    return managed, legacy


def _content_run_after(now: datetime, content_read_at: datetime | None) -> datetime:
    from app.api.sharepoint_webhooks import _webhook_min_interval_seconds

    earliest = now + timedelta(seconds=_CONTENT_DEBOUNCE_SECONDS)
    interval = _webhook_min_interval_seconds()
    if interval and content_read_at is not None:
        earliest = max(earliest, content_read_at + timedelta(seconds=interval))
    return earliest


def dispatch_generation(connection_id: str, drive_ids: list[str]) -> dict[str, Any]:
    from app.worker.registry import job_max_attempts

    repo = sharepoint_drive_sync_repo()
    now = datetime.now(UTC)
    drives: list[dict[str, Any]] = []
    for drive_id in drive_ids:
        generation = repo.request_delta(connection_id, drive_id)
        if generation is None:
            continue
        sync = repo.drive_sync(connection_id, drive_id) or {}
        payload = {"connection_id": connection_id, "drive_id": drive_id}
        acl_job = jobs_repo().enqueue(
            ACL_DELTA_KIND,
            payload,
            idempotency_key=f"{ACL_DELTA_KIND}:{connection_id}:{drive_id}",
            max_attempts=job_max_attempts(ACL_DELTA_KIND),
        )
        content_job = jobs_repo().enqueue(
            CONTENT_DELTA_KIND,
            payload,
            idempotency_key=f"{CONTENT_DELTA_KIND}:{connection_id}:{drive_id}",
            run_after=_content_run_after(now, sync.get("content_read_at")),
            max_attempts=job_max_attempts(CONTENT_DELTA_KIND),
        )
        drives.append(
            {
                "drive_id": drive_id,
                "requested_gen": generation,
                "acl_job_id": acl_job["id"] if acl_job else None,
                "content_job_id": content_job["id"] if content_job else None,
            }
        )
    return {"drives": drives}
