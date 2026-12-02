from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.api.v2_cache import TTLCache
from connectors.sharepoint import graph_client, state_store
from connectors.sharepoint.access.ancestry import ParentSource
from connectors.sharepoint.access.enumerate import latest_cursor
from connectors.sharepoint.access.gates import content_managed
from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.access.rate_limit import ResourceUnitLimiter, ru_cost
from connectors.sharepoint.crawler import (
    _DELTA_PAGE_SIZE,
    CrawlStats,
    CrawlTimeout,
    DriveTarget,
    _ExclusionIndex,
    GraphAuth,
    GraphGone,
    GraphTransport,
    _convert_child_max_rss_bytes,
    _convert_child_memory_limit_bytes,
    _convert_recycle_after_docs,
    _convert_recycle_rss_bytes,
    _convert_spares_per_slot,
    _ConvertProcessPool,
    _Deadline,
    _drive_targets,
    _excluded_path_prefixes,
    _Ingestor,
    _item_timeout_seconds,
    _max_converted_output_bytes,
    _max_file_mb,
    _maybe_stream_facts_extraction,
    _process_page,
    _require_graph_url,
    _resolve_concurrency,
    _retry_failed_items,
    _run_blocking,
    _ScopeContext,
    _state_lock,
    _timeout_seconds,
    _zone_routes_for_scope,
    load_state,
    resolve_anonymizer,
    resolve_min_modified,
    save_state,
    stored_ctag_matcher,
)
from connectors.sharepoint.content_delta_log import age_seconds, log_event
from connectors.sharepoint.drive_paths import scope_kind
from connectors.sharepoint.run_liveness import is_stalled
from connectors.sharepoint.settings import resolve_sharepoint_settings
from src.repositories import (
    RequiresPostgresBackend,
    corpus_file_sources_repo,
    extraction_runs_repo,
    sharepoint_acl_repo,
    sharepoint_drive_sync_repo,
    source_connections_repo,
)
from src.sharepoint_access.store_types import LeaseLost, Stream, UnverifiedBinding

logger = logging.getLogger(__name__)

CONTENT_SHARE = 0.7
DEFER_WHILE_CRAWLING_S = 60
RETRY_REPLAY_BUDGET_S = 900
MAX_PARENT_LOOKUPS = 500
GRAPH_STABLE_ID_PREFIX = "graph:"
PROGRESS_LOG_EVERY_PAGES = 10
ROUTE_CACHE_TTL_S = 3600

_ROUTE_CACHE = TTLCache(maxsize=4096, ttl_seconds=ROUTE_CACHE_TTL_S)


class LimitedGraphTransport(GraphTransport):
    def __init__(self, auth: GraphAuth, stats: CrawlStats, limiter: ResourceUnitLimiter, **kwargs: Any) -> None:
        super().__init__(auth, stats, **kwargs)
        self._limiter = limiter

    @property
    def limiter(self) -> ResourceUnitLimiter:
        return self._limiter

    async def get_json(self, url: str) -> dict[str, Any]:
        await self._limiter.acquire(ru_cost("GET", url))
        return await super().get_json(url)

    async def download_to_temp(self, drive_id: str, item_id: str, name: str, *, max_bytes: int) -> Any:
        await self._limiter.acquire(1)
        return await super().download_to_temp(drive_id, item_id, name, max_bytes=max_bytes)

    def _classify(self, resp: Any, attempt: int, throttle_wait: float, refreshed: bool) -> tuple[str, float]:
        action, wait = super()._classify(resp, attempt, throttle_wait, refreshed)
        if resp.status_code == 429:
            self._limiter.on_throttle(self._retry_after(resp, attempt))
        return action, wait


@dataclass
class _Route:
    ctx: _ScopeContext
    target: DriveTarget
    delete_target: DriveTarget
    excluded_folder_ids: tuple[str, ...] = ()

    @property
    def whole_drive(self) -> bool:
        return self.target.root_item_id is None

    @property
    def folder_ids(self) -> list[str]:
        return [self.target.root_item_id] if self.target.root_item_id else []


