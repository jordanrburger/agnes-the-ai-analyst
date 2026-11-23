from __future__ import annotations

import json
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

REVISION_CAP = 30
REVISION_HARD_CAP = 200

_COPY = "id, artifact_id, owner_user_id, base_version, revision, kind, created_at, updated_at"
_SUMMARY = (
    "revision, html_sha256, ops, receipt, restored_from, chat_session_id, turn_id, key_sha256, request_sha256, "
    "created_at"
)
_CONTENT = f"{_SUMMARY}, html, companion, parts"


class RevisionMismatch(Exception):
    def __init__(self, current: int) -> None:
        super().__init__("working copy revision mismatch")
        self.current = current


class CopyReplaced(Exception):
    pass


def _json(value: Any) -> str | None:
    return None if value is None else json.dumps(value, sort_keys=True, ensure_ascii=False)


class ArtifactHtmlWorkingCopiesPgRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def get(self, artifact_id: str, owner_user_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COPY} FROM artifact_html_working_copies "
                        "WHERE artifact_id = :artifact AND owner_user_id = :owner"
                    ),
                    {"artifact": artifact_id, "owner": owner_user_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_changed(self, owner_user_id: str, limit: int) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT c.id, c.artifact_id, c.base_version, c.revision, c.kind, c.created_at, c.updated_at "
                    "FROM artifact_html_working_copies c "
                    "JOIN artifact_working_copy_revisions cur "
                    "ON cur.working_copy_id = c.id AND cur.revision = c.revision "
                    "LEFT JOIN artifact_working_copy_revisions start "
                    "ON start.working_copy_id = c.id AND start.revision = 0 "
                    "WHERE c.owner_user_id = :owner "
                    "AND (start.html_sha256 IS NULL OR start.html_sha256 <> cur.html_sha256) "
                    "ORDER BY c.updated_at DESC, c.id DESC LIMIT :limit"
                ),
                {"owner": owner_user_id, "limit": limit},
            ).mappings()
            return [dict(row) for row in rows]

    def get_by_id(self, working_copy_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_COPY} FROM artifact_html_working_copies WHERE id = :id"),
                    {"id": working_copy_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def revision(self, working_copy_id: str, revision: int) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_CONTENT} FROM artifact_working_copy_revisions "
                        "WHERE working_copy_id = :copy AND revision = :revision"
                    ),
                    {"copy": working_copy_id, "revision": revision},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def revision_by_key(self, working_copy_id: str, key_sha256: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_SUMMARY} FROM artifact_working_copy_revisions "
                        "WHERE working_copy_id = :copy AND key_sha256 = :key"
                    ),
                    {"copy": working_copy_id, "key": key_sha256},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_revisions(self, working_copy_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_SUMMARY} FROM artifact_working_copy_revisions "
                    "WHERE working_copy_id = :copy ORDER BY revision DESC"
                ),
                {"copy": working_copy_id},
            ).mappings()
            return [dict(row) for row in rows]

    def append(
        self,
        artifact_id: str,
        owner_user_id: str,
        *,
        base_version: int,
        kind: str,
        expected_revision: int,
        content: dict[str, Any],
        seed: dict[str, Any] | None = None,
        working_copy_id: str | None = None,
    ) -> dict[str, Any]:
        with self.engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_html_working_copies (id, artifact_id, owner_user_id, base_version, "
                    "revision, kind) VALUES (:id, :artifact, :owner, :base, 0, :kind) "
                    "ON CONFLICT (artifact_id, owner_user_id) DO NOTHING"
                ),
                {
                    "id": uuid.uuid4().hex,
                    "artifact": artifact_id,
                    "owner": owner_user_id,
                    "base": base_version,
                    "kind": kind,
                },
            )
            copy = self._locked(conn, artifact_id, owner_user_id)
            if working_copy_id is not None and copy["id"] != working_copy_id:
                raise CopyReplaced()
            if int(copy["revision"]) != expected_revision:
                raise RevisionMismatch(int(copy["revision"]))
            if seed is not None and expected_revision == 0:
                self._insert(conn, copy["id"], 0, seed)
            number = expected_revision + 1
            self._insert(conn, copy["id"], number, content)
            conn.execute(
                sa.text(
                    "UPDATE artifact_html_working_copies SET revision = :revision, updated_at = now() WHERE id = :id"
                ),
                {"revision": number, "id": copy["id"]},
            )
            self._prune(conn, copy["id"], number)
            return {**copy, "revision": number}

    @staticmethod
    def _prune(conn: Connection, working_copy_id: str, newest: int) -> None:
        rows = (
            conn.execute(
                sa.text(
                    "SELECT revision, chat_session_id, turn_id FROM artifact_working_copy_revisions "
                    "WHERE working_copy_id = :copy"
                ),
                {"copy": working_copy_id},
            )
            .mappings()
            .all()
        )
        numbers = sorted(int(row["revision"]) for row in rows)
        keep = {0} | {number for number in numbers if number > newest - REVISION_CAP}
        turns: dict[tuple[str, str], list[int]] = {}
        for row in rows:
            if row["chat_session_id"] and row["turn_id"]:
                turns.setdefault((row["chat_session_id"], row["turn_id"]), []).append(int(row["revision"]))
        for members in turns.values():
            keep.update(members)
            keep.add(min(members) - 1)
        kept = sorted(number for number in numbers if number in keep)
        overflow = len(kept) - REVISION_HARD_CAP
        if overflow > 0:
            dropped = [number for number in kept if number != 0][:overflow]
            keep.difference_update(dropped)
        doomed = [number for number in numbers if number not in keep]
        if doomed:
            conn.execute(
                sa.text(
                    "DELETE FROM artifact_working_copy_revisions "
                    "WHERE working_copy_id = :copy AND revision = ANY(:doomed)"
                ),
                {"copy": working_copy_id, "doomed": doomed},
            )

    @staticmethod
    def _locked(conn: Connection, artifact_id: str, owner_user_id: str) -> dict[str, Any]:
        row = (
            conn.execute(
                sa.text(
                    f"SELECT {_COPY} FROM artifact_html_working_copies "
                    "WHERE artifact_id = :artifact AND owner_user_id = :owner FOR UPDATE"
                ),
                {"artifact": artifact_id, "owner": owner_user_id},
            )
            .mappings()
            .one()
        )
        return dict(row)

    @staticmethod
    def _insert(conn: Connection, working_copy_id: str, revision: int, content: dict[str, Any]) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_working_copy_revisions (working_copy_id, revision, html, companion, parts, "
                "html_sha256, ops, receipt, restored_from, chat_session_id, turn_id, key_sha256, request_sha256) "
                "VALUES (:copy, :revision, :html, :companion, CAST(:parts AS jsonb), :sha, CAST(:ops AS jsonb), "
                "CAST(:receipt AS jsonb), :restored_from, :session, :turn, :key, :request)"
            ),
            {
                "copy": working_copy_id,
                "revision": revision,
                "html": content["html"],
                "companion": content.get("companion"),
                "parts": _json(content.get("parts")),
                "sha": content["html_sha256"],
                "ops": _json(content.get("ops") or []),
                "receipt": _json(content.get("receipt") or {}),
                "restored_from": content.get("restored_from"),
                "session": content.get("chat_session_id"),
                "turn": content.get("turn_id"),
                "key": content.get("key_sha256"),
                "request": content.get("request_sha256"),
            },
        )

    def lock_for_publish(
        self, conn: Connection, artifact_id: str, owner_user_id: str, expected_revision: int
    ) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    f"SELECT {_COPY} FROM artifact_html_working_copies "
                    "WHERE artifact_id = :artifact AND owner_user_id = :owner FOR UPDATE"
                ),
                {"artifact": artifact_id, "owner": owner_user_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        if int(row["revision"]) != expected_revision:
            raise RevisionMismatch(int(row["revision"]))
        return dict(row)

    def delete_in(self, conn: Connection, working_copy_id: str) -> None:
        conn.execute(sa.text("DELETE FROM artifact_html_working_copies WHERE id = :id"), {"id": working_copy_id})

    def delete(self, artifact_id: str, owner_user_id: str) -> bool:
        with self.engine.begin() as conn:
            removed = conn.execute(
                sa.text(
                    "DELETE FROM artifact_html_working_copies "
                    "WHERE artifact_id = :artifact AND owner_user_id = :owner RETURNING id"
                ),
                {"artifact": artifact_id, "owner": owner_user_id},
            ).first()
        return removed is not None
