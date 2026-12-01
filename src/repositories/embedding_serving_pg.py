from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

KEY = "builtin"
RETIRED_KEY = "retired"
SEARCH_KEY = "search"
_FILL_COLUMNS = "model, after_id, found, done, pass_started_at"


class EmbeddingServingPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(sa.text("SELECT model FROM embedding_serving WHERE key = :k"), {"k": KEY}).scalar()

    def ensure(self, model: str) -> str:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO embedding_serving (key, model) VALUES (:k, :m) ON CONFLICT (key) DO NOTHING"),
                {"k": KEY, "m": model},
            )
            return conn.execute(sa.text("SELECT model FROM embedding_serving WHERE key = :k"), {"k": KEY}).scalar_one()

    def set(self, model: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO embedding_serving (key, model) VALUES (:k, :m) "
                    "ON CONFLICT (key) DO UPDATE SET model = excluded.model, updated_at = now()"
                ),
                {"k": KEY, "m": model},
            )

    def serving_age_seconds(self) -> float:
        with self._engine.connect() as conn:
            age = conn.execute(
                sa.text("SELECT extract(epoch FROM now() - updated_at) FROM embedding_serving WHERE key = :k"),
                {"k": KEY},
            ).scalar()
        return float(age) if age is not None else 0.0

    def retired(self) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT model FROM embedding_serving WHERE key = :k"), {"k": RETIRED_KEY}
            ).scalar()

    def mark_retired(self, model: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO embedding_serving (key, model) VALUES (:k, :m) "
                    "ON CONFLICT (key) DO UPDATE SET model = excluded.model, updated_at = now()"
                ),
                {"k": RETIRED_KEY, "m": model},
            )

    def clear_retired(self) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM embedding_serving WHERE key = :k"), {"k": RETIRED_KEY})

    def search(self) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT model FROM embedding_serving WHERE key = :k"), {"k": SEARCH_KEY}
            ).scalar()

    def set_search(self, model: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO embedding_serving (key, model) VALUES (:k, :m) "
                    "ON CONFLICT (key) DO UPDATE SET model = excluded.model, updated_at = now()"
                ),
                {"k": SEARCH_KEY, "m": model},
            )

    def switched_at(self) -> datetime | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT updated_at FROM embedding_serving WHERE key = :k"), {"k": SEARCH_KEY}
            ).scalar()

    def find_fill(self, model: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text(f"SELECT {_FILL_COLUMNS} FROM embedding_fill WHERE model = :m"), {"m": model})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def fill(self, model: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO embedding_fill (model) VALUES (:m) ON CONFLICT (model) DO NOTHING"),
                {"m": model},
            )
            row = conn.execute(
                sa.text(f"SELECT {_FILL_COLUMNS} FROM embedding_fill WHERE model = :m"), {"m": model}
            ).mappings()
            return dict(row.one())

    def advance_fill(self, model: str, after_id: str, found: int) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE embedding_fill SET after_id = :a, found = found + :f WHERE model = :m"),
                {"m": model, "a": after_id, "f": int(found)},
            )

    def restart_fill(self, model: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE embedding_fill SET after_id = NULL, found = 0, done = false, pass_started_at = now() "
                    "WHERE model = :m"
                ),
                {"m": model},
            )

    def finish_fill(self, model: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("UPDATE embedding_fill SET done = true WHERE model = :m"), {"m": model})

    def has_endpoint_fill(self) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text("SELECT EXISTS (SELECT 1 FROM embedding_fill WHERE model LIKE :endpoint)"),
                    {"endpoint": "%#%"},
                ).scalar()
            )

    def drop_fills(self, keep: str | None = None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM embedding_fill WHERE model IS DISTINCT FROM CAST(:keep AS text)"),
                {"keep": keep},
            )
