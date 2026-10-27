from __future__ import annotations

import logging
import threading
import time
from typing import Any

import sqlalchemy as sa

from src.db_pg import get_engine
from src.sharepoint_access.predicate import scope_probe_sql
from src.sharepoint_access.scope import ReadScope

logger = logging.getLogger(__name__)

PROBE_TIMEOUT_MS = 5_000
CACHE_TTL_SECONDS = 60.0
CACHE_MAX_ENTRIES = 1024

ScopeIndex = dict[str, list[tuple[dict[str, Any], dict[str, Any]]]]

_lock = threading.Lock()
_cache: dict[tuple, tuple[float, frozenset[int]]] = {}


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _probe(scope: dict[str, Any]) -> tuple[str, str] | None:
    from connectors.sharepoint.drive_paths import scope_kind
    from connectors.sharepoint.listing_reconcile import SCOPE_REL_ROOT_KEY

    source_scope_id = str(scope.get("source_scope_id") or "")
    kind = scope_kind(source_scope_id)
    if kind == "drive":
        return source_scope_id, "%"
    if kind == "site":
        return None
    rel_root = scope.get(SCOPE_REL_ROOT_KEY)
    drive_id = scope.get("drive_id")
    if rel_root is None or not drive_id:
        return None
    rel_root = str(rel_root).strip("/")
    pattern = f"{_escape_like(rel_root)}/%" if rel_root else "%"
    return str(drive_id), pattern


def _readable_probe_positions(
    reader: ReadScope, collection_id: str, probes: list[tuple[str, str]]
) -> frozenset[int] | None:
    files = reader.readable_files("f")
    params = {
        **files.params,
        "cid": collection_id,
        "idx": list(range(len(probes))),
        "drive": [probe[0] for probe in probes],
        "pattern": [probe[1] for probe in probes],
    }
    try:
        with get_engine().connect() as conn:
            reader.tune_search_connection(conn)
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {PROBE_TIMEOUT_MS}"))
            rows = conn.execute(sa.text(scope_probe_sql(files.text)), params)
            return frozenset(row[0] for row in rows)
    except sa.exc.DBAPIError as exc:
        logger.warning("source scopes of %s hidden, readable-scope probe failed: %s", collection_id, exc)
        return None


def _cached_probe_positions(reader: ReadScope, collection_id: str, probes: list[tuple[str, str]]) -> frozenset[int]:
    key = (collection_id, reader.readable_sets.set_ids, tuple(probes))
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit is not None and hit[0] > now:
            return hit[1]
    positions = _readable_probe_positions(reader, collection_id, probes)
    if positions is None:
        return frozenset()
    with _lock:
        if len(_cache) >= CACHE_MAX_ENTRIES:
            _cache.clear()
        _cache[key] = (now + CACHE_TTL_SECONDS, positions)
    return positions


def invalidate() -> None:
    with _lock:
        _cache.clear()


def hidden_scope_keys(reader: ReadScope, index: ScopeIndex) -> frozenset[tuple[str, str]]:
    hidden: set[tuple[str, str]] = set()
    accessible = reader.accessible_collection_ids
    for collection_id, members in index.items():
        scopes = [
            scope for connection, scope in members if (connection.get("source_type") or "").strip() == "sharepoint"
        ]
        scope_ids = [str(scope.get("source_scope_id") or "") for scope in scopes]
        probes = [(scope_id, _probe(scope)) for scope_id, scope in zip(scope_ids, scopes, strict=True)]
        mappable = [(scope_id, probe) for scope_id, probe in probes if probe is not None]
        readable_ids: set[str] = set()
        if mappable and (accessible is None or collection_id in accessible):
            positions = _cached_probe_positions(reader, collection_id, [probe for _id, probe in mappable])
            readable_ids = {mappable[position][0] for position in positions}
        hidden.update((collection_id, scope_id) for scope_id in scope_ids if scope_id not in readable_ids)
    return frozenset(hidden)
