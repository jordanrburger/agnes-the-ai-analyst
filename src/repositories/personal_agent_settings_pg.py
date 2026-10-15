from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

DEFAULT_DIGEST_LOCAL_TIME = "08:00"
UPDATABLE_FIELDS = frozenset({"auto_follow", "digest_local_time", "timezone"})


def _defaults(user_id: str) -> dict[str, Any]:
    return {
        "user_id": user_id,
        "auto_follow": True,
        "backfill_state": "pending",
        "backfill_done_at": None,
        "digest_local_time": DEFAULT_DIGEST_LOCAL_TIME,
        "timezone": None,
        "updated_at": None,
    }


class PersonalAgentSettingsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get(self, user_id: str) -> dict[str, Any]:
        with self._engine.connect() as conn:
            return self.get_in(conn, user_id)

    def get_in(self, conn: Connection, user_id: str) -> dict[str, Any]:
        row = (
            conn.execute(sa.text("SELECT * FROM personal_agent_settings WHERE user_id = :uid"), {"uid": user_id})
            .mappings()
            .first()
        )
        return dict(row) if row else _defaults(user_id)

    def update(self, user_id: str, **fields: Any) -> dict[str, Any]:
        unknown = sorted(set(fields) - UPDATABLE_FIELDS)
        if unknown:
            raise ValueError(f"not updatable: {', '.join(unknown)}")
        with self._engine.begin() as conn:
            self._ensure_row(conn, user_id)
            if fields:
                assignments = ", ".join(f"{name} = :{name}" for name in fields)
                conn.execute(
                    sa.text(
                        f"UPDATE personal_agent_settings SET {assignments}, updated_at = CURRENT_TIMESTAMP "
                        "WHERE user_id = :uid"
                    ),
                    {**fields, "uid": user_id},
                )
            return self.get_in(conn, user_id)

    def claim_backfill(self, conn: Connection, user_id: str) -> bool:
        self._ensure_row(conn, user_id)
        result = conn.execute(
            sa.text(
                "UPDATE personal_agent_settings SET backfill_state = 'running', updated_at = CURRENT_TIMESTAMP "
                "WHERE user_id = :uid AND backfill_state = 'pending'"
            ),
            {"uid": user_id},
        )
        return bool(result.rowcount)

    def finish_backfill(self, conn: Connection, user_id: str, now: datetime) -> None:
        conn.execute(
            sa.text(
                "UPDATE personal_agent_settings SET backfill_state = 'done', backfill_done_at = :now, "
                "updated_at = :now WHERE user_id = :uid"
            ),
            {"uid": user_id, "now": now},
        )

    def stale_running_backfills(self, older_than: datetime) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT user_id FROM personal_agent_settings "
                    "WHERE backfill_state = 'running' AND updated_at < :cutoff ORDER BY user_id"
                ),
                {"cutoff": older_than},
            )
            return [str(row[0]) for row in rows]

    def pending_backfills_with_follows(
        self,
        limit: int,
        include_groups: Iterable[str] = (),
        exclude_groups: Iterable[str] = (),
        include_wins: bool = False,
    ) -> list[str]:
        from src.repositories.artifact_follows_pg import audience_clause

        clause, params = audience_clause("u.user_id", include_groups, exclude_groups, include_wins)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT u.user_id FROM (SELECT DISTINCT user_id FROM artifact_follows "
                    "WHERE source <> 'manual' AND state <> 'suppressed') u "
                    "LEFT JOIN personal_agent_settings s ON s.user_id = u.user_id "
                    "WHERE COALESCE(s.backfill_state, 'pending') = 'pending' AND COALESCE(s.auto_follow, TRUE) "
                    "AND NOT EXISTS (SELECT 1 FROM jobs j "
                    "WHERE j.idempotency_key = 'artifact-follow-backfill:' || u.user_id "
                    "AND j.status IN ('queued', 'running')) "
                    f"AND {clause} "
                    "ORDER BY s.updated_at ASC NULLS FIRST, u.user_id LIMIT :limit"
                ),
                {"limit": int(limit), **params},
            )
            return [str(row[0]) for row in rows]

    def touch(self, user_ids: Iterable[str]) -> None:
        ids = list(dict.fromkeys(str(user_id) for user_id in user_ids))
        if not ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO personal_agent_settings (user_id) SELECT unnest(CAST(:ids AS TEXT[])) "
                    "ON CONFLICT (user_id) DO UPDATE SET updated_at = CURRENT_TIMESTAMP "
                    "WHERE personal_agent_settings.backfill_state = 'pending'"
                ),
                {"ids": ids},
            )

    def _ensure_row(self, conn: Connection, user_id: str) -> None:
        conn.execute(
            sa.text("INSERT INTO personal_agent_settings (user_id) VALUES (:uid) ON CONFLICT (user_id) DO NOTHING"),
            {"uid": user_id},
        )
