from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class HomeLayoutsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT layout, updated_at FROM home_layouts WHERE user_id = :u"), {"u": user_id})
                .mappings()
                .first()
            )
        return None if row is None else {"layout": row["layout"], "updated_at": row["updated_at"]}

    def put(
        self, user_id: str, layout: dict[str, Any], *, if_updated_at: datetime | None = None, guarded: bool = False
    ) -> dict[str, Any] | None:
        params = {"u": user_id, "l": json.dumps(layout), "now": datetime.now(UTC), "base": if_updated_at}
        if guarded and if_updated_at is not None:
            sql = """UPDATE home_layouts SET layout = CAST(:l AS JSONB), updated_at = :now
                     WHERE user_id = :u AND updated_at <= :base
                     RETURNING layout, updated_at"""
        else:
            conflict = (
                "DO NOTHING" if guarded else "DO UPDATE SET layout = EXCLUDED.layout, updated_at = EXCLUDED.updated_at"
            )
            sql = f"""INSERT INTO home_layouts (user_id, layout, updated_at)
                      VALUES (:u, CAST(:l AS JSONB), :now)
                      ON CONFLICT (user_id) {conflict}
                      RETURNING layout, updated_at"""
        with self._engine.begin() as conn:
            row = conn.execute(sa.text(sql), params).mappings().first()
        return None if row is None else {"layout": row["layout"], "updated_at": row["updated_at"]}

    def delete(self, user_id: str) -> bool:
        with self._engine.begin() as conn:
            return conn.execute(sa.text("DELETE FROM home_layouts WHERE user_id = :u"), {"u": user_id}).rowcount > 0