@dataclass(frozen=True)
class _PeerScope:
    folder_id: str | None
    excluded_folder_ids: tuple[str, ...] = ()


@dataclass
class _Peer:
    connection_id: str
    kinds: list[str]
    folders: dict[str, list[_PeerScope]]


@dataclass
class _Run:
    connection: dict[str, Any]
    connection_id: str
    drive_id: str
    epoch: int
    state: dict[str, Any]
    stats: CrawlStats
    transport: LimitedGraphTransport
    ingestor: _Ingestor
    parents: ParentSource
    routes: list[_Route]
    deadline: _Deadline
    convert_pool: _ConvertProcessPool
    concurrency: int
    max_file_mb: int
    anonymization_key: bytes | None
    detector: Any
    shard_key: str
    peers: tuple[_Peer, ...] = ()
    own: _Peer | None = None
    bindings_written: int = 0
    unresolved: int = 0
    pages: int = 0
    rows: int = 0

    def save(self) -> None:
        save_state(self.connection_id, self.state, shard_key=self.shard_key)


def _running_crawl(connection_id: str) -> dict[str, Any] | None:
    try:
        return extraction_runs_repo().get_running(connection_id)
    except RequiresPostgresBackend:
        return None


def _progress(run: _Run) -> dict[str, Any]:
    stats = run.stats
    elapsed = time.monotonic() - stats.started
    return {
        "pages": run.pages,
        "rows": run.rows,
        "new": stats.new,
        "changed": stats.changed,
        "deleted": stats.deleted,
        "errors": stats.errors,
        "unresolved": run.unresolved,
        "parent_lookups": run.parents.lookups,
        "downloads": stats.downloads,
        "mb": stats.bytes_downloaded // (1024 * 1024),
        "requests": stats.requests,
        "http_429": stats.http_429,
        "throttle_wait_s": round(stats.throttle_wait_s),
        "retry_wait_s": round(stats.retry_wait_s),
        "item_s": round(stats.item_seconds),
        "max_in_flight": stats.max_in_flight,
        "convert_failed": stats.convert_failed,
        "files_per_min": round((stats.new + stats.changed) * 60 / max(elapsed, 1), 1),
        "elapsed_s": round(elapsed),
    }


def _log(run: _Run, event: str, level: int = logging.INFO, **fields: Any) -> None:
    log_event(run.connection_id, run.drive_id, event, level, **fields)


def _crawl_kinds(connection_id: str) -> list[str]:
    return ["crawl", *state_store.list_kinds(connection_id, "crawl:")]


def _peer_folders(config: dict[str, Any], drive_id: str) -> dict[str, list[_PeerScope]]:
    folders: dict[str, list[_PeerScope]] = {}
    for scope in config.get("scopes") or []:
        if not isinstance(scope, dict) or not scope.get("source_scope_id") or not scope.get("collection_id"):
            continue
        scope_id = str(scope["source_scope_id"])
        kind = scope_kind(scope_id)
        excluded = _excluded_folder_ids(scope)
        if kind == "folder" and str(scope.get("drive_id") or "") == drive_id:
            folders.setdefault(str(scope["collection_id"]), []).append(_PeerScope(scope_id, excluded))
        elif kind == "site" or scope_id == drive_id:
            folders.setdefault(str(scope["collection_id"]), []).append(_PeerScope(None, excluded))
    for zone in config.get("acl_zones") or []:
        if not isinstance(zone, dict) or not zone.get("collection_id") or not zone.get("zone_item_id"):
            continue
        if str(zone.get("drive_id") or "") == drive_id:
            folders.setdefault(str(zone["collection_id"]), []).append(_PeerScope(str(zone["zone_item_id"])))
    return folders


def _peers(connection_id: str, drive_id: str) -> tuple[_Peer, ...]:
    peers: list[_Peer] = []
    for other in source_connections_repo().list("sharepoint"):
        other_id = str(other["id"])
        folders = _peer_folders(other.get("config") or {}, drive_id)
        if other_id == connection_id or not folders:
            continue
        peers.append(_Peer(other_id, _crawl_kinds(other_id), folders))
    return tuple(peers)


