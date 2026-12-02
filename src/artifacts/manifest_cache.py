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
    try:
        return _validated(validate)
    finally:
        _record("manifest_cache_miss", started)


def lookup(key: Hashable, generation: int, validate: Callable[[], Manifest]) -> Manifest:
    started = time.perf_counter()
    found = flight = None
    owner = False
    with _lock:
        if _state["generation"] == generation:
            found = _entries.get(key)
            flight = None if found is not None else _flights.get(key)
            owner = found is None and flight is None
            if owner:
                flight = _flights[key] = _Flight()
                _state["running"] += 1
    if found is not None:
        served = copy.deepcopy(found)
        _record("manifest_cache_hit", started)
        return served
    try:
        if flight is None:
            return _validated(validate)
        if owner:
            return _own(key, generation, flight, validate)
        return _join(key, generation, flight, validate)
    finally:
        _record("manifest_cache_miss", started)


def _retire_locked(key: Hashable, flight: _Flight) -> None:
    if _flights.get(key) is flight:
        del _flights[key]
    _state["running"] -= 1
    flight.done.set()


def _settle(key: Hashable, generation: int, flight: _Flight, value: Manifest) -> None:
    kept: Manifest | None = None
    unkept = False
    try:
        kept = copy.deepcopy(value)
    except Exception:
        unkept = True
    finally:
        with _lock:
            try:
                if kept is not None and _state["generation"] == generation:
                    _entries[key] = kept
            except Exception:
                kept = None
                unkept = True
            finally:
                flight.value = kept
                _retire_locked(key, flight)
    if unkept:
        log.warning("artifacts: a validated manifest could not be kept; it is validated again next time")


def _own(key: Hashable, generation: int, flight: _Flight, validate: Callable[[], Manifest]) -> Manifest:
    try:
        value = _validated(validate)
    except BaseException as exc:
        with _lock:
            flight.error = exc
            _retire_locked(key, flight)
        raise
    _settle(key, generation, flight, value)
    return value


def _join(key: Hashable, generation: int, flight: _Flight, validate: Callable[[], Manifest]) -> Manifest:
    started = time.perf_counter()
    if not flight.done.wait(FLIGHT_WAIT_S):
        log.warning("artifacts: a manifest validation did not finish in %ss; validating again", FLIGHT_WAIT_S)
        return _replace_stalled(key, generation, flight, validate)
    if flight.error is not None:
        raise flight.error
    if flight.value is None:
        return _validated(validate)
    served = copy.deepcopy(flight.value)
    _record("manifest_cache_wait", started)
    return served


def _replace_stalled(key: Hashable, generation: int, stalled: _Flight, validate: Callable[[], Manifest]) -> Manifest:
    with _lock:
        _state["running"] += 1
    try:
        value = _validated(validate)
    except BaseException:
        with _lock:
            _state["running"] -= 1
        raise
    _settle(key, generation, stalled, value)
    return value
