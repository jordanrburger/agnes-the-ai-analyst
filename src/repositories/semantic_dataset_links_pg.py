from __future__ import annotations

import secrets
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.models.semantic_dataset_links import SemanticDatasetLink


def _link_id() -> str:
    return f"sdl_{secrets.token_hex(8)}"


class SemanticDatasetLinksPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._table = SemanticDatasetLink.__table__

    def upsert(self, *, model_id: str, dataset_name: str, table_id: str, created_by: str | None) -> dict[str, Any]:
        statement = sa.text(
            "INSERT INTO semantic_dataset_links (id, model_id, dataset_name, table_id, created_by) "
            "VALUES (:id, :model_id, :dataset_name, :table_id, :created_by) "
            "ON CONFLICT (model_id, lower(dataset_name)) DO UPDATE SET "
            "table_id = EXCLUDED.table_id, dataset_name = EXCLUDED.dataset_name, "
            "created_by = EXCLUDED.created_by, updated_at = CURRENT_TIMESTAMP "
            "RETURNING id, model_id, dataset_name, table_id, created_by, created_at, updated_at"
        )
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    statement,
                    {
                        "id": _link_id(),
                        "model_id": model_id,
                        "dataset_name": dataset_name,
                        "table_id": table_id,
                        "created_by": created_by,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def delete(self, *, model_id: str, dataset_name: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.delete(self._table).where(
                    self._table.c.model_id == model_id,
                    sa.func.lower(self._table.c.dataset_name) == dataset_name.casefold(),
                )
            )
        return result.rowcount > 0

    def list_for_model(self, model_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(self._table).where(self._table.c.model_id == model_id).order_by(self._table.c.dataset_name)
            ).mappings()
            return [dict(r) for r in rows]

    def list_all(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.select(self._table).order_by(self._table.c.model_id, self._table.c.dataset_name))
            return [dict(r) for r in rows.mappings()]

    def lookup(self) -> dict[tuple[str, str], str]:
        return {(r["model_id"], r["dataset_name"].casefold()): r["table_id"] for r in self.list_all()}
