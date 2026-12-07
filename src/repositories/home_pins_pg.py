from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_COLUMNS = "id, user_id, artifact_id, query_name, position, kind, created_at"


class HomePinLimitReached(Exception):
    pass


class HomePinsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def list_for_user(self, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return self._list_on(conn, user_id)

    def _list_on(self, conn: Connection, user_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            sa.text(f"SELECT {_COLUMNS} FROM home_pins WHERE user_id = :u ORDER BY position, created_at, id"),
            {"u": user_id},
        ).mappings()
        return [dict(row) for row in rows]

    def add(
        self, user_id: str, artifact_id: str, query_name: str, *, limit: int, kind: str = "artifact"
    ) -> tuple[dict[str, Any], bool]:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"home_pins:{user_id}"})
            existing = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM home_pins "
                        "WHERE user_id = :u AND artifact_id = :a AND query_name = :q AND kind = :k"
                    ),
                    {"u": user_id, "a": artifact_id, "q": query_name, "k": kind},
                )
                .mappings()
                .first()
            )
            if existing is not None:
                return dict(existing), False
            count, top = conn.execute(
                sa.text("SELECT COUNT(*), COALESCE(MAX(position), -1) FROM home_pins WHERE user_id = :u"),
                {"u": user_id},
            ).one()
            if count >= limit:
                raise HomePinLimitReached
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO home_pins (id, user_id, artifact_id, query_name, position, kind) "
                        f"VALUES (:id, :u, :a, :q, :p, :k) RETURNING {_COLUMNS}"
                    ),
                    {
                        "id": str(uuid.uuid4()),
                        "u": user_id,
                        "a": artifact_id,
                        "q": query_name,
                        "p": int(top) + 1,
                        "k": kind,
                    },
                )
                .mappings()
                .one()
            )
            return dict(row), True

    def delete(self, user_id: str, pin_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM home_pins WHERE id = :id AND user_id = :u"), {"id": pin_id, "u": user_id}
            )
            return result.rowcount > 0

    def reorder(self, user_id: str, ids: Sequence[str]) -> list[dict[str, Any]] | None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"home_pins:{user_id}"})
            current = {row["id"] for row in self._list_on(conn, user_id)}
            if len(ids) != len(set(ids)) or set(ids) != current:
                return None
            for position, pin_id in enumerate(ids):
                conn.execute(
                    sa.text("UPDATE home_pins SET position = :p WHERE id = :id AND user_id = :u"),
                    {"p": position, "id": pin_id, "u": user_id},
                )
            return self._list_on(conn, user_id)

    def get_value(self, pin_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT pin_id, value, previous, period, target, unit, series, app_id, source, fetched_at, "
                        "attempted_at, last_error FROM home_pin_values WHERE pin_id = :id"
                    ),
                    {"id": pin_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def bind(self, pin_id: str, *, app_id: str, source: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO home_pin_values (pin_id, app_id, source, attempted_at) "
                    "VALUES (:id, :a, :s, to_timestamp(0)) "
                    "ON CONFLICT (pin_id) DO UPDATE SET app_id = COALESCE(home_pin_values.app_id, :a)"
                ),
                {"id": pin_id, "a": app_id, "s": source},
            )

    def record_attempt(
        self,
        pin_id: str,
        *,
        now: datetime,
        app_id: str | None = None,
        source: str | None = None,
        value: float | None = None,
        previous: float | None = None,
        period: str | None = None,
        target: float | None = None,
        unit: str | None = None,
        series: list[list[Any]] | None = None,
        error: str | None = None,
        clear: bool = False,
    ) -> None:
        with self._engine.begin() as conn:
            if error is None:
                conn.execute(
                    sa.text(
                        "INSERT INTO home_pin_values "
                        "(pin_id, value, previous, period, target, unit, series, app_id, source, fetched_at, "
                        "attempted_at, last_error) "
                        "VALUES (:id, :v, :p, :per, :t, :u, CAST(:ser AS jsonb), :a, :s, :now, :now, NULL) "
                        "ON CONFLICT (pin_id) DO UPDATE SET value = :v, previous = :p, period = :per, "
                        "target = :t, unit = :u, series = CAST(:ser AS jsonb), app_id = :a, source = :s, fetched_at = :now, "
                        "attempted_at = :now, last_error = NULL"
                    ),
                    {
                        "id": pin_id,
                        "v": value,
                        "p": previous,
                        "per": period,
                        "t": target,
                        "u": unit,
                        "ser": None if series is None else json.dumps(series),
                        "a": app_id,
                        "s": source,
                        "now": now,
                    },
                )
            elif clear:
                conn.execute(
                    sa.text(
                        "INSERT INTO home_pin_values (pin_id, app_id, source, attempted_at, last_error) "
                        "VALUES (:id, :a, :s, :now, :e) "
                        "ON CONFLICT (pin_id) DO UPDATE SET value = NULL, previous = NULL, period = NULL, "
                        "target = NULL, unit = NULL, series = NULL, fetched_at = NULL, app_id = :a, source = :s, "
                        "attempted_at = :now, last_error = :e"
                    ),
                    {"id": pin_id, "a": app_id, "s": source, "now": now, "e": error},
                )
            else:
                conn.execute(
                    sa.text(
                        "INSERT INTO home_pin_values (pin_id, app_id, source, attempted_at, last_error) "
                        "VALUES (:id, :a, :s, :now, :e) "
                        "ON CONFLICT (pin_id) DO UPDATE SET attempted_at = :now, last_error = :e"
                    ),
                    {"id": pin_id, "a": app_id, "s": source, "now": now, "e": error},
                )
