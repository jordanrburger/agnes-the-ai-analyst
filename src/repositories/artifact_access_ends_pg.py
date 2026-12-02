from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

PUBLIC_LINK = "public_link"
EVERYONE = "everyone"
GROUP = "group"
USER = "user"
TARGET_KINDS = (PUBLIC_LINK, EVERYONE, GROUP, USER)


NOW_SQL = "clock_timestamp()"


def _ended(artifact_sql: str, kind: str, target_sql: str, at: str = NOW_SQL) -> str:
    return (
        "EXISTS (SELECT 1 FROM artifact_access_ends ae "
        f"WHERE ae.artifact_id = {artifact_sql} AND ae.target_kind = '{kind}' AND ae.target_id = {target_sql} "
        f"AND ae.ends_at <= {at})"
    )


def public_link_ended_sql(artifact_sql: str) -> str:
    return _ended(artifact_sql, PUBLIC_LINK, "''")


def everyone_ended_sql(artifact_sql: str, at: str = NOW_SQL) -> str:
    return _ended(artifact_sql, EVERYONE, "''", at)


def group_ended_sql(artifact_sql: str, group_sql: str, at: str = NOW_SQL) -> str:
    return _ended(artifact_sql, GROUP, group_sql, at)


def user_ended_sql(artifact_sql: str, user_sql: str, at: str = NOW_SQL) -> str:
    return _ended(artifact_sql, USER, user_sql, at)


def public_link_live(artifact_sql: str) -> str:
    return f"NOT {public_link_ended_sql(artifact_sql)}"


def everyone_live(artifact_sql: str, at: str = NOW_SQL) -> str:
    return f"NOT {everyone_ended_sql(artifact_sql, at)}"


def group_live(artifact_sql: str, group_sql: str, at: str = NOW_SQL) -> str:
    return f"NOT {group_ended_sql(artifact_sql, group_sql, at)}"


def user_live(artifact_sql: str, user_sql: str, at: str = NOW_SQL) -> str:
    return f"NOT {user_ended_sql(artifact_sql, user_sql, at)}"


def resource_grant_live(alias: str, at: str = NOW_SQL) -> str:
    prefix = f"{alias}." if alias else "resource_grants."
    artifact = f"{prefix}resource_id"
    return (
        f"(CASE WHEN {prefix}scope = 'everyone' THEN {everyone_live(artifact, at)} "
        f"ELSE {group_live(artifact, prefix + 'group_id', at)} END)"
    )


def _ends_at(artifact_sql: str, kind: str) -> str:
    return (
        "(SELECT ae.ends_at FROM artifact_access_ends ae "
        f"WHERE ae.artifact_id = {artifact_sql} AND ae.target_kind = '{kind}' AND ae.target_id = '')"
    )


def ended_columns(artifact_sql: str) -> str:
    return (
        f"{public_link_ended_sql(artifact_sql)} AS public_link_ended, "
        f"{everyone_ended_sql(artifact_sql)} AS everyone_ended, "
        f"{_ends_at(artifact_sql, PUBLIC_LINK)} AS public_link_ends_at, "
        f"{_ends_at(artifact_sql, EVERYONE)} AS everyone_ends_at"
    )


class ArtifactAccessEndsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def list_for(self, artifact_id: str, *, conn: Connection | None = None) -> list[dict[str, Any]]:
        statement = sa.text(
            "SELECT artifact_id, target_kind, target_id, ends_at, schedule_id, set_by, set_at, "
            "ended_recorded_at, reminded_at, last_error, ends_at <= clock_timestamp() AS ended "
            "FROM artifact_access_ends WHERE artifact_id = :a ORDER BY target_kind, target_id"
        )
        if conn is not None:
            return [dict(r) for r in conn.execute(statement, {"a": artifact_id}).mappings()]
        with self._engine.connect() as own:
            return [dict(r) for r in own.execute(statement, {"a": artifact_id}).mappings()]

    def list_for_many(self, artifact_ids: list[str]) -> list[dict[str, Any]]:
        if not artifact_ids:
            return []
        statement = sa.text(
            "SELECT artifact_id, target_kind, target_id, ends_at <= clock_timestamp() AS ended "
            "FROM artifact_access_ends WHERE artifact_id = ANY(:ids)"
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(statement, {"ids": list(artifact_ids)}).mappings()]

    def get(self, artifact_id: str, kind: str, target_id: str = "") -> dict[str, Any] | None:
        for row in self.list_for(artifact_id):
            if row["target_kind"] == kind and row["target_id"] == target_id:
                return row
        return None

    def is_ended(self, artifact_id: str, kind: str, target_id: str = "") -> bool:
        row = self.get(artifact_id, kind, target_id)
        return bool(row and row["ended"])

    def has_any(self, artifact_id: str) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text("SELECT EXISTS (SELECT 1 FROM artifact_access_ends WHERE artifact_id = :a)"),
                    {"a": artifact_id},
                ).scalar()
            )

    def set_in(
        self,
        conn: Connection,
        artifact_id: str,
        kind: str,
        target_id: str,
        ends_at: datetime,
        *,
        set_by: str | None,
    ) -> bool:
        self._lapse_ended_share(conn, artifact_id, kind, target_id)
        row = conn.execute(
            sa.text(
                "INSERT INTO artifact_access_ends (artifact_id, target_kind, target_id, ends_at, schedule_id, set_by) "
                "VALUES (:a, :k, :t, :e, CAST(:s AS uuid), :by) "
                "ON CONFLICT (artifact_id, target_kind, target_id) DO UPDATE SET "
                "ends_at = EXCLUDED.ends_at, schedule_id = EXCLUDED.schedule_id, set_by = EXCLUDED.set_by, "
                "set_at = CURRENT_TIMESTAMP, ended_recorded_at = NULL, reminded_at = NULL, last_error = NULL "
                "WHERE artifact_access_ends.ends_at IS DISTINCT FROM EXCLUDED.ends_at RETURNING 1"
            ),
            {"a": artifact_id, "k": kind, "t": target_id, "e": ends_at, "s": str(uuid.uuid4()), "by": set_by},
        ).first()
        return row is not None

    def set(self, artifact_id: str, kind: str, target_id: str, ends_at: datetime, *, set_by: str | None = None) -> bool:
        with self._engine.begin() as conn:
            return self.set_in(conn, artifact_id, kind, target_id, ends_at, set_by=set_by)

    @staticmethod
    def _lapse_ended_share(conn: Connection, artifact_id: str, kind: str, target_id: str) -> None:
        if kind != USER:
            return
        from src.repositories.artifact_data_approvals_pg import lapse_for_ended_share_in

        lapse_for_ended_share_in(conn, artifact_id, target_id)

    def delete_in(self, conn: Connection, artifact_id: str, kind: str, target_id: str = "") -> bool:
        self._lapse_ended_share(conn, artifact_id, kind, target_id)
        row = conn.execute(
            sa.text(
                "DELETE FROM artifact_access_ends WHERE artifact_id = :a AND target_kind = :k AND target_id = :t "
                "RETURNING 1"
            ),
            {"a": artifact_id, "k": kind, "t": target_id},
        ).first()
        return row is not None

    def delete(self, artifact_id: str, kind: str, target_id: str = "") -> bool:
        with self._engine.begin() as conn:
            return self.delete_in(conn, artifact_id, kind, target_id)

    def db_now(self, conn: Connection) -> datetime:
        return conn.execute(sa.text("SELECT clock_timestamp()")).scalar_one()

    def record_ended_in(self, conn: Connection, artifact_id: str, kind: str, target_id: str = "") -> bool:
        from src.repositories.audit_pg import insert_audit_row

        row = (
            conn.execute(
                sa.text(
                    "UPDATE artifact_access_ends SET ended_recorded_at = clock_timestamp() "
                    "WHERE artifact_id = :a AND target_kind = :k AND target_id = :t "
                    "AND ended_recorded_at IS NULL AND ends_at <= clock_timestamp() "
                    "RETURNING ends_at, ended_recorded_at, schedule_id"
                ),
                {"a": artifact_id, "k": kind, "t": target_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            return False
        insert_audit_row(
            conn,
            user_id=None,
            action="artifact.access.ended",
            resource=f"artifact:{artifact_id}",
            params={
                "target_kind": kind,
                "target_id": target_id,
                "ends_at": row["ends_at"].isoformat(),
                "recorded_at": row["ended_recorded_at"].isoformat(),
                "schedule_id": str(row["schedule_id"]),
            },
        )
        return True

    AUDIT_FAILED = "audit_failed"

    def record_ended(self, artifact_id: str, kind: str, target_id: str = "") -> bool:
        with self._engine.begin() as conn:
            return self.record_ended_in(conn, artifact_id, kind, target_id)

    def pending_ended(self, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT artifact_id, target_kind, target_id, ends_at, schedule_id FROM artifact_access_ends "
                    "WHERE ended_recorded_at IS NULL AND ends_at <= clock_timestamp() "
                    "ORDER BY CASE WHEN last_error LIKE :failed || '@%' THEN last_error ELSE '' END, "
                    "ends_at, artifact_id, target_kind, target_id "
                    "LIMIT :n"
                ),
                {"failed": self.AUDIT_FAILED, "n": limit},
            ).mappings()
            return [dict(r) for r in rows]

    def mark_audit_failed(self, artifact_id: str, kind: str, target_id: str, schedule_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE artifact_access_ends SET last_error = :failed || '@' || "
                    "to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US') "
                    "WHERE artifact_id = :a AND target_kind = :k AND target_id = :t "
                    "AND schedule_id = CAST(:s AS uuid)"
                ),
                {"failed": self.AUDIT_FAILED, "a": artifact_id, "k": kind, "t": target_id, "s": schedule_id},
            )

    def due_reminders(self, hours: int, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT e.artifact_id, e.target_kind, e.target_id, e.ends_at, e.schedule_id "
                    "FROM artifact_access_ends e JOIN artifacts a ON a.id = e.artifact_id "
                    "WHERE e.reminded_at IS NULL AND a.status <> 'trashed' AND e.ends_at > clock_timestamp() "
                    "AND e.ends_at <= clock_timestamp() + make_interval(hours => :h) "
                    "ORDER BY (e.last_error IS NOT NULL), e.ends_at, e.artifact_id, e.target_kind, e.target_id "
                    "LIMIT :n"
                ),
                {"h": hours, "n": limit},
            ).mappings()
            return [dict(r) for r in rows]

    def release_reminder(self, artifact_id: str, kind: str, target_id: str, schedule_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE artifact_access_ends SET reminded_at = NULL "
                    "WHERE artifact_id = :a AND target_kind = :k AND target_id = :t "
                    "AND schedule_id = CAST(:s AS uuid)"
                ),
                {"a": artifact_id, "k": kind, "t": target_id, "s": schedule_id},
            )

    def claim_reminder(self, artifact_id: str, kind: str, target_id: str, schedule_id: str, hours: int) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE artifact_access_ends SET reminded_at = clock_timestamp() "
                    "WHERE artifact_id = :a AND target_kind = :k AND target_id = :t "
                    "AND schedule_id = CAST(:s AS uuid) AND reminded_at IS NULL AND ends_at > clock_timestamp() "
                    "AND ends_at <= clock_timestamp() + make_interval(hours => :h) RETURNING 1"
                ),
                {"a": artifact_id, "k": kind, "t": target_id, "s": schedule_id, "h": hours},
            ).first()
        return row is not None

    def reminder_still_due(self, artifact_id: str, kind: str, target_id: str, schedule_id: str) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "SELECT EXISTS (SELECT 1 FROM artifact_access_ends WHERE artifact_id = :a "
                        "AND target_kind = :k AND target_id = :t AND schedule_id = CAST(:s AS uuid) "
                        "AND ends_at > clock_timestamp())"
                    ),
                    {"a": artifact_id, "k": kind, "t": target_id, "s": schedule_id},
                ).scalar()
            )

    def record_reminder_error(
        self, artifact_id: str, kind: str, target_id: str, schedule_id: str, error: str
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE artifact_access_ends SET last_error = :e WHERE artifact_id = :a "
                    "AND target_kind = :k AND target_id = :t AND schedule_id = CAST(:s AS uuid)"
                ),
                {"e": error, "a": artifact_id, "k": kind, "t": target_id, "s": schedule_id},
            )

    def delete_target_in(self, conn: Connection, kind: str, target_id: str) -> None:
        pending = (
            conn.execute(
                sa.text(
                    "SELECT artifact_id FROM artifact_access_ends WHERE target_kind = :k AND target_id = :t "
                    "AND ended_recorded_at IS NULL AND ends_at <= clock_timestamp()"
                ),
                {"k": kind, "t": target_id},
            )
            .scalars()
            .all()
        )
        for artifact_id in pending:
            self.record_ended_in(conn, artifact_id, kind, target_id)
        conn.execute(
            sa.text("DELETE FROM artifact_access_ends WHERE target_kind = :k AND target_id = :t"),
            {"k": kind, "t": target_id},
        )
