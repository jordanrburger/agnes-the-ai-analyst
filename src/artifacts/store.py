"""The object store that holds artifact blobs — mandatory, never a
silent no-op (unlike the optional distribution mirror)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.instance_config import ArtifactsStoreCredentials
    from src.object_store import ObjectStore

logger = logging.getLogger(__name__)


class ArtifactsStoreUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class StoreBackend:
    validate: Callable[[dict], None]
    resolve_credentials: Callable[[dict], ArtifactsStoreCredentials]
    build: Callable[[dict, ArtifactsStoreCredentials], ObjectStore]


@dataclass(frozen=True)
class _Snapshot:
    backend: str
    settings: tuple[tuple[str, object], ...]
    credentials: ArtifactsStoreCredentials


def _s3_validate(settings: dict) -> None:
    if not settings.get("bucket"):
        raise ArtifactsStoreUnavailable("artifacts.object_store.bucket is not configured")


def _s3_resolve_credentials(settings: dict) -> ArtifactsStoreCredentials:
    from app.instance_config import artifacts_object_store_credentials

    return artifacts_object_store_credentials()


def _s3_build(settings: dict, credentials: ArtifactsStoreCredentials) -> ObjectStore:
    from src import object_store

    if object_store.boto3 is None:
        raise ArtifactsStoreUnavailable("boto3 is not installed; pip install 'agnes[server]'")
    if credentials.source == "invalid":
        raise ArtifactsStoreUnavailable(
            "artifacts object-store credentials are incomplete or unreadable: set both "
            "artifacts/object_store_access_key and artifacts/object_store_secret_key, or clear both"
        )
    return object_store.S3ObjectStore(
        bucket=settings["bucket"],
        prefix=settings.get("prefix") or "",
        endpoint_url=settings.get("endpoint_url"),
        region=settings.get("region"),
        access_key=credentials.access_key,
        secret_key=credentials.secret_key,
        timeout_s=settings.get("timeout_s"),
    )


_GCS_IGNORED_WARNED: set[str] = set()


def _gcs_validate(settings: dict) -> None:
    if not settings.get("bucket"):
        raise ArtifactsStoreUnavailable("artifacts.object_store.bucket is not configured")
    ignored = sorted(name for name in ("endpoint_url", "region") if settings.get(name))
    if ignored and "gcs" not in _GCS_IGNORED_WARNED:
        _GCS_IGNORED_WARNED.add("gcs")
        logger.warning(
            "artifacts.object_store.%s ignored under backend 'gcs'; remove it from instance.yaml",
            ", ".join(ignored),
        )


def _gcs_resolve_credentials(settings: dict) -> ArtifactsStoreCredentials:
    from app.instance_config import ArtifactsStoreCredentials

    return ArtifactsStoreCredentials("adc")


def _gcs_build(settings: dict, credentials: ArtifactsStoreCredentials) -> ObjectStore:
    from src.artifacts import store_gcs

    if not store_gcs.gcs_library_available():
        raise ArtifactsStoreUnavailable(store_gcs.GCS_MISSING_MSG)
    return store_gcs.GcsObjectStore(
        bucket=settings["bucket"],
        prefix=settings.get("prefix") or "",
        timeout_s=settings.get("timeout_s"),
    )


def _local_validate(settings: dict) -> None:
    from src.artifacts.store_local import InvalidObjectKey, key_segments

    root = str(settings.get("root") or "").strip()
    if not root:
        raise ArtifactsStoreUnavailable("artifacts.object_store.root is not configured")
    if Path(root).exists() and not Path(root).is_dir():
        raise ArtifactsStoreUnavailable(f"artifacts.object_store.root {root!r} is not a directory")
    try:
        key_segments(str(settings.get("prefix") or ""), what="prefix")
    except InvalidObjectKey as exc:
        raise ArtifactsStoreUnavailable(f"artifacts.object_store.prefix is invalid: {exc}") from exc


def _local_resolve_credentials(settings: dict) -> ArtifactsStoreCredentials:
    from app.instance_config import ArtifactsStoreCredentials

    return ArtifactsStoreCredentials("none")


def _local_build(settings: dict, credentials: ArtifactsStoreCredentials) -> ObjectStore:
    from src.artifacts.store_local import LocalDiskObjectStore

    root = Path(str(settings["root"]).strip())
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ArtifactsStoreUnavailable(
            f"artifacts.object_store.root {str(root)!r} cannot be created: {exc.strerror or type(exc).__name__}"
        ) from exc
    return LocalDiskObjectStore(root, prefix=str(settings.get("prefix") or ""))


BACKENDS: dict[str, StoreBackend] = {
    "s3": StoreBackend(validate=_s3_validate, resolve_credentials=_s3_resolve_credentials, build=_s3_build),
    "gcs": StoreBackend(validate=_gcs_validate, resolve_credentials=_gcs_resolve_credentials, build=_gcs_build),
    "local": StoreBackend(validate=_local_validate, resolve_credentials=_local_resolve_credentials, build=_local_build),
}

_lock = threading.Lock()
_current: tuple[_Snapshot, ObjectStore] | None = None


def resolve_store() -> tuple[_Snapshot, StoreBackend]:
    from app.instance_config import artifacts_object_store_config

    settings = artifacts_object_store_config()
    if settings is None:
        raise ArtifactsStoreUnavailable("artifacts.object_store.bucket is not configured")
    name = settings.get("backend") or "s3"
    backend = BACKENDS.get(name)
    if backend is None:
        raise ArtifactsStoreUnavailable(f"artifacts.object_store.backend {name!r} is not supported")
    backend.validate(settings)
    snapshot = _Snapshot(
        backend=name,
        settings=tuple(sorted((k, v) for k, v in settings.items() if k != "backend")),
        credentials=backend.resolve_credentials(settings),
    )
    return snapshot, backend


def artifacts_object_store() -> ObjectStore:
    global _current
    snapshot, backend = resolve_store()
    current = _current
    if current is not None and current[0] == snapshot:
        return current[1]
    with _lock:
        if _current is None or _current[0] != snapshot:
            rebuilt = _current is not None
            _current = (snapshot, backend.build(dict(snapshot.settings), snapshot.credentials))
            if rebuilt:
                logger.info(
                    "artifacts object store configuration changed; rebuilt the %s client (credentials: %s)",
                    snapshot.backend,
                    snapshot.credentials.source,
                )
        return _current[1]


def reset_artifacts_object_store_cache() -> None:
    global _current
    from app.instance_config import reset_artifacts_object_store_credentials_cache

    reset_artifacts_object_store_credentials_cache()
    with _lock:
        _current = None
