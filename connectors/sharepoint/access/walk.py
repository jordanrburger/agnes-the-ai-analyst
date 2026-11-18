from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from connectors.sharepoint.access.ancestry import ancestor_folders
from connectors.sharepoint.access.bind_plan import plan_bindings
from connectors.sharepoint.access.enumerate import (
    ACL_PREFER,
    EnumerationInvalid,
    first_page_url,
    inventory_from_staged,
    latest_cursor,
    stage_page,
)
from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.access.principals import map_permissions, mask_login
from connectors.sharepoint.access.rate_limit import ResourceUnitLimiter, ru_cost
from connectors.sharepoint.drive_paths import connection_collection_ids, scope_drives_and_sites
from connectors.sharepoint.graph_batch import BatchStats, batch_get
from connectors.sharepoint.graph_client import GRAPH_BASE, SharePointGraphError
from connectors.sharepoint.settings import SharePointSettings, resolve_sharepoint_settings
from src.sharepoint_access import read_model
from src.sharepoint_access.settings import access_settings
from src.sharepoint_access.store_types import (
    AclSetRead,
    ChangedSet,
    CommitReport,
    Exclusion,
    FolderParent,
    LeaseLost,
    Principal,
    WalkResult,
)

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


ACCESS_SHARE = 0.9
FULL_SHARE = 1.0


def access_http(settings: SharePointSettings, *, share: float = ACCESS_SHARE) -> AccessHttp:
    effective = share if read_model.current() == "document" else FULL_SHARE
    return AccessHttp(
        settings, limiter=ResourceUnitLimiter(settings.tenant_id, settings.client_id, share=effective), cost=ru_cost
    )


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
                    mask_login(ex.principal),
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


SLICE_BUDGET_S = 50.0
READ_CHUNK = 100


@dataclass(frozen=True)
class SliceOutcome:
    done: bool
    summary: dict[str, Any]


def _principal_rows(read: AclSetRead) -> list[list[str]]:
    return [[p.kind, p.ref] for p in sorted(read.principals)]


def _exclusion_rows(read: AclSetRead) -> list[dict[str, Any]]:
    return [
        {
            "permission_id": x.permission_id,
            "entry_kind": x.entry_kind,
            "principal": x.principal,
            "reason": x.reason,
            "link_scope": x.link_scope,
            "redeemer_ids": list(x.redeemer_ids),
        }
        for x in read.exclusions
    ]


def _read_from_row(row: dict[str, Any]) -> AclSetRead:
    if row["status"] == "failed":
        return AclSetRead(row["item_id"], None, failed=True, error=row.get("error"))
    return AclSetRead(
        row["item_id"],
        None,
        frozenset(Principal(kind, ref) for kind, ref in row.get("principals") or []),
        tuple(
            Exclusion(
                permission_id=x["permission_id"],
                entry_kind=x["entry_kind"],
                principal=x.get("principal"),
                reason=x["reason"],
                link_scope=x.get("link_scope"),
                redeemer_ids=tuple(x.get("redeemer_ids") or ()),
            )
            for x in row.get("exclusions") or []
        ),
    )


async def _read_chunk(
    http: AccessHttp, drive_id: str, items: list[str], root_id: str, tenant_id: str, site_id: str
) -> tuple[list[dict[str, Any]], BatchStats]:
    stats = BatchStats()
    paths = {item: f"/drives/{quote(drive_id, safe='!')}/items/{quote(item, safe='!')}/permissions" for item in items}
    results = await batch_get(http, list(paths.values()), units_per_request=PERMISSIONS_UNITS, stats=stats)
    rows: list[dict[str, Any]] = []
    for item, path in paths.items():
        sub = results.get(path)
        base = {"item_id": item, "principals": None, "exclusions": None, "site_group_entries": None, "error": None}
        if sub is None or sub.status != 200:
            status = sub.status if sub is not None else 0
            rows.append({**base, "status": "failed", "error": f"/permissions answered HTTP {status}"})
            continue
        entries = list(sub.body.get("value") or [])
        if not entries:
            rows.append({**base, "status": "failed", "error": "/permissions answered no entries"})
            continue
        mapped = map_permissions(entries, tenant_id=tenant_id, site_id=site_id)
        if item != root_id and not mapped.has_direct_entry:
            rows.append({**base, "status": "not_root"})
            continue
        read = AclSetRead(item, None, mapped.principals, mapped.exclusions)
        rows.append(
            {
                **base,
                "status": "set",
                "principals": _principal_rows(read),
                "exclusions": _exclusion_rows(read),
                "site_group_entries": [
                    [str(entry.get("id") or ""), str(entry["grantedToV2"]["siteGroup"]["id"])]
                    for entry in entries
                    if isinstance((entry.get("grantedToV2") or {}).get("siteGroup"), dict)
                    and entry["grantedToV2"]["siteGroup"].get("id") is not None
                ],
            }
        )
    return rows, stats


