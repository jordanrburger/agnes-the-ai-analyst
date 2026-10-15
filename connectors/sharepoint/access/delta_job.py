from __future__ import annotations

import logging
import time
from typing import Any

from connectors.sharepoint.access.acl_delta import effects_from, page_state, plan_acl_page
from connectors.sharepoint.access.ancestry import ParentSource
from connectors.sharepoint.access.drive_sync import next_round, renews_synced_at
from connectors.sharepoint.access.enumerate import ACL_PREFER, latest_cursor
from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.access.walk import (
    access_http,
    drive_site,
    load_connection,
    log_exclusions,
    log_hidden_membership_entries,
    read_acl_sets,
)
from connectors.sharepoint.graph_client import SharePointGraphError
from connectors.sharepoint.settings import resolve_sharepoint_settings
from src.sharepoint_access.store_types import LeaseLost, Stream

logger = logging.getLogger(__name__)

GONE_FOLLOW_UPS = ["acl_refresh_all", "membership_refresh", "walk"]
DELTA_BUDGET_S = 30.0


class _BudgetSpent(Exception):
    pass


async def run_sp_delta(connection_id: str, drive_id: str) -> dict[str, Any]:
    from src.repositories import sharepoint_acl_repo, sharepoint_drive_sync_repo

    sync_repo = sharepoint_drive_sync_repo()
    sync = sync_repo.drive_sync(connection_id, drive_id)
    if sync is None or sync["delta_synced_at"] is None:
        return {"skipped": "drive_not_managed"}
    settings = resolve_sharepoint_settings(load_connection(connection_id))
    stats: dict[str, Any] = {"rounds": 0, "pages": 0, "rows": 0, "changed_sets": 0, "verified": 0, "unverified": 0}
    deadline = time.monotonic() + DELTA_BUDGET_S
    async with access_http(settings) as http:
        site = await drive_site(http, drive_id)
        epoch = sync_repo.acquire_stream(connection_id, drive_id, Stream.ACL)
        try:
            while True:
                sync = sync_repo.drive_sync(connection_id, drive_id) or {}
                target = next_round(int(sync["requested_gen"]), int(sync["completed_gen"]))
                if target is None:
                    return stats
                stats["rounds"] += 1
                try:
                    unverified_left = await _read_feed(
                        http,
                        sharepoint_acl_repo(),
                        sync,
                        connection_id,
                        drive_id,
                        epoch,
                        site.site_id,
                        settings,
                        stats,
                        deadline,
                    )
                except _BudgetSpent:
                    return {**stats, "continue": True}
                except SharePointGraphError as exc:
                    if exc.status_code != 410:
                        raise
                    cursor = await latest_cursor(http, drive_id, acl=True)
                    sync_repo.on_gone(connection_id, drive_id, Stream.ACL, epoch, cursor)
                    sync_repo.commit_stream_round(connection_id, drive_id, Stream.ACL, epoch, target)
                    return {
                        **stats,
                        "gone": True,
                        "gone_cursor": sync.get("acl_cursor"),
                        "gap_opened": sync.get("acl_gap_since") is None,
                        "follow_ups": list(GONE_FOLLOW_UPS),
                    }
                sync_repo.commit_stream_round(
                    connection_id,
                    drive_id,
                    Stream.ACL,
                    epoch,
                    target,
                    renew_synced=renews_synced_at(True, sync["acl_gap_since"] is not None, unverified_left),
                )
        except LeaseLost:
            logger.info("sharepoint delta of drive %s lost its lease", drive_id)
            return {**stats, "lease_lost": True}


async def _read_feed(
    http: AccessHttp,
    repo: Any,
    sync: dict[str, Any],
    connection_id: str,
    drive_id: str,
    epoch: int,
    site_id: str,
    settings: Any,
    stats: dict[str, Any],
    deadline: float,
) -> int:
    folders = repo.folder_parents(connection_id, drive_id)
    url = sync["acl_cursor"]
    if not url:
        raise SharePointGraphError("the drive has no ACL cursor", status_code=410)
    while url:
        page = await http.get_json(url, headers={"Prefer": ACL_PREFER})
        rows = list(page.get("value") or [])
        stats["pages"] += 1
        stats["rows"] += len(rows)
        next_link = page.get("@odata.nextLink")
        cursor = str(next_link or page.get("@odata.deltaLink") or "") or None
        known_roots = repo.acl_roots(connection_id, drive_id)
        plan = plan_acl_page(rows, known_roots, folders)
        reads: dict[str, Any] = {}
        site_group_entries: list[tuple[str, str, str]] = []
        if plan.permission_reads:
            reads, _, site_group_entries = await read_acl_sets(
                http, drive_id, list(plan.permission_reads), plan.drive_root or "", settings.tenant_id, site_id
            )
        state = page_state(plan, reads, known_roots, folders)
        parents = {**state.folders, **{f.item_id: f.parent_item_id for f in plan.files}}
        resolver = ParentSource(http, drive_id, parents)
        file_roots = {f.item_id: await resolver.nearest_acl_root(f.item_id, state.roots) for f in plan.files}
        effects = effects_from(plan, reads, state, file_roots)
        report = repo.commit_acl_page(connection_id, drive_id, epoch, effects, cursor)
        folders = state.folders
        stats["changed_sets"] += len(report.changed)
        log_exclusions(connection_id, site_id, drive_id, report.changed)
        if site_group_entries:
            log_hidden_membership_entries(connection_id, site_id, drive_id, site_group_entries)
        url = str(next_link) if next_link else None
        if url and time.monotonic() > deadline:
            raise _BudgetSpent
    return await _verify_unverified(http, repo, connection_id, drive_id, epoch, folders, stats)


async def _verify_unverified(
    http: AccessHttp,
    repo: Any,
    connection_id: str,
    drive_id: str,
    epoch: int,
    folders: dict[str, str | None],
    stats: dict[str, Any],
) -> int:
    read_version = repo.binding_version(connection_id, drive_id)
    items = repo.unverified_items(connection_id, drive_id)
    if not items:
        return 0
    roots = set(repo.acl_roots(connection_id, drive_id))
    parents = {**folders, **{item: parent for item, parent in items if parent is not None}}
    resolver = ParentSource(http, drive_id, parents)
    resolved: dict[str, str] = {}
    for item_id, _ in items:
        root = await resolver.nearest_acl_root(item_id, roots)
        if root is not None:
            resolved[item_id] = root
    verified = repo.verify_unverified(connection_id, drive_id, epoch, resolved, read_version=read_version)
    remaining = len(repo.unverified_items(connection_id, drive_id))
    stats["verified"] += verified
    stats["unverified"] = remaining
    return remaining
