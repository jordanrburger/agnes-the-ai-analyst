from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from app.worker.registry import Deferred
from src.sharepoint_access.store_types import LeaseLost

WALK_KIND = "sp-acl-walk"
MEMBERSHIP_KIND = "sp-membership-refresh"
DISPATCH_KIND = "sp-membership-dispatch"
WALK_SLOT = "sp-acl-walk-slot"
WALK_SLOT_TTL_S = 3 * 3600
WAIT_FOR_SLOT = timedelta(seconds=60)


def walk_idempotency_key(connection_id: str, drive_id: str) -> str:
    return f"{WALK_KIND}:{connection_id}:{drive_id}"


def membership_idempotency_key(connection_id: str) -> str:
    return f"{MEMBERSHIP_KIND}:{connection_id}"


def run_sp_acl_walk(payload: dict) -> dict | Deferred:
    from app.coordination import coordination
    from connectors.sharepoint.access.walk import run_walk

    connection_id = str(payload["connection_id"])
    drive_id = str(payload["drive_id"])
    holder = walk_idempotency_key(connection_id, drive_id)
    backend = coordination()
    if not backend.lease_acquire(WALK_SLOT, holder, ttl_s=WALK_SLOT_TTL_S):
        return Deferred(run_after=datetime.now(UTC) + WAIT_FOR_SLOT)
    try:
        summary = asyncio.run(run_walk(connection_id, drive_id))
    except LeaseLost as exc:
        return {"status": "lease_lost", "detail": str(exc)}
    finally:
        backend.lease_release(WALK_SLOT, holder)
    enqueue_membership_refresh(connection_id)
    return {"status": "ok", **summary}


def run_sp_membership_refresh(payload: dict) -> dict:
    from connectors.sharepoint.access.memberships import refresh_connection

    return asyncio.run(refresh_connection(str(payload["connection_id"])))


def run_sp_membership_dispatch(_payload: dict) -> dict:
    from src.repositories import sharepoint_acl_repo
    from src.repository_errors import RequiresPostgresBackend

    try:
        connection_ids = sharepoint_acl_repo().walked_connections()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires the Postgres app-state backend"}
    queued = [cid for cid in connection_ids if enqueue_membership_refresh(cid) is not None]
    return {"status": "ok", "connections": len(connection_ids), "queued": len(queued)}


def enqueue_membership_refresh(connection_id: str) -> dict | None:
    from src.repositories import jobs_repo

    result: dict | None = jobs_repo().enqueue(
        MEMBERSHIP_KIND,
        {"connection_id": connection_id},
        idempotency_key=membership_idempotency_key(connection_id),
    )
    return result
