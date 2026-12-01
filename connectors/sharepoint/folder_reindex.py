from __future__ import annotations

import asyncio
import base64
import logging
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any
from urllib.parse import quote, urlsplit

from connectors.sharepoint import crawler, graph_client
from connectors.sharepoint.access.folders import nearest_acl_set
from connectors.sharepoint.acl_sync import active_zone_rows
from connectors.sharepoint.crawl_scope import preparation_stamp
from connectors.sharepoint.drive_paths import drive_relative_path, nested_under, scope_kind, under_prefix
from connectors.sharepoint.listing_reconcile import SCOPE_REL_ROOT_KEY
from connectors.sharepoint.settings import SharePointSettingsError, resolve_sharepoint_settings
from src.collection_sources import scope_index
from src.sharepoint_access.scope import ReadScope
from src.sharepoint_access.store_types import UnverifiedBinding

logger = logging.getLogger(__name__)

FOLDER_REINDEX_JOB_KIND = "sharepoint-folder-reindex"
FOLDER_REINDEX_TIMEOUT_SETTING = "extraction.folder_reindex_timeout_s"
DEFAULT_FOLDER_REINDEX_TIMEOUT_S = 15 * 60


def folder_reindex_timeout_s() -> int:
    from app.instance_config import get_value

    raw = get_value("extraction", "folder_reindex_timeout_s", default=DEFAULT_FOLDER_REINDEX_TIMEOUT_S)
    try:
        return max(int(raw), 1)
    except (TypeError, ValueError):
        return DEFAULT_FOLDER_REINDEX_TIMEOUT_S


class _ReindexDeadline(crawler._Deadline):
    def check(self) -> None:
        if self.expired():
            raise crawler.CrawlTimeout(
                f"{FOLDER_REINDEX_TIMEOUT_SETTING} ({self.timeout_s:.0f}s) elapsed — stopping; "
                "files indexed so far stay; reindex a subfolder to finish the rest"
            )


class ReindexFailure(StrEnum):
    FOLDER_MOVED = "folder_moved"
    DESTINATIONS_CHANGED = "destinations_changed"
    ACCESS_REVOKED = "access_revoked"
    SCOPE_GONE = "scope_gone"


class FolderReindexListingRefused(RuntimeError):
    pass


class FolderReindexFailed(RuntimeError):
    def __init__(self, failure: ReindexFailure) -> None:
        super().__init__(failure.value)
        self.failure = failure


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


def _walk_started(connection_id: str) -> bool:
    from src.repositories import RequiresPostgresBackend, sharepoint_acl_repo

    try:
        return bool(sharepoint_acl_repo().connections_with_walk([connection_id]))
    except RequiresPostgresBackend:
        return False


def graph_transport_for(connection: dict[str, Any], stats: crawler.CrawlStats) -> crawler.GraphTransport:
    from connectors.sharepoint.access.folder_transport import FolderGraphTransport

    settings = resolve_sharepoint_settings(connection)
    base = crawler.graph_transport(settings, stats)
    if not _walk_started(str(connection["id"])):
        return base
    return FolderGraphTransport(base.auth, stats, settings)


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
    if scope_kind(owner.scope_id) == "folder" and await _refresh_rel_root(owner, transport):
        return await _locate(feeds, folder)
    item = await _probe_folder(transport, drive_id, folder)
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


async def _authorize(
    collection_id: str,
    owner: FeedingScope,
    transport: crawler.GraphTransport,
    item: dict[str, Any],
    can_access: Callable[[str], bool],
    read_scope: ReadScope,
) -> ResolvedFolder | FolderRefusal:
    drive_id = scope_drive_id(owner)
    if not await read_scope.can_open_folder(
        lambda: nearest_acl_set(owner.connection_id, drive_id, str(item["id"]), transport)
    ):
        return FolderRefusal(RefusalReason.NOT_FOUND)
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


def _plain_feeds_or_refusal(collection_id: str) -> list[FeedingScope] | FolderRefusal:
    feeds = feeding_scopes(sharepoint_connections(), collection_id)
    plain = [feed for feed in feeds if not feed.scope.get("anonymize")]
    if not plain:
        return FolderRefusal(RefusalReason.ANONYMIZED_SCOPE if feeds else RefusalReason.NOT_FOUND)
    return plain


async def resolve_folder(
    collection_id: str, rel_path: str, *, can_access: Callable[[str], bool], read_scope: ReadScope
) -> ResolvedFolder | FolderRefusal:
    folder = normalize_rel_path(rel_path)
    if folder is None:
        return FolderRefusal(RefusalReason.NOT_FOUND)
    plain = _plain_feeds_or_refusal(collection_id)
    if isinstance(plain, FolderRefusal):
        return plain
    located = await _locate(plain, folder)
    if isinstance(located, FolderRefusal):
        return located
    owner, transport, item = located
    return await _authorize(collection_id, owner, transport, item, can_access, read_scope)


