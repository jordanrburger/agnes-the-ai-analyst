from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from src.artifacts.errors import ArtifactError
from src.artifacts.session_readers import BrowserReader
from src.repositories.artifact_data_approvals_pg import ACCOUNT_UNAVAILABLE, TABLES_CHANGED, lapse_in
from src.request_memo import ensure_request_memo

logger = logging.getLogger(__name__)

TABLES_UNKNOWN = "tables_unknown"
BLOCKED = "artifact_blocked"
GRANTED_KIND = "artifact_data_approval"
REVOKED_KIND = "artifact_data_approval_revoked"


@dataclass(frozen=True)
class DataTables:
    tables: tuple[str, ...]
    fingerprint: str


def _rows(artifact_id: str) -> list[dict[str, Any]]:
    from src.repositories import RequiresPostgresBackend, artifact_data_approvals_repo
    from src.request_memo import memoized

    def read() -> list[dict[str, Any]]:
        try:
            return artifact_data_approvals_repo().approved_for(artifact_id)
        except RequiresPostgresBackend:
            return []

    return memoized(("artifact_data_approvals", artifact_id), read)


def tables_read(artifact: dict) -> list[str] | None:
    from src.request_memo import memoized

    key = ("artifact_tables_read", str(artifact["id"]), artifact.get("head_version"), artifact.get("remote_allowed"))
    return memoized(key, lambda: _tables_read(artifact))


def _tables_read(artifact: dict) -> list[str] | None:
    from src.artifacts.live_data import live_data_service

    try:
        live = live_data_service()
        return _manifest_tables(live, live.manifest(artifact))
    except Exception:
        logger.warning("artifacts: could not resolve the tables of %s", artifact.get("id"), exc_info=True)
        return None


def _manifest_tables(live: Any, manifest: Any) -> list[str] | None:
    if manifest.fetches:
        return None
    return live.manifest_tables(manifest)


def holds(artifact: dict, row: dict[str, Any]) -> str | None:
    if row["why"] is not None:
        return str(row["why"])
    if (artifact.get("data_mode") or "none") != "shared" or str(artifact.get("data_identity_user_id") or "") != row[
        "identity_user_id"
    ]:
        return ACCOUNT_UNAVAILABLE
    tables = tables_read(artifact)
    if tables is None:
        return TABLES_UNKNOWN
    return None if set(tables) <= set(row["tables"]) else TABLES_CHANGED


def approved_people(artifact: dict) -> dict[str, dict[str, Any]]:
    with ensure_request_memo():
        rows = _rows(str(artifact["id"]))
        return {str(row["user_id"]): row for row in rows if holds(artifact, row) is None}


def open_approvals(artifact: dict) -> dict[str, dict[str, Any]]:
    with ensure_request_memo():
        return {str(row["user_id"]): {**row, "why": holds(artifact, row)} for row in _rows(str(artifact["id"]))}


def approved(artifact: dict, reader: Any) -> bool:
    if not isinstance(reader, BrowserReader):
        return False
    return str(reader.user.get("id") or "") in approved_people(artifact)


def result_open(artifact: dict, reader: Any, tables: Any) -> bool:
    from src.artifacts.audience import data_approvals_enabled, needs_approval

    if (artifact.get("data_mode") or "none") != "shared" or not isinstance(reader, BrowserReader):
        return True
    if not data_approvals_enabled() or not needs_approval(artifact, reader):
        return True
    row = approved_people(artifact).get(str(reader.user.get("id") or ""))
    return row is not None and isinstance(tables, list) and {str(t) for t in tables} <= set(row["tables"])


def data_tables(artifact: dict) -> DataTables | None:
    if (artifact.get("data_mode") or "none") != "shared" or not artifact.get("data_identity_user_id"):
        return None
    tables = tables_read(artifact)
    if tables is None:
        return None
    ordered = tuple(sorted(tables))
    material = [str(artifact["data_identity_user_id"]), int(artifact.get("data_generation") or 0), list(ordered)]
    return DataTables(ordered, hashlib.sha256(json.dumps(material).encode()).hexdigest()[:32])


def table_labels(tables: tuple[str, ...] | list[str]) -> list[dict[str, str]]:
    from src.repositories import table_registry_repo

    names = {str(r["id"]): str(r.get("name") or r["id"]) for r in table_registry_repo().get_many(list(tables))}
    return [{"id": t, "name": names.get(t, t)} for t in tables]


def tables_changed() -> ArtifactError:
    return ArtifactError(
        "data_tables_changed",
        409,
        "what this artifact reads changed since the list of tables was shown",
        hint="look at the list again and decide again",
    )


