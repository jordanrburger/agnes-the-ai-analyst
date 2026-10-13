from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from connectors.sharepoint.access.ancestry import MAX_DEPTH, ParentSource, nearest_acl_root
from connectors.sharepoint.access.http import AccessHttp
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
from src.sharepoint_access.store_types import AclPageEffects, AclSetRead, FileMove, FolderParent, LeaseLost, Stream

logger = logging.getLogger(__name__)

MAX_ANCESTOR_LOOKUPS = 2000
ANCESTOR_RETRY_AFTER = timedelta(minutes=5)


@dataclass(frozen=True)
class _AncestorScan:
    folders: frozenset[str]
    parents: dict[str, str | None]
    items: frozenset[str]
    drive_root: str | None
    lookups: int
    incomplete: bool
    bindings_version: int | None


async def _bound_ancestors(http: AccessHttp, repo: Any, connection_id: str, drive_id: str) -> _AncestorScan:
    bindings_version = repo.binding_version(connection_id, drive_id)
    items = repo.bound_item_parents(connection_id, drive_id)
    known = {**repo.folder_parents(connection_id, drive_id), **{i: p for i, p in items.items() if p}}
    resolver = ParentSource(http, drive_id, known, max_lookups=MAX_ANCESTOR_LOOKUPS, max_depth=MAX_DEPTH)
    folders: set[str] = set()
    for item_id in sorted(items):
        folders.update(await resolver.ancestors(item_id))
    return _AncestorScan(
        folders=frozenset(folders),
        parents=resolver.folder_links(()),
        items=frozenset(items),
        drive_root=resolver.drive_root(),
        lookups=resolver.lookups,
        incomplete=resolver.incomplete,
        bindings_version=bindings_version,
    )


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
    stats: dict[str, Any] = {
        "due": len(due),
        "changed": 0,
        "failed": 0,
        "skipped_changed_meanwhile": 0,
        "inherited": 0,
        "ancestor_folders": 0,
        "parent_lookups": 0,
        "permission_reads": 0,
        "new_roots": 0,
        "ancestor_retry": False,
    }
    if not due:
        return stats
    root = next((str(s["root_item_id"]) for s in due if s["parent_acl_set_id"] is None), "")
    known_roots = set(repo.acl_roots(connection_id, drive_id))
    settings = resolve_sharepoint_settings(load_connection(connection_id))
    scan: _AncestorScan | None = None
    extra: list[str] = []
    async with access_http(settings) as http:
        site = await drive_site(http, drive_id)
        if all_sets:
            scan = await _bound_ancestors(http, repo, connection_id, drive_id)
            extra = sorted(scan.folders - known_roots)
            root = root or scan.drive_root or ""
            stats["ancestor_folders"] = len(scan.folders)
            stats["parent_lookups"] = scan.lookups
        reads, batch_stats, site_group_entries = await read_acl_sets(
            http, drive_id, [str(s["root_item_id"]) for s in due] + extra, root, settings.tenant_id, site.site_id
        )
    stats["permission_reads"] = batch_stats.sub_requests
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
    if scan is not None:
        new_reads = {r: reads[r] for r in extra if r in reads and not reads[r].failed}
        stats["new_roots"] = _add_new_roots(connection_id, drive_id, scan, new_reads)
        if scan.incomplete or any(reads[r].failed for r in extra if r in reads):
            stats["ancestor_retry"] = schedule_ancestor_retry(connection_id, drive_id)
    log_exclusions(connection_id, site.site_id, drive_id, tuple(changed))
    if site_group_entries:
        log_hidden_membership_entries(connection_id, site.site_id, drive_id, site_group_entries)
    return stats


def schedule_ancestor_retry(connection_id: str, drive_id: str) -> bool:
    from connectors.sharepoint.access.jobs import enqueue_acl_refresh

    retry_at = datetime.now(UTC) + ANCESTOR_RETRY_AFTER
    return enqueue_acl_refresh(connection_id, drive_id, all_sets=True, retry_at=retry_at) is not None


def _add_new_roots(connection_id: str, drive_id: str, scan: _AncestorScan, new_reads: dict[str, AclSetRead]) -> int:
    from src.repositories import sharepoint_acl_repo, sharepoint_drive_sync_repo

    if not new_reads:
        return 0
    before = set(sharepoint_acl_repo().acl_roots(connection_id, drive_id)) - set(new_reads)
    after = before | set(new_reads)
    sets = tuple(
        AclSetRead(
            root,
            nearest_acl_root(root, scan.parents, before, include_self=False),
            read.principals,
            read.exclusions,
        )
        for root, read in sorted(new_reads.items())
    )
    moves = tuple(
        FileMove(item, scan.parents.get(item), nearest_acl_root(item, scan.parents, after))
        for item in sorted(scan.items)
        if nearest_acl_root(item, scan.parents, after) != nearest_acl_root(item, scan.parents, before)
    )
    folders = tuple(FolderParent(item, parent) for item, parent in sorted(scan.parents.items()) if item in scan.folders)
    sync_repo = sharepoint_drive_sync_repo()
    epoch = sync_repo.acquire_stream(connection_id, drive_id, Stream.ACL)
    sync = sync_repo.drive_sync(connection_id, drive_id) or {}
    effects = AclPageEffects(
        sets=sets,
        folder_upserts=folders,
        file_moves=moves,
        subtree_rebinds=tuple(sorted(new_reads)),
        bindings_read_version=scan.bindings_version,
    )
    try:
        report = sharepoint_acl_repo().commit_acl_page(connection_id, drive_id, epoch, effects, sync.get("acl_cursor"))
    except LeaseLost:
        logger.info("sharepoint acl refresh of drive %s lost the lease before adding new roots", drive_id)
        schedule_ancestor_retry(connection_id, drive_id)
        return 0
    finally:
        sync_repo.request_delta(connection_id, drive_id)
    if report.bound < len(moves):
        schedule_ancestor_retry(connection_id, drive_id)
    return len(sets)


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
