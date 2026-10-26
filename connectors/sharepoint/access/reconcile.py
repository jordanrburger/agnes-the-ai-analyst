from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from connectors.sharepoint.access import jobs
from connectors.sharepoint.access.gates import content_managed
from connectors.sharepoint.access.walk import access_http, load_connection
from connectors.sharepoint.drive_paths import connection_collection_ids
from connectors.sharepoint.graph_batch import batch_get
from connectors.sharepoint.settings import resolve_sharepoint_settings
from src.sharepoint_access import membership_tracking, read_model
from src.sharepoint_access.connection_removal import prune_removed_connections
from src.sharepoint_access.settings import FAILED_RETRY_BACKOFF, AccessSettings, access_settings
from src.sharepoint_access.store_types import UnverifiedBinding

logger = logging.getLogger(__name__)

ACL_BACKSTOP = timedelta(minutes=5)
DAILY_WALK = timedelta(hours=24)
ORPHAN_PROBE_UNITS = 1
MAX_ORPHAN_PROBES = 200


@dataclass(frozen=True)
class EnqueueIntent:
    kind: str
    connection_id: str
    drive_id: str | None = None
    request_delta: bool = False
    trigger: str | None = None


def plan_dispatch(rows: list[dict[str, Any]], now: datetime, settings: AccessSettings) -> list[EnqueueIntent]:
    from app.worker.kinds_sharepoint_access import MEMBERSHIP_KIND, WALK_KIND

    reconcile_every = timedelta(hours=settings.reconcile_interval_hours)
    intents: list[EnqueueIntent] = []
    connections: list[str] = []
    for row in rows:
        cid, did = str(row["connection_id"]), str(row["drive_id"])
        if cid not in connections:
            connections.append(cid)
        generation_behind = int(row["requested_gen"]) > int(row["completed_gen"])
        backstop = row["acl_read_at"] is None or now - row["acl_read_at"] > ACL_BACKSTOP
        poll = backstop and not generation_behind
        if generation_behind or backstop:
            intents.append(EnqueueIntent(jobs.ACL_DELTA_KIND, cid, did, request_delta=poll))
        content_due = (
            poll or row["content_read_at"] is None or int(row["requested_gen"]) > int(row["content_completed_gen"])
        )
        if row["content_managed"] and content_due:
            intents.append(EnqueueIntent(jobs.CONTENT_DELTA_KIND, cid, did))
        if not row.get("walk_running"):
            if row["acl_gap_since"] is not None:
                intents.append(EnqueueIntent(WALK_KIND, cid, did, trigger="gap"))
            elif row.get("walk_finished_at") is None or now - row["walk_finished_at"] > DAILY_WALK:
                intents.append(EnqueueIntent(WALK_KIND, cid, did, trigger="daily"))
        if row.get("sets_due"):
            intents.append(EnqueueIntent(jobs.ACL_REFRESH_KIND, cid, did))
        if row["reconciled_at"] is None or now - row["reconciled_at"] >= reconcile_every:
            intents.append(EnqueueIntent(jobs.RECONCILE_KIND, cid, did))
    intents.extend(EnqueueIntent(MEMBERSHIP_KIND, cid) for cid in connections)
    return intents


def _apply(intent: EnqueueIntent) -> None:
    from app.worker.kinds_sharepoint_access import MEMBERSHIP_KIND, WALK_KIND, enqueue_membership_refresh
    from src.repositories import sharepoint_drive_sync_repo

    cid, did = intent.connection_id, str(intent.drive_id)
    if intent.request_delta:
        sharepoint_drive_sync_repo().request_delta(cid, did)
    if intent.kind == jobs.ACL_DELTA_KIND:
        jobs.enqueue_acl_delta(cid, did)
    elif intent.kind == jobs.CONTENT_DELTA_KIND:
        jobs.enqueue_content_delta(cid, did)
    elif intent.kind == WALK_KIND:
        jobs.enqueue_walk(cid, did, trigger=intent.trigger)
    elif intent.kind == jobs.ACL_REFRESH_KIND:
        jobs.enqueue_acl_refresh(cid, did)
    elif intent.kind == jobs.RECONCILE_KIND:
        jobs.enqueue_reconcile(cid, did)
    elif intent.kind == MEMBERSHIP_KIND:
        enqueue_membership_refresh(cid)


