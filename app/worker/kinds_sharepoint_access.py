from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import math
import secrets
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any

from app.worker.registry import Deferred
from connectors.sharepoint.access import jobs
from src.sharepoint_access.readability_cache import publish_invalidation
from src.sharepoint_access.store_types import LeaseLost

logger = logging.getLogger(__name__)

WALK_KIND = "sp-acl-walk"
MEMBERSHIP_KIND = "sp-membership-refresh"
MEMBERSHIP_PART_KIND = "sp-membership-part"
DIRECTORY_DELTA_KIND = "sp-directory-delta"
WALK_SLOT = "sp-acl-walk-slot"
WALK_SLOT_TTL_S = 120
SLOT_HEARTBEAT_S = 30.0
NEXT_SLICE = timedelta(seconds=5)
WAIT_FOR_SLOT = timedelta(seconds=60)
CHAIN_INTERVAL = timedelta(minutes=15)
DELAYED_USERS_BUCKET_S = 10


def walk_idempotency_key(connection_id: str, drive_id: str) -> str:
    return f"{WALK_KIND}:{connection_id}:{drive_id}"


def membership_idempotency_key(connection_id: str) -> str:
    return f"{MEMBERSHIP_KIND}:{connection_id}"


class SlotLost(RuntimeError):
    pass


def while_connection_exists(handler: Callable[[dict], Any]) -> Callable[[dict], Any]:
    @functools.wraps(handler)
    def run(payload: dict) -> Any:
        from src.repositories import source_connections_repo

        connection_id = str(payload["connection_id"])
        if source_connections_repo().get(connection_id) is None:
            logger.info("sharepoint job skipped: connection %s is gone", connection_id)
            return {"status": "connection_removed", "connection_id": connection_id}
        return handler(payload)

    return run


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


@while_connection_exists
def run_sp_acl_walk(payload: dict) -> dict | Deferred:
    from app.coordination import coordination
    from connectors.sharepoint.access.walk import run_walk_slice

    connection_id = str(payload["connection_id"])
    drive_id = str(payload["drive_id"])
    first_listing = bool(payload.get("first_listing"))
    holder = walk_idempotency_key(connection_id, drive_id)
    backend = coordination()
    held = backend.lease_renew(WALK_SLOT, holder, ttl_s=WALK_SLOT_TTL_S) or backend.lease_acquire(
        WALK_SLOT, holder, ttl_s=WALK_SLOT_TTL_S
    )
    if not held:
        return Deferred(run_after=datetime.now(UTC) + WAIT_FOR_SLOT)
    try:
        outcome = asyncio.run(
            _hold_slot_while(backend, holder, run_walk_slice(connection_id, drive_id, first_listing=first_listing))
        )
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
    if first_listing:
        jobs.enqueue_content_delta(connection_id, drive_id)
    return {"status": "ok", **outcome.summary}


def _has_security_subscription(config: dict) -> bool:
    return any(isinstance(r, dict) and r.get("security") for r in config.get("webhook_subscriptions") or [])


def sync_webhook_plumbing(connection_ids: list[str], *, document_mode: bool) -> None:
    from connectors.sharepoint.graph_subscriptions import SubscriptionError
    from connectors.sharepoint.subscriptions import connection_needs_renewal, ensure_subscriptions
    from connectors.sharepoint.webhook_secret import (
        move_to_vault,
        set_webhook_secret,
        webhook_secret,
        webhook_secret_deleted,
    )
    from src.repositories import source_connections_repo

    for connection_id in connection_ids:
        try:
            move_to_vault(connection_id)
        except Exception:
            logger.exception("sharepoint webhook secret move to the vault failed for connection %s", connection_id)
        try:
            connection = source_connections_repo().get(connection_id)
            config = (connection or {}).get("config") or {}
            if not connection or webhook_secret_deleted(connection_id):
                continue
            if document_mode and not webhook_secret(connection_id):
                set_webhook_secret(connection_id, secrets.token_hex(32))
            upgrades_security = bool(config.get("webhook_subscriptions")) and _has_security_subscription(config)
            if (document_mode or upgrades_security) and connection_needs_renewal(connection, datetime.now(UTC)):
                asyncio.run(ensure_subscriptions(connection))
        except SubscriptionError as exc:
            logger.warning(
                "sharepoint subscriptions not ensured for connection %s: %s (%s)", connection_id, exc.error, exc.message
            )
        except Exception:
            logger.exception("sharepoint subscription sync failed for connection %s", connection_id)


def enqueue_catchup_extraction(connection_id: str) -> None:
    from app.api.admin_sharepoint import _extraction_idempotency_key
    from app.worker.registry import job_max_attempts
    from src.repositories import jobs_repo

    jobs_repo().enqueue(
        "corpus-extraction",
        {"connection_id": connection_id},
        idempotency_key=_extraction_idempotency_key(connection_id),
        max_attempts=job_max_attempts("corpus-extraction"),
    )


