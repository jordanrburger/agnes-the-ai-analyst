from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

logger = logging.getLogger(__name__)

ACL_DELTA_KIND = "sp-delta"
CONTENT_DELTA_KIND = "sp-content-delta"
ACL_REFRESH_KIND = "sp-acl-refresh"
RECONCILE_KIND = "sp-reconcile"
DISPATCH_KIND = "sp-freshness-dispatch"
MAX_QUEUED_AGAIN = 4

LONG_WORK_SLOT = "sp-access-long-work"
LONG_WORK_SLOT_TTL_S = 120
LONG_WORK_RENEW_S = 30.0
LONG_WORK_RETRY = timedelta(seconds=5)
SITE_GROUPS_DEBOUNCE = timedelta(seconds=30)


def drive_key(kind: str, connection_id: str, drive_id: str) -> str:
    return f"{kind}:{connection_id}:{drive_id}"


def _enqueue(
    kind: str, payload: dict[str, Any], key: str, run_after: datetime | None = None, priority: int = 0
) -> dict[str, Any] | None:
    from app.worker.registry import job_max_attempts
    from src.repositories import jobs_repo

    result: dict[str, Any] | None = jobs_repo().enqueue(
        kind,
        payload,
        idempotency_key=key,
        max_attempts=job_max_attempts(kind),
        run_after=run_after,
        priority=priority,
    )
    return result


def _drive_payload(connection_id: str, drive_id: str) -> dict[str, Any]:
    return {"connection_id": connection_id, "drive_id": drive_id}


def enqueue_acl_delta(connection_id: str, drive_id: str) -> dict[str, Any] | None:
    return _enqueue(
        ACL_DELTA_KIND, _drive_payload(connection_id, drive_id), drive_key(ACL_DELTA_KIND, connection_id, drive_id)
    )


def enqueue_content_delta(
    connection_id: str, drive_id: str, *, run_after: datetime | None = None, retry_failed: bool = False
) -> dict[str, Any] | None:
    payload = _drive_payload(connection_id, drive_id)
    if retry_failed:
        payload["retry_failed"] = True
    return _enqueue(CONTENT_DELTA_KIND, payload, drive_key(CONTENT_DELTA_KIND, connection_id, drive_id), run_after)


def enqueue_acl_refresh(
    connection_id: str,
    drive_id: str,
    *,
    all_sets: bool = False,
    retry_at: datetime | None = None,
    phase: str = "both",
    priority: int = 0,
) -> dict[str, Any] | None:
    key = drive_key(ACL_REFRESH_KIND, connection_id, drive_id) + (":rest" if phase == "rest" else "")
    payload = {**_drive_payload(connection_id, drive_id), "all": all_sets, "phase": phase, "priority": priority}
    if retry_at is not None:
        return _enqueue(ACL_REFRESH_KIND, payload, f"{key}:retry", retry_at, priority)
    job = _enqueue(ACL_REFRESH_KIND, payload, key, priority=priority)
    for _ in range(MAX_QUEUED_AGAIN):
        if not (all_sets and job is not None and job.get("deduped") and job.get("status") == "running"):
            return job
        key = f"{key}:again"
        job = _enqueue(ACL_REFRESH_KIND, payload, key, priority=priority)
    return job


def enqueue_refresh_continuation(
    connection_id: str,
    drive_id: str,
    *,
    all_sets: bool,
    phase: str,
    stage: str,
    after: str | None,
    priority: int,
) -> dict[str, Any] | None:
    payload = {
        **_drive_payload(connection_id, drive_id),
        "all": all_sets,
        "phase": phase,
        "stage": stage,
        "after": after,
        "priority": priority,
    }
    scope = phase if all_sets else "due"
    key = f"{drive_key(ACL_REFRESH_KIND, connection_id, drive_id)}:cont:{scope}:{stage}:{after or ''}"
    return _enqueue(ACL_REFRESH_KIND, payload, key, priority=priority)


def enqueue_changelog_continuation(
    connection_id: str, drive_id: str, *, token: str | None, priority: int
) -> dict[str, Any] | None:
    payload = {
        **_drive_payload(connection_id, drive_id),
        "all": True,
        "phase": "changelog",
        "after": token,
        "priority": priority,
    }
    key = f"{drive_key(ACL_REFRESH_KIND, connection_id, drive_id)}:changelog:{token or ''}"
    return _enqueue(ACL_REFRESH_KIND, payload, key, priority=priority)


