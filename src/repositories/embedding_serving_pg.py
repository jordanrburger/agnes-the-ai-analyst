from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.engine import Engine

KEY = "builtin"
RETIRED_KEY = "retired"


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
