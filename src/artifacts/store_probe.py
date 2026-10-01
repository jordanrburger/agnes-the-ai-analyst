from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from src.artifacts.store import ArtifactsStoreUnavailable, resolve_store

if TYPE_CHECKING:
    from app.instance_config import ArtifactsStoreCredentials
    from src.object_store import ObjectStore

PROBE_TIMEOUT_S = 5.0
PROBE_CACHE_TTL_S = 45.0
_MAX_ERROR_CHARS = 200

_lock = threading.Lock()
_cached: dict[str, Any] | None = None
_cached_at = 0.0
_cached_key: tuple | None = None


def _describe_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"[:_MAX_ERROR_CHARS]


def _result(snapshot: Any, *, ok: bool, error: str | None, started: float) -> dict[str, Any]:
    settings = dict(snapshot.settings) if snapshot is not None else {}
    return {
        "ok": ok,
        "backend": snapshot.backend if snapshot is not None else None,
        "endpoint": settings.get("endpoint_url"),
        "bucket": settings.get("bucket"),
        "credential_source": snapshot.credentials.source if snapshot is not None else "none",
        "error": error,
        "latency_ms": int((time.monotonic() - started) * 1000),
    }


def probe_store(open_store: Callable[[dict, ArtifactsStoreCredentials], ObjectStore] | None = None) -> dict[str, Any]:
    started = time.monotonic()
    snapshot = None
    try:
        snapshot, backend = resolve_store()
        if snapshot.credentials.source == "invalid":
            return _result(
                snapshot, ok=False, error="object-store credentials are incomplete or unreadable", started=started
            )
        settings = {**dict(snapshot.settings), "timeout_s": PROBE_TIMEOUT_S}
        store = (open_store or backend.build)(settings, snapshot.credentials)
        next(iter(store.list_keys("")), None)
        result = _result(snapshot, ok=True, error=None, started=started)
        identity = getattr(store, "identity", None)
        if isinstance(identity, str) and identity:
            result["credential_source"] = f"adc:{identity}"
        return result
    except Exception as exc:  # noqa: BLE001
        return _result(snapshot, ok=False, error=_describe_error(exc), started=started)


def _cache_key() -> tuple | None:
    try:
        snapshot, _ = resolve_store()
    except ArtifactsStoreUnavailable:
        return None
    return (snapshot.backend, snapshot.settings, snapshot.credentials)


def cached_probe_store() -> dict[str, Any]:
    global _cached, _cached_at, _cached_key
    key = _cache_key()
    with _lock:
        if _cached is not None and key == _cached_key and (time.monotonic() - _cached_at) < PROBE_CACHE_TTL_S:
            return dict(_cached)
    result = probe_store()
    with _lock:
        _cached, _cached_at, _cached_key = result, time.monotonic(), key
    return dict(result)


def reset_probe_cache() -> None:
    global _cached, _cached_at, _cached_key
    with _lock:
        _cached, _cached_at, _cached_key = None, 0.0, None
