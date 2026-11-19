from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from sqlalchemy.engine import Connection

log = logging.getLogger(__name__)

NEW_VERSION = "new_version"
BACKFILL = "backfill"
SYSTEM = "system"
MEMBER = "member"
PUBLIC = "public"
DELETED_PASSWORD_SET = "deleted_password_set"
DELETED_VIEWER_DATA = "deleted_viewer_data"
DELETED_VERSION = "deleted_version"


def _repo() -> Any:
    from src.repositories import artifact_previews_repo

    return artifact_previews_repo()


def available() -> bool:
    try:
        from src.repositories import use_pg

        return bool(use_pg())
    except Exception:
        return False


def enqueue_after_publish(artifact_id: str, number: int | None) -> None:
    if number is None:
        return
    try:
        from app.render.settings import previews_enabled

        if not available() or not previews_enabled():
            return
        if _repo().enqueue(str(artifact_id), int(number), NEW_VERSION):
            from app.render import previews as preview_worker

            preview_worker.kick()
    except Exception:
        log.warning("artifact previews: could not queue %s v%s; the sweep adds it", artifact_id, number, exc_info=True)


def revoke_in(
    conn: Connection, artifacts: Any, artifact_id: str, outcome: str, *, version_number: int | None = None
) -> list[str]:
    if not available():
        return []
    keys = _repo().revoke_in(conn, str(artifact_id), outcome, version_number=version_number)
    artifacts.enqueue_blob_deletions(conn, str(artifact_id), keys)
    log.info(
        "artifact preview revoked",
        extra={"event": "artifact_preview", "artifact_id": str(artifact_id), "outcome": outcome, "files": len(keys)},
    )
    return keys


def keys_in(conn: Connection, artifact_id: str) -> list[str]:
    if not available():
        return []
    return list(_repo().keys_in(conn, str(artifact_id)))


def after_change(artifact_id: str, removed_keys: list[str]) -> None:
    if not removed_keys:
        return
    try:
        from src.artifacts.store import artifacts_object_store

        store = artifacts_object_store()
    except Exception:
        log.warning("artifact previews: no object store for %s; the deletion job removes the files", artifact_id)
        return
    for key in removed_keys:
        try:
            store.delete_object(key)
        except Exception:
            log.warning("artifact previews: could not delete %s; the deletion job retries", key, exc_info=True)


def rendered_visible(artifact: Mapping[str, Any], *, audience: str | None) -> bool:
    from src.artifacts.secrets import password_active

    if audience not in (SYSTEM, MEMBER, PUBLIC):
        return False
    mode = artifact.get("data_mode") or "none"
    if mode not in ("none", "shared") or artifact.get("status") == "trashed":
        return False
    if "password_hash" not in artifact or password_active(dict(artifact)):
        return False
    if mode == "none" or audience == SYSTEM:
        return True
    from src.artifacts.audience import live_audience_covers

    if not live_audience_covers(dict(artifact)):
        return False
    if audience == MEMBER:
        return True
    from app.artifacts.reader_auth import public_snapshot_allowed

    return public_snapshot_allowed(dict(artifact))


def load_into(row: dict[str, Any]) -> dict[str, Any]:
    if "preview_cover_key" in row or not available() or not row.get("id"):
        return row
    try:
        found = _repo().rendered_for(str(row["id"]))
    except Exception:
        log.warning("artifact previews: could not read the rendered picture of %s", row.get("id"), exc_info=True)
        found = None
    row.update(found or {"preview_cover_key": None, "preview_cover_sha256": None})
    return row


def apply_rendered(row: dict[str, Any], *, audience: str | None) -> dict[str, Any]:
    key = row.pop("preview_cover_key", None)
    digest = row.pop("preview_cover_sha256", None)
    row.pop("rendered_cover_key", None)
    row.pop("rendered_cover_sha256", None)
    if key and rendered_visible(row, audience=audience):
        row["rendered_cover_key"] = key
        row["rendered_cover_sha256"] = digest
    return row