async def read_acl_sets(
    http: AccessHttp, drive_id: str, candidates: list[str], root_id: str, tenant_id: str, site_id: str
) -> tuple[dict[str, AclSetRead], BatchStats, list[tuple[str, str, str]]]:
    rows, stats = await _read_chunk(http, drive_id, candidates, root_id, tenant_id, site_id)
    reads = {row["item_id"]: _read_from_row(row) for row in rows if row["status"] != "not_root"}
    entries = [
        (row["item_id"], permission_id, group_id)
        for row in rows
        for permission_id, group_id in row.get("site_group_entries") or []
    ]
    return reads, stats, entries


def _prepare_reads(repo: Any, connection_id: str, drive_id: str, epoch: int, checkpoint: dict[str, Any]) -> None:
    staged = repo.staged_walk_items(connection_id, drive_id, epoch)
    kinds = {item: (parent, kind) for item, parent, kind, _ in staged}
    inventory = inventory_from_staged(drive_id, staged)
    ancestors = sorted(
        {a for item in inventory.files_seen for a in ancestor_folders(item, inventory.parents)} - inventory.shared
    )
    enumeration = float(checkpoint["counters"].get("enumeration_seconds") or 0)
    cost = len(ancestors) * PERMISSIONS_UNITS * 60 / access_settings().rate_limit_ru_per_minute
    if ancestors and cost > max(enumeration, 1.0):
        checkpoint["ancestors_left_to_refresh"] = len(ancestors)
        ancestors = []
    checkpoint["ancestors"] = ancestors
    checkpoint["reads_at"] = datetime.now(UTC).isoformat()
    checkpoint["reads_binding_version"] = repo.binding_version(connection_id, drive_id)
    rows = [(a, kinds.get(a, (None, "folder"))[0], kinds.get(a, (None, "folder"))[1], True) for a in ancestors]
    repo.stage_walk_items(connection_id, drive_id, epoch, rows, checkpoint)


def _add(counters: dict[str, Any], **values: float) -> None:
    for key, value in values.items():
        counters[key] = round(counters.get(key, 0) + value, 1)


async def _start(
    http: AccessHttp, repo: Any, connection_id: str, drive_id: str, first_listing: bool = False
) -> tuple[int, dict[str, Any]]:
    site = await drive_site(http, drive_id)
    repo.ensure_drive(connection_id, drive_id, site.site_id, site.site_url)
    if first_listing:
        from connectors.sharepoint.content_delta import first_listing_cursor
        from src.repositories import sharepoint_drive_sync_repo

        sharepoint_drive_sync_repo().prepare_first_listing(connection_id, drive_id, first_listing_cursor(drive_id))
    epoch = repo.acquire_walk_lease(connection_id, drive_id)
    checkpoint = {
        "phase": "enumerate",
        "epoch": epoch,
        "site_id": site.site_id,
        "site_url": site.site_url,
        "content_cursor": await latest_cursor(http, drive_id, acl=False),
        "acl_cursor": await latest_cursor(http, drive_id, acl=True),
        "next_link": None,
        "root_id": None,
        "root_shared": False,
        "started_at": time.time(),
        "counters": {},
    }
    repo.save_walk_checkpoint(connection_id, drive_id, epoch, checkpoint)
    return epoch, checkpoint


