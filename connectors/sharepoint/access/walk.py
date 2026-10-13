from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from connectors.sharepoint.access.ancestry import ancestor_folders
from connectors.sharepoint.access.bind_plan import plan_bindings
from connectors.sharepoint.access.enumerate import enumerate_drive, latest_cursor
from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.access.principals import map_permissions
from connectors.sharepoint.access.rate_limit import ResourceUnitLimiter, ru_cost
from connectors.sharepoint.drive_paths import connection_collection_ids, scope_drives_and_sites
from connectors.sharepoint.graph_batch import BatchStats, batch_get
from connectors.sharepoint.graph_client import GRAPH_BASE
from connectors.sharepoint.settings import SharePointSettings, resolve_sharepoint_settings
from src.sharepoint_access.store_types import AclSetRead, ChangedSet, CommitReport, FolderParent, WalkResult

logger = logging.getLogger(__name__)

PERMISSIONS_UNITS = 5


@dataclass(frozen=True)
class DriveSite:
    site_id: str
    site_url: str


def load_connection(connection_id: str) -> dict[str, Any]:
    from src.repositories import source_connections_repo

    row = source_connections_repo().get(connection_id)
    if row is None:
        raise LookupError(f"connection {connection_id} not found")
    return dict(row)


def access_http(settings: SharePointSettings) -> AccessHttp:
    return AccessHttp(settings, limiter=ResourceUnitLimiter(settings.tenant_id, settings.client_id), cost=ru_cost)


async def drive_site(http: AccessHttp, drive_id: str) -> DriveSite:
    body = await http.get_json(
        f"{GRAPH_BASE}/drives/{quote(drive_id, safe='!')}", params={"$select": "id,sharePointIds"}
    )
    ids = body.get("sharePointIds") or {}
    site_url = str(ids.get("siteUrl") or "")
    host = site_url.split("/")[2] if site_url.count("/") >= 2 else ""
    site_id = ",".join(x for x in (host, ids.get("siteId"), ids.get("webId")) if x)
    if not site_id or not site_url:
        raise LookupError(f"drive {drive_id} has no SharePoint site ids")
    return DriveSite(site_id=site_id, site_url=site_url)


async def drives_for_connection(http: AccessHttp, config: dict[str, Any]) -> tuple[list[str], list[str]]:
    drives, sites = scope_drives_and_sites(config)
    empty_sites: list[str] = []
    for site_id in sites:
        found = [
            str(drive["id"])
            for drive in await http.get_all(
                f"{GRAPH_BASE}/sites/{quote(site_id, safe=',')}/drives?$select=id,driveType"
            )
            if drive.get("driveType") == "documentLibrary" and drive.get("id")
        ]
        if not found:
            empty_sites.append(site_id)
        drives.extend(found)
    return list(dict.fromkeys(drives)), empty_sites


def log_exclusions(connection_id: str, site_id: str, drive_id: str, changed: tuple[ChangedSet, ...]) -> None:
    for change in changed:
        for ex in change.exclusions:
            if ex.reason == "redeemed_link":
                logger.info(
                    "sharepoint redeemed organization link grants nothing in Agnes: connection=%s site=%s "
                    "drive=%s item=%s permission=%s link_scope=%s redeemers=%s",
                    connection_id,
                    site_id,
                    drive_id,
                    change.root_item_id,
                    ex.permission_id,
                    ex.link_scope,
                    ",".join(ex.redeemer_ids),
                )
            else:
                logger.info(
                    "sharepoint permission entry ignored: connection=%s site=%s drive=%s item=%s permission=%s "
                    "entry_kind=%s principal=%s reason=%s",
                    connection_id,
                    site_id,
                    drive_id,
                    change.root_item_id,
                    ex.permission_id,
                    ex.entry_kind,
                    ex.principal,
                    ex.reason,
                )


def log_hidden_membership_entries(
    connection_id: str, site_id: str, drive_id: str, entries: list[tuple[str, str, str]]
) -> None:
    from src.repositories import sharepoint_memberships_repo

    forbidden = sharepoint_memberships_repo().forbidden_site_groups(connection_id, site_id)
    for item_id, permission_id, group_id in entries:
        if group_id in forbidden:
            logger.info(
                "sharepoint permission entry ignored: connection=%s site=%s drive=%s item=%s permission=%s "
                "entry_kind=siteGroup principal=%s reason=hidden_membership (members answer 403)",
                connection_id,
                site_id,
                drive_id,
                item_id,
                permission_id,
                group_id,
            )


