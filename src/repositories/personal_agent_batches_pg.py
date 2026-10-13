from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class PersonalAgentBatchesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get(self, batch_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM personal_agent_batches WHERE id = :id"), {"id": batch_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def append_read_deps(self, batch_id: str, dep: dict[str, Any]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE personal_agent_batches SET read_deps = read_deps || CAST(:dep AS jsonb) WHERE id = :id"
                ),
                {"id": batch_id, "dep": json.dumps([dep])},
            )
