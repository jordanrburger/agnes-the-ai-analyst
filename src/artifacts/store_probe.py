from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from src.object_store import ObjectStore, S3ObjectStore, boto3

PROBE_TIMEOUT_S = 5.0
PROBE_CACHE_TTL_S = 45.0
_MAX_ERROR_CHARS = 200

_lock = threading.Lock()
_cached: dict[str, Any] | None = None
_cached_at = 0.0
_cached_key: tuple | None = None


def credential_source(cfg: dict | None) -> str:
    if cfg is None:
        return "none"
    if cfg.get("access_key") and cfg.get("secret_key"):
        return "explicit"
    return "default_chain"


def _open_probe_store(cfg: dict) -> ObjectStore:
    return S3ObjectStore(
        bucket=cfg["bucket"],
        prefix=cfg.get("prefix") or "",
        endpoint_url=cfg.get("endpoint_url"),
        region=cfg.get("region"),
        access_key=cfg.get("access_key"),
        secret_key=cfg.get("secret_key"),
        timeout_s=PROBE_TIMEOUT_S,
    )


def _describe_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"[:_MAX_ERROR_CHARS]


def _result(cfg: dict | None, *, ok: bool, error: str | None, started: float) -> dict[str, Any]:
    return {
        "ok": ok,
        "backend": "s3",
        "endpoint": (cfg or {}).get("endpoint_url"),
        "bucket": (cfg or {}).get("bucket"),
        "credential_source": credential_source(cfg),
        "error": error,
        "latency_ms": int((time.monotonic() - started) * 1000),
    }


def probe_store(open_store: Callable[[dict], ObjectStore] | None = None) -> dict[str, Any]:
    from app.instance_config import artifacts_object_store_config

    started = time.monotonic()
    cfg: dict | None = None
    try:
        cfg = artifacts_object_store_config()
        if cfg is None:
            return _result(cfg, ok=False, error="artifacts.object_store.bucket is not configured", started=started)
        if boto3 is None:
            return _result(cfg, ok=False, error="boto3 is not installed", started=started)
        store = (open_store or _open_probe_store)(cfg)
        next(iter(store.list_keys("")), None)
        return _result(cfg, ok=True, error=None, started=started)
    except Exception as exc:  # noqa: BLE001
        return _result(cfg, ok=False, error=_describe_error(exc), started=started)


def cached_probe_store() -> dict[str, Any]:
    global _cached, _cached_at, _cached_key
    from app.instance_config import artifacts_object_store_config

    cfg = artifacts_object_store_config()
    key = None if cfg is None else (cfg["bucket"], cfg.get("endpoint_url"), cfg.get("prefix"), credential_source(cfg))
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
