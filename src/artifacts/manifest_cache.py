from __future__ import annotations

import copy
import logging
import threading
import time
from collections.abc import Callable, Hashable
from typing import Any

from cachetools import LRUCache

from src.artifacts.queries import Manifest

log = logging.getLogger(__name__)

SWITCH = "artifact_live_direct"
MAX_ENTRIES = 256
MAX_FLIGHTS = 64
MAX_CATALOGS = 16
FINGERPRINT_TTL_S = 30.0

_clock: Callable[[], float] = time.monotonic


class _Flight:
    __slots__ = ("done", "error", "value")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.value: Manifest | None = None
        self.error: BaseException | None = None


_lock = threading.Lock()
_entries: LRUCache = LRUCache(maxsize=MAX_ENTRIES)
_flights: dict[Hashable, _Flight] = {}
_snapshots: LRUCache = LRUCache(maxsize=MAX_CATALOGS)
_state: dict[str, Any] = {"generation": 0, "observed": None}


def _record(phase: str, started: float) -> None:
    from app.observability.metrics import record_artifact_live_phase

    record_artifact_live_phase(phase, time.perf_counter() - started)


def _reset_locked() -> None:
    _state["generation"] += 1
    _entries.clear()
    _flights.clear()
    _snapshots.clear()


def clear() -> None:
    with _lock:
        _reset_locked()


def enabled() -> bool:
    from app import switches

    try:
        on = bool(switches.switch_value(SWITCH))
    except Exception:
        log.warning("artifacts: could not read the %s switch; validating every manifest", SWITCH, exc_info=True)
        on = False
    with _lock:
        if _state["observed"] is not on:
            _state["observed"] = on
            _reset_locked()
    return on


def identity(source: object) -> Hashable:
    from src.request_memo import store_identity
    from src.table_registry_read_scope import unscoped

    return store_identity(unscoped(source))


def remote_snapshot(namespace: Hashable, read: Callable[[], Any]) -> tuple[list[dict[str, Any]], str]:
    from src.artifacts.queries import remote_catalog_snapshot

    now = _clock()
    with _lock:
        generation = _state["generation"]
        held = _snapshots.get(namespace)
        if held is not None and held[0] > now:
            return held[1], held[2]
    rows, fingerprint = remote_catalog_snapshot(read())
    with _lock:
        if _state["generation"] == generation:
            _snapshots[namespace] = (now + FINGERPRINT_TTL_S, rows, fingerprint)
    return rows, fingerprint


def settings_key() -> tuple[Any, ...]:
    from src import sql_length
    from src.artifacts import reader_params

    return (
        sql_length.max_sql_bytes(),
        sql_length.max_inspected_sql_bytes(),
        reader_params.declared_cap(),
        reader_params.today().isoformat(),
    )


def lookup(key: Hashable, validate: Callable[[], Manifest]) -> Manifest:
    started = time.perf_counter()
    with _lock:
        generation = _state["generation"]
        found = _entries.get(key)
        flight = None if found is not None else _flights.get(key)
        owner = found is None and flight is None and len(_flights) < MAX_FLIGHTS
        if owner:
            flight = _flights[key] = _Flight()
    if found is not None:
        served = copy.deepcopy(found)
        _record("manifest_cache_hit", started)
        return served
    if flight is None:
        value = validate()
        _record("manifest_validate", started)
        return value
    if not owner:
        flight.done.wait()
        if flight.error is not None:
            raise flight.error
        assert flight.value is not None
        served = copy.deepcopy(flight.value)
        _record("manifest_cache_wait", started)
        return served
    try:
        value = validate()
    except BaseException as exc:
        with _lock:
            flight.error = exc
            if _flights.get(key) is flight:
                del _flights[key]
            flight.done.set()
        raise
    kept = copy.deepcopy(value)
    with _lock:
        flight.value = kept
        if _state["generation"] == generation:
            _entries[key] = kept
        if _flights.get(key) is flight:
            del _flights[key]
        flight.done.set()
    _record("manifest_validate", started)
    return value
