from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.engine import Engine


_RUN_LOCK_KEY = 7261530148812301


class AdminQueueNotificationStatePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def counts(self) -> dict[str, int]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT queue_key, last_count FROM admin_queue_notification_state")).all()
        return {str(key): int(count) for key, count in rows}

    def set_count(self, queue_key: str, count: int) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO admin_queue_notification_state (queue_key, last_count, updated_at) "
                    "VALUES (:k, :c, now()) "
                    "ON CONFLICT (queue_key) DO UPDATE SET last_count = EXCLUDED.last_count, updated_at = now()"
                ),
                {"k": queue_key, "c": int(count)},
            )

    def cutoffs(self) -> dict[str, datetime]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT queue_key, per_item_since FROM admin_queue_notification_state")
            ).all()
        return {str(key): since for key, since in rows if since is not None}

    def start_rollout(self, queue_key: str, backlog_ids: Sequence[str]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO admin_queue_notification_state (queue_key, last_count, updated_at, per_item_since) "
                    "VALUES (:k, 0, now(), now()) "
                    "ON CONFLICT (queue_key) DO UPDATE SET "
                    "per_item_since = COALESCE(admin_queue_notification_state.per_item_since, now())"
                ),
                {"k": queue_key},
            )
            conn.execute(sa.text("DELETE FROM admin_queue_backlog WHERE queue_key = :k"), {"k": queue_key})
            if backlog_ids:
                conn.execute(
                    sa.text(
                        "INSERT INTO admin_queue_backlog (queue_key, item_id) "
                        "SELECT :k, unnest(CAST(:ids AS text[])) ON CONFLICT DO NOTHING"
                    ),
                    {"k": queue_key, "ids": list(backlog_ids)},
                )

    def backlog_ids(self, queue_key: str) -> set[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT item_id FROM admin_queue_backlog WHERE queue_key = :k"), {"k": queue_key}
            ).all()
        return {str(r[0]) for r in rows}

    def remove_backlog(self, queue_key: str, item_ids: Sequence[str]) -> None:
        if not item_ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "DELETE FROM admin_queue_backlog WHERE queue_key = :k AND item_id = ANY(CAST(:ids AS text[]))"
                ),
                {"k": queue_key, "ids": list(item_ids)},
            )

    def reset_queue(self, queue_key: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM admin_queue_backlog WHERE queue_key = :k"), {"k": queue_key})
            conn.execute(
                sa.text(
                    "UPDATE admin_queue_notification_state SET per_item_since = NULL, last_count = 0, "
                    "updated_at = now() WHERE queue_key = :k"
                ),
                {"k": queue_key},
            )

    @contextmanager
    def exclusive_run(self) -> Iterator[bool]:
        conn = self._engine.connect()
        try:
            acquired = bool(conn.execute(sa.text("SELECT pg_try_advisory_lock(:key)"), {"key": _RUN_LOCK_KEY}).scalar())
            try:
                yield acquired
            finally:
                if acquired:
                    conn.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": _RUN_LOCK_KEY})
        finally:
            conn.close()