async def _enumerate(
    http: AccessHttp,
    repo: Any,
    connection_id: str,
    drive_id: str,
    epoch: int,
    checkpoint: dict[str, Any],
    ingested: dict[str, list[str]],
    deadline: float,
) -> None:
    counters = checkpoint["counters"]
    started = time.monotonic()
    while True:
        url = checkpoint.get("next_link") or first_page_url(drive_id)
        try:
            page = await http.get_json(url, headers={"Prefer": ACL_PREFER})
        except SharePointGraphError as exc:
            if exc.status_code != 410 or not checkpoint.get("next_link"):
                raise
            logger.warning("sharepoint walk of drive %s: delta link expired, enumeration restarts", drive_id)
            repo.reset_walk_items(connection_id, drive_id, epoch)
            checkpoint.update(next_link=None, root_id=None, root_shared=False)
            counters.update(
                pages=0, rows=0, staged_items=0, enumeration_restarts=counters.get("enumeration_restarts", 0) + 1
            )
            repo.save_walk_checkpoint(connection_id, drive_id, epoch, checkpoint)
            continue
        rows = stage_page(page, ingested.keys())
        if rows.root_id:
            checkpoint["root_id"] = rows.root_id
        checkpoint["root_shared"] = bool(checkpoint.get("root_shared")) or rows.root_shared
        _add(counters, pages=1, rows=rows.rows, staged_items=len(rows.staged))
        next_link = page.get("@odata.nextLink")
        checkpoint["next_link"] = str(next_link) if next_link else None
        if not next_link:
            if not checkpoint.get("root_id") or not checkpoint.get("root_shared"):
                raise EnumerationInvalid(
                    f"drive {drive_id}: the enumeration's root row carries no 'shared' facet, so the sharing "
                    "Prefer or $select was not applied"
                )
            checkpoint["phase"] = "read"
        _add(counters, enumeration_seconds=time.monotonic() - started)
        started = time.monotonic()
        repo.stage_walk_items(connection_id, drive_id, epoch, rows.staged, checkpoint)
        if checkpoint["phase"] != "enumerate" or time.monotonic() >= deadline:
            return


async def _read(
    http: AccessHttp,
    repo: Any,
    connection_id: str,
    drive_id: str,
    epoch: int,
    checkpoint: dict[str, Any],
    tenant_id: str,
    deadline: float,
) -> None:
    counters = checkpoint["counters"]
    if "reads_at" not in checkpoint:
        _prepare_reads(repo, connection_id, drive_id, epoch, checkpoint)
    while True:
        pending = repo.unread_walk_candidates(connection_id, drive_id, epoch)
        if not pending:
            checkpoint["phase"] = "commit"
            repo.save_walk_checkpoint(connection_id, drive_id, epoch, checkpoint)
            return
        rows, stats = await _read_chunk(
            http, drive_id, pending[:READ_CHUNK], checkpoint["root_id"], tenant_id, checkpoint["site_id"]
        )
        _add(
            counters,
            permission_reads=stats.sub_requests,
            sub_requests_throttled=stats.sub_throttled,
            sub_requests_gave_up=stats.gave_up,
            batch_envelopes=stats.envelopes,
        )
        repo.stage_walk_reads(connection_id, drive_id, epoch, rows, checkpoint)
        if time.monotonic() >= deadline:
            return


def _commit(
    repo: Any, connection_id: str, drive_id: str, epoch: int, checkpoint: dict[str, Any], ingested: dict[str, list[str]]
) -> tuple[CommitReport, dict[str, Any], list[tuple[str, str, str]]]:
    started = time.monotonic()
    counters = checkpoint["counters"]
    inventory = inventory_from_staged(drive_id, repo.staged_walk_items(connection_id, drive_id, epoch))
    read_rows = repo.staged_walk_reads(connection_id, drive_id, epoch)
    reads = {row["item_id"]: _read_from_row(row) for row in read_rows if row["status"] != "not_root"}
    ancestors = set(checkpoint.get("ancestors") or [])
    unread_ancestors = sorted(item for item, read in reads.items() if read.failed and item in ancestors)
    reads = {item: read for item, read in reads.items() if item not in unread_ancestors}
    site_group_entries = [
        (row["item_id"], permission_id, group_id)
        for row in read_rows
        for permission_id, group_id in row.get("site_group_entries") or []
    ]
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
        "pages": int(counters.get("pages", 0)),
        "rows": int(counters.get("rows", 0)),
        "staged_items": int(counters.get("staged_items", 0)),
        "enumeration_seconds": counters.get("enumeration_seconds", 0),
        "enumeration_restarts": int(counters.get("enumeration_restarts", 0)),
        "candidates": len(inventory.shared),
        "ancestor_folders": len(ancestors),
        "unread_ancestor_folders": len(unread_ancestors),
        "ancestors_left_to_refresh": int(checkpoint.get("ancestors_left_to_refresh") or 0),
        "roots": len(sets),
        "failed_reads": sum(1 for s in sets if s.failed),
        "permission_reads": int(counters.get("permission_reads", 0)),
        "sub_requests_throttled": int(counters.get("sub_requests_throttled", 0)),
        "sub_requests_gave_up": int(counters.get("sub_requests_gave_up", 0)),
        "batch_envelopes": int(counters.get("batch_envelopes", 0)),
        "ingested_files_seen": len(inventory.files_seen),
        "bindings": len(plan.bindings),
        "unresolved_items": len(plan.unresolved_items),
        "http_requests": int(counters.get("http_requests", 0)),
        "http_throttled": int(counters.get("http_throttled", 0)),
        "resource_units": int(counters.get("resource_units", 0)),
        "slices": int(counters.get("slices", 0)) + 1,
        "slice_seconds": counters.get("slice_seconds", 0),
        "seconds": round(time.time() - float(checkpoint["started_at"]), 1),
    }
    stats["commit_plan_seconds"] = round(time.monotonic() - started, 1)
    result = WalkResult(
        site_id=checkpoint["site_id"],
        sets=sets,
        bindings=plan.bindings,
        content_cursor=checkpoint.get("content_cursor"),
        acl_cursor=checkpoint.get("acl_cursor"),
        stats=stats,
        folders=tuple(
            FolderParent(item_id, parent)
            for item_id, parent in sorted(inventory.parents.items())
            if item_id not in inventory.files_seen
        ),
        reads_at=datetime.fromisoformat(checkpoint["reads_at"]) if checkpoint.get("reads_at") else None,
        reads_binding_version=checkpoint.get("reads_binding_version"),
    )
    write_started = time.monotonic()
    report = repo.commit_walk(connection_id, drive_id, epoch, result)
    stats["commit_write_seconds"] = round(time.monotonic() - write_started, 1)
    if unread_ancestors:
        from connectors.sharepoint.access.acl_refresh import schedule_ancestor_retry

        schedule_ancestor_retry(connection_id, drive_id)
    logger.info(
        "sharepoint walk committed: connection=%s drive=%s slices=%d seconds=%s plan_seconds=%s write_seconds=%s",
        connection_id,
        drive_id,
        stats["slices"],
        stats["seconds"],
        stats["commit_plan_seconds"],
        stats["commit_write_seconds"],
    )
    return report, stats, site_group_entries