def _peer_tracks(peer: _Peer, stable_id: str) -> bool:
    if state_store.crawl_item_tracked(peer.connection_id, peer.kinds, stable_id):
        return True
    current = _crawl_kinds(peer.connection_id)
    if current == peer.kinds:
        return False
    peer.kinds[:] = current
    return state_store.crawl_item_tracked(peer.connection_id, peer.kinds, stable_id)


async def _tracked_here(run: _Run, stable_id: str) -> bool:
    if stable_id in run.state.get("ctags", {}):
        return True
    return run.own is not None and bool(await _run_blocking(None, _peer_tracks, run.own, stable_id))


def _copy_owner(collection_id: str, stable_id: str) -> tuple[str | None, str | None]:
    file_id = corpus_file_sources_repo().resolve(collection_id, stable_id)
    if not file_id:
        return None, None
    return file_id, sharepoint_acl_repo().binding_owner(file_id)


async def _delete_unshared(run: _Run, collection_id: str, item_id: str) -> bool:
    stable_id = _stable_id(item_id)
    file_id, owner = await _run_blocking(None, _copy_owner, collection_id, stable_id)
    if file_id is None:
        return False
    if owner != run.connection_id and not await _tracked_here(run, stable_id):
        return False
    for peer in run.peers:
        if not await _peer_covers(run, peer.folders.get(collection_id, []), item_id):
            continue
        if owner in (None, peer.connection_id) or await _run_blocking(None, _peer_tracks, peer, stable_id):
            logger.info(
                "sharepoint content delta: kept %s in %s, connection %s still covers it",
                stable_id,
                collection_id,
                peer.connection_id,
            )
            return False
    return bool(await _run_blocking(None, run.ingestor.delete, collection_id, stable_id))


def _stable_id(item_id: str) -> str:
    return f"{GRAPH_STABLE_ID_PREFIX}{item_id}"


def _parent_id(row: dict[str, Any]) -> str | None:
    reference = row.get("parentReference")
    parent = reference.get("id") if isinstance(reference, dict) else None
    return parent if isinstance(parent, str) and parent else None


def _scope_key(connection_id: str, drive_id: str, scope: dict[str, Any]) -> str:
    digest = hashlib.sha256(json.dumps(scope, sort_keys=True, default=str).encode()).hexdigest()
    return f"{connection_id}|{drive_id}|{digest}"


async def _resolve_scope(
    key: str, drive_id: str, scope: dict[str, Any], transport: LimitedGraphTransport
) -> tuple[list[DriveTarget], _ExclusionIndex]:
    cached = _ROUTE_CACHE.get(key)
    if cached is not None:
        return cached
    targets = [t for t in await _drive_targets(transport, scope) if t.drive_id == drive_id]
    exclusions = await _excluded_path_prefixes(transport, scope) if targets else _ExclusionIndex()
    _ROUTE_CACHE.set(key, (targets, exclusions))
    return targets, exclusions