def enqueue_reconcile(connection_id: str, drive_id: str) -> dict[str, Any] | None:
    return _enqueue(
        RECONCILE_KIND, _drive_payload(connection_id, drive_id), drive_key(RECONCILE_KIND, connection_id, drive_id)
    )


def live_walk(connection_id: str, drive_id: str) -> dict[str, Any] | None:
    from app.worker.kinds_sharepoint_access import walk_idempotency_key
    from src.repositories import jobs_repo

    key = walk_idempotency_key(connection_id, drive_id)
    live = jobs_repo().list_by_idempotency_prefix(key, statuses=["queued", "running"])
    return next((job for job in live if job["idempotency_key"] == key), None)


def enqueue_walk(
    connection_id: str, drive_id: str, *, trigger: str | None = None, first_listing: bool = False
) -> dict[str, Any] | None:
    from app.worker.kinds_sharepoint_access import WALK_KIND, walk_idempotency_key

    payload = _drive_payload(connection_id, drive_id)
    if trigger:
        payload["trigger"] = trigger
    if first_listing:
        payload["first_listing"] = True
    return _enqueue(WALK_KIND, payload, walk_idempotency_key(connection_id, drive_id))


def enqueue_site_groups(connection_id: str, site_id: str, *, now: datetime) -> dict[str, Any] | None:
    from app.worker.kinds_sharepoint_access import MEMBERSHIP_PART_KIND

    payload = {"connection_id": connection_id, "part": {"kind": "site", "site_id": site_id}}
    key = f"{MEMBERSHIP_PART_KIND}:{connection_id}:site:{site_id}:webhook"
    from src.repositories import jobs_repo

    pending = jobs_repo().list_by_idempotency_prefix(key, statuses=["queued"])
    if pending:
        return {**pending[0], "deduped": True}
    run_after = now + SITE_GROUPS_DEBOUNCE
    job = _enqueue(MEMBERSHIP_PART_KIND, payload, key, run_after)
    if job is not None and job.get("deduped") and job.get("status") == "running":
        job = _enqueue(MEMBERSHIP_PART_KIND, payload, f"{key}:again", run_after)
    return job


def enqueue_dispatch() -> dict[str, Any] | None:
    return _enqueue(DISPATCH_KIND, {}, DISPATCH_KIND)


def last_full_refresh(connection_id: str, drive_id: str) -> dict[str, Any] | None:
    from src.repositories import jobs_repo

    done = jobs_repo().list_by_idempotency_prefix(
        drive_key(ACL_REFRESH_KIND, connection_id, drive_id), statuses=["done"]
    )
    full = [
        j
        for j in done
        if (j.get("payload_json") or {}).get("all")
        and "path_sets" in ((j.get("payload_json") or {}).get("result") or {})
    ]
    if not full:
        return None
    latest = max(full, key=lambda j: j["finished_at"])
    result = latest["payload_json"]["result"]
    return {
        "finished_at": latest["finished_at"],
        "path_sets": int(result["path_sets"]),
        "path_seconds": float(result.get("path_seconds") or 0),
        "permission_reads": int(result.get("permission_reads") or 0),
        "ancestor_folders": int(result.get("ancestor_folders") or 0),
    }


def membership_users_slot(connection_id: str) -> str:
    return f"sp-membership-users:{connection_id}"


def run_one_at_a_time(handler: Callable[[dict], Any], payload: dict, *, slot: str = LONG_WORK_SLOT) -> Any:
    from app.coordination import coordination
    from app.worker.registry import Deferred

    holder = uuid4().hex
    backend = coordination()
    if not backend.lease_acquire(slot, holder, ttl_s=LONG_WORK_SLOT_TTL_S):
        return Deferred(run_after=datetime.now(UTC) + LONG_WORK_RETRY)
    done = threading.Event()
    keeper = threading.Thread(target=_keep_slot, args=(backend, slot, holder, done), daemon=True)
    keeper.start()
    try:
        return handler(payload)
    finally:
        done.set()
        keeper.join()
        backend.lease_release(slot, holder)


def _keep_slot(backend: Any, slot: str, holder: str, done: threading.Event) -> None:
    while not done.wait(LONG_WORK_RENEW_S):
        if not backend.lease_renew(slot, holder, ttl_s=LONG_WORK_SLOT_TTL_S):
            logger.warning("sharepoint slot %s moved away from %s while its job was still running", slot, holder)
            return
