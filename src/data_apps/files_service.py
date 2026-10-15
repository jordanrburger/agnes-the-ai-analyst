from __future__ import annotations

import contextlib
import hashlib
import logging
import time
from collections.abc import Iterator
from typing import Any

from src.audit_helpers import log_safe
from src.data_apps import files, files_store
from src.data_apps.files import FileError, FileLimits
from src.repositories import data_app_files_repo, data_apps_repo

logger = logging.getLogger(__name__)

LIST_DEFAULT_LIMIT = 200
LIST_MAX_LIMIT = 1000

_PATH_LOCK_TTL_S = 120
_PATH_LOCK_RETRIES = 300
_PATH_LOCK_RETRY_DELAY_S = 0.1


class FileNotFound(Exception):
    pass


class StoreWriteFailed(Exception):
    pass


class FileLocked(Exception):
    pass


def _path_lease_name(app_id: str, path: str) -> str:
    return f"dataapp:file:{app_id}:{path}"


@contextlib.contextmanager
def _path_lock(app_id: str, path: str) -> Iterator[None]:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination
    from app.coordination.leases import default_holder_id

    name = _path_lease_name(app_id, path)
    holder = default_holder_id()
    try:
        coord = coordination()
    except CoordinationUnavailable:
        yield
        return
    acquired = False
    for attempt in range(_PATH_LOCK_RETRIES):
        try:
            acquired = coord.lease_acquire(name, holder, ttl_s=_PATH_LOCK_TTL_S)
        except CoordinationUnavailable:
            acquired = True
        if acquired:
            break
        if attempt < _PATH_LOCK_RETRIES - 1:
            time.sleep(_PATH_LOCK_RETRY_DELAY_S)
    if not acquired:
        raise FileLocked(path)
    try:
        yield
    finally:
        with contextlib.suppress(CoordinationUnavailable):
            coord.lease_release(name, holder)


def _iso(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else None


def public_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "path": row["path"],
        "content_type": row["content_type"],
        "size_bytes": int(row["size_bytes"]),
        "sha256": row["sha256"],
        "uploaded_by": row["uploaded_by"],
        "uploaded_at": _iso(row.get("uploaded_at")),
        "updated_at": _iso(row.get("updated_at")),
        "serve_path": f"{files.FILES_URL_SEGMENT}/{row['path']}",
    }


def put_file(
    app_row: dict[str, Any],
    path: str,
    declared_content_type: str | None,
    data: bytes,
    *,
    actor_id: str,
    via: str,
    limits: FileLimits,
) -> dict[str, Any]:
    repo = data_app_files_repo()
    normalized = files.normalize_path(path)
    media_type = files.resolve_content_type(declared_content_type, normalized)
    if len(data) > limits.max_file_bytes:
        raise FileError("file_too_large", max_bytes=limits.max_file_bytes)
    files.verify_content(media_type, data)
    store = files_store.files_object_store()

    sha256 = hashlib.sha256(data).hexdigest()
    md5 = hashlib.md5(data, usedforsecurity=False).hexdigest()
    with _path_lock(app_row["id"], normalized):
        row, previous = repo.upsert(
            app_id=app_row["id"],
            path=normalized,
            content_type=media_type,
            size_bytes=len(data),
            sha256=sha256,
            uploaded_by=actor_id,
            max_files=limits.max_files_per_app,
            max_total_bytes=limits.max_total_bytes_per_app,
        )
        try:
            store.put_bytes(files.object_key(app_row["id"], normalized), data, md5)
        except Exception as exc:
            logger.warning("data-app file upload failed for %s/%s: %s", app_row["slug"], normalized, type(exc).__name__)
            if previous is None:
                repo.delete(app_row["id"], normalized)
            else:
                repo.restore(previous)
            raise StoreWriteFailed(normalized) from exc

    log_safe(
        user_id=actor_id,
        action="data_app.file_put",
        resource=f"data_app:{app_row['slug']}",
        params={
            "path": normalized,
            "size_bytes": len(data),
            "content_type": media_type,
            "created": previous is None,
            "via": via,
        },
    )
    return {**public_view(row), "created": previous is None}


def list_files(app_row: dict[str, Any], *, prefix: str | None, limit: int | None) -> dict[str, Any]:
    repo = data_app_files_repo()
    files_store.files_object_store()
    normalized_prefix = files.normalize_prefix(prefix)
    effective_limit = min(max(limit or LIST_DEFAULT_LIMIT, 1), LIST_MAX_LIMIT)
    rows = repo.list_for_app(app_row["id"], prefix=normalized_prefix, limit=effective_limit)
    totals = repo.totals(app_row["id"])
    return {
        "files": [public_view(r) for r in rows],
        "count": totals["count"],
        "total_bytes": totals["total_bytes"],
    }


def delete_file(app_row: dict[str, Any], path: str, *, actor_id: str) -> None:
    repo = data_app_files_repo()
    normalized = files.normalize_path(path)
    store = files_store.files_object_store()
    with _path_lock(app_row["id"], normalized):
        row = repo.get(app_row["id"], normalized)
        if row is None:
            raise FileNotFound(normalized)
        try:
            store.delete_object(files.object_key(app_row["id"], normalized))
        except Exception as exc:
            logger.warning("data-app file delete failed for %s/%s: %s", app_row["slug"], normalized, type(exc).__name__)
            raise StoreWriteFailed(normalized) from exc
        repo.delete(app_row["id"], normalized)
    log_safe(
        user_id=actor_id,
        action="data_app.file_delete",
        resource=f"data_app:{app_row['slug']}",
        params={"path": normalized, "size_bytes": int(row["size_bytes"])},
    )


def get_file_row(app_id: str, path: str) -> dict[str, Any]:
    repo = data_app_files_repo()
    try:
        normalized = files.normalize_path(path)
    except FileError as exc:
        raise FileNotFound(path) from exc
    row = repo.get(app_id, normalized)
    if row is None:
        raise FileNotFound(normalized)
    return row


def open_file_stream(app_id: str, row: dict[str, Any]) -> Iterator[bytes]:
    store = files_store.files_object_store()
    stream = store.open_stream(files.object_key(app_id, row["path"]))
    if stream is None:
        raise FileNotFound(row["path"])
    return stream


def purge_all_for_app(app_id: str) -> dict[str, int]:
    repo = data_app_files_repo()
    rows = repo.list_for_app(app_id)
    if not rows:
        return {"deleted": 0, "failed": 0}
    try:
        store = files_store.files_object_store()
    except files_store.FilesStoreUnavailable:
        return {"deleted": 0, "failed": len(rows)}
    deleted = failed = 0
    for row in rows:
        try:
            store.delete_object(files.object_key(app_id, row["path"]))
            repo.delete(app_id, row["path"])
            deleted += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            logger.warning("data-app file purge failed for app %s: %s", app_id, type(exc).__name__)
    return {"deleted": deleted, "failed": failed}


def purge_orphaned() -> dict[str, int]:
    repo = data_app_files_repo()
    apps = data_apps_repo()
    deleted = failed = 0
    for app_id in repo.list_app_ids():
        if apps.get(app_id) is not None:
            continue
        outcome = purge_all_for_app(app_id)
        deleted += outcome["deleted"]
        failed += outcome["failed"]
    return {"deleted": deleted, "failed": failed}