async def _nearest_set_of_path(collection_id: str, folder: str) -> int | None:
    plain = _plain_feeds_or_refusal(collection_id)
    if isinstance(plain, FolderRefusal):
        return None
    located = await _locate(plain, folder)
    if isinstance(located, FolderRefusal):
        return None
    owner, transport, item = located
    return await nearest_acl_set(owner.connection_id, scope_drive_id(owner), str(item["id"]), transport)


async def can_open_folder_path(collection_id: str, folder: str, read_scope: ReadScope) -> bool:
    return await read_scope.can_open_folder(lambda: _nearest_set_of_path(collection_id, folder))


SHAREPOINT_HOST_SUFFIX = ".sharepoint.com"


def sharepoint_link_host(link: str) -> str | None:
    parts = urlsplit(link.strip())
    try:
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or port:
        return None
    host = parts.hostname.lower()
    return host if host.endswith(SHAREPOINT_HOST_SUFFIX) else None


def share_token(link: str) -> str:
    return "u!" + base64.urlsafe_b64encode(link.strip().encode()).decode().rstrip("=")


async def _drive_host(transport: crawler.GraphTransport, drive_id: str) -> str | None:
    try:
        body = await transport.get_json(f"{crawler.GRAPH_BASE}/drives/{drive_id}?$select=webUrl")
    except crawler.GraphGone:
        return None
    except graph_client.SharePointGraphError as exc:
        if exc.status_code in (403, 404):
            return None
        raise
    return (urlsplit(str(body.get("webUrl") or "")).hostname or "").lower() or None


async def _shared_item(transport: crawler.GraphTransport, link: str) -> dict[str, Any] | None:
    try:
        body = await transport.get_json(
            f"{crawler.GRAPH_BASE}/shares/{share_token(link)}/driveItem?$select=id,name,folder,parentReference"
        )
    except graph_client.SharePointGraphError as exc:
        if exc.status_code in (400, 403, 404):
            return None
        raise
    if not isinstance(body, dict) or body.get("folder") is None or not body.get("id"):
        return None
    return body


async def _resolve_link_in(
    collection_id: str,
    feeds: Sequence[FeedingScope],
    all_feeds: Sequence[FeedingScope],
    transport: crawler.GraphTransport,
    host: str,
    link: str,
    can_access: Callable[[str], bool],
    read_scope: ReadScope,
) -> ResolvedFolder | FolderRefusal | None:
    drives = {scope_drive_id(feed) for feed in feeds} - {""}
    if host not in {await _drive_host(transport, drive) for drive in sorted(drives)}:
        return None
    item = await _shared_item(transport, link)
    if item is None:
        return None
    drive_id = str((item.get("parentReference") or {}).get("driveId") or "")
    folder = drive_relative_path(item.get("parentReference") or {}, str(item.get("name") or ""))
    same_drive = [feed for feed in all_feeds if scope_drive_id(feed) == drive_id]
    if not folder or not same_drive:
        return None
    owner = owning_scope(same_drive, folder)
    if owner is None:
        await _backfill_missing_rel_roots(same_drive)
        owner = owning_scope(same_drive, folder)
    if not isinstance(owner, FeedingScope):
        return owner or FolderRefusal(RefusalReason.AMBIGUOUS_SCOPE)
    owner_transport = graph_transport_for(owner.connection, crawler.CrawlStats())
    if scope_kind(owner.scope_id) == "folder" and await _refresh_rel_root(owner, owner_transport):
        owner = owning_scope(same_drive, folder)
        if not isinstance(owner, FeedingScope):
            return owner or FolderRefusal(RefusalReason.AMBIGUOUS_SCOPE)
        owner_transport = graph_transport_for(owner.connection, crawler.CrawlStats())
    return await _authorize(collection_id, owner, owner_transport, item, can_access, read_scope)


