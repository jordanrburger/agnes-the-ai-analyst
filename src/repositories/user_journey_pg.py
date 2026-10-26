"""Postgres-backed repository for ``user_journey_state``.

Mirrors ``src/repositories/user_journey.py`` (the DuckDB impl) on the
``UserJourneyRepository`` public surface. Cross-engine parity is covered
by ``tests/db_pg/test_user_journey_contract.py``.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.repositories.user_journey import _ALL_FIELDS, JOURNEY_DEFAULT, _changed_columns


class UserJourneyPgRepository:
    """Postgres twin of ``UserJourneyRepository``."""

    def __init__(self, engine: Engine):
        self._engine = engine

    def get(self, user_id: str) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT first_asked, stack_setup_done, explored_stack, "
                    "catalog_discovered, use_anywhere, agent_created, onboarded, "
                    "successful_answers "
                    "FROM user_journey_state WHERE user_id = :user_id"
                ),
                {"user_id": user_id},
            ).first()
        if row is None:
            return dict(JOURNEY_DEFAULT)
        return {
            "first_asked": bool(row[0]),
            "stack_setup_done": bool(row[1]),
            "explored_stack": bool(row[2]),
            "catalog_discovered": bool(row[3]),
            "use_anywhere": bool(row[4]),
            "agent_created": bool(row[5]),
            "onboarded": bool(row[6]),
            "successful_answers": int(row[7]),
        }

    def update(self, user_id: str, **fields: Any) -> dict[str, Any]:
        unknown = set(fields) - set(_ALL_FIELDS)
        if unknown:
            raise ValueError(f"Unknown journey field(s): {sorted(unknown)}")

        row = {**JOURNEY_DEFAULT, **fields}
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    f"INSERT INTO user_journey_state (user_id, {', '.join(_ALL_FIELDS)}, updated_at) "
                    f"VALUES (:user_id, {', '.join(':' + name for name in _ALL_FIELDS)}, now()) "
                    f"ON CONFLICT (user_id) DO UPDATE SET {_changed_columns(fields)}"
                ),
                {"user_id": user_id, **row},
            )
        return self.get(user_id)

    def reset(self, user_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM user_journey_state WHERE user_id = :user_id"),
                {"user_id": user_id},
            )