async def _build_routes(
    connection: dict[str, Any], drive_id: str, transport: LimitedGraphTransport, stored_matches: Any
) -> list[_Route]:
    connection_id = str(connection["id"])
    scopes = [
        scope
        for scope in (connection.get("config") or {}).get("scopes") or []
        if isinstance(scope, dict) and scope.get("source_scope_id") and scope.get("collection_id")
    ]
    routes: list[_Route] = []
    for scope in scopes:
        scope_id = str(scope["source_scope_id"])
        kind = scope_kind(scope_id)
        if kind == "drive" and scope_id != drive_id:
            continue
        if kind == "folder" and str(scope.get("drive_id") or "") != drive_id:
            continue
        targets, exclusions = await _resolve_scope(
            _scope_key(connection_id, drive_id, scope), drive_id, scope, transport
        )
        if not targets:
            continue
        min_modified, _source = resolve_min_modified(connection, scope=scope)
        ctx = _ScopeContext(
            connection_id=connection_id,
            source_scope_id=scope_id,
            collection_id=str(scope["collection_id"]),
            anonymize=bool(scope.get("anonymize")),
            preparation_profile=scope.get("preparation_profile") or "default",
            preparation_revision=scope.get("preparation_revision") or "",
            exclusions=exclusions,
            zone_routes_by_drive=await _zone_routes_for_scope(transport, connection, scope),
            min_modified=min_modified,
            legacy_ctags={},
            stored_ctag_matches=stored_matches,
        )
        for target in targets:
            routes.append(
                _Route(
                    ctx=ctx,
                    target=target,
                    delete_target=DriveTarget(drive_id=drive_id, drive_name=None),
                    excluded_folder_ids=_excluded_folder_ids(scope),
                )
            )
    return routes


def _excluded_folder_ids(scope: dict[str, Any]) -> tuple[str, ...]:
    if scope.get("include_excluded_subtrees"):
        return ()
    entries = scope.get("excluded_subtrees")
    if not isinstance(entries, list):
        return ()
    return tuple(
        str(entry["item_id"])
        for entry in entries
        if isinstance(entry, dict) and entry.get("kind") != "file" and entry.get("item_id")
    )


async def _scope_verdict(
    run: _Run, item_id: str, folder_ids: list[str], whole_drive: bool, excluded_folder_ids: tuple[str, ...]
) -> bool | None:
    verdict = await run.parents.in_scope(item_id, folder_ids, whole_drive=whole_drive)
    if verdict is not True or not excluded_folder_ids:
        return verdict
    excluded = await run.parents.in_scope(item_id, excluded_folder_ids, whole_drive=False)
    if excluded is None:
        return None
    return not excluded


async def _route_verdict(run: _Run, route: _Route, item_id: str) -> bool | None:
    return await _scope_verdict(run, item_id, route.folder_ids, route.whole_drive, route.excluded_folder_ids)


async def _peer_covers(run: _Run, scopes: list[_PeerScope], item_id: str) -> bool:
    for scope in scopes:
        folder_ids = [scope.folder_id] if scope.folder_id else []
        verdict = await _scope_verdict(run, item_id, folder_ids, scope.folder_id is None, scope.excluded_folder_ids)
        if verdict is not False:
            return True
    return False


def _candidate_collections(routes: list[_Route], drive_id: str) -> list[str]:
    return list(dict.fromkeys(c for route in routes for c in route.ctx.candidate_collection_ids(drive_id)))


def _corpus_file_ids(route: _Route, drive_id: str, item_id: str) -> list[str]:
    sources = corpus_file_sources_repo()
    found = (sources.resolve(c, _stable_id(item_id)) for c in route.ctx.candidate_collection_ids(drive_id))
    return list(dict.fromkeys(f for f in found if f))


async def _bind_ingested(run: _Run, route: _Route, rows: list[dict[str, Any]], before: dict[str, Any]) -> None:
    ctags = run.state["ctags"]
    bindings: list[UnverifiedBinding] = []
    for row in rows:
        item_id = str(row["id"])
        current = ctags.get(_stable_id(item_id))
        if not current or current == before.get(item_id):
            continue
        for file_id in await _run_blocking(None, _corpus_file_ids, route, run.drive_id, item_id):
            bindings.append(UnverifiedBinding(file_id, item_id, _parent_id(row)))
    if bindings:
        run.bindings_written += await _run_blocking(
            None, sharepoint_acl_repo().upsert_unverified_bindings, run.connection_id, run.drive_id, bindings
        )


async def _process_for_route(run: _Run, route: _Route, rows: list[dict[str, Any]]) -> None:
    ctags = run.state["ctags"]
    before = {str(row["id"]): ctags.get(_stable_id(str(row["id"]))) for row in rows}
    await _process_page(
        rows,
        target=route.target,
        ctx=route.ctx,
        transport=run.transport,
        ingestor=run.ingestor,
        state=run.state,
        stats=run.stats,
        max_file_mb=run.max_file_mb,
        anonymization_key=run.anonymization_key,
        detector=run.detector,
        deadline=run.deadline,
        concurrency=run.concurrency,
        convert_pool=run.convert_pool,
    )
    await _bind_ingested(run, route, rows, before)


