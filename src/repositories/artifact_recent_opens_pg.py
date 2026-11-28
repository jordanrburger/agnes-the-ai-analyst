from __future__ import annotations

from collections.abc import Collection
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_EFFECTIVE_DAYS = "LEAST(COALESCE({user_days}, CAST(:server AS INTEGER)), CAST(:server AS INTEGER))"


class ArtifactRecentOpensPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @staticmethod
    def _lock(conn: Connection, user_id: str, *, shared: bool) -> None:
        function = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
        conn.execute(
            sa.text(f"SELECT {function}(hashtext('artifact_recent_opens:' || CAST(:uid AS TEXT)))"),
            {"uid": user_id},
        )

    def record(
        self,
        *,
        user_id: str,
        artifact_id: str,
        title: str,
        share_id: str | None,
        opened_at: datetime,
        throttle_seconds: int = 60,
    ) -> bool:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL statement_timeout = '2s'"))
            conn.execute(sa.text("SET LOCAL lock_timeout = '1s'"))
            self._lock(conn, user_id, shared=True)
            result = conn.execute(
                sa.text(
                    """
                    INSERT INTO artifact_recent_opens AS recent
                           (user_id, artifact_id, last_opened_at, title_seen, opened_share_id)
                    SELECT CAST(:uid AS TEXT), CAST(:aid AS TEXT), CAST(:opened_at AS TIMESTAMPTZ),
                           CAST(:title AS TEXT), CAST(:share AS TEXT)
                     WHERE CAST(:opened_at AS TIMESTAMPTZ) > COALESCE(
                             (SELECT recent_opens_cleared_at FROM user_preferences WHERE user_id = :uid),
                             '-infinity'::timestamptz)
                    ON CONFLICT (user_id, artifact_id) DO UPDATE SET
                           last_opened_at = EXCLUDED.last_opened_at,
                           title_seen = EXCLUDED.title_seen,
                           opened_share_id = COALESCE(EXCLUDED.opened_share_id, recent.opened_share_id)
                     WHERE recent.last_opened_at
                           < EXCLUDED.last_opened_at - make_interval(secs => CAST(:throttle AS INTEGER))
                    """
                ),
                {
                    "uid": user_id,
                    "aid": artifact_id,
                    "opened_at": opened_at,
                    "title": title,
                    "share": share_id,
                    "throttle": throttle_seconds,
                },
            )
            return bool(result.rowcount)

    def clear(self, user_id: str, *, cleared_at: datetime) -> int:
        with self._engine.begin() as conn:
            self._lock(conn, user_id, shared=False)
            conn.execute(
                sa.text(
                    """
                    INSERT INTO user_preferences (user_id, recent_opens_cleared_at, updated_at)
                    VALUES (:uid, :cleared_at, :cleared_at)
                    ON CONFLICT (user_id) DO UPDATE SET
                      recent_opens_cleared_at = GREATEST(
                        EXCLUDED.recent_opens_cleared_at,
                        COALESCE(user_preferences.recent_opens_cleared_at, '-infinity'::timestamptz)),
                      updated_at = EXCLUDED.updated_at
                    """
                ),
                {"uid": user_id, "cleared_at": cleared_at},
            )
            return conn.execute(
                sa.text("DELETE FROM artifact_recent_opens WHERE user_id = :uid"), {"uid": user_id}
            ).rowcount

    def remove(self, user_id: str, artifact_id: str) -> bool:
        with self._engine.begin() as conn:
            return bool(
                conn.execute(
                    sa.text("DELETE FROM artifact_recent_opens WHERE user_id = :uid AND artifact_id = :aid"),
                    {"uid": user_id, "aid": artifact_id},
                ).rowcount
            )

    def user_retention_days(self, user_id: str) -> int | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT recent_opens_retention_days FROM user_preferences WHERE user_id = :uid"),
                {"uid": user_id},
            ).scalar()
        return int(value) if value is not None else None

    def set_retention(self, user_id: str, days: int | None, *, server_days: int) -> int:
        with self._engine.begin() as conn:
            self._lock(conn, user_id, shared=False)
            conn.execute(
                sa.text(
                    """
                    INSERT INTO user_preferences (user_id, recent_opens_retention_days, updated_at)
                    VALUES (:uid, :days, clock_timestamp())
                    ON CONFLICT (user_id) DO UPDATE SET
                      recent_opens_retention_days = EXCLUDED.recent_opens_retention_days,
                      updated_at = EXCLUDED.updated_at
                    """
                ),
                {"uid": user_id, "days": days},
            )
            effective = min(days, server_days) if days is not None else server_days
            return conn.execute(
                sa.text(
                    """
                    DELETE FROM artifact_recent_opens
                     WHERE user_id = :uid
                       AND last_opened_at <= clock_timestamp() - make_interval(days => CAST(:days AS INTEGER))
                    """
                ),
                {"uid": user_id, "days": effective},
            ).rowcount

    def prune_user(self, user_id: str, server_days: int) -> int:
        effective = _EFFECTIVE_DAYS.format(
            user_days="(SELECT q.recent_opens_retention_days FROM user_preferences q WHERE q.user_id = :uid)"
        )
        with self._engine.begin() as conn:
            return conn.execute(
                sa.text(
                    f"""
                    DELETE FROM artifact_recent_opens r
                     WHERE (r.user_id, r.artifact_id) IN (
                           SELECT o.user_id, o.artifact_id
                             FROM artifact_recent_opens o
                            WHERE o.user_id = :uid
                              AND o.last_opened_at <= now() - make_interval(days => {effective})
                              FOR UPDATE SKIP LOCKED)
                    """
                ),
                {"uid": user_id, "server": server_days},
            ).rowcount

    def page(
        self,
        user_id: str,
        *,
        days: int,
        limit: int,
        after: tuple[datetime, str] | None = None,
        scope_ids: list[str] | None = None,
        scope_agent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"uid": user_id, "days": days, "limit": limit}
        where = "r.user_id = :uid AND r.last_opened_at > now() - make_interval(days => CAST(:days AS INTEGER))"
        if after is not None:
            where += " AND (r.last_opened_at, r.artifact_id) < (CAST(:after_at AS TIMESTAMPTZ), :after_id)"
            params["after_at"], params["after_id"] = after
        if scope_ids is not None:
            scoped = "r.artifact_id = ANY(:scope_ids)"
            params["scope_ids"] = list(scope_ids)
            if scope_agent_id:
                scoped += (
                    " OR EXISTS (SELECT 1 FROM artifacts p WHERE p.id = r.artifact_id"
                    " AND p.owner_user_id = :uid AND p.created_by_agent_id = :scope_agent)"
                )
                params["scope_agent"] = scope_agent_id
            where += f" AND ({scoped})"
        sql = f"""
            SELECT r.artifact_id, r.last_opened_at, r.title_seen, r.opened_share_id
              FROM artifact_recent_opens r
             WHERE {where}
             ORDER BY r.last_opened_at DESC, r.artifact_id DESC
             LIMIT :limit
        """
        with self._engine.connect() as conn:
            return [dict(row) for row in conn.execute(sa.text(sql), params).mappings().all()]

    def page_visible(
        self,
        user_id: str,
        *,
        days: int,
        limit: int,
        after: tuple[datetime, str] | None = None,
        group_ids: list[str],
        include_everyone: bool,
        principal_ids: list[str],
        principal_agent_id: str | None,
        brain_ids: Collection[str] = (),
    ) -> list[dict[str, Any]]:
        from src.repositories.artifacts_pg import _HEAD_VERSION_JOIN, _VERIFIABLE_NUMBERS_SQL, ArtifactsPgRepository

        visible, params, _personal = ArtifactsPgRepository._list_view_where(
            user_id,
            group_ids=group_ids,
            include_everyone=include_everyone,
            view="all",
            is_admin=False,
            tag=None,
            keyword=None,
            status=None,
            include_trashed=False,
            has_live_data=None,
            watching=False,
            principal_ids=principal_ids,
            principal_agent_id=principal_agent_id,
            brain_ids=brain_ids,
            with_brain=True,
        )
        params.update({"uid": user_id, "days": days, "limit": limit})
        where = "r.user_id = :uid AND r.last_opened_at > now() - make_interval(days => CAST(:days AS INTEGER))"
        if after is not None:
            where += " AND (r.last_opened_at, r.artifact_id) < (CAST(:after_at AS TIMESTAMPTZ), :after_id)"
            params["after_at"], params["after_id"] = after
        sql = f"""
            SELECT r.artifact_id, r.last_opened_at, r.title_seen, r.opened_share_id,
                   p.title, p.share_id, p.status, p.updated_at, u.name AS owner_name, u.email AS owner_email,
                   {_VERIFIABLE_NUMBERS_SQL} AS verifiable_numbers
              FROM artifact_recent_opens r
              JOIN artifacts p ON p.id = r.artifact_id
              LEFT JOIN users u ON u.id = p.owner_user_id
              {_HEAD_VERSION_JOIN}
             WHERE {where} AND {visible}
             ORDER BY r.last_opened_at DESC, r.artifact_id DESC
             LIMIT :limit
        """
        with self._engine.connect() as conn:
            return [dict(row) for row in conn.execute(sa.text(sql), params).mappings().all()]

    def changed_by_others(self, user_id: str, artifact_ids: list[str], *, grace_seconds: int = 60) -> set[str]:
        if not artifact_ids:
            return set()
        sql = """
            SELECT r.artifact_id
              FROM artifact_recent_opens r
             WHERE r.user_id = :uid
               AND r.artifact_id = ANY(CAST(:ids AS TEXT[]))
               AND (EXISTS (SELECT 1 FROM artifact_versions v
                              JOIN artifacts a ON a.id = v.artifact_id
                             WHERE v.artifact_id = r.artifact_id
                               AND (a.head_mode IS DISTINCT FROM 'pinned' OR v.number = a.head_version)
                               AND v.finalized_at > r.last_opened_at + make_interval(secs => :grace)
                               AND v.author_user_id IS DISTINCT FROM r.user_id)
                    OR EXISTS (SELECT 1 FROM artifact_page_versions pv
                                 JOIN artifact_pages cp ON cp.id = pv.page_id
                                WHERE cp.artifact_id = r.artifact_id AND cp.kind = 'page'
                                  AND cp.trashed_at IS NULL
                                  AND pv.finalized_at > r.last_opened_at + make_interval(secs => :grace)
                                  AND pv.author_user_id IS DISTINCT FROM r.user_id))
        """
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {"uid": user_id, "ids": artifact_ids, "grace": grace_seconds})
            return {str(row[0]) for row in rows}

    def prune_older_than(self, server_days: int, *, batch: int = 5000) -> int:
        effective = _EFFECTIVE_DAYS.format(user_days="p.recent_opens_retention_days")
        recheck = _EFFECTIVE_DAYS.format(
            user_days="(SELECT q.recent_opens_retention_days FROM user_preferences q WHERE q.user_id = r.user_id)"
        )
        statement = sa.text(
            f"""
            DELETE FROM artifact_recent_opens r
             WHERE (r.user_id, r.artifact_id) IN (
                   SELECT o.user_id, o.artifact_id
                     FROM artifact_recent_opens o
                     LEFT JOIN user_preferences p ON p.user_id = o.user_id
                    WHERE o.last_opened_at <= now() - make_interval(days => {effective})
                    LIMIT :batch
                      FOR UPDATE OF o SKIP LOCKED)
               AND r.last_opened_at <= now() - make_interval(days => {recheck})
            """
        )
        removed = 0
        while True:
            with self._engine.begin() as conn:
                count = conn.execute(statement, {"server": server_days, "batch": batch}).rowcount
            removed += count
            if count < batch:
                return removed
