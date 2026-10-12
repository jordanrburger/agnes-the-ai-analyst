from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from app.worker.registry import Deferred
from src.sharepoint_access.readability_cache import publish_invalidation
from src.sharepoint_access.store_types import LeaseLost

logger = logging.getLogger(__name__)

WALK_KIND = "sp-acl-walk"
MEMBERSHIP_KIND = "sp-membership-refresh"
WALK_SLOT = "sp-acl-walk-slot"
WALK_SLOT_TTL_S = 3 * 3600
WAIT_FOR_SLOT = timedelta(seconds=60)
CHAIN_INTERVAL = timedelta(minutes=15)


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
    publish_invalidation()
    enqueue_membership_refresh(connection_id)
    return {"status": "ok", **summary}


def run_sp_membership_refresh(payload: dict) -> dict | Deferred:
    from connectors.sharepoint.access.memberships import refresh_connection

    connection_id = str(payload["connection_id"])
    try:
        summary = asyncio.run(refresh_connection(connection_id))
    except LookupError as exc:
        return {"status": "stopped", "detail": str(exc)}
    except Exception:
        publish_invalidation()
        if payload.get("once"):
            raise
        logger.exception("sharepoint membership refresh failed for connection %s; next run in 15 min", connection_id)
        return Deferred(run_after=datetime.now(UTC) + CHAIN_INTERVAL)
    publish_invalidation()
    if payload.get("once"):
        return {"status": "ok", **summary}
    logger.info("sharepoint membership refresh for connection %s: %s", connection_id, summary)
    return Deferred(run_after=datetime.now(UTC) + CHAIN_INTERVAL)


def enqueue_membership_refresh(connection_id: str, *, once: bool = False) -> dict | None:
    from src.repositories import jobs_repo

    key = membership_idempotency_key(connection_id)
    result: dict | None = jobs_repo().enqueue(
        MEMBERSHIP_KIND,
        {"connection_id": connection_id, "once": once},
        idempotency_key=f"{key}:now" if once else key,
    )
    return result