async def _delete_everywhere(run: _Run, item_id: str, *, reconciled: bool) -> None:
    stable_id = _stable_id(item_id)
    deleted = False
    for collection_id in _candidate_collections(run.routes, run.drive_id):
        if await _delete_unshared(run, collection_id, item_id):
            deleted = True
    if deleted:
        run.stats.add(**{"reconciled_deleted" if reconciled else "deleted": 1})
    with _state_lock:
        run.state["ctags"].pop(stable_id, None)
        run.state.setdefault("failed_items", {}).pop(stable_id, None)


def _collections_left(run: _Run, verdicts: list[bool | None]) -> list[str]:
    kept = {
        c
        for route, v in zip(run.routes, verdicts)
        if v is not False
        for c in route.ctx.candidate_collection_ids(run.drive_id)
    }
    gone = (
        c
        for route, v in zip(run.routes, verdicts)
        if v is False
        for c in route.ctx.candidate_collection_ids(run.drive_id)
    )
    return [c for c in dict.fromkeys(gone) if c not in kept]


async def _delete_from(run: _Run, item_id: str, collections: list[str]) -> None:
    for collection_id in collections:
        if await _delete_unshared(run, collection_id, item_id):
            run.stats.add(deleted=1)


async def _route_page(run: _Run, rows: list[dict[str, Any]]) -> None:
    for row in rows:
        run.parents.learn(str(row["id"]), _parent_id(row), is_root=row.get("root") is not None)
    deleted = [row for row in rows if row.get("deleted")]
    assigned: list[list[dict[str, Any]]] = [[] for _ in run.routes]
    outside: list[dict[str, Any]] = []
    left: list[tuple[str, list[str]]] = []
    for row in rows:
        if row.get("deleted") or "file" not in row:
            continue
        verdicts = [await _route_verdict(run, route, str(row["id"])) for route in run.routes]
        for index, verdict in enumerate(verdicts):
            if verdict is True:
                assigned[index].append(row)
        if True in verdicts:
            left.append((str(row["id"]), _collections_left(run, verdicts)))
            continue
        if None in verdicts:
            run.unresolved += 1
            continue
        outside.append(row)
    if deleted:
        for route in run.routes:
            await _process_page(
                deleted,
                target=route.delete_target,
                ctx=route.ctx,
                transport=run.transport,
                ingestor=run.ingestor,
                state=run.state,
                stats=run.stats,
                max_file_mb=run.max_file_mb,
                anonymization_key=run.anonymization_key,
                detector=run.detector,
                deadline=run.deadline,
                concurrency=run.concurrency,
                convert_pool=run.convert_pool,
            )
    for route, route_rows in zip(run.routes, assigned):
        if route_rows:
            await _process_for_route(run, route, route_rows)
    for item_id, collections in left:
        await _delete_from(run, item_id, collections)
    for row in outside:
        await _delete_everywhere(run, str(row["id"]), reconciled=False)
    run.convert_pool.repair()


async def _remove_absent(run: _Run, listed: set[str]) -> bool:
    bound = await _run_blocking(None, sharepoint_acl_repo().bound_items, run.connection_id, run.drive_id)
    errors_before = run.parents.lookup_errors
    complete = True
    for item_id in sorted(set(bound) - listed):
        run.deadline.check()
        verdicts = [
            await run.parents.in_scope(item_id, route.folder_ids, whole_drive=route.whole_drive) for route in run.routes
        ]
        if any(v is not False for v in verdicts):
            complete = complete and True in verdicts
            continue
        await _delete_everywhere(run, item_id, reconciled=True)
    return complete and run.parents.lookup_errors == errors_before


