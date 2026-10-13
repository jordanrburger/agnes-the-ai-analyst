from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any

from app.worker.registry import Deferred
from src.sharepoint_access.readability_cache import publish_invalidation
from src.sharepoint_access.store_types import LeaseLost

logger = logging.getLogger(__name__)

WALK_KIND = "sp-acl-walk"
MEMBERSHIP_KIND = "sp-membership-refresh"
MEMBERSHIP_PART_KIND = "sp-membership-part"
WALK_SLOT = "sp-acl-walk-slot"
WALK_SLOT_TTL_S = 120
SLOT_HEARTBEAT_S = 30.0
NEXT_SLICE = timedelta(seconds=5)
WAIT_FOR_SLOT = timedelta(seconds=60)
CHAIN_INTERVAL = timedelta(minutes=15)


def walk_idempotency_key(connection_id: str, drive_id: str) -> str:
    return f"{WALK_KIND}:{connection_id}:{drive_id}"


def membership_idempotency_key(connection_id: str) -> str:
    return f"{MEMBERSHIP_KIND}:{connection_id}"


class SlotLost(RuntimeError):
    pass


async def _hold_slot_while(backend: Any, holder: str, work: Coroutine[Any, Any, Any]) -> Any:
    task = asyncio.ensure_future(work)
    while True:
        done, _ = await asyncio.wait({task}, timeout=SLOT_HEARTBEAT_S)
        if done:
            return task.result()
        if not backend.lease_renew(WALK_SLOT, holder, ttl_s=WALK_SLOT_TTL_S):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            raise SlotLost(f"walk slot moved away from {holder}")


def run_sp_acl_walk(payload: dict) -> dict | Deferred:
    from app.coordination import coordination
    from connectors.sharepoint.access.walk import run_walk_slice

    connection_id = str(payload["connection_id"])
    drive_id = str(payload["drive_id"])
    holder = walk_idempotency_key(connection_id, drive_id)
    backend = coordination()
    held = backend.lease_renew(WALK_SLOT, holder, ttl_s=WALK_SLOT_TTL_S) or backend.lease_acquire(
        WALK_SLOT, holder, ttl_s=WALK_SLOT_TTL_S
    )
    if not held:
        return Deferred(run_after=datetime.now(UTC) + WAIT_FOR_SLOT)
    try:
        outcome = asyncio.run(_hold_slot_while(backend, holder, run_walk_slice(connection_id, drive_id)))
    except SlotLost:
        logger.warning("sharepoint walk of drive %s lost the walk slot mid-slice; resuming later", drive_id)
        return Deferred(run_after=datetime.now(UTC) + WAIT_FOR_SLOT)
    except LeaseLost as exc:
        backend.lease_release(WALK_SLOT, holder)
        return {"status": "lease_lost", "detail": str(exc)}
    except BaseException:
        backend.lease_release(WALK_SLOT, holder)
        raise
    if not outcome.done:
        return Deferred(run_after=datetime.now(UTC) + NEXT_SLICE)
    backend.lease_release(WALK_SLOT, holder)
    publish_invalidation()
    enqueue_membership_refresh(connection_id)
    return {"status": "ok", **outcome.summary}


def run_sp_membership_refresh(payload: dict) -> dict | Deferred:
    from connectors.sharepoint.access.memberships import connection_sites

    connection_id = str(payload["connection_id"])
    try:
        parts = [{"kind": "site", "site_id": site_id} for site_id in sorted(connection_sites(connection_id))]
        parts.append({"kind": "users"})
        for part in parts:
            enqueue_membership_part(connection_id, part)
    except Exception:
        if payload.get("once"):
            raise
        logger.exception("sharepoint membership refresh failed for connection %s; next run in 15 min", connection_id)
        return Deferred(run_after=datetime.now(UTC) + CHAIN_INTERVAL)
    if payload.get("once"):
        return {"status": "ok", "parts": len(parts)}
    return Deferred(run_after=datetime.now(UTC) + CHAIN_INTERVAL)


def run_sp_membership_part(payload: dict) -> dict:
    from connectors.sharepoint.access.memberships import refresh_part

    connection_id = str(payload["connection_id"])
    part = dict(payload["part"])
    try:
        summary, follow = asyncio.run(refresh_part(connection_id, part))
    except LookupError as exc:
        return {"status": "stopped", "detail": str(exc)}
    finally:
        publish_invalidation()
    if follow is not None:
        enqueue_membership_part(connection_id, follow)
    logger.info("sharepoint membership part for connection %s: %s continues=%s", connection_id, summary, bool(follow))
    return {"status": "ok", "continues": follow is not None, **summary}


def membership_part_key(connection_id: str, part: dict) -> str:
    target = part.get("site_id") or "users"
    cursor = part.get("after_group") if part["kind"] == "site" else part.get("after_user")
    return f"{MEMBERSHIP_PART_KIND}:{connection_id}:{part['kind']}:{target}:{cursor if cursor is not None else 'start'}"


def enqueue_membership_part(connection_id: str, part: dict) -> dict | None:
    from src.repositories import jobs_repo

    result: dict | None = jobs_repo().enqueue(
        MEMBERSHIP_PART_KIND,
        {"connection_id": connection_id, "part": part},
        idempotency_key=membership_part_key(connection_id, part),
    )
    return result


def enqueue_membership_refresh(connection_id: str, *, once: bool = False) -> dict | None:
    from src.repositories import jobs_repo

    key = membership_idempotency_key(connection_id)
    result: dict | None = jobs_repo().enqueue(
        MEMBERSHIP_KIND,
        {"connection_id": connection_id, "once": once},
        idempotency_key=f"{key}:now" if once else key,
    )
    return result
