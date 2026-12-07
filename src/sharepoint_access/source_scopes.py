from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa

from src.db_pg import get_engine
from src.sharepoint_access.predicate import scope_probe_sql
from src.sharepoint_access.scope import ReadScope

logger = logging.getLogger(__name__)

PROBE_TIMEOUT_MS = 20_000
CACHE_TTL_SECONDS = 60.0
FAILURE_TTL_SECONDS = 60.0
CACHE_MAX_ENTRIES = 1024

Probe = tuple[str, int, str]

_lock = threading.Lock()
_cache: dict[tuple, tuple[float, frozenset[Probe]]] = {}
_flights: dict[tuple, tuple[threading.Lock, list[int]]] = {}
_generation = 0


def _probe(scope: dict[str, Any]) -> Probe | None:
    from connectors.sharepoint.listing_reconcile import feeding_scope

    feeding = feeding_scope(scope)
    if feeding.drive_id is None or feeding.root_path is None:
        return None
    root = feeding.root_path.strip("/")
    return feeding.drive_id, len(root.split("/")) if root else 0, root.casefold()


def _readable_probes(reader: ReadScope, collection_id: str, probes: list[Probe]) -> frozenset[Probe] | None:
    params = {
        "cid": collection_id,
        "drives": sorted({probe[0] for probe in probes}),
        "depths": sorted({probe[1] for probe in probes}),
    }
    try:
        files = reader.readable_files("f")
        with get_engine().connect() as conn:
            reader.tune_search_connection(conn)
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {PROBE_TIMEOUT_MS}"))
            rows = conn.execute(sa.text(scope_probe_sql(files.text)), {**files.params, **params})
            return frozenset((row[0], row[1], row[2].casefold()) for row in rows)
    except sa.exc.DBAPIError:
        logger.warning("source scopes of %s hidden, readable-scope probe failed", collection_id, exc_info=True)
        return None


def _fresh(key: tuple) -> frozenset[Probe] | None:
    with _lock:
        hit = _cache.get(key)
    return hit[1] if hit is not None and hit[0] > time.monotonic() else None


@contextmanager
def _single_flight(key: tuple) -> Iterator[None]:
    with _lock:
        lock, holders = _flights.setdefault(key, (threading.Lock(), [0]))
        holders[0] += 1
    try:
        with lock:
            yield
    finally:
        with _lock:
            holders[0] -= 1
            if holders[0] == 0:
                _flights.pop(key, None)


def _cached_readable_probes(reader: ReadScope, collection_id: str, probes: list[Probe]) -> frozenset[Probe]:
    files = reader.readable_files("f")
    fingerprint = hashlib.blake2b(repr((files.text, files.params)).encode(), digest_size=16).hexdigest()
    key = (collection_id, fingerprint, frozenset(probes))
    cached = _fresh(key)
    if cached is not None:
        return cached
    with _single_flight(key):
        cached = _fresh(key)
        if cached is not None:
            return cached
        with _lock:
            generation = _generation
        probed = _readable_probes(reader, collection_id, probes)
        readable = probed if probed is not None else frozenset()
        ttl = CACHE_TTL_SECONDS if probed is not None else FAILURE_TTL_SECONDS
        with _lock:
            if generation == _generation:
                if len(_cache) >= CACHE_MAX_ENTRIES:
                    _cache.clear()
                _cache[key] = (time.monotonic() + ttl, readable)
    return readable


def invalidate() -> None:
    global _generation
    with _lock:
        _generation += 1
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
