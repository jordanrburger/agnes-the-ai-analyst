from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class MaterializedResultBasesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get(self, table_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT table_id, source_bases, recorded_at FROM materialized_result_bases WHERE table_id = :id"
                    ),
                    {"id": table_id},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        out = dict(row)
        if isinstance(out.get("source_bases"), str):
            out["source_bases"] = json.loads(out["source_bases"])
        return out

    def put(self, table_id: str, source_bases: list[Any] | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO materialized_result_bases (table_id, source_bases, recorded_at)
                       VALUES (:id, CAST(:bases AS JSONB), CURRENT_TIMESTAMP)
                       ON CONFLICT (table_id) DO UPDATE SET
                         source_bases = EXCLUDED.source_bases,
                         recorded_at = EXCLUDED.recorded_at"""
                ),
                {"id": table_id, "bases": json.dumps(source_bases) if source_bases is not None else None},
            )

    def delete(self, table_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM materialized_result_bases WHERE table_id = :id"), {"id": table_id})