def first_listing_cursor(drive_id: str) -> str:
    return f"{DriveTarget(drive_id=drive_id, drive_name=None).delta_url}?$top={_DELTA_PAGE_SIZE}"


async def _read_feed(run: _Run, cursor: str | None) -> bool:
    repo = sharepoint_drive_sync_repo()
    base = first_listing_cursor(run.drive_id)
    listing = cursor is None
    url: str | None = cursor or base
    listed: set[str] = set()
    while url:
        run.deadline.check()
        try:
            page = await run.transport.get_json(url)
        except GraphGone:
            if listing:
                raise
            _log(run, "cursor reset", logging.WARNING, reason="graph_gone", **_progress(run))
            repo.on_gone(run.connection_id, run.drive_id, Stream.CONTENT, run.epoch, None)
            run.stats.add(delta_resyncs=1)
            listing, url = True, base
            listed.clear()
            continue
        rows = [row for row in page.get("value", []) if isinstance(row, dict) and row.get("id")]
        if listing:
            listed.update(str(row["id"]) for row in rows)
        await _route_page(run, rows)
        _maybe_stream_facts_extraction(run.connection_id, run.stats)
        run.pages += 1
        run.rows += len(rows)
        if run.pages == 1 or run.pages % PROGRESS_LOG_EVERY_PAGES == 0:
            _log(run, "page done", listing=listing, **_progress(run))
        with _state_lock:
            run.save()
        delta_link = page.get("@odata.deltaLink")
        next_link = page.get("@odata.nextLink")
        if delta_link:
            if listing and not await _remove_absent(run, listed):
                with _state_lock:
                    run.save()
                return False
            repo.advance_stream_cursor(
                run.connection_id, run.drive_id, Stream.CONTENT, run.epoch, _require_graph_url(str(delta_link))
            )
            url = None
        else:
            url = _require_graph_url(str(next_link)) if next_link else None
            if url and not listing:
                repo.advance_stream_cursor(run.connection_id, run.drive_id, Stream.CONTENT, run.epoch, url)
    return True


def retry_replay_budget_s() -> int:
    from app.instance_config import get_value

    value = get_value("extraction", "retry_replay_budget_s", default=RETRY_REPLAY_BUDGET_S)
    try:
        resolved = int(value)
    except (TypeError, ValueError, OverflowError):
        return RETRY_REPLAY_BUDGET_S
    return resolved if resolved > 0 else RETRY_REPLAY_BUDGET_S


def _routes_with_failures(run: _Run) -> list[_Route]:
    oldest: dict[str, str] = {}
    for entry in (run.state.get("failed_items") or {}).values():
        attempted = str(entry.get("last_failed_at") or "")
        key = str(entry.get("state_key"))
        oldest[key] = min(attempted, oldest.get(key, attempted))
    return sorted(
        (route for route in run.routes if route.target.state_key in oldest), key=lambda r: oldest[r.target.state_key]
    )


async def _replay_failed(run: _Run) -> None:
    ctags = run.state["ctags"]
    replay_started = time.monotonic()
    limit_s = retry_replay_budget_s()
    if run.deadline.timeout_s > 0:
        limit_s = min(limit_s, run.deadline.timeout_s / 2)
    budget = _Deadline(limit_s)
    time_boxed = False
    for route in _routes_with_failures(run):
        entries = [
            entry["item"]
            for entry in (run.state.get("failed_items") or {}).values()
            if entry.get("state_key") == route.target.state_key and isinstance(entry.get("item"), dict)
        ]
        before = {str(item["id"]): ctags.get(_stable_id(str(item["id"]))) for item in entries}
        try:
            await _retry_failed_items(
                route.target,
                ctx=route.ctx,
                transport=run.transport,
                ingestor=run.ingestor,
                connection_id=run.connection_id,
                state=run.state,
                stats=run.stats,
                max_file_mb=run.max_file_mb,
                anonymization_key=run.anonymization_key,
                detector=run.detector,
                deadline=budget,
                recorder=None,
                convert_pool=run.convert_pool,
                include_given_up=True,
                save_state_fn=run.save,
            )
        except CrawlTimeout:
            time_boxed = True
            with _state_lock:
                run.save()
        await _bind_ingested(run, route, entries, before)
        if time_boxed:
            break
    _log(
        run,
        "replayed failed items",
        failed_items=len(run.state.get("failed_items") or {}),
        time_boxed=time_boxed,
        budget_s=round(budget.timeout_s),
        elapsed_s=round(time.monotonic() - replay_started),
    )


