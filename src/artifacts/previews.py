from __future__ import annotations

import hashlib
import json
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


def enqueue_after_publish(artifact_id: str, number: int | None = None) -> None:
    try:
        from app.render.settings import previews_enabled

        if not available() or not previews_enabled():
            return
        from src.repositories import artifacts_repo

        row = artifacts_repo().get(str(artifact_id)) or {}
        if row.get("origin") == "brain":
            return
        if number is None:
            number = row.get("head_version")
        if number is None:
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
    from src.artifacts import thumbs

    thumbs.refresh(artifact_id)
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


AUTHORITY_FIELDS = ("data_generation", "data_mode", "data_identity_user_id", "public_snapshot_allowed")
DELETED_DATA_SETTINGS = "deleted_data_settings"


def authority_of(artifact: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "data_generation": int(artifact.get("data_generation") or 0),
        "data_mode": artifact.get("data_mode") or "none",
        "data_identity_user_id": artifact.get("data_identity_user_id"),
        "public_snapshot_allowed": bool(artifact.get("public_snapshot_allowed")),
    }


def authority_matches(captured: Mapping[str, Any] | None, artifact: Mapping[str, Any]) -> bool:
    if not captured or captured.get("data_mode") is None or captured.get("data_generation") is None:
        return False
    current = authority_of(artifact)
    return all(
        (bool(captured.get(field)) if field == "public_snapshot_allowed" else captured.get(field)) == current[field]
        for field in AUTHORITY_FIELDS
    )


def policy_hash(table: Mapping[str, Any]) -> str:
    payload = json.dumps(
        [
            table.get("access_policy_sql"),
            str(table.get("access_policy_updated_at") or ""),
            table.get("enforcement_mode"),
            table.get("where_filters"),
        ],
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _table_rules() -> dict[str, tuple[Any, str]] | None:
    try:
        from src.repositories import table_registry_repo

        return {
            str(r.get("id") or ""): (r.get("access_policy_sql"), policy_hash(r))
            for r in table_registry_repo().list_all()
        }
    except Exception:
        log.warning("artifact previews: could not read table access rules", exc_info=True)
        return None


def _current_rules() -> dict[str, tuple[Any, str]] | None:
    from src.request_memo import memoized

    return memoized(("artifact_preview_table_rules",), _table_rules)


def table_policies(tables: list[str]) -> dict[str, str] | None:
    rules = _current_rules()
    if rules is None or any(str(t) not in rules for t in tables):
        return None
    return {str(t): rules[str(t)][1] for t in tables}


def time_bound_tables(tables: Any) -> bool:
    if not isinstance(tables, dict):
        return True
    if not tables:
        return False
    from src.access_policy_time import time_dependent

    rules = _current_rules()
    if rules is None:
        return True
    try:
        return any(
            str(t) not in rules or rules[str(t)][1] != digest or time_dependent(rules[str(t)][0])
            for t, digest in tables.items()
        )
    except Exception:
        log.warning("artifact previews: could not evaluate table access rules", exc_info=True)
        return True


def rendered_visible(
    artifact: Mapping[str, Any], *, audience: str | None, captured: Mapping[str, Any] | None = None
) -> bool:
    from src.artifacts.secrets import password_active

    if audience not in (SYSTEM, MEMBER, PUBLIC):
        return False
    mode = artifact.get("data_mode") or "none"
    if mode not in ("none", "shared") or artifact.get("status") == "trashed":
        return False
    if "password_hash" not in artifact or password_active(dict(artifact)):
        return False
    if not authority_matches(captured, artifact):
        return False
    if mode == "none":
        return True
    if audience != SYSTEM:
        from src.artifacts.audience import live_audience_covers

        if not live_audience_covers(dict(artifact)):
            return False
        if audience == PUBLIC:
            from app.artifacts.reader_auth import public_snapshot_allowed

            if not public_snapshot_allowed(dict(artifact)):
                return False
    return not time_bound_tables((captured or {}).get("data_tables"))


_PREVIEW_FIELDS = (
    "preview_cover_key",
    "preview_cover_sha256",
    "preview_data_generation",
    "preview_data_mode",
    "preview_data_identity_user_id",
    "preview_public_snapshot_allowed",
    "preview_data_tables",
)


def drop_fields(row: dict[str, Any]) -> dict[str, Any]:
    for field in _PREVIEW_FIELDS:
        row.pop(field, None)
    return row


def captured_of(row: Mapping[str, Any]) -> dict[str, Any]:
    return {field[len("preview_") :]: row.get(field) for field in _PREVIEW_FIELDS}


def load_into(row: dict[str, Any]) -> dict[str, Any]:
    if "preview_cover_key" in row or not available() or not row.get("id"):
        return row
    try:
        found = _repo().rendered_for(str(row["id"]))
    except Exception:
        log.warning("artifact previews: could not read the rendered picture of %s", row.get("id"), exc_info=True)
        found = None
    row.update({field: (found or {}).get(field) for field in _PREVIEW_FIELDS})
    return row


def apply_rendered(row: dict[str, Any], *, audience: str | None) -> dict[str, Any]:
    preview = {field[len("preview_") :]: row.pop(field, None) for field in _PREVIEW_FIELDS}
    row.pop("rendered_cover_key", None)
    row.pop("rendered_cover_sha256", None)
    if preview["cover_key"] and rendered_visible(row, audience=audience, captured=preview):
        row["rendered_cover_key"] = preview["cover_key"]
        row["rendered_cover_sha256"] = preview["cover_sha256"]
    return row