def _walk_live(row: dict[str, Any]) -> bool:
    from app.worker.kinds_sharepoint_access import walk_idempotency_key
    from src.repositories import jobs_repo

    key = walk_idempotency_key(str(row["connection_id"]), str(row["drive_id"]))
    return any(
        j["idempotency_key"] == key for j in jobs_repo().list_by_idempotency_prefix(key, statuses=["queued", "running"])
    )


def run_dispatch() -> dict[str, Any]:
    from app.worker.kinds_sharepoint_access import sync_webhook_plumbing
    from connectors.sharepoint.access.acl_refresh import due_cutoff
    from src.repositories import sharepoint_drive_sync_repo

    removed = prune_removed_connections()
    repo = sharepoint_drive_sync_repo()
    now = datetime.now(UTC)
    settings = access_settings()
    rows = repo.dispatch_rows(
        sets_due_before=due_cutoff(now, settings.refresh_interval_hours, 0.0),
        retry_failed_before=now - FAILED_RETRY_BACKOFF,
    )
    document_mode = read_model.current() == "document"
    if not document_mode:
        for row in rows:
            if row.get("content_read_at") is not None:
                repo.reset_content_stream(str(row["connection_id"]), str(row["drive_id"]))
    rows = [{**row, "content_managed": document_mode, "walk_running": _walk_live(row)} for row in rows]
    intents = plan_dispatch(rows, now, settings)
    failed = 0
    for intent in intents:
        try:
            _apply(intent)
        except Exception:
            failed += 1
            logger.exception(
                "sharepoint freshness dispatch: %s for connection %s drive %s failed",
                intent.kind,
                intent.connection_id,
                intent.drive_id,
            )
    connection_ids = sorted({str(row["connection_id"]) for row in rows})
    sync_webhook_plumbing(connection_ids, document_mode=document_mode)
    directory_reads = membership_tracking.tick(connection_ids, now) if document_mode else {}
    stood_down = {} if document_mode else membership_tracking.stand_down()
    walk_triggers = [i.trigger for i in intents if i.trigger]
    return {
        "drives": len(rows),
        "intents": len(intents),
        "failed": failed,
        "walk_triggers": walk_triggers,
        "removed_connections": removed,
        "directory_reads": directory_reads,
        "directory_subscriptions_removed": stood_down,
    }


async def _bind_orphans(connection_id: str, drive_id: str) -> int:
    from src.repositories import sharepoint_acl_repo

    repo = sharepoint_acl_repo()
    connection = load_connection(connection_id)
    orphans = repo.orphan_files(connection_collection_ids(connection.get("config") or {}))[:MAX_ORPHAN_PROBES]
    if not orphans:
        return 0
    drive = quote(drive_id, safe="!")
    paths = {
        item_id: f"/drives/{drive}/items/{quote(item_id, safe='!')}?$select=id,parentReference"
        for _, item_id in orphans
    }
    settings = resolve_sharepoint_settings(connection)
    async with access_http(settings) as http:
        results = await batch_get(http, list(paths.values()), units_per_request=ORPHAN_PROBE_UNITS)
    found: list[UnverifiedBinding] = []
    for file_id, item_id in orphans:
        sub = results.get(paths[item_id])
        if sub is None or sub.status != 200:
            continue
        parent = (sub.body.get("parentReference") or {}).get("id")
        found.append(UnverifiedBinding(file_id, item_id, str(parent) if parent else None))
    return repo.upsert_unverified_bindings(connection_id, drive_id, found)


async def run_reconcile(connection_id: str, drive_id: str) -> dict[str, Any]:
    from src.repositories import sharepoint_drive_sync_repo

    repo = sharepoint_drive_sync_repo()
    sync = repo.drive_sync(connection_id, drive_id)
    if sync is None or sync["delta_synced_at"] is None:
        return {"skipped": "drive_not_managed"}
    repo.request_delta(connection_id, drive_id)
    if content_managed(connection_id, drive_id):
        jobs.enqueue_content_delta(connection_id, drive_id, retry_failed=True)
    bound = await _bind_orphans(connection_id, drive_id)
    if bound:
        jobs.enqueue_acl_delta(connection_id, drive_id)
    repo.mark_reconciled(connection_id, drive_id)
    return {"bound_orphans": bound}
