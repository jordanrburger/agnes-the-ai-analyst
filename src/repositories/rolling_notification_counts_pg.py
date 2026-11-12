from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.notifications import RollingNotificationCount


class RollingNotificationCountsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._t = RollingNotificationCount.__table__

    def get(self, user_id: str, event_key: str) -> int:
        stmt = sa.select(self._t.c.last_count).where(self._t.c.user_id == user_id, self._t.c.event_key == event_key)
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
            return int(row[0]) if row else 0

    def set(self, user_id: str, event_key: str, count: int) -> None:
        stmt = (
            pg_insert(self._t)
            .values(user_id=user_id, event_key=event_key, last_count=int(count))
            .on_conflict_do_update(
                index_elements=[self._t.c.user_id, self._t.c.event_key],
                set_={"last_count": int(count), "updated_at": sa.func.now()},
            )
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def keys_with_prefix(self, prefix: str) -> list[dict[str, Any]]:
        escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        stmt = sa.select(self._t).where(self._t.c.event_key.like(f"{escaped}%", escape="\\"))
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]
