from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any
from urllib.parse import quote

from connectors.sharepoint import crawler, graph_client
from connectors.sharepoint.acl_sync import active_zone_rows
from connectors.sharepoint.drive_paths import drive_relative_path, nested_under, scope_kind, under_prefix
from connectors.sharepoint.listing_reconcile import SCOPE_REL_ROOT_KEY
from connectors.sharepoint.settings import SharePointSettingsError, resolve_sharepoint_settings
from src.collection_sources import scope_index

logger = logging.getLogger(__name__)

FOLDER_REINDEX_JOB_KIND = "sharepoint-folder-reindex"
FOLDER_REINDEX_TIMEOUT_S = 15 * 60


class RefusalReason(StrEnum):
    NOT_FOUND = "not_found"
    ANONYMIZED_SCOPE = "anonymized_scope"
    AMBIGUOUS_SCOPE = "ambiguous_scope"
    EXCLUDED = "excluded"
    OTHER_COLLECTION = "other_collection"
    FORBIDDEN = "forbidden"


@dataclass(frozen=True)
class FolderRefusal:
    reason: RefusalReason


@dataclass(frozen=True)
class ResolvedFolder:
    connection_id: str
    scope_id: str
    drive_id: str
    folder_item_id: str
    collection_id: str
    rel_path: str
    destination_collection_ids: tuple[str, ...]


@dataclass(frozen=True)
class FeedingScope:
    connection: dict[str, Any]
    scope: dict[str, Any]

    @property
    def connection_id(self) -> str:
        return str(self.connection["id"])

    @property
    def scope_id(self) -> str:
        return str(self.scope.get("source_scope_id") or "")


@dataclass(frozen=True)
class FolderReindexResult:
    files_seen: int
    files_indexed: int
    files_unchanged: int
    files_failed: int
    files_removed: int
    files_withheld: int


def folder_reindex_idempotency_key(connection_id: str, folder_item_id: str) -> str:
    return f"{FOLDER_REINDEX_JOB_KIND}:{connection_id}:{folder_item_id}"


def normalize_rel_path(raw: str) -> str | None:
    segments = [segment.strip() for segment in (raw or "").split("/") if segment.strip()]
    if not segments or any(segment in (".", "..") for segment in segments):
        return None
    return "/".join(segments)


def sharepoint_connections() -> list[dict[str, Any]]:
    from src.repositories import source_connections_repo

    return [c for c in source_connections_repo().list() if c.get("source_type") == "sharepoint"]


def feeding_scopes(connections: Iterable[dict[str, Any]], collection_id: str) -> list[FeedingScope]:
    found: dict[tuple[str, str], FeedingScope] = {}
    for connection, scope in scope_index(connections).get(collection_id, []):
        found[(str(connection.get("id")), str(scope.get("source_scope_id")))] = FeedingScope(connection, scope)
    for connection in connections:
        zone_parents = {
            str(zone.get("parent_scope_id"))
            for zone in active_zone_rows(connection)
            if zone.get("collection_id") == collection_id
        }
        for scope in crawler._confirmed_scopes(connection):
            if str(scope.get("source_scope_id")) in zone_parents:
                found[(str(connection.get("id")), str(scope.get("source_scope_id")))] = FeedingScope(connection, scope)
    return list(found.values())


def plain_feeding_scopes(collection_id: str) -> list[FeedingScope]:
    return [feed for feed in feeding_scopes(sharepoint_connections(), collection_id) if not feed.scope.get("anonymize")]