async def resolve_link(
    collection_id: str, link: str, *, can_access: Callable[[str], bool], read_scope: ReadScope
) -> ResolvedFolder | FolderRefusal:
    host = sharepoint_link_host(link)
    if host is None:
        return FolderRefusal(RefusalReason.NOT_FOUND)
    plain = _plain_feeds_or_refusal(collection_id)
    if isinstance(plain, FolderRefusal):
        return plain
    feeds_by_connection: dict[str, list[FeedingScope]] = {}
    for feed in plain:
        feeds_by_connection.setdefault(feed.connection_id, []).append(feed)
    outage: Exception | None = None
    refusal: FolderRefusal | None = None
    for feeds in feeds_by_connection.values():
        try:
            transport = graph_transport_for(feeds[0].connection, crawler.CrawlStats())
        except SharePointSettingsError as exc:
            logger.warning(
                "folder reindex: skipping connection %s, its settings are unusable: %s", feeds[0].connection_id, exc
            )
            continue
        try:
            found = await _resolve_link_in(collection_id, feeds, plain, transport, host, link, can_access, read_scope)
        except (
            graph_client.SharePointGraphError,
            SharePointSettingsError,
            crawler.CrawlError,
            crawler.GraphGone,
        ) as exc:
            logger.warning("folder reindex: SharePoint failed for connection %s: %s", feeds[0].connection_id, exc)
            outage = outage or exc
            continue
        if isinstance(found, ResolvedFolder):
            return found
        refusal = refusal or found
    if outage is not None:
        raise outage
    if refusal is not None:
        return refusal
    return FolderRefusal(RefusalReason.NOT_FOUND)


def _counts(stats: crawler.CrawlStats) -> FolderReindexResult:
    return FolderReindexResult(
        files_seen=stats.items_done,
        files_indexed=stats.new + stats.changed,
        files_unchanged=stats.unchanged + stats.renamed,
        files_failed=stats.errors,
        files_removed=stats.reconciled_deleted,
    )


class FolderReindexIngestor(crawler._Ingestor):
    def __init__(self, connection_id: str, drive_id: str, *, batch_size: int = 100) -> None:
        super().__init__()
        from src.repositories import sharepoint_acl_repo

        self._acl = sharepoint_acl_repo()
        self._connection_id = connection_id
        self._drive_id = drive_id
        self._batch_size = batch_size
        self._lock = threading.Lock()
        self._pending: list[UnverifiedBinding] = []
        self.indexed: set[str] = set()
        self.failed: set[str] = set()
        self.removed: set[str] = set()

    def _held(self, file_id: str, stable_id: str) -> None:
        self._acl.drop_binding(file_id)
        with self._lock:
            self._pending.append(UnverifiedBinding(file_id, stable_id.removeprefix("graph:")))
            due = len(self._pending) >= self._batch_size
        if due:
            self.flush()

    def flush(self) -> None:
        with self._lock:
            batch, self._pending = self._pending, []
        self._acl.insert_reindexed_bindings(self._connection_id, self._drive_id, batch)

    def ingest(self, **kwargs: Any) -> tuple[str, bool]:
        collection_id, stable_id = kwargs["collection_id"], kwargs["stable_id"]
        old_id = self._sources_repo.resolve(collection_id, stable_id)
        if old_id is not None:
            self._acl.drop_binding(old_id)
        try:
            file_id, was_new = super().ingest(**kwargs)
        except Exception:
            failed_id = self._sources_repo.resolve(collection_id, stable_id)
            if failed_id is not None:
                self.failed.add(failed_id)
                self._held(failed_id, stable_id)
            raise
        self.indexed.add(file_id)
        self._held(file_id, stable_id)
        return file_id, was_new

    def rename(self, *, collection_id: str, stable_id: str, path: str, filename: str) -> bool:
        renamed = super().rename(collection_id=collection_id, stable_id=stable_id, path=path, filename=filename)
        file_id = self._sources_repo.resolve(collection_id, stable_id) if renamed else None
        if file_id is not None:
            self._held(file_id, stable_id)
        return renamed

    def delete(self, collection_id: str, stable_id: str) -> bool:
        file_id = self._sources_repo.resolve(collection_id, stable_id)
        deleted = super().delete(collection_id, stable_id)
        if deleted and file_id is not None:
            self.removed.add(file_id)
        return deleted


def read_scope_for_job(payload: dict[str, Any]) -> ReadScope | None:
    from src.agent_scope_intersection import resolve_caller_authority
    from src.repositories import users_repo
    from src.sharepoint_access.scope import read_scope_for_request, read_scope_for_user

    user = users_repo().get_by_id(str(payload.get("requested_by_caller") or payload["requested_by"]))
    if user is None:
        return None
    agent_id = payload.get("requested_by_agent")
    if not agent_id:
        surface = payload.get("credential_surface")
        return read_scope_for_request({**user, "credential_surface": surface} if surface else dict(user))
    scope = read_scope_for_user(user)
    authority = resolve_caller_authority(str(agent_id), payload.get("requested_by_caller"))
    return scope.narrowed(authority.get("collection", frozenset()))