async def run_walk_slice(
    connection_id: str, drive_id: str, *, budget_s: float | None = None, first_listing: bool = False
) -> SliceOutcome:
    from src.repositories import sharepoint_acl_repo

    slice_started = time.monotonic()
    deadline = slice_started + (SLICE_BUDGET_S if budget_s is None else budget_s)
    connection = load_connection(connection_id)
    config = connection.get("config") or {}
    settings = resolve_sharepoint_settings(connection)
    repo = sharepoint_acl_repo()
    async with access_http(settings) as http:
        state = repo.walk_checkpoint(connection_id, drive_id)
        if state is None or state[1] is None:
            epoch, checkpoint = await _start(http, repo, connection_id, drive_id, first_listing)
        else:
            epoch, checkpoint = state
            if int(checkpoint.get("epoch", -1)) != epoch:
                raise LeaseLost(f"walk checkpoint of drive {drive_id} belongs to epoch {checkpoint.get('epoch')}")
        phase_at_start = checkpoint["phase"]
        try:
            ingested = repo.ingested_items(connection_collection_ids(config))
            if checkpoint["phase"] == "enumerate":
                await _enumerate(http, repo, connection_id, drive_id, epoch, checkpoint, ingested, deadline)
            if checkpoint["phase"] == "read" and (phase_at_start == "read" or time.monotonic() < deadline):
                await _read(http, repo, connection_id, drive_id, epoch, checkpoint, settings.tenant_id, deadline)
            counters = checkpoint["counters"]
            _add(
                counters,
                http_requests=http.stats.requests,
                http_throttled=http.stats.throttled,
                resource_units=http.stats.units,
            )
            if checkpoint["phase"] != "commit" or (phase_at_start != "commit" and time.monotonic() >= deadline):
                _add(counters, slices=1, slice_seconds=time.monotonic() - slice_started)
                repo.save_walk_checkpoint(connection_id, drive_id, epoch, checkpoint)
                return SliceOutcome(False, {"phase": checkpoint["phase"], **counters})
            _add(counters, slice_seconds=time.monotonic() - slice_started)
            report, stats, site_group_entries = _commit(repo, connection_id, drive_id, epoch, checkpoint, ingested)
        except LeaseLost:
            raise
        except Exception as exc:
            if not repo.fail_walk(connection_id, drive_id, epoch, f"{type(exc).__name__}: {exc}"):
                logger.warning("sharepoint walk of drive %s lost its lease before failing", drive_id)
            raise
    log_hidden_membership_entries(connection_id, checkpoint["site_id"], drive_id, site_group_entries)
    log_exclusions(connection_id, checkpoint["site_id"], drive_id, report.changed)
    return SliceOutcome(True, {**stats, "changed_sets": len(report.changed), "unverified": report.unverified})
