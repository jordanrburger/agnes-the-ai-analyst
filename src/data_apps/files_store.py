from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from src import object_store as object_store_module
from src.object_store import ObjectStore, S3ObjectStore

logger = logging.getLogger(__name__)

VAULT_ACCESS_KEY = "data_apps/object_store_access_key"
VAULT_SECRET_KEY = "data_apps/object_store_secret_key"
CREDENTIAL_NAMES: dict[str, str] = {
    "access_key": VAULT_ACCESS_KEY,
    "secret_key": VAULT_SECRET_KEY,
}

GCS_RETRY_AFTER_SECONDS = 30.0


class FilesStoreUnavailable(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class LocalRootInvalid(ValueError):
    pass


_lock = threading.Lock()
_cached_signature: tuple | None = None
_cached_store: ObjectStore | None = None
_gcs_failure: tuple[tuple, float] | None = None
_gcs_ignored_warned: set[str] = set()


def resolve_local_root(root: str) -> Path:
    from app.utils import get_data_dir

    raw = (root or "").strip()
    if not raw:
        raise LocalRootInvalid("data_apps.object_store.root is empty")
    candidate = Path(raw)
    if ".." in candidate.parts:
        raise LocalRootInvalid("data_apps.object_store.root must not contain '..'")
    data_dir = Path(os.path.realpath(get_data_dir()))
    if not candidate.is_absolute():
        candidate = data_dir / candidate
    resolved = Path(os.path.realpath(candidate))
    if resolved == data_dir or data_dir not in resolved.parents:
        raise LocalRootInvalid("data_apps.object_store.root must be a folder inside DATA_DIR")
    if resolved.exists() and not resolved.is_dir():
        raise LocalRootInvalid("data_apps.object_store.root is not a directory")
    return resolved


def _vault_credentials() -> tuple[str | None, str | None]:
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    values: list[str | None] = []
    for name in (VAULT_ACCESS_KEY, VAULT_SECRET_KEY):
        present = repo.has(name)
        value = (repo.get(name) or "").strip() or None
        if present and value is None:
            raise FilesStoreUnavailable("credentials_unreadable")
        values.append(value)
    access, secret = values
    if bool(access) != bool(secret):
        raise FilesStoreUnavailable("credentials_incomplete")
    return access, secret


def _resolve_config() -> dict[str, Any]:
    from app.instance_config import data_apps_files_object_store_config

    config = data_apps_files_object_store_config()
    if config is None:
        raise FilesStoreUnavailable("object_store_not_configured")
    backend = config["backend"]
    if backend == "s3":
        access, secret = _vault_credentials()
        return {**config, "access_key": access, "secret_key": secret}
    if backend == "gcs":
        ignored = sorted(name for name in ("endpoint_url", "region") if config.get(name))
        if ignored and "gcs" not in _gcs_ignored_warned:
            _gcs_ignored_warned.add("gcs")
            logger.warning(
                "data_apps.object_store.%s ignored under backend 'gcs'; clear it in Server config",
                ", ".join(ignored),
            )
        return config
    if backend == "local":
        return config
    raise FilesStoreUnavailable("object_store_invalid")


def _signature(config: dict[str, Any]) -> tuple:
    return tuple(
        sorted(
            (key, value)
            for key, value in config.items()
            if key not in ("endpoint_url", "region") or config["backend"] == "s3"
        )
    )


def _build_s3(config: dict[str, Any]) -> ObjectStore:
    if object_store_module.boto3 is None:
        raise FilesStoreUnavailable("boto3_not_installed")
    return S3ObjectStore(
        bucket=config["bucket"],
        prefix=config["prefix"],
        endpoint_url=config["endpoint_url"],
        region=config["region"],
        access_key=config["access_key"],
        secret_key=config["secret_key"],
    )


def _build_gcs(config: dict[str, Any]) -> ObjectStore:
    global _gcs_failure
    from src.artifacts import store_gcs

    signature = _signature(config)
    failure = _gcs_failure
    if failure is not None and failure[0] == signature and time.monotonic() < failure[1]:
        raise FilesStoreUnavailable("gcs_unavailable")
    if not store_gcs.gcs_library_available():
        raise FilesStoreUnavailable("gcs_unavailable")
    store = store_gcs.GcsObjectStore(bucket=config["bucket"], prefix=config["prefix"])
    try:
        store._storage_client()
    except Exception as exc:
        logger.warning("data-app files GCS client could not authenticate: %s", type(exc).__name__)
        _gcs_failure = (signature, time.monotonic() + GCS_RETRY_AFTER_SECONDS)
        raise FilesStoreUnavailable("gcs_unavailable") from exc
    _gcs_failure = None
    return store


def _build_local(config: dict[str, Any]) -> ObjectStore:
    from src.artifacts.store_local import InvalidObjectKey, LocalDiskObjectStore, key_segments

    try:
        root = resolve_local_root(config["root"])
        key_segments(config["prefix"], what="prefix")
        root.mkdir(parents=True, exist_ok=True)
    except (LocalRootInvalid, InvalidObjectKey, OSError) as exc:
        logger.warning("data-app files local root is not usable: %s", type(exc).__name__)
        raise FilesStoreUnavailable("local_root_invalid") from exc
    return LocalDiskObjectStore(root, prefix=config["prefix"])


_BUILDERS = {"s3": _build_s3, "gcs": _build_gcs, "local": _build_local}


def files_object_store() -> ObjectStore:
    global _cached_signature, _cached_store
    config = _resolve_config()
    signature = _signature(config)
    with _lock:
        if _cached_store is not None and _cached_signature == signature:
            return _cached_store
        try:
            store = _BUILDERS[config["backend"]](config)
        except FilesStoreUnavailable:
            raise
        except Exception as exc:
            logger.warning("data-app files object store could not be built: %s", type(exc).__name__)
            raise FilesStoreUnavailable("object_store_invalid") from exc
        _cached_signature, _cached_store = signature, store
        return store


def reset_files_object_store_cache() -> None:
    global _cached_signature, _cached_store, _gcs_failure
    with _lock:
        _cached_signature, _cached_store, _gcs_failure = None, None, None
