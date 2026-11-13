from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from connectors.sharepoint.access.ancestry import MAX_DEPTH, ParentSource, nearest_acl_root
from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.access.walk import (
    PERMISSIONS_UNITS,
    access_http,
    drive_site,
    load_connection,
    log_exclusions,
    log_hidden_membership_entries,
    read_acl_sets,
)
from connectors.sharepoint.graph_client import SharePointGraphError
from connectors.sharepoint.settings import resolve_sharepoint_settings
from src.job_priority import PERSON_STARTED
from src.sharepoint_access.settings import REFRESH_JITTER_FRACTION, access_settings
from src.sharepoint_access.store_types import (
    AclPageEffects,
    AclSetRead,
    ChangedSet,
    FileMove,
    FolderParent,
    LeaseLost,
    Stream,
)

logger = logging.getLogger(__name__)

MAX_ANCESTOR_LOOKUPS = 2000
INLINE_ANCESTOR_LOOKUPS = 50
INLINE_PATH_READS = 120
PATH_PRIORITY = PERSON_STARTED
RUN_BUDGET_S = 50.0


def _rate() -> int:
    return access_settings().rate_limit_ru_per_minute


def _last_walk_listing_seconds(repo: Any, connection_id: str, drive_id: str) -> float | None:
    for drive in repo.drive_status(connection_id):
        if drive["drive_id"] == drive_id:
            seconds = (drive.get("walk_stats") or {}).get("enumeration_seconds")
            return float(seconds) if seconds else None
    return None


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


async def _bound_ancestors(
    http: AccessHttp, repo: Any, connection_id: str, drive_id: str, max_lookups: int = MAX_ANCESTOR_LOOKUPS
) -> _AncestorScan:
    bindings_version = repo.binding_version(connection_id, drive_id)
    items = repo.bound_item_parents(connection_id, drive_id)
    known = {**repo.folder_parents(connection_id, drive_id), **{i: p for i, p in items.items() if p}}
    resolver = ParentSource(http, drive_id, known, max_lookups=max_lookups, max_depth=MAX_DEPTH)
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


async def run_acl_refresh(
    connection_id: str,
    drive_id: str,
    *,
    all_sets: bool = False,
    phase: str = "both",
    inline_limit: int | None = None,
    stage: str | None = None,
    after: str | None = None,
    priority: int = 0,
) -> dict[str, Any]:
    try:
        return await _run_acl_refresh(
            connection_id,
            drive_id,
            all_sets=all_sets,
            phase=phase,
            inline_limit=inline_limit,
            stage=stage,
            after=after,
            priority=priority,
        )
    except (SharePointGraphError, httpx.HTTPError, OSError) as exc:
        _record_failure(connection_id, drive_id, all_sets, exc)
        raise


def _record_failure(connection_id: str, drive_id: str, all_sets: bool, exc: BaseException) -> None:
    from src.repositories import sharepoint_acl_repo

    repo = sharepoint_acl_repo()
    cutoff = None
    if not all_sets:
        cutoff = due_cutoff(datetime.now(UTC), access_settings().refresh_interval_hours, 0.5)
    ids = [int(t["id"]) for t in repo.sets_due_refresh(connection_id, drive_id, cutoff)]
    repo.record_failed_attempts(ids, f"{type(exc).__name__}: {exc}")