async def read_acl_sets(
    http: AccessHttp, drive_id: str, candidates: list[str], root_id: str, tenant_id: str, site_id: str
) -> tuple[dict[str, AclSetRead], BatchStats, list[tuple[str, str, str]]]:
    stats = BatchStats()
    site_group_entries: list[tuple[str, str, str]] = []
    paths = {
        item: f"/drives/{quote(drive_id, safe='!')}/items/{quote(item, safe='!')}/permissions" for item in candidates
    }
    results = await batch_get(http, list(paths.values()), units_per_request=PERMISSIONS_UNITS, stats=stats)
    reads: dict[str, AclSetRead] = {}
    for item, path in paths.items():
        sub = results.get(path)
        if sub is None or sub.status != 200:
            status = sub.status if sub is not None else 0
            reads[item] = AclSetRead(item, None, failed=True, error=f"/permissions answered HTTP {status}")
            continue
        entries = list(sub.body.get("value") or [])
        if not entries:
            reads[item] = AclSetRead(item, None, failed=True, error="/permissions answered no entries")
            continue
        mapped = map_permissions(entries, tenant_id=tenant_id, site_id=site_id)
        if item == root_id or mapped.has_direct_entry:
            reads[item] = AclSetRead(item, None, mapped.principals, mapped.exclusions)
            site_group_entries.extend(
                (item, str(entry.get("id") or ""), str(entry["grantedToV2"]["siteGroup"]["id"]))
                for entry in entries
                if isinstance((entry.get("grantedToV2") or {}).get("siteGroup"), dict)
                and entry["grantedToV2"]["siteGroup"].get("id") is not None
            )
    return reads, stats, site_group_entries


async def run_walk(connection_id: str, drive_id: str) -> dict[str, Any]:
    from src.repositories import sharepoint_acl_repo

    started = time.monotonic()
    connection = load_connection(connection_id)
    config = connection.get("config") or {}
    settings = resolve_sharepoint_settings(connection)
    repo = sharepoint_acl_repo()
    async with access_http(settings) as http:
        site = await drive_site(http, drive_id)
        repo.ensure_drive(connection_id, drive_id, site.site_id, site.site_url)
        epoch = repo.acquire_walk_lease(connection_id, drive_id)
        try:
            report, stats = await _walk(http, repo, connection_id, drive_id, epoch, site, config, settings, started)
        except Exception as exc:
            if not repo.fail_walk(connection_id, drive_id, epoch, f"{type(exc).__name__}: {exc}"):
                logger.warning("sharepoint walk of drive %s lost its lease before failing", drive_id)
            raise
    log_exclusions(connection_id, site.site_id, drive_id, report.changed)
    return {**stats, "changed_sets": len(report.changed), "unverified": report.unverified}


async def _walk(
    http: AccessHttp,
    repo: Any,
    connection_id: str,
    drive_id: str,
    epoch: int,
    site: DriveSite,
    config: dict[str, Any],
    settings: SharePointSettings,
    started: float,
) -> tuple[CommitReport, dict[str, Any]]:
    content_cursor = await latest_cursor(http, drive_id, acl=False)
    acl_cursor = await latest_cursor(http, drive_id, acl=True)
    ingested = repo.ingested_items(connection_collection_ids(config))
    inventory = await enumerate_drive(http, drive_id, ingested.keys())
    ancestors = {a for item in inventory.files_seen for a in ancestor_folders(item, inventory.parents)}
    candidates = sorted(inventory.shared | ancestors)
    reads_at = datetime.now(UTC)
    reads_binding_version = repo.binding_version(connection_id, drive_id)
    reads, batch_stats, site_group_entries = await read_acl_sets(
        http, drive_id, candidates, inventory.root_id or "", settings.tenant_id, site.site_id
    )
    unread_ancestors = sorted(i for i, r in reads.items() if r.failed and i not in inventory.shared)
    reads = {item: read for item, read in reads.items() if item not in unread_ancestors}
    plan = plan_bindings(inventory, reads.keys(), ingested)
    sets = tuple(
        AclSetRead(
            read.root_item_id,
            plan.parent_root.get(read.root_item_id),
            read.principals,
            read.exclusions,
            read.failed,
            read.error,
        )
        for read in reads.values()
    )
    stats = {
        "pages": inventory.pages,
        "rows": inventory.rows,
        "distinct_items": inventory.distinct_items,
        "enumeration_seconds": inventory.seconds,
        "candidates": len(candidates),
        "ancestor_folders": len(ancestors),
        "unread_ancestor_folders": len(unread_ancestors),
        "roots": len(sets),
        "failed_reads": sum(1 for s in sets if s.failed),
        "permission_reads": batch_stats.sub_requests,
        "sub_requests_throttled": batch_stats.sub_throttled,
        "sub_requests_gave_up": batch_stats.gave_up,
        "batch_envelopes": batch_stats.envelopes,
        "ingested_files_seen": len(inventory.files_seen),
        "bindings": len(plan.bindings),
        "unresolved_items": len(plan.unresolved_items),
        "http_requests": http.stats.requests,
        "http_throttled": http.stats.throttled,
        "resource_units": http.stats.units,
        "seconds": round(time.monotonic() - started, 1),
    }
    result = WalkResult(
        site_id=site.site_id,
        sets=sets,
        bindings=plan.bindings,
        content_cursor=content_cursor,
        acl_cursor=acl_cursor,
        stats=stats,
        reads_at=reads_at,
        reads_binding_version=reads_binding_version,
        folders=tuple(
            FolderParent(item_id, parent)
            for item_id, parent in sorted(inventory.parents.items())
            if item_id not in inventory.files_seen
        ),
    )
    report = repo.commit_walk(connection_id, drive_id, epoch, result)
    if unread_ancestors:
        from connectors.sharepoint.access.acl_refresh import schedule_ancestor_retry

        schedule_ancestor_retry(connection_id, drive_id)
    log_hidden_membership_entries(connection_id, site.site_id, drive_id, site_group_entries)
    return report, stats