def owning_scope(feeds: Sequence[FeedingScope], folder: str) -> FeedingScope | FolderRefusal | None:
    folder_feeds = [feed for feed in feeds if scope_kind(feed.scope_id) == "folder"]
    rooted = [
        (feed, feed.scope[SCOPE_REL_ROOT_KEY])
        for feed in folder_feeds
        if isinstance(feed.scope.get(SCOPE_REL_ROOT_KEY), str) and feed.scope[SCOPE_REL_ROOT_KEY]
    ]
    containing = [(feed, root) for feed, root in rooted if nested_under(folder.lower(), root.lower())]
    if containing:
        deepest = max(len(root) for _feed, root in containing)
        winners = [feed for feed, root in containing if len(root) == deepest]
        return winners[0] if len(winners) == 1 else FolderRefusal(RefusalReason.AMBIGUOUS_SCOPE)
    if len(rooted) < len(folder_feeds):
        return None
    drive_feeds = [feed for feed in feeds if scope_kind(feed.scope_id) == "drive"]
    if any(scope_kind(feed.scope_id) == "site" for feed in feeds) or len(drive_feeds) > 1:
        return FolderRefusal(RefusalReason.AMBIGUOUS_SCOPE)
    if drive_feeds:
        return drive_feeds[0]
    return FolderRefusal(RefusalReason.NOT_FOUND)


def known_owning_scope(collection_id: str, folder: str) -> FeedingScope | None:
    owner = owning_scope(plain_feeding_scopes(collection_id), folder)
    return owner if isinstance(owner, FeedingScope) else None


def scope_drive_id(feed: FeedingScope) -> str:
    if scope_kind(feed.scope_id) == "drive":
        return feed.scope_id
    return str(feed.scope.get("drive_id") or "")


def folder_up_to_date_as_of(collection_id: str, folder: str) -> datetime | None:
    from src.repositories import extraction_runs_repo, jobs_repo

    moments = [jobs_repo().latest_clean_folder_job_start(FOLDER_REINDEX_JOB_KIND, collection_id, folder)]
    owner = known_owning_scope(collection_id, folder)
    if owner is not None:
        moments.append(extraction_runs_repo().latest_covering_start(owner.connection_id, owner.scope_id))
    known = [moment for moment in moments if moment is not None]
    return max(known) if known else None


def graph_transport_for(connection: dict[str, Any], stats: crawler.CrawlStats) -> crawler.GraphTransport:
    return crawler.graph_transport(resolve_sharepoint_settings(connection), stats)


async def _probe_folder(transport: crawler.GraphTransport, drive_id: str, rel_path: str) -> dict[str, Any] | None:
    encoded = "/".join(quote(segment, safe="") for segment in rel_path.split("/"))
    try:
        body = await transport.get_json(
            f"{crawler.GRAPH_BASE}/drives/{drive_id}/root:/{encoded}?$select=id,name,folder,parentReference"
        )
    except graph_client.SharePointGraphError as exc:
        if exc.status_code == 404:
            return None
        raise
    if not isinstance(body, dict) or body.get("folder") is None or not body.get("id"):
        return None
    return body


async def _refresh_rel_root(feed: FeedingScope, transport: crawler.GraphTransport) -> bool:
    previous = feed.scope.get(SCOPE_REL_ROOT_KEY)
    rel_root = await crawler._scope_rel_root(transport, feed.scope)
    crawler._remember_scope_rel_root(feed.connection_id, feed.scope, rel_root)
    return rel_root != previous


async def _backfill_missing_rel_roots(feeds: Sequence[FeedingScope]) -> None:
    for feed in feeds:
        if scope_kind(feed.scope_id) != "folder" or feed.scope.get(SCOPE_REL_ROOT_KEY) is not None:
            continue
        try:
            await _refresh_rel_root(feed, graph_transport_for(feed.connection, crawler.CrawlStats()))
        except (crawler.CrawlError, SharePointSettingsError) as exc:
            logger.warning("folder reindex: could not store the root path of scope %s: %s", feed.scope_id, exc)


