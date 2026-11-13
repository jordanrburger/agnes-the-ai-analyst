from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_EMPTY: dict[str, Any] = {
    "cursor": None,
    "cursor_at": None,
    "results": None,
    "last_success_at": None,
    "last_error": None,
    "last_error_at": None,
}

_MAX_ERROR = 200


class SupportPullStatePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get(self) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT cursor, cursor_at, results, last_success_at, last_error, last_error_at "
                        "FROM support_pull_state WHERE id = 1"
                    )
                )
                .mappings()
                .first()
            )
        return dict(row) if row else dict(_EMPTY)

    def store_answer(
        self, *, previous: str | None, cursor: str, cursor_at: datetime | None, results: dict[str, Any] | None
    ) -> bool:
        with self._engine.begin() as conn:
            stored = conn.execute(
                sa.text(
                    "INSERT INTO support_pull_state "
                    "(id, cursor, cursor_at, results, last_success_at, last_error, last_error_at, updated_at) "
                    "VALUES (1, :cursor, :cursor_at, CAST(:results AS jsonb), now(), NULL, NULL, now()) "
                    "ON CONFLICT (id) DO UPDATE SET cursor = EXCLUDED.cursor, cursor_at = EXCLUDED.cursor_at, "
                    "results = EXCLUDED.results, last_success_at = now(), last_error = NULL, "
                    "last_error_at = NULL, updated_at = now() "
                    "WHERE support_pull_state.cursor IS NOT DISTINCT FROM CAST(:previous AS text)"
                ),
                {
                    "previous": previous,
                    "cursor": cursor,
                    "cursor_at": cursor_at,
                    "results": None if results is None else json.dumps(results),
                },
            )
        return stored.rowcount == 1

    def record_error(self, error: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO support_pull_state (id, last_error, last_error_at, updated_at) "
                    "VALUES (1, :error, now(), now()) "
                    "ON CONFLICT (id) DO UPDATE SET last_error = EXCLUDED.last_error, "
                    "last_error_at = now(), updated_at = now()"
                ),
                {"error": error[:_MAX_ERROR]},
            )
