from __future__ import annotations

import logging
import threading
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


class FilesStoreUnavailable(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


_lock = threading.Lock()
_cached_signature: tuple | None = None
_cached_store: ObjectStore | None = None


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
    access, secret = _vault_credentials()
    return {**config, "access_key": access, "secret_key": secret}


def files_object_store() -> ObjectStore:
    global _cached_signature, _cached_store
    config = _resolve_config()
    if object_store_module.boto3 is None:
        raise FilesStoreUnavailable("boto3_not_installed")
    signature = (
        config["bucket"],
        config["prefix"],
        config["endpoint_url"],
        config["region"],
        config["access_key"],
        config["secret_key"],
    )
    with _lock:
        if _cached_store is not None and _cached_signature == signature:
            return _cached_store
        try:
            store = S3ObjectStore(
                bucket=config["bucket"],
                prefix=config["prefix"],
                endpoint_url=config["endpoint_url"],
                region=config["region"],
                access_key=config["access_key"],
                secret_key=config["secret_key"],
            )
        except Exception as exc:
            logger.warning("data-app files object store could not be built: %s", type(exc).__name__)
            raise FilesStoreUnavailable("object_store_invalid") from exc
        _cached_signature, _cached_store = signature, store
        return store


def reset_files_object_store_cache() -> None:
    global _cached_signature, _cached_store
    with _lock:
        _cached_signature, _cached_store = None, None