async def _locate(
    feeds: Sequence[FeedingScope], folder: str
) -> tuple[FeedingScope, crawler.GraphTransport, dict[str, Any]] | FolderRefusal:
    owner = owning_scope(feeds, folder)
    if owner is None:
        await _backfill_missing_rel_roots(feeds)
        owner = owning_scope(feeds, folder)
    if not isinstance(owner, FeedingScope):
        return owner or FolderRefusal(RefusalReason.AMBIGUOUS_SCOPE)
    transport = graph_transport_for(owner.connection, crawler.CrawlStats())
    drive_id = scope_drive_id(owner)
    if not drive_id:
        return FolderRefusal(RefusalReason.AMBIGUOUS_SCOPE)
    item = await _probe_folder(transport, drive_id, folder)
    if item is None and scope_kind(owner.scope_id) == "folder" and await _refresh_rel_root(owner, transport):
        return await _locate(feeds, folder)
    if item is None:
        return FolderRefusal(RefusalReason.NOT_FOUND)
    return owner, transport, item


def destination_collections(
    rel_path: str, drive_id: str, scope_collection_id: str, zone_routes: dict[str, list[tuple[str, str]]]
) -> tuple[str, ...]:
    routes = zone_routes.get(drive_id, [])
    containing = next(
        (collection for prefix, collection in routes if nested_under(rel_path, prefix)),
        scope_collection_id,
    )
    ordered: list[str] = []
    for collection in [containing, *(collection for prefix, collection in routes if nested_under(prefix, rel_path))]:
        if collection not in ordered:
            ordered.append(collection)
    return tuple(ordered)


async def resolve_folder(
    collection_id: str, rel_path: str, *, can_access: Callable[[str], bool]
) -> ResolvedFolder | FolderRefusal:
    folder = normalize_rel_path(rel_path)
    if folder is None:
        return FolderRefusal(RefusalReason.NOT_FOUND)
    feeds = feeding_scopes(sharepoint_connections(), collection_id)
    plain = [feed for feed in feeds if not feed.scope.get("anonymize")]
    if not plain:
        return FolderRefusal(RefusalReason.ANONYMIZED_SCOPE if feeds else RefusalReason.NOT_FOUND)
    located = await _locate(plain, folder)
    if isinstance(located, FolderRefusal):
        return located
    owner, transport, item = located
    drive_id = scope_drive_id(owner)
    canonical = drive_relative_path(item.get("parentReference") or {}, str(item.get("name") or ""))
    if not canonical:
        return FolderRefusal(RefusalReason.NOT_FOUND)
    exclusions = await crawler._excluded_path_prefixes(transport, owner.scope)
    if under_prefix(canonical, exclusions.folder_prefixes):
        return FolderRefusal(RefusalReason.EXCLUDED)
    zone_routes = await crawler._zone_routes_for_scope(transport, owner.connection, owner.scope)
    destinations = destination_collections(canonical, drive_id, str(owner.scope["collection_id"]), zone_routes)
    if destinations[0] != collection_id:
        return FolderRefusal(RefusalReason.OTHER_COLLECTION)
    if not all(can_access(destination) for destination in destinations):
        return FolderRefusal(RefusalReason.FORBIDDEN)
    return ResolvedFolder(
        connection_id=owner.connection_id,
        scope_id=owner.scope_id,
        drive_id=drive_id,
        folder_item_id=str(item["id"]),
        collection_id=collection_id,
        rel_path=canonical,
        destination_collection_ids=destinations,
    )


def _withhold_unknown_permissions() -> bool:
    from app.switches import switch_value

    return switch_value("acl_guarantee_mode") == "must_not"


