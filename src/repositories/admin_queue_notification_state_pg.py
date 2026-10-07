from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.engine import Engine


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