async def _reindex_async(
    connection: dict[str, Any],
    scope: dict[str, Any],
    payload: dict[str, Any],
    can_access: Callable[[str], bool],
    read_scope: ReadScope,
) -> dict[str, Any]:
    cap, configured, source = crawler._resolve_concurrency(None)
    stats = crawler.CrawlStats(
        concurrency=cap,
        concurrency_configured=configured,
        concurrency_source=source,
        concurrency_effective_max=cap,
        concurrency_min_target=cap,
    )
    if not all(can_access(destination) for destination in payload["destination_collection_ids"]):
        raise FolderReindexFailed(ReindexFailure.ACCESS_REVOKED)
    transport = graph_transport_for(connection, stats)
    drive_id = str(payload["drive_id"])
    folder_item_id = str(payload["folder_item_id"])
    if not await read_scope.can_open_folder(
        lambda: nearest_acl_set(str(connection["id"]), drive_id, folder_item_id, transport)
    ):
        raise FolderReindexFailed(ReindexFailure.ACCESS_REVOKED)
    root_path = await crawler._item_rel_path(transport, drive_id, folder_item_id)
    if root_path.lower() != str(payload["rel_path"]).lower():
        raise FolderReindexFailed(ReindexFailure.FOLDER_MOVED)
    if scope_kind(str(scope.get("source_scope_id") or "")) == "folder":
        scope_root = await crawler._scope_rel_root(transport, scope)
        if not nested_under(root_path.lower(), scope_root.lower()):
            raise FolderReindexFailed(ReindexFailure.FOLDER_MOVED)
    zone_routes = await crawler._zone_routes_for_scope(transport, connection, scope)
    destinations = destination_collections(root_path, drive_id, str(scope["collection_id"]), zone_routes)
    if list(destinations) != list(payload["destination_collection_ids"]):
        raise FolderReindexFailed(ReindexFailure.DESTINATIONS_CHANGED)
    if not all(can_access(destination) for destination in destinations):
        raise FolderReindexFailed(ReindexFailure.ACCESS_REVOKED)
    target = crawler.DriveTarget(
        drive_id=drive_id, drive_name=root_path, root_item_id=folder_item_id, root_path=root_path
    )
    state = crawler.empty_crawl_state()
    stamp = preparation_stamp(scope.get("preparation_profile") or "default", scope.get("preparation_revision") or "")
    state["preparation_profiles"] = {str(scope.get("source_scope_id") or ""): {target.state_key: stamp}}
    ingestor = FolderReindexIngestor(str(connection["id"]), drive_id) if read_scope.sp_enforced else None
    try:
        await crawler.crawl_subtree(
            connection,
            scope,
            [target],
            transport=transport,
            ingestor=ingestor,
            stats=stats,
            cap=cap,
            max_file_mb=crawler._max_file_mb(),
            deadline=_ReindexDeadline(folder_reindex_timeout_s()),
            recorder=None,
            stop_watcher=None,
            extra_exclude_prefixes=(),
            force_reprocess=False,
            retry_failed=False,
            retry_empty=False,
            state_for=lambda _target: state,
            save_for=lambda _target, _state: None,
            stored_ctag_matches=crawler.stored_ctag_matcher(str(connection["id"])),
        )
    finally:
        if ingestor is not None:
            ingestor.flush()
    if stats.permission_skips:
        raise FolderReindexListingRefused("SharePoint refused the folder listing")
    result = {"mode": "folder_reindex", **asdict(_counts(stats))}
    if ingestor is not None:
        from src.repositories import corpus_file_sources_repo

        sources = corpus_file_sources_repo()
        ingestor.failed.update(
            file_id
            for collection in destinations
            for stable_id in state["failed_items"]
            if (file_id := sources.resolve(collection, stable_id)) is not None
        )
        seen = {
            file_id
            for collection in destinations
            for stable_id in state["ctags"]
            if (file_id := sources.resolve(collection, stable_id)) is not None
        }
        result["file_outcomes"] = {
            "files_seen": sorted(seen | ingestor.indexed | ingestor.failed),
            "files_indexed": sorted(ingestor.indexed),
            "files_unchanged": sorted(seen - ingestor.indexed - ingestor.failed),
            "files_failed": sorted(ingestor.failed),
            "files_removed": sorted(ingestor.removed),
        }
    return result


def run_folder_reindex(
    payload: dict[str, Any], *, can_access: Callable[[str], bool], read_scope: ReadScope
) -> dict[str, Any]:
    from src.repositories import source_connections_repo

    connection = source_connections_repo().get(str(payload["connection_id"]))
    if connection is None:
        raise FolderReindexFailed(ReindexFailure.SCOPE_GONE)
    scope = next(
        (s for s in crawler._confirmed_scopes(connection) if str(s.get("source_scope_id")) == str(payload["scope_id"])),
        None,
    )
    if scope is None or scope.get("anonymize"):
        raise FolderReindexFailed(ReindexFailure.SCOPE_GONE)
    try:
        result = asyncio.run(_reindex_async(connection, scope, payload, can_access, read_scope))
    except SharePointSettingsError as exc:
        raise RuntimeError(f"sharepoint-folder-reindex: {exc}") from exc
    return result