async def _run_rounds(run: _Run, retry_failed: bool) -> dict[str, Any]:
    repo = sharepoint_drive_sync_repo()
    cid, did = run.connection_id, run.drive_id
    _log(
        run,
        "started",
        epoch=run.epoch,
        retry_failed=retry_failed,
        failed_items=len(run.state.get("failed_items") or {}),
        routes=len(run.routes),
        setup_s=round(time.monotonic() - run.stats.started),
        concurrency=run.stats.concurrency,
        concurrency_source=run.stats.concurrency_source,
        max_file_mb=run.max_file_mb,
        timeout_s=round(run.deadline.timeout_s),
    )
    if retry_failed:
        await _replay_failed(run)
    rounds = 0
    complete = True
    while True:
        sync = repo.drive_sync(cid, did)
        if sync is None:
            break
        target_gen = int(sync["requested_gen"])
        if target_gen <= int(sync["content_completed_gen"]):
            break
        _log(
            run,
            "round started",
            mode="resumed_feed" if sync["content_cursor"] else "full_listing",
            backlog_gens=target_gen - int(sync["content_completed_gen"]),
        )
        if not await _read_feed(run, sync["content_cursor"]):
            complete = False
            break
        repo.commit_stream_round(cid, did, Stream.CONTENT, run.epoch, target_gen)
        rounds += 1
    if run.bindings_written:
        repo.request_delta(cid, did)
    if run.stats.new + run.stats.changed > 0:
        _maybe_stream_facts_extraction(cid, run.stats, final=True)
    _log(run, "finished", status="done" if complete else "incomplete", rounds=rounds, **_progress(run))
    return {
        "status": "done" if complete else "incomplete",
        "rounds": rounds,
        "pages": run.pages,
        "unverified_bindings": run.bindings_written,
        "unresolved_rows": run.unresolved,
        "new": run.stats.new,
        "changed": run.stats.changed,
        "deleted": run.stats.deleted,
        "reconciled_deleted": run.stats.reconciled_deleted,
        "errors": run.stats.errors,
    }


async def _activate_stream(
    http: AccessHttp, connection_id: str, drive_id: str, epoch: int, on_seeded: Callable[[], None] | None
) -> None:
    repo = sharepoint_drive_sync_repo()
    cursor = await latest_cursor(http, drive_id, acl=False)
    if cursor:
        repo.advance_stream_cursor(connection_id, drive_id, Stream.CONTENT, epoch, cursor)
    if on_seeded is not None:
        on_seeded()
    sync = repo.drive_sync(connection_id, drive_id) or {}
    repo.commit_stream_round(
        connection_id, drive_id, Stream.CONTENT, epoch, int(sync.get("content_completed_gen") or 0)
    )


