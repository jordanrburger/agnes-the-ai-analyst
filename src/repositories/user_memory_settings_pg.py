from __future__ import annotations

from typing import cast

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.user_memory_settings import UserMemorySetting

MODES = frozenset({"ask", "auto", "off"})
DEFAULT_MODE = "auto"

_table = cast(sa.Table, UserMemorySetting.__table__)


class UserMemorySettingsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get_mode(self, user_id: str) -> str:
        with self._engine.connect() as conn:
            mode = conn.execute(sa.select(_table.c.mode).where(_table.c.user_id == user_id)).scalar()
        return mode if mode in MODES else DEFAULT_MODE

    def modes_for(self, user_ids: list[str]) -> dict[str, str]:
        wanted = sorted(set(user_ids))
        if not wanted:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(sa.select(_table.c.user_id, _table.c.mode).where(_table.c.user_id.in_(wanted))).all()
        stored = {str(user_id): str(mode) for user_id, mode in rows if mode in MODES}
        return {user_id: stored.get(user_id, DEFAULT_MODE) for user_id in wanted}

    def set_mode(self, user_id: str, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"unknown personal memory mode: {mode!r}")
        stmt = pg_insert(_table).values(user_id=user_id, mode=mode)
        with self._engine.begin() as conn:
            conn.execute(
                stmt.on_conflict_do_update(index_elements=["user_id"], set_={"mode": mode, "updated_at": sa.func.now()})
            )