async def _run_acl_refresh(
    connection_id: str,
    drive_id: str,
    *,
    all_sets: bool = False,
    phase: str = "both",
    inline_limit: int | None = None,
    stage: str | None = None,
    after: str | None = None,
    priority: int = 0,
) -> dict[str, Any]:
    from src.repositories import sharepoint_acl_repo, sharepoint_drive_sync_repo

    sync = sharepoint_drive_sync_repo().drive_sync(connection_id, drive_id)
    if sync is None or sync["delta_synced_at"] is None:
        return {"skipped": "drive_not_managed"}
    if phase == "changelog":
        result = await run_changelog(connection_id, drive_id, token=after)
        if result["status"] == "fallback":
            enqueue_path_job(connection_id, drive_id)
            result["walk_trigger"] = f"changelog_{result.get('reason')}"
            _ensure_walk(connection_id, drive_id, trigger=result["walk_trigger"])
        elif result.get("known_refresh"):
            enqueue_path_job(connection_id, drive_id)
        return result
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
        "path_sets": 0,
        "path_seconds": 0.0,
        "ancestors_left_to_walk": 0,
    }
    if not due:
        return stats
    started = time.monotonic()
    stage = stage or ("path" if all_sets and phase != "rest" else "rest")
    root = next((str(s["root_item_id"]) for s in due if s["parent_acl_set_id"] is None), "")
    known_roots = set(repo.acl_roots(connection_id, drive_id))
    by_root = {str(t["root_item_id"]): t for t in due}
    settings = resolve_sharepoint_settings(load_connection(connection_id))
    changed: list[ChangedSet] = []
    entries: list[tuple[str, str, str]] = []
    async with access_http(settings) as http:
        site = await drive_site(http, drive_id)

        async def read(items: list[str]) -> dict[str, AclSetRead]:
            reads, batch_stats, site_group_entries = await read_acl_sets(
                http, drive_id, items, root, settings.tenant_id, site.site_id
            )
            stats["permission_reads"] += batch_stats.sub_requests
            entries.extend(site_group_entries)
            return reads

        scan: _AncestorScan | None = None
        path_items: list[str] = []
        rest_items = sorted(by_root)
        if all_sets:
            lookups = INLINE_ANCESTOR_LOOKUPS if inline_limit is not None else MAX_ANCESTOR_LOOKUPS
            scan = await _bound_ancestors(http, repo, connection_id, drive_id, lookups)
            root = root or scan.drive_root or ""
            path = scan.folders | (scan.items & known_roots)
            path_known = [r for r in by_root if r in path]
            extra = sorted(scan.folders - known_roots)
            stats["ancestor_folders"] = len(scan.folders)
            stats["parent_lookups"] = scan.lookups
            stats["path_sets"] = len(path_known) + len(extra)
            if inline_limit is not None:
                stats["inline"] = not scan.incomplete and stats["path_sets"] <= inline_limit
                if not stats["inline"]:
                    return stats
            walk_seconds = _last_walk_listing_seconds(repo, connection_id, drive_id)
            if walk_seconds and len(extra) * PERMISSIONS_UNITS * 60 / _rate() > walk_seconds:
                stats["ancestors_left_to_walk"] = len(extra)
                extra = []
                _ensure_walk(connection_id, drive_id)
            path_items = sorted(path_known + extra)
            rest_items = [] if phase == "path" else sorted(r for r in by_root if r not in path)
        stages = [("path", path_items), ("rest", rest_items)]
        unread_ancestor = scan is not None and scan.incomplete
        size = _chunk_size()
        progressed = False
        for name, items in stages[0 if stage == "path" else 1 :]:
            pending = [r for r in items if after is None or r > after] if name == stage else items
            last: str | None = after if name == stage else None
            for start in range(0, len(pending), size):
                if inline_limit is None and progressed and time.monotonic() - started > RUN_BUDGET_S:
                    if unread_ancestor:
                        stats["ancestor_retry"] = schedule_ancestor_retry(connection_id, drive_id)
                    stats["continued"] = _continue(connection_id, drive_id, all_sets, phase, name, last, priority)
                    _finish(connection_id, drive_id, site.site_id, changed, entries, stats)
                    return stats
                chunk = pending[start : start + size]
                reads = await read(chunk)
                changed += _apply_reads(
                    connection_id, drive_id, [by_root[r] for r in chunk if r in by_root], reads, stats
                )
                if scan is not None:
                    ancestors = [r for r in chunk if r not in by_root and r in reads]
                    new_reads = {r: reads[r] for r in ancestors if not reads[r].failed}
                    stats["new_roots"] += _add_new_roots(connection_id, drive_id, scan, new_reads)
                    unread_ancestor = unread_ancestor or any(reads[r].failed for r in ancestors)
                last = chunk[-1]
                progressed = True
            if name == "path":
                stats["path_seconds"] = round(time.monotonic() - started, 1)
        if unread_ancestor:
            stats["ancestor_retry"] = schedule_ancestor_retry(connection_id, drive_id)
    _finish(connection_id, drive_id, site.site_id, changed, entries, stats)
    return stats


