from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = "t.id, t.user_id, t.day, t.amount_usd, t.reason, t.granted_by_user_id, t.created_at, t.updated_at"


def _row(mapping: Any) -> dict[str, Any]:
    row = dict(mapping)
    row["amount_usd"] = float(row["amount_usd"])
    return row


class DailyBudgetTopupsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, user_id: str, day: date) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            found = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM daily_budget_topups t WHERE t.user_id = :u AND t.day = :d"),
                    {"u": user_id, "d": day},
                )
                .mappings()
                .first()
            )
        return _row(found) if found else None

    def amount_for_email(self, email: str, day: date) -> float:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text(
                    "SELECT t.amount_usd FROM daily_budget_topups t JOIN users u ON u.id = t.user_id "
                    "WHERE lower(u.email) = lower(:e) AND t.day = :d"
                ),
                {"e": email, "d": day},
            ).scalar()
        return float(value) if value is not None else 0.0

    def set(
        self, user_id: str, day: date, amount_usd: float, *, reason: str | None, granted_by_user_id: str | None
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            stored = (
                conn.execute(
                    sa.text(
                        f"""INSERT INTO daily_budget_topups AS t
                             (id, user_id, day, amount_usd, reason, granted_by_user_id, created_at, updated_at)
                           VALUES (:id, :u, :d, :a, :r, :g, :now, :now)
                           ON CONFLICT (user_id, day) DO UPDATE SET
                             amount_usd = EXCLUDED.amount_usd,
                             reason = EXCLUDED.reason,
                             granted_by_user_id = EXCLUDED.granted_by_user_id,
                             updated_at = EXCLUDED.updated_at
                           RETURNING {_COLUMNS}"""
                    ),
                    {
                        "id": str(uuid.uuid4()),
                        "u": user_id,
                        "d": day,
                        "a": amount_usd,
                        "r": reason,
                        "g": granted_by_user_id,
                        "now": now,
                    },
                )
                .mappings()
                .one()
            )
        return _row(stored)

    def delete(self, user_id: str, day: date) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM daily_budget_topups WHERE user_id = :u AND day = :d"),
                {"u": user_id, "d": day},
            )
        return bool(result.rowcount)
