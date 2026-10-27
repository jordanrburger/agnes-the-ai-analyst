from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa

from src.db_pg import get_engine
from src.sharepoint_access.predicate import scope_probe_sql
from src.sharepoint_access.scope import ReadScope

logger = logging.getLogger(__name__)

PROBE_TIMEOUT_MS = 5_000
CACHE_TTL_SECONDS = 60.0
CACHE_MAX_ENTRIES = 1024

Probe = tuple[str, str]

_lock = threading.Lock()
_cache: dict[tuple, tuple[float, frozenset[Probe]]] = {}


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _probe(scope: dict[str, Any]) -> Probe | None:
    from connectors.sharepoint.listing_reconcile import feeding_scope

    feeding = feeding_scope(scope)
    if feeding.drive_id is None or feeding.root_path is None:
        return None
    root = feeding.root_path.strip("/")
    return feeding.drive_id, (f"{_escape_like(root)}/%" if root else "%")


def _readable_probes(reader: ReadScope, collection_id: str, probes: list[Probe]) -> frozenset[Probe] | None:
    files = reader.readable_files("f")
    params = {
        **files.params,
        "cid": collection_id,
        "drive": [probe[0] for probe in probes],
        "pattern": [probe[1] for probe in probes],
    }
    try:
        with get_engine().connect() as conn:
            reader.tune_search_connection(conn)
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {PROBE_TIMEOUT_MS}"))
            rows = conn.execute(sa.text(scope_probe_sql(files.text)), params)
            return frozenset((row[0], row[1]) for row in rows)
    except sa.exc.DBAPIError:
        logger.warning("source scopes of %s hidden, readable-scope probe failed", collection_id, exc_info=True)
        return None


def _cached_readable_probes(reader: ReadScope, collection_id: str, probes: list[Probe]) -> frozenset[Probe]:
    key = (collection_id, reader.readable_sets.set_ids, frozenset(probes))
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit is not None and hit[0] > now:
            return hit[1]
    readable = _readable_probes(reader, collection_id, probes)
    if readable is None:
        return frozenset()
    with _lock:
        if len(_cache) >= CACHE_MAX_ENTRIES:
            _cache.clear()
        _cache[key] = (now + CACHE_TTL_SECONDS, readable)
    return readable


def invalidate() -> None:
    with _lock:
        _cache.clear()


def hidden_scope_ids(
    reader: ReadScope, collection_id: str, members: Iterable[tuple[dict[str, Any], dict[str, Any]]]
) -> frozenset[str]:
    scopes = [scope for connection, scope in members if (connection.get("source_type") or "").strip() == "sharepoint"]
    probed = [(str(scope.get("source_scope_id") or ""), _probe(scope)) for scope in scopes]
    probes = [probe for _scope_id, probe in probed if probe is not None]
    accessible = reader.accessible_collection_ids
    readable = (
        _cached_readable_probes(reader, collection_id, probes)
        if probes and (accessible is None or collection_id in accessible)
        else frozenset()
    )
    return frozenset(scope_id for scope_id, probe in probed if probe not in readable)
