from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_CUTOFF = "clock_timestamp() - make_interval(secs => :grace)"
_LOCK = sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))")
_UNREFERENCED = (
    "NOT EXISTS (SELECT 1 FROM artifact_version_parts v "
    "WHERE v.artifact_id = artifact_parts.artifact_id AND v.sha256 = artifact_parts.sha256)"
)


def _lock(conn: Connection, artifact_id: str, sha256: str) -> None:
    conn.execute(_LOCK, {"key": f"artifact-part:{artifact_id}:{sha256}"})


class ArtifactPartsPgRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def unreferenced_before(self, grace_seconds: int, limit: int) -> list[tuple[str, str]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT artifact_id, sha256 FROM artifact_parts "
                    f"WHERE claimed_at < {_CUTOFF} AND {_UNREFERENCED} ORDER BY claimed_at LIMIT :limit"
                ),
                {"grace": grace_seconds, "limit": limit},
            ).all()
        return [(str(row[0]), str(row[1])) for row in rows]

    def collect(self, artifact_id: str, sha256: str, grace_seconds: int, delete_blob: Callable[[], None]) -> bool:
        with self.engine.begin() as conn:
            _lock(conn, artifact_id, sha256)
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM artifact_parts WHERE artifact_id = :artifact AND sha256 = :sha "
                    f"AND claimed_at < {_CUTOFF} AND {_UNREFERENCED} FOR UPDATE"
                ),
                {"artifact": artifact_id, "sha": sha256, "grace": grace_seconds},
            ).first()
            if row is None:
                return False
            conn.execute(
                sa.text("DELETE FROM artifact_parts WHERE artifact_id = :artifact AND sha256 = :sha"),
                {"artifact": artifact_id, "sha": sha256},
            )
            delete_blob()
            return True

    def collect_rowless(self, artifact_id: str, sha256: str, delete_blob: Callable[[], None]) -> bool:
        with self.engine.begin() as conn:
            _lock(conn, artifact_id, sha256)
            row = conn.execute(
                sa.text("SELECT 1 FROM artifact_parts WHERE artifact_id = :artifact AND sha256 = :sha"),
                {"artifact": artifact_id, "sha": sha256},
            ).first()
            if row is not None:
                return False
            delete_blob()
            return True

    @staticmethod
    def record_version(
        conn: Connection, artifact_id: str, number: int, entries: Iterable[tuple[str, str, str]]
    ) -> None:
        for role, name, sha256 in entries:
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_version_parts (artifact_id, number, role, name, sha256) "
                    "VALUES (:artifact, :number, :role, :name, :sha)"
                ),
                {"artifact": artifact_id, "number": number, "role": role, "name": name, "sha": sha256},
            )

    def version_parts(self, artifact_id: str, number: int) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT v.role, v.name, v.sha256, p.bytes FROM artifact_version_parts v "
                        "JOIN artifact_parts p ON p.artifact_id = v.artifact_id AND p.sha256 = v.sha256 "
                        "WHERE v.artifact_id = :artifact AND v.number = :number ORDER BY v.role, v.name"
                    ),
                    {"artifact": artifact_id, "number": number},
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def composed_versions(self, artifact_id: str, numbers: Iterable[int]) -> set[int]:
        wanted = sorted({int(n) for n in numbers})
        if not wanted:
            return set()
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT number FROM artifact_version_parts WHERE artifact_id = :artifact "
                    "AND role = 'manifest' AND number = ANY(:numbers)"
                ),
                {"artifact": artifact_id, "numbers": wanted},
            ).all()
        return {int(row[0]) for row in rows}

    @staticmethod
    def look_in(conn: Connection, artifact_id: str, number: int) -> tuple[str, str] | None:
        found = conn.execute(
            sa.text(
                "SELECT role, sha256 FROM artifact_version_parts WHERE artifact_id = :artifact "
                "AND number = :number AND role IN ('design', 'behaviour')"
            ),
            {"artifact": artifact_id, "number": number},
        ).all()
        rows: dict[str, str] = {str(row[0]): str(row[1]) for row in found}
        if "design" not in rows or "behaviour" not in rows:
            return None
        return str(rows["design"]), str(rows["behaviour"])

    @staticmethod
    def lock_in(conn: Connection, artifact_id: str) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "SELECT artifact_id, design_sha256, behaviour_sha256, version, locked_by_user_id, locked_at "
                    "FROM artifact_look_locks WHERE artifact_id = :artifact"
                ),
                {"artifact": artifact_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def lock(self, artifact_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            return self.lock_in(conn, artifact_id)

    @staticmethod
    def set_lock(
        conn: Connection, artifact_id: str, *, design: str, behaviour: str, version: int, user_id: str | None
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_look_locks (artifact_id, design_sha256, behaviour_sha256, version, "
                "locked_by_user_id) VALUES (:artifact, :design, :behaviour, :version, :user) "
                "ON CONFLICT (artifact_id) DO UPDATE SET design_sha256 = EXCLUDED.design_sha256, "
                "behaviour_sha256 = EXCLUDED.behaviour_sha256, version = EXCLUDED.version, "
                "locked_by_user_id = EXCLUDED.locked_by_user_id, locked_at = now()"
            ),
            {"artifact": artifact_id, "design": design, "behaviour": behaviour, "version": version, "user": user_id},
        )

    @staticmethod
    def clear_lock(conn: Connection, artifact_id: str) -> bool:
        gone = conn.execute(
            sa.text("DELETE FROM artifact_look_locks WHERE artifact_id = :artifact RETURNING artifact_id"),
            {"artifact": artifact_id},
        ).first()
        return gone is not None
