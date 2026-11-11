"""End dates of an artifact's access targets — POSTGRES-ONLY repository (A3 ratchet).

Schema: migration ``0524_artifact_access_ends``, model
``src.models.artifacts.ArtifactAccessEnd``. One row ends one target of an
artifact: its public link, its Everyone audience (both representations), one
group (both layers) or one directly shared person.

Enforcement is read-time only. A row whose ``ends_at`` has passed on the
DATABASE clock (``clock_timestamp()``, never the transaction-start ``now()``)
makes its target grant nothing on any read path; no job ever mutates grants,
visibility or audience. The ``*_live`` fragments below are the one SQL
spelling of that rule; the artifact repository and the workflow authority
check splice them into their access queries.
"""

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


def _ended(artifact_sql: str, kind: str, target_sql: str) -> str:
    return (
        "EXISTS (SELECT 1 FROM artifact_access_ends ae "
        f"WHERE ae.artifact_id = {artifact_sql} AND ae.target_kind = '{kind}' AND ae.target_id = {target_sql} "
        "AND ae.ends_at <= clock_timestamp())"
    )


def public_link_ended_sql(artifact_sql: str) -> str:
    return _ended(artifact_sql, PUBLIC_LINK, "''")


def everyone_ended_sql(artifact_sql: str) -> str:
    return _ended(artifact_sql, EVERYONE, "''")


def group_ended_sql(artifact_sql: str, group_sql: str) -> str:
    return _ended(artifact_sql, GROUP, group_sql)


def user_ended_sql(artifact_sql: str, user_sql: str) -> str:
    return _ended(artifact_sql, USER, user_sql)


def public_link_live(artifact_sql: str) -> str:
    return f"NOT {public_link_ended_sql(artifact_sql)}"


def everyone_live(artifact_sql: str) -> str:
    return f"NOT {everyone_ended_sql(artifact_sql)}"


def group_live(artifact_sql: str, group_sql: str) -> str:
    return f"NOT {group_ended_sql(artifact_sql, group_sql)}"


def user_live(artifact_sql: str, user_sql: str) -> str:
    return f"NOT {user_ended_sql(artifact_sql, user_sql)}"


def resource_grant_live(alias: str) -> str:
    """Whether a ``resource_grants`` row of an artifact still grants read.

    An ``everyone``-scoped row answers to the Everyone end only, even when its
    group id also matches the caller's groups; any other row answers to its
    group's end.
    """
    prefix = f"{alias}." if alias else "resource_grants."
    artifact = f"{prefix}resource_id"
    return (
        f"(CASE WHEN {prefix}scope = 'everyone' THEN {everyone_live(artifact)} "
        f"ELSE {group_live(artifact, prefix + 'group_id')} END)"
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
        """Set or replace one end. Returns whether the stored end changed;
        a same-value write keeps the row, its ``schedule_id`` and its
        reminder state untouched."""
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

    def delete_in(self, conn: Connection, artifact_id: str, kind: str, target_id: str = "") -> bool:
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