@while_connection_exists
def run_sp_membership_refresh(payload: dict) -> dict | Deferred:
    from connectors.sharepoint.access.memberships import connection_sites

    connection_id = str(payload["connection_id"])
    try:
        parts = [{"kind": "site", "site_id": site_id} for site_id in sorted(connection_sites(connection_id))]
        for part in parts:
            enqueue_membership_part(connection_id, part)
        enqueue_users_refresh(connection_id)
        parts.append({"kind": "users"})
    except Exception:
        if payload.get("once"):
            raise
        logger.exception("sharepoint membership refresh failed for connection %s; next run in 15 min", connection_id)
        return Deferred(run_after=datetime.now(UTC) + CHAIN_INTERVAL)
    if payload.get("once"):
        return {"status": "ok", "parts": len(parts)}
    return Deferred(run_after=datetime.now(UTC) + CHAIN_INTERVAL)


@while_connection_exists
def run_sp_membership_part(payload: dict) -> dict:
    from connectors.sharepoint.access.memberships import refresh_part

    connection_id = str(payload["connection_id"])
    part = dict(payload["part"])
    try:
        summary, follow = asyncio.run(refresh_part(connection_id, part))
    except LookupError as exc:
        return {"status": "stopped", "detail": str(exc)}
    except Exception:
        _retry_failed_requests(connection_id, part)
        raise
    finally:
        publish_invalidation()
    if summary.get("users_failed"):
        _retry_failed_requests(connection_id, part)
    if follow is not None:
        enqueue_membership_part(connection_id, follow)
    logger.info("sharepoint membership part for connection %s: %s continues=%s", connection_id, summary, bool(follow))
    return {"status": "ok", "continues": follow is not None, **summary}


def _retry_failed_requests(connection_id: str, part: dict) -> None:
    from src.sharepoint_access.membership_refresh import document_access_on
    from src.sharepoint_access.settings import REQUESTED_RETRY_BACKOFF

    if part.get("kind") != "users" or not document_access_on():
        return
    try:
        enqueue_users_refresh(connection_id, run_after=datetime.now(UTC) + REQUESTED_RETRY_BACKOFF)
    except Exception:
        logger.exception("sharepoint users retry after a failed refresh was not queued; the next tick queues it")


def membership_part_key(connection_id: str, part: dict) -> str:
    target = part.get("site_id") or "users"
    cursor = part.get("after_group") if part["kind"] == "site" else part.get("slice")
    return f"{MEMBERSHIP_PART_KIND}:{connection_id}:{part['kind']}:{target}:{cursor if cursor is not None else 'start'}"


def enqueue_membership_part(connection_id: str, part: dict) -> dict | None:
    from src.repositories import jobs_repo

    result: dict | None = jobs_repo().enqueue(
        MEMBERSHIP_PART_KIND,
        {"connection_id": connection_id, "part": part},
        idempotency_key=membership_part_key(connection_id, part),
    )
    return result


def enqueue_users_refresh(connection_id: str, *, run_after: datetime | None = None) -> dict | None:
    from src.repositories import jobs_repo

    part = {"kind": "users"}
    if run_after is not None:
        bucket = math.ceil(run_after.timestamp() / DELAYED_USERS_BUCKET_S) * DELAYED_USERS_BUCKET_S
        result: dict | None = jobs_repo().enqueue(
            MEMBERSHIP_PART_KIND,
            {"connection_id": connection_id, "part": part},
            idempotency_key=f"{MEMBERSHIP_PART_KIND}:{connection_id}:users-delayed:{bucket}",
            run_after=datetime.fromtimestamp(bucket, UTC),
        )
        return result
    key = membership_part_key(connection_id, part)
    queued = jobs_repo().list_by_idempotency_prefix(
        f"{MEMBERSHIP_PART_KIND}:{connection_id}:users:", statuses=["queued"]
    )
    if queued:
        return {**queued[0], "deduped": True}
    job = enqueue_membership_part(connection_id, part)
    if job is not None and job.get("deduped") and job.get("status") == "running":
        job = jobs_repo().enqueue(
            MEMBERSHIP_PART_KIND, {"connection_id": connection_id, "part": part}, idempotency_key=f"{key}:again"
        )
    return job


def enqueue_membership_refresh(connection_id: str, *, once: bool = False) -> dict | None:
    from src.repositories import jobs_repo

    key = membership_idempotency_key(connection_id)
    result: dict | None = jobs_repo().enqueue(
        MEMBERSHIP_KIND,
        {"connection_id": connection_id, "once": once},
        idempotency_key=f"{key}:now" if once else key,
    )
    return result


@while_connection_exists
def run_sp_directory_delta(payload: dict) -> dict | Deferred:
    from connectors.sharepoint.access.directory_delta import run_directory_delta

    summary = asyncio.run(run_directory_delta(str(payload["connection_id"])))
    if summary.get("continue"):
        return Deferred(run_after=datetime.now(UTC))
    return summary