async def run_changelog(
    connection_id: str, drive_id: str, *, cursor: str | None = None, token: str | None = None
) -> dict[str, Any]:
    from connectors.sharepoint.access.changelog import (
        MappingFailed,
        drive_items,
        drive_list,
        read_changes,
        start_token,
    )
    from src.repositories import sharepoint_acl_repo

    repo = sharepoint_acl_repo()
    started = time.monotonic()
    stats: dict[str, Any] = {
        "status": "fallback",
        "reason": None,
        "rows": 0,
        "items": 0,
        "changed": 0,
        "failed": 0,
        "skipped_changed_meanwhile": 0,
        "inherited": 0,
        "new_roots": 0,
        "moved": 0,
        "permission_reads": 0,
    }
    settings = resolve_sharepoint_settings(load_connection(connection_id))
    entries: list[tuple[str, str, str]] = []
    async with access_http(settings) as http:
        site = await drive_site(http, drive_id)
        ids = site.site_id.split(",")
        token = token or (start_token(cursor, ids[1]) if len(ids) == 3 else None)
        if token is None:
            stats["reason"] = "no_token"
            return stats
        list_id = await drive_list(http, drive_id)
        changes = await read_changes(http, site.site_url, token, list_id, ids[2], started + RUN_BUDGET_S)
        stats["rows"] = changes.rows
        stats["known_refresh"] = changes.known_refresh
        if changes.status == "fallback":
            stats["reason"] = changes.reason
            return stats
        try:
            mapped = await drive_items(http, drive_id, changes.assigned | changes.renamed)
        except MappingFailed:
            stats["reason"] = "mapping_failed"
            return stats
        assigned = {str(mapped[i]["id"]) for i in changes.assigned if i in mapped}
        renamed = {
            str(mapped[i]["id"]): ((mapped[i].get("parentReference") or {}).get("id") or None)
            for i in changes.renamed
            if i in mapped
        }
        stats["items"] = len(assigned) + len(renamed)
        scan = await _bound_ancestors(http, repo, connection_id, drive_id, INLINE_ANCESTOR_LOOKUPS)
        scan.parents.update(renamed)
        reads: dict[str, AclSetRead] = {}
        if assigned:
            reads, batch_stats, entries = await read_acl_sets(
                http, drive_id, sorted(assigned), scan.drive_root or "", settings.tenant_id, site.site_id
            )
            stats["permission_reads"] = batch_stats.sub_requests
    if any(read.failed for read in reads.values()):
        stats["reason"] = "read_failed"
        return stats
    known = set(repo.acl_roots(connection_id, drive_id))
    targets = [t for t in repo.sets_due_refresh(connection_id, drive_id, None) if str(t["root_item_id"]) in assigned]
    changed = _apply_reads(connection_id, drive_id, targets, reads, stats)
    candidates = [r for r in sorted(assigned - known) if r in reads]
    stats["new_roots"] = _add_new_roots(connection_id, drive_id, scan, {r: reads[r] for r in candidates})
    stats["moved"] = _apply_renames(connection_id, drive_id, scan, renamed)
    stats["status"] = changes.status
    if changes.status == "continue":
        _continue_changelog(connection_id, drive_id, changes.next_token)
    _finish(connection_id, drive_id, site.site_id, changed, entries, stats)
    return stats


def _continue_changelog(connection_id: str, drive_id: str, token: str | None) -> None:
    from connectors.sharepoint.access.jobs import enqueue_changelog_continuation

    if enqueue_changelog_continuation(connection_id, drive_id, token=token, priority=PATH_PRIORITY) is None:
        raise RuntimeError(f"sharepoint change-log read of drive {drive_id} could not queue its continuation")


