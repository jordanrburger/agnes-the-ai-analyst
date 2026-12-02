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
MAX_CATALOGS = 16
FINGERPRINT_TTL_S = 30.0
FLIGHT_WAIT_S = 120.0
MAX_REENTRIES = 2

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
_state: dict[str, Any] = {"generation": 0, "observed": None, "running": 0}


def _record(phase: str, started: float) -> None:
    from app.observability.metrics import record_artifact_live_phase

    record_artifact_live_phase(phase, time.perf_counter() - started)


def _reset_locked() -> None:
    _state["generation"] += 1
    _entries.clear()
    for flight in _flights.values():
        flight.done.set()
    _flights.clear()
    _snapshots.clear()


def clear() -> None:
    with _lock:
        _reset_locked()


def _config_revision() -> Hashable:
    try:
        from app.instance_config import config_revision

        return config_revision()
    except Exception:
        log.warning("artifacts: could not read the configuration revision", exc_info=True)
        return None


def admit() -> int | None:
    from app import switches

    try:
        on = bool(switches.switch_value(SWITCH))
    except Exception:
        log.warning("artifacts: could not read the %s switch; validating every manifest", SWITCH, exc_info=True)
        on = False
    observed = (on, _config_revision())
    with _lock:
        if _state["observed"] != observed:
            _state["observed"] = observed
            _reset_locked()
        return _state["generation"] if on else None


def enabled() -> bool:
    return admit() is not None


def in_flight() -> int:
    with _lock:
        return int(_state["running"])


def identity(source: object) -> Hashable:
    from src.request_memo import store_identity
    from src.table_registry_read_scope import unscoped

    return store_identity(unscoped(source))


def remote_snapshot(namespace: Hashable, read: Callable[[], Any], generation: int) -> tuple[list[dict[str, Any]], str]:
    from src.artifacts.queries import remote_catalog_snapshot

    now = _clock()
    with _lock:
        held = _snapshots.get(namespace) if _state["generation"] == generation else None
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


def _validated(validate: Callable[[], Manifest]) -> Manifest:
    started = time.perf_counter()
    try:
        return validate()
    except BaseException:
        _record("manifest_validate_failed", started)
        raise
    finally:
        _record("manifest_validate", started)


def uncached(validate: Callable[[], Manifest]) -> Manifest:
    started = time.perf_counter()
    with _lock:
        _state["running"] += 1
    try:
        return _counted(validate)
    finally:
        _record("manifest_cache_miss", started)


def lookup(key: Hashable, generation: int, validate: Callable[[], Manifest]) -> Manifest:
    started = time.perf_counter()
    deadline = time.monotonic() + FLIGHT_WAIT_S
    reentries = 0
    while True:
        found = flight = None
        owner = False
        exhausted = reentries > MAX_REENTRIES or time.monotonic() >= deadline
        with _lock:
            if not exhausted and _state["generation"] == generation:
                found = _entries.get(key)
                flight = None if found is not None else _flights.get(key)
                owner = found is None and flight is None
                if owner:
                    flight = _flights[key] = _Flight()
            if owner or (found is None and flight is None):
                _state["running"] += 1
        if found is not None:
            served = copy.deepcopy(found)
            _record("manifest_cache_hit", started)
            return served
        if flight is None:
            try:
                return _counted(validate)
            finally:
                _record("manifest_cache_miss", started)
        if owner:
            try:
                return _own(key, generation, flight, validate)
            finally:
                _record("manifest_cache_miss", started)
        served = _await(key, flight, max(0.0, deadline - time.monotonic()))
        if served is not None:
            _record("manifest_cache_wait", started)
            _record("manifest_cache_miss", started)
            return served
        reentries += 1


def _counted(validate: Callable[[], Manifest]) -> Manifest:
    try:
        return _validated(validate)
    finally:
        with _lock:
            _state["running"] -= 1


def _own(key: Hashable, generation: int, flight: _Flight, validate: Callable[[], Manifest]) -> Manifest:
    try:
        value = _validated(validate)
    except BaseException as exc:
        with _lock:
            _state["running"] -= 1
            if _flights.get(key) is flight:
                del _flights[key]
                flight.error = exc
                flight.done.set()
        raise
    kept: Manifest | None = None
    unkept = False
    try:
        kept = copy.deepcopy(value)
    except Exception:
        unkept = True
    finally:
        with _lock:
            _state["running"] -= 1
            if _flights.get(key) is flight:
                del _flights[key]
                try:
                    if kept is not None and _state["generation"] == generation:
                        _entries[key] = kept
                except Exception:
                    kept = None
                    unkept = True
                finally:
                    flight.value = kept
                    flight.done.set()
    if unkept:
        log.warning("artifacts: a validated manifest could not be kept; it is validated again next time")
    return value


def _await(key: Hashable, flight: _Flight, timeout: float) -> Manifest | None:
    if not flight.done.wait(timeout):
        log.warning("artifacts: a manifest validation did not finish in %ss; starting a new one", FLIGHT_WAIT_S)
        with _lock:
            if _flights.get(key) is flight:
                del _flights[key]
                flight.done.set()
        return None
    if flight.error is not None:
        raise flight.error
    if flight.value is None:
        return None
    return copy.deepcopy(flight.value)
