from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = "app_slug, label, tab_ids, position, updated_by, updated_at"


def _row(mapping: Any) -> dict[str, Any]:
    row = dict(mapping)
    tabs = row.get("tab_ids")
    if isinstance(tabs, str):
        tabs = json.loads(tabs)
    row["tab_ids"] = [str(tab) for tab in tabs or []]
    return row


class AppMenuSectionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def list_all(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM app_menu_sections ORDER BY position, label, app_slug")
            ).mappings()
            return [_row(row) for row in rows]

    def get(self, app_slug: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM app_menu_sections WHERE app_slug = :s"), {"s": app_slug}
                )
                .mappings()
                .first()
            )
            return _row(row) if row else None

    def upsert(
        self, app_slug: str, *, label: str, tab_ids: list[str], position: int, updated_by: str | None
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO app_menu_sections (app_slug, label, tab_ids, position, updated_by, updated_at) "
                        "VALUES (:s, :l, CAST(:t AS jsonb), :p, :u, CURRENT_TIMESTAMP) "
                        "ON CONFLICT (app_slug) DO UPDATE SET label = EXCLUDED.label, tab_ids = EXCLUDED.tab_ids, "
                        "position = EXCLUDED.position, updated_by = EXCLUDED.updated_by, "
                        f"updated_at = CURRENT_TIMESTAMP RETURNING {_COLUMNS}"
                    ),
                    {"s": app_slug, "l": label, "t": json.dumps(tab_ids), "p": position, "u": updated_by},
                )
                .mappings()
                .one()
            )
            return _row(row)

    def delete(self, app_slug: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(sa.text("DELETE FROM app_menu_sections WHERE app_slug = :s"), {"s": app_slug})
            return result.rowcount > 0

    def delete_for_app(self, app_slug: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(sa.text("DELETE FROM app_menu_sections WHERE app_slug = :s"), {"s": app_slug})
            return result.rowcount