async def _execute(
    connection: dict[str, Any],
    drive_id: str,
    epoch: int,
    retry_failed: bool,
    activation: Callable[[], None] | None = None,
    activate: bool = False,
) -> dict[str, Any]:
    connection_id = str(connection["id"])
    settings = resolve_sharepoint_settings(connection)
    cap, configured, source = _resolve_concurrency(None)
    stats = CrawlStats(
        concurrency=cap,
        concurrency_configured=configured,
        concurrency_source=source,
        concurrency_effective_max=cap,
        concurrency_min_target=cap,
    )
    limiter = ResourceUnitLimiter(settings.tenant_id, settings.client_id, share=CONTENT_SHARE)
    auth = GraphAuth(
        acquire=lambda: graph_client.get_app_token(
            settings.tenant_id, settings.client_id, settings.private_key, client_secret=settings.client_secret
        ),
        stats=stats,
    )
    transport = LimitedGraphTransport(auth, stats, limiter)
    shard_key = f"sp-delta:{drive_id}"
    convert_pool = _ConvertProcessPool(
        cap,
        recycle_after_docs=_convert_recycle_after_docs(),
        recycle_rss_bytes=_convert_recycle_rss_bytes(),
        memory_limit_bytes=_convert_child_memory_limit_bytes(),
        timeout_s=_item_timeout_seconds(),
        max_output_bytes=_max_converted_output_bytes(),
        max_rss_bytes=_convert_child_max_rss_bytes(),
        spares_per_slot=_convert_spares_per_slot(),
    )
    convert_pool.start()
    try:
        async with AccessHttp(settings, limiter=limiter, cost=ru_cost) as http:
            if activate:
                await _activate_stream(http, connection_id, drive_id, epoch, activation)
            routes = await _build_routes(connection, drive_id, transport, stored_ctag_matcher(connection_id))
            anonymization_key, detector = resolve_anonymizer([{"anonymize": r.ctx.anonymize} for r in routes])
            folders = await _run_blocking(None, sharepoint_acl_repo().folder_parents, connection_id, drive_id)
            run = _Run(
                connection=connection,
                connection_id=connection_id,
                drive_id=drive_id,
                epoch=epoch,
                state=load_state(connection_id, shard_key=shard_key),
                stats=stats,
                transport=transport,
                ingestor=_Ingestor(),
                parents=ParentSource(http, drive_id, folders, max_lookups=MAX_PARENT_LOOKUPS),
                routes=routes,
                deadline=_Deadline(_timeout_seconds()),
                convert_pool=convert_pool,
                concurrency=cap,
                max_file_mb=_max_file_mb(),
                anonymization_key=anonymization_key,
                detector=detector,
                shard_key=shard_key,
                peers=await _run_blocking(None, _peers, connection_id, drive_id),
                own=_Peer(connection_id, await _run_blocking(None, _crawl_kinds, connection_id), {}),
            )
            try:
                return await _run_rounds(run, retry_failed)
            except CrawlTimeout:
                _log(run, "timed out", logging.WARNING, **_progress(run))
                raise
    finally:
        convert_pool.shutdown()


def run_content_delta(
    connection_id: str,
    drive_id: str,
    *,
    retry_failed: bool = False,
    on_activation: Callable[[], None] | None = None,
) -> dict[str, Any]:
    repo = sharepoint_drive_sync_repo()
    sync = repo.drive_sync(connection_id, drive_id)
    if sync is None or sync["delta_synced_at"] is None or not content_managed(connection_id, drive_id):
        return {"status": "skipped", "reason": "drive_not_managed"}
    connection = source_connections_repo().get(connection_id)
    if connection is None:
        return {"status": "skipped", "reason": "connection_missing"}
    crawl = _running_crawl(connection_id)
    if crawl is not None:
        checkpoint_age = age_seconds(crawl.get("checkpoint_at"))
        crawl_fields = {
            "crawl_run": crawl.get("id"),
            "crawl_phase": crawl.get("phase"),
            "crawl_checkpoint_age_s": checkpoint_age,
        }
        if not is_stalled(checkpoint_age):
            log_event(connection_id, drive_id, "deferred", **crawl_fields)
            return {"status": "deferred", "run_after_s": DEFER_WHILE_CRAWLING_S}
        log_event(connection_id, drive_id, "stalled crawl ignored", logging.WARNING, **crawl_fields)
    epoch = repo.acquire_stream(connection_id, drive_id, Stream.CONTENT)
    try:
        return asyncio.run(
            _execute(connection, drive_id, epoch, retry_failed, on_activation, sync["content_read_at"] is None)
        )
    except LeaseLost:
        log_event(connection_id, drive_id, "lease lost", logging.WARNING)
        return {"status": "lease_lost"}
