from __future__ import annotations

import logging
import random
from datetime import UTC, datetime, timedelta
from typing import Any

from connectors.sharepoint.access.walk import (
    access_http,
    drive_site,
    load_connection,
    log_exclusions,
    log_hidden_membership_entries,
    read_acl_sets,
)
from connectors.sharepoint.settings import resolve_sharepoint_settings
from src.sharepoint_access.settings import REFRESH_JITTER_FRACTION, access_settings
from src.sharepoint_access.store_types import AclPageEffects, LeaseLost, Stream

logger = logging.getLogger(__name__)


def due_cutoff(now: datetime, refresh_interval_hours: int, jitter: float) -> datetime:
    return now - timedelta(hours=refresh_interval_hours * (1 - jitter * REFRESH_JITTER_FRACTION))


async def run_acl_refresh(connection_id: str, drive_id: str, *, all_sets: bool = False) -> dict[str, Any]:
    from src.repositories import sharepoint_acl_repo, sharepoint_drive_sync_repo

    sync = sharepoint_drive_sync_repo().drive_sync(connection_id, drive_id)
    if sync is None or sync["delta_synced_at"] is None:
        return {"skipped": "drive_not_managed"}
    repo = sharepoint_acl_repo()
    cutoff = None
    if not all_sets:
        cutoff = due_cutoff(datetime.now(UTC), access_settings().refresh_interval_hours, random.random())
    due = repo.sets_due_refresh(connection_id, drive_id, cutoff)
    stats: dict[str, Any] = {"due": len(due), "changed": 0, "failed": 0, "skipped_changed_meanwhile": 0, "inherited": 0}
    if not due:
        return stats
    root = next((str(s["root_item_id"]) for s in due if s["parent_acl_set_id"] is None), "")
    settings = resolve_sharepoint_settings(load_connection(connection_id))
    async with access_http(settings) as http:
        site = await drive_site(http, drive_id)
        reads, _, site_group_entries = await read_acl_sets(
            http, drive_id, [str(s["root_item_id"]) for s in due], root, settings.tenant_id, site.site_id
        )
    changed = []
    inherited: dict[str, int] = {}
    for target in due:
        read = reads.get(str(target["root_item_id"]))
        if read is None:
            if target["parent_acl_set_id"] is not None:
                inherited[str(target["root_item_id"])] = int(target["version"])
            continue
        applied, change = repo.refresh_set(int(target["id"]), int(target["version"]), read)
        if not applied:
            stats["skipped_changed_meanwhile"] += 1
        elif read.failed:
            stats["failed"] += 1
        elif change is not None:
            changed.append(change)
    stats["changed"] = len(changed)
    stats["inherited"] = _remove_inherited_roots(connection_id, drive_id, inherited)
    log_exclusions(connection_id, site.site_id, drive_id, tuple(changed))
    if site_group_entries:
        log_hidden_membership_entries(connection_id, site.site_id, drive_id, site_group_entries)
    return stats


def _remove_inherited_roots(connection_id: str, drive_id: str, read_versions: dict[str, int]) -> int:
    from src.repositories import sharepoint_acl_repo, sharepoint_drive_sync_repo

    if not read_versions:
        return 0
    sync_repo = sharepoint_drive_sync_repo()
    epoch = sync_repo.acquire_stream(connection_id, drive_id, Stream.ACL)
    current = {
        str(s["root_item_id"]): int(s["version"])
        for s in sharepoint_acl_repo().sets_due_refresh(connection_id, drive_id, None)
    }
    roots = [root for root, version in read_versions.items() if current.get(root) == version]
    sync = sync_repo.drive_sync(connection_id, drive_id) or {}
    if not roots:
        sync_repo.request_delta(connection_id, drive_id)
        return 0
    try:
        sharepoint_acl_repo().commit_acl_page(
            connection_id, drive_id, epoch, AclPageEffects(removed_roots=tuple(roots)), sync.get("acl_cursor")
        )
    except LeaseLost:
        logger.info("sharepoint acl refresh of drive %s lost the lease before removing inherited roots", drive_id)
        return 0
    finally:
        sync_repo.request_delta(connection_id, drive_id)
    return len(roots)