def _apply_renames(connection_id: str, drive_id: str, scan: _AncestorScan, renamed: dict[str, str | None]) -> int:
    from src.repositories import sharepoint_acl_repo, sharepoint_drive_sync_repo

    if not renamed:
        return 0
    roots = set(sharepoint_acl_repo().acl_roots(connection_id, drive_id))
    moves = tuple(
        FileMove(item, parent, nearest_acl_root(item, scan.parents, roots))
        for item, parent in sorted(renamed.items())
        if item in scan.items
    )
    folders = tuple(FolderParent(item, parent) for item, parent in sorted(renamed.items()) if item not in scan.items)
    sync_repo = sharepoint_drive_sync_repo()
    epoch = sync_repo.acquire_stream(connection_id, drive_id, Stream.ACL)
    sync = sync_repo.drive_sync(connection_id, drive_id) or {}
    effects = AclPageEffects(
        folder_upserts=folders,
        file_moves=moves,
        subtree_rebinds=tuple(f.item_id for f in folders),
        bindings_read_version=scan.bindings_version,
    )
    try:
        report = sharepoint_acl_repo().commit_acl_page(connection_id, drive_id, epoch, effects, sync.get("acl_cursor"))
    except LeaseLost:
        schedule_ancestor_retry(connection_id, drive_id)
        return 0
    finally:
        sync_repo.request_delta(connection_id, drive_id)
    if report.bound < len(moves):
        schedule_ancestor_retry(connection_id, drive_id)
    return len(moves) + len(folders)


def _chunk_size() -> int:
    return max(10, _rate() // PERMISSIONS_UNITS // 4)


def _continue(
    connection_id: str,
    drive_id: str,
    all_sets: bool,
    phase: str,
    stage: str,
    after: str | None,
    priority: int,
) -> dict[str, Any]:
    from connectors.sharepoint.access.jobs import enqueue_refresh_continuation

    job = enqueue_refresh_continuation(
        connection_id, drive_id, all_sets=all_sets, phase=phase, stage=stage, after=after, priority=priority
    )
    if job is None:
        raise RuntimeError(f"sharepoint permission refresh of drive {drive_id} could not queue its continuation")
    return {"stage": stage, "after": after}


def _ensure_walk(connection_id: str, drive_id: str, *, trigger: str = "ancestors_left_to_walk") -> None:
    from connectors.sharepoint.access.jobs import enqueue_walk

    enqueue_walk(connection_id, drive_id, trigger=trigger)


def _finish(
    connection_id: str,
    drive_id: str,
    site_id: str,
    changed: list[ChangedSet],
    entries: list[tuple[str, str, str]],
    stats: dict[str, Any],
) -> None:
    stats["changed"] = len(changed)
    log_exclusions(connection_id, site_id, drive_id, tuple(changed))
    if entries:
        log_hidden_membership_entries(connection_id, site_id, drive_id, entries)


def _apply_reads(
    connection_id: str,
    drive_id: str,
    targets: list[dict[str, Any]],
    reads: dict[str, AclSetRead],
    stats: dict[str, Any],
) -> list[ChangedSet]:
    from src.repositories import sharepoint_acl_repo

    repo = sharepoint_acl_repo()
    changed: list[ChangedSet] = []
    inherited: dict[str, int] = {}
    for target in targets:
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
    stats["inherited"] += _remove_inherited_roots(connection_id, drive_id, inherited)
    return changed


def enqueue_path_job(connection_id: str, drive_id: str) -> None:
    from connectors.sharepoint.access.jobs import enqueue_acl_refresh

    enqueue_acl_refresh(connection_id, drive_id, all_sets=True, priority=PATH_PRIORITY)


def schedule_ancestor_retry(connection_id: str, drive_id: str) -> bool:
    from connectors.sharepoint.access.jobs import enqueue_acl_refresh

    retry_at = datetime.now(UTC) + ANCESTOR_RETRY_AFTER
    job = enqueue_acl_refresh(connection_id, drive_id, all_sets=True, retry_at=retry_at, priority=PATH_PRIORITY)
    return job is not None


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
