from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = "id, kind, title, body, url, target_type, target_id, event_key, created_at, read_at, resolved_at"


class NotificationsInboxPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def add(
        self,
        *,
        user_id: str,
        kind: str,
        title: str,
        event_key: str,
        body: str | None = None,
        url: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "INSERT INTO notifications "
                    "(id, user_id, kind, title, body, url, target_type, target_id, event_key) "
                    "SELECT CAST(:id AS text), CAST(:uid AS text), CAST(:kind AS text), CAST(:title AS text), "
                    "CAST(:body AS text), CAST(:url AS text), CAST(:tt AS text), CAST(:tid AS text), CAST(:ek AS text) "
                    "WHERE EXISTS (SELECT 1 FROM users WHERE id = :uid) "
                    "ON CONFLICT (user_id, event_key) DO NOTHING"
                ),
                {
                    "id": uuid.uuid4().hex,
                    "uid": user_id,
                    "kind": kind,
                    "title": title,
                    "body": body,
                    "url": url,
                    "tt": target_type,
                    "tid": target_id,
                    "ek": event_key,
                },
            )
            return bool(result.rowcount)

    def list_for_user(
        self,
        user_id: str,
        *,
        unread_only: bool = False,
        limit: int = 50,
        before: tuple[datetime, str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = :uid"]
        params: dict[str, Any] = {"uid": user_id, "limit": limit}
        if unread_only:
            clauses.append("read_at IS NULL AND resolved_at IS NULL")
        if before is not None:
            clauses.append("(created_at, id) < (:before_at, :before_id)")
            params["before_at"], params["before_id"] = before
        sql = (
            f"SELECT {_COLUMNS} FROM notifications WHERE {' AND '.join(clauses)} "
            "ORDER BY created_at DESC, id DESC LIMIT :limit"
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(sa.text(sql), params).mappings().all()]

    def unread_count(self, user_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT count(*) FROM notifications "
                        "WHERE user_id = :uid AND read_at IS NULL AND resolved_at IS NULL"
                    ),
                    {"uid": user_id},
                ).scalar()
                or 0
            )

    def mark_read(self, user_id: str, notification_id: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE notifications SET read_at = COALESCE(read_at, now()) "
                    "WHERE id = :id AND user_id = :uid RETURNING id"
                ),
                {"id": notification_id, "uid": user_id},
            ).first()
            return row is not None

    def mark_all_read(self, user_id: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE notifications SET read_at = now() "
                    "WHERE user_id = :uid AND read_at IS NULL AND resolved_at IS NULL AND created_at <= now()"
                ),
                {"uid": user_id},
            )
            return int(result.rowcount or 0)

    def resolve(self, event_key: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE notifications SET resolved_at = now() WHERE event_key = :ek AND resolved_at IS NULL"),
                {"ek": event_key},
            )
            return int(result.rowcount or 0)

    def prune_older_than(self, days: int) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM notifications WHERE created_at < now() - make_interval(days => :days)"),
                {"days": int(days)},
            )
            return int(result.rowcount or 0)
