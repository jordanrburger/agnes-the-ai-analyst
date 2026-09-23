"""The object store that holds artifact blobs — mandatory, never a
silent no-op (unlike the optional distribution mirror)."""

from __future__ import annotations

import threading

from src.object_store import ObjectStore, S3ObjectStore, boto3


class ArtifactsStoreUnavailable(RuntimeError):
    """Raised when the artifacts bucket is not configured or boto3 is missing."""


_lock = threading.Lock()
_cache: ObjectStore | None = None
_ready = False


def artifacts_object_store() -> ObjectStore:
    global _cache, _ready
    if _ready and _cache is not None:
        return _cache
    with _lock:
        if not _ready:
            from app.instance_config import artifacts_object_store_config

            cfg = artifacts_object_store_config()
            if cfg is None:
                raise ArtifactsStoreUnavailable("artifacts.object_store.bucket is not configured")
            if boto3 is None:
                raise ArtifactsStoreUnavailable("boto3 is not installed; pip install 'agnes[distribution]'")
            _cache = S3ObjectStore(
                bucket=cfg["bucket"],
                prefix=cfg.get("prefix") or "",
                endpoint_url=cfg.get("endpoint_url"),
                region=cfg.get("region"),
                access_key=cfg.get("access_key"),
                secret_key=cfg.get("secret_key"),
            )
            _ready = True
    assert _cache is not None
    return _cache


def reset_artifacts_object_store_cache() -> None:
    global _cache, _ready
    with _lock:
        _cache, _ready = None, False