async def _paths_with_unique_permissions(
    transport: crawler.GraphTransport, target: crawler.DriveTarget, known_stable_ids: Iterable[str]
) -> list[str]:
    known = set(known_stable_ids)
    candidates: dict[str, str] = {}
    url: str | None = f"{target.delta_url}?$top=200&$select=id,name,parentReference,folder,file,root,deleted"
    while url:
        page = await transport.get_json(url)
        for item in page.get("value", []):
            if not isinstance(item, dict) or not item.get("id") or item.get("deleted") or item.get("root") is not None:
                continue
            if str(item["id"]) == target.root_item_id or f"graph:{item['id']}" in known:
                continue
            candidates[str(item["id"])] = drive_relative_path(
                item.get("parentReference") or {}, str(item.get("name") or "")
            )
        url = page.get("@odata.nextLink")
    if not candidates:
        return []
    flags = await graph_client.probe_unique_permissions(await transport.auth.token(), target.drive_id, list(candidates))
    withhold_unknown = _withhold_unknown_permissions()
    return sorted(
        path
        for item_id, path in candidates.items()
        if path and (flags.get(item_id) is True or (flags.get(item_id) is None and withhold_unknown))
    )


def _counts(stats: crawler.CrawlStats, withheld: int) -> FolderReindexResult:
    return FolderReindexResult(
        files_seen=stats.items_done,
        files_indexed=stats.new + stats.changed,
        files_unchanged=stats.unchanged + stats.renamed,
        files_failed=stats.errors,
        files_removed=stats.reconciled_deleted,
        files_withheld=withheld,
    )


async def _reindex_async(
    connection: dict[str, Any], scope: dict[str, Any], payload: dict[str, Any]
) -> FolderReindexResult:
    cap, configured, source = crawler._resolve_concurrency(None)
    stats = crawler.CrawlStats(
        concurrency=cap,
        concurrency_configured=configured,
        concurrency_source=source,
        concurrency_effective_max=cap,
        concurrency_min_target=cap,
    )
    transport = graph_transport_for(connection, stats)
    drive_id = str(payload["drive_id"])
    folder_item_id = str(payload["folder_item_id"])
    root_path = await crawler._item_rel_path(transport, drive_id, folder_item_id)
    if root_path.lower() != str(payload["rel_path"]).lower():
        raise crawler.CrawlError(
            f"the folder moved since the reindex was requested (now {root_path!r}); open it again and reindex"
        )
    target = crawler.DriveTarget(
        drive_id=drive_id, drive_name=root_path, root_item_id=folder_item_id, root_path=root_path
    )
    withheld: list[str] = []
    if not scope.get("include_excluded_subtrees"):
        known = crawler.load_state(str(connection["id"])).get("ctags") or {}
        withheld = await _paths_with_unique_permissions(transport, target, known)
    state = crawler.empty_crawl_state()
    await crawler.crawl_subtree(
        connection,
        scope,
        [target],
        transport=transport,
        stats=stats,
        cap=cap,
        max_file_mb=crawler._max_file_mb(),
        deadline=crawler._Deadline(FOLDER_REINDEX_TIMEOUT_S),
        recorder=None,
        stop_watcher=None,
        extra_exclude_prefixes=withheld,
        force_reprocess=False,
        retry_failed=False,
        retry_empty=False,
        state_for=lambda _target: state,
        save_for=lambda _target, _state: None,
    )
    return _counts(stats, len(withheld))


def run_folder_reindex(payload: dict[str, Any]) -> dict[str, Any]:
    from src.repositories import source_connections_repo

    connection = source_connections_repo().get(str(payload["connection_id"]))
    if connection is None:
        raise RuntimeError("sharepoint-folder-reindex: the connection no longer exists")
    scope = next(
        (s for s in crawler._confirmed_scopes(connection) if str(s.get("source_scope_id")) == str(payload["scope_id"])),
        None,
    )
    if scope is None:
        raise RuntimeError("sharepoint-folder-reindex: the scope is no longer confirmed on this connection")
    if scope.get("anonymize"):
        raise RuntimeError("sharepoint-folder-reindex: an anonymised scope cannot be reindexed by folder")
    try:
        result = asyncio.run(_reindex_async(connection, scope, payload))
    except SharePointSettingsError as exc:
        raise RuntimeError(f"sharepoint-folder-reindex: {exc}") from exc
    return {"mode": "folder_reindex", **asdict(result)}