def expected_tables(artifact: dict, fingerprint: str) -> DataTables:
    found = data_tables(artifact)
    if found is None:
        raise ArtifactError(
            "data_tables_unknown",
            409,
            "the tables this artifact reads could not be worked out, so nobody can be allowed its data",
            hint="check that the artifact has service-account live data and that its queries still work",
        )
    if found.fingerprint != fingerprint:
        raise tables_changed()
    return found


def grant_in(
    conn: Connection,
    artifact: dict,
    people: dict[str, datetime | None],
    found: DataTables,
    *,
    decided_by: str,
    reason: str | None = None,
) -> list[dict[str, Any]]:
    from src.repositories import artifact_data_approvals_repo

    artifact_id = str(artifact["id"])
    locked = (
        conn.execute(
            sa.text(
                "SELECT head_version, data_generation, data_mode, data_identity_user_id, remote_allowed, status "
                "FROM artifacts WHERE id = :a FOR NO KEY UPDATE"
            ),
            {"a": artifact_id},
        )
        .mappings()
        .first()
    )
    if locked is None or any(locked[name] != artifact.get(name) for name in locked):
        raise tables_changed()
    repo = artifact_data_approvals_repo()
    out: list[dict[str, Any]] = []
    for user_id in sorted(people):
        if not repo.holds_access(conn, artifact_id, user_id):
            raise without_access([user_id])
        approval_id, created = repo.grant_in(
            conn,
            artifact_id,
            user_id,
            identity_user_id=str(artifact["data_identity_user_id"]),
            tables=list(found.tables),
            ends_at=people[user_id],
            decided_by=decided_by,
            reason=reason,
        )
        out.append({"id": approval_id, "user_id": user_id, "ends_at": people[user_id], "created": created})
    return out


def require_needed(artifact: dict, user_ids: list[str]) -> None:
    from src.artifacts.audience import people_not_covered

    covered = sorted(set(user_ids) - set(people_not_covered(artifact, user_ids)))
    if covered:
        raise ArtifactError(
            "approval_not_needed",
            409,
            "the service account may already serve this person, so there is nothing to allow",
            extra={"user_ids": covered},
        )


def without_access(user_ids: list[str]) -> ArtifactError:
    return ArtifactError(
        "approval_without_access",
        422,
        "only a person the artifact is shared with directly can be allowed its data",
        hint="share the artifact with the person first, or in the same request",
        extra={"user_ids": user_ids},
    )


def lapse_for_head_in(conn: Connection, artifact_id: str, version: dict[str, Any] | None) -> None:
    tables = _version_tables(artifact_id, version)
    lapse_in(conn, artifact_id, TABLES_CHANGED if tables is not None else TABLES_UNKNOWN, within_tables=tables)


def _version_tables(artifact_id: str, version: dict[str, Any] | None) -> list[str] | None:
    from src.artifacts.live_data import live_data_service
    from src.artifacts.queries import parse_manifest

    key = (version or {}).get("queries_key")
    if not key:
        return []
    try:
        live = live_data_service()
        return _manifest_tables(live, parse_manifest(json.loads(live.store.get_bytes(key) or "")))
    except Exception:
        logger.warning("artifacts: could not resolve the tables of the head of %s", artifact_id, exc_info=True)
        return None


def _notice(artifact: dict, approval_id: str, kind: str, body: str) -> dict[str, Any]:
    from src.notification_wording import thing_name

    return {
        "kind": kind,
        "title": thing_name(artifact.get("title") or "Untitled", "Untitled"),
        "body": body,
        "url": f"/artifacts/{artifact['id']}",
        "event_key": f"{kind}:{approval_id}",
        "target_type": "artifact",
        "target_id": artifact["id"],
    }


def notify_granted(artifact: dict, user_ids: list[str], decider: dict) -> None:
    from app.notifications import publish_notification
    from src.notification_wording import person_name, row_body

    for user_id in user_ids:
        try:
            row = approved_people(artifact).get(user_id)
            if row is None:
                continue
            body = row_body("You can now see the numbers", person_name(decider))
            publish_notification(user_id, _notice(artifact, row["id"], GRANTED_KIND, body))
        except Exception:
            logger.warning("artifacts: data approval notice to %s failed", user_id, exc_info=True)


def notify_revoked(row: dict[str, Any], decider: dict) -> None:
    from app.notifications import publish_notification
    from src.notification_wording import person_name, row_body
    from src.repositories import artifacts_repo

    try:
        artifact = artifacts_repo().get(row["artifact_id"])
        owner = str((artifact or {}).get("owner_user_id") or "")
        if artifact is None or not owner or owner == str(decider.get("id")):
            return
        person = person_name({"name": row["person_name"], "email": row["person_email"]})
        body = row_body("No longer sees the numbers", person, person_name(decider))
        publish_notification(owner, _notice(artifact, row["id"], REVOKED_KIND, body))
    except Exception:
        logger.warning("artifacts: data approval revoke notice failed", exc_info=True)
