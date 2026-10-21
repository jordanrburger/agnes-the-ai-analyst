from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

SOURCE_STRENGTH: tuple[str, ...] = ("manual", "created", "published", "share", "mention", "comment", "reply", "open")
_RANK = {name: index for index, name in enumerate(SOURCE_STRENGTH)}


def stronger_source(first: str, second: str) -> str:
    return first if _RANK[first] <= _RANK[second] else second


def audience_clause(
    user_column: str, include_groups: Iterable[str], exclude_groups: Iterable[str], include_wins: bool
) -> tuple[str, dict[str, Any]]:
    member_of = (
        "EXISTS (SELECT 1 FROM user_group_members am JOIN user_groups ag ON ag.id = am.group_id "
        f"WHERE am.user_id = {user_column} AND lower(ag.name) = ANY(CAST(:{{names}} AS TEXT[])))"
    )
    included = member_of.format(names="audience_include")
    excluded = member_of.format(names="audience_exclude")
    include = sorted({name.lower() for name in include_groups})
    exclude = sorted({name.lower() for name in exclude_groups})
    clause = (
        f"NOT EXISTS (SELECT 1 FROM users su WHERE su.id = {user_column} AND su.kind = 'service') "
        f"AND (NOT :audience_has_include OR {included}) AND (NOT {excluded} OR (:audience_include_wins AND {included}))"
    )
    return clause, {
        "audience_include": include,
        "audience_exclude": exclude,
        "audience_has_include": bool(include),
        "audience_include_wins": include_wins,
    }


class ArtifactFollowsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def user_locks(self, conn: Connection, user_ids: list[str]) -> None:
        for user_id in sorted(set(user_ids)):
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext('artifact_follows:' || CAST(:uid AS TEXT)))"),
                {"uid": user_id},
            )

    def get(self, conn: Connection, user_id: str, artifact_id: str) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text("SELECT * FROM artifact_follows WHERE user_id = :uid AND artifact_id = :aid"),
                {"uid": user_id, "aid": artifact_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def upsert(
        self,
        conn: Connection,
        *,
        user_id: str,
        artifact_id: str,
        source: str,
        expires_at: datetime | None,
        now: datetime,
        state: str = "active",
    ) -> dict[str, Any]:
        inserted = conn.execute(
            sa.text(
                """
                INSERT INTO artifact_follows
                  (user_id, artifact_id, source, state, created_at, last_interaction_at, expires_at, state_changed_at)
                VALUES (:uid, :aid, :source, :state, :now, :now, :expires, :now)
                ON CONFLICT (user_id, artifact_id) DO NOTHING
                """
            ),
            {
                "uid": user_id,
                "aid": artifact_id,
                "source": source,
                "state": state,
                "now": now,
                "expires": expires_at if source == "open" else None,
            },
        )
        row = (
            conn.execute(
                sa.text("SELECT * FROM artifact_follows WHERE user_id = :uid AND artifact_id = :aid FOR UPDATE"),
                {"uid": user_id, "aid": artifact_id},
            )
            .mappings()
            .one()
        )
        current = dict(row)
        if inserted.rowcount:
            return current
        if current["state"] == "suppressed" and source != "manual":
            return current
        merged_source = stronger_source(current["source"], source)
        lapsed = current["expires_at"] is not None and current["expires_at"] <= now
        merged_state = "active" if current["state"] == "active" and not lapsed else state
        merged_expires = expires_at if merged_source == "open" else None
        reactivated = (current["state"] != "active" and merged_state == "active") or lapsed
        updated = (
            conn.execute(
                sa.text(
                    """
                    UPDATE artifact_follows
                       SET source = :source,
                           state = :state,
                           expires_at = :expires,
                           last_interaction_at = :now,
                           created_at = :created_at,
                           state_changed_at = :changed_at
                     WHERE user_id = :uid AND artifact_id = :aid
                 RETURNING *
                    """
                ),
                {
                    "source": merged_source,
                    "state": merged_state,
                    "expires": merged_expires,
                    "now": now,
                    "created_at": now if reactivated else current["created_at"],
                    "changed_at": now if merged_state != current["state"] else current["state_changed_at"],
                    "uid": user_id,
                    "aid": artifact_id,
                },
            )
            .mappings()
            .one()
        )
        return dict(updated)

    def count_active(self, conn: Connection, user_id: str, now: datetime) -> int:
        return int(
            conn.execute(
                sa.text(
                    "SELECT COUNT(*) FROM artifact_follows WHERE user_id = :uid AND state = 'active' "
                    "AND (expires_at IS NULL OR expires_at > :now)"
                ),
                {"uid": user_id, "now": now},
            ).scalar_one()
        )

    def set_state(self, conn: Connection, *, user_id: str, artifact_id: str, state: str, now: datetime) -> bool:
        result = conn.execute(
            sa.text(
                "UPDATE artifact_follows SET state = :state, state_changed_at = :now "
                "WHERE user_id = :uid AND artifact_id = :aid AND state <> :state"
            ),
            {"state": state, "now": now, "uid": user_id, "aid": artifact_id},
        )
        return bool(result.rowcount)

    def list_for_user(self, user_id: str, *, now: datetime, states: tuple[str, ...]) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM artifact_follows WHERE user_id = :uid AND state = ANY(:states) "
                    "AND (state <> 'active' OR expires_at IS NULL OR expires_at > :now) "
                    "ORDER BY last_interaction_at DESC, artifact_id"
                ),
                {"uid": user_id, "states": list(states), "now": now},
            ).mappings()
            return [dict(r) for r in rows]

    def users_missing_personal_agent(
        self,
        *,
        now: datetime,
        limit: int,
        include_groups: Iterable[str] = (),
        exclude_groups: Iterable[str] = (),
        include_wins: bool = False,
    ) -> list[str]:
        clause, params = audience_clause("f.user_id", include_groups, exclude_groups, include_wins)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT f.user_id FROM artifact_follows f "
                    "JOIN users u ON u.id = f.user_id AND u.active IS NOT FALSE "
                    "LEFT JOIN personal_agents p ON p.user_id = f.user_id "
                    "WHERE p.user_id IS NULL AND f.state = 'active' "
                    "AND (f.expires_at IS NULL OR f.expires_at > :now) "
                    f"AND {clause} "
                    "ORDER BY f.user_id LIMIT :limit"
                ),
                {"now": now, "limit": limit, **params},
            )
            return [str(row[0]) for row in rows]