def enqueue_directory_delta(connection_id: str) -> dict | None:
    from app.worker.registry import job_max_attempts
    from src.repositories import jobs_repo

    result: dict | None = jobs_repo().enqueue(
        DIRECTORY_DELTA_KIND,
        {"connection_id": connection_id},
        idempotency_key=f"{DIRECTORY_DELTA_KIND}:{connection_id}",
        max_attempts=job_max_attempts(DIRECTORY_DELTA_KIND),
    )
    return result


@while_connection_exists
def run_sp_delta(payload: dict) -> dict | Deferred:
    try:
        return _run_sp_delta(str(payload["connection_id"]), str(payload["drive_id"]))
    finally:
        publish_invalidation()


def _run_sp_delta(connection_id: str, drive_id: str) -> dict | Deferred:
    from connectors.sharepoint.access.delta_job import run_sp_delta as run

    summary = asyncio.run(run(connection_id, drive_id))
    if summary.get("continue"):
        return Deferred(run_after=datetime.now(UTC))
    if summary.get("follow_ups"):
        gap_opened = bool(summary.pop("gap_opened", False))
        summary["changelog"] = _changelog_inline(connection_id, drive_id, summary.pop("gone_cursor", None))
        enqueue_membership_refresh(connection_id, once=True)
        status = summary["changelog"].get("status")
        if status == "fallback" or summary["changelog"].get("known_refresh"):
            summary["path_phase"] = _path_phase_inline(connection_id, drive_id)
        if status == "fallback":
            summary["walk_trigger"] = f"changelog_{summary['changelog'].get('reason')}"
            jobs.enqueue_walk(connection_id, drive_id, trigger=summary["walk_trigger"])
        elif gap_opened and status == "ok":
            _close_gap(connection_id, drive_id)
    return summary


def _close_gap(connection_id: str, drive_id: str) -> None:
    from src.repositories import sharepoint_drive_sync_repo

    sharepoint_drive_sync_repo().close_acl_gap(connection_id, drive_id)


def _changelog_inline(connection_id: str, drive_id: str, cursor: str | None) -> dict:
    from connectors.sharepoint.access.acl_refresh import run_changelog

    try:
        return asyncio.run(run_changelog(connection_id, drive_id, cursor=cursor))
    except Exception as exc:
        logger.exception("sharepoint change-log read of drive %s failed; falling back", drive_id)
        return {"status": "fallback", "reason": f"error_{type(exc).__name__}"}


def _path_phase_inline(connection_id: str, drive_id: str) -> dict:
    from connectors.sharepoint.access.acl_refresh import INLINE_PATH_READS, PATH_PRIORITY, run_acl_refresh

    try:
        stats = asyncio.run(
            run_acl_refresh(connection_id, drive_id, all_sets=True, phase="path", inline_limit=INLINE_PATH_READS)
        )
    except Exception:
        logger.exception("sharepoint inline permission refresh of drive %s failed; queued as a job", drive_id)
        stats = {"inline": False}
    if stats.get("inline"):
        jobs.enqueue_acl_refresh(connection_id, drive_id, all_sets=True, phase="rest")
    else:
        jobs.enqueue_acl_refresh(connection_id, drive_id, all_sets=True, priority=PATH_PRIORITY)
    return stats


@while_connection_exists
def run_sp_content_delta(payload: dict) -> dict | Deferred:
    from connectors.sharepoint.content_delta import run_content_delta

    connection_id = str(payload["connection_id"])
    drive_id = str(payload["drive_id"])
    result = run_content_delta(
        connection_id,
        drive_id,
        retry_failed=bool(payload.get("retry_failed")),
        on_activation=lambda: enqueue_catchup_extraction(connection_id),
    )
    if result.get("status") == "deferred":
        return Deferred(run_after=datetime.now(UTC) + timedelta(seconds=int(result["run_after_s"])))
    if int(result.get("unverified_bindings") or 0) > 0:
        jobs.enqueue_acl_delta(connection_id, drive_id)
    return result


@while_connection_exists
def run_sp_acl_refresh(payload: dict) -> dict:
    from connectors.sharepoint.access.acl_refresh import run_acl_refresh

    try:
        return asyncio.run(
            run_acl_refresh(
                str(payload["connection_id"]),
                str(payload["drive_id"]),
                all_sets=bool(payload.get("all")),
                phase=str(payload.get("phase") or "both"),
                stage=payload.get("stage"),
                after=payload.get("after"),
                priority=int(payload.get("priority") or 0),
            )
        )
    finally:
        publish_invalidation()


@while_connection_exists
def run_sp_reconcile(payload: dict) -> dict:
    from connectors.sharepoint.access.reconcile import run_reconcile

    try:
        return asyncio.run(run_reconcile(str(payload["connection_id"]), str(payload["drive_id"])))
    finally:
        publish_invalidation()


def run_sp_freshness_dispatch(payload: dict) -> dict:
    from connectors.sharepoint.access.reconcile import run_dispatch

    return run_dispatch()
