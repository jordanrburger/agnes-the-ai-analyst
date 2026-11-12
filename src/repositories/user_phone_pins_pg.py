from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class UserPhonePinsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT user_id, pin_hash, updated_at, locked_at FROM user_phone_pins WHERE user_id = :u"),
                {"u": user_id},
            ).first()
        return None if row is None else dict(row._mapping)

    def set(self, user_id: str, pin_hash: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "INSERT INTO user_phone_pins (user_id, pin_hash, updated_at, locked_at) VALUES (:u, :h, :t, NULL) "
                    "ON CONFLICT (user_id) DO UPDATE SET pin_hash = EXCLUDED.pin_hash, "
                    "updated_at = EXCLUDED.updated_at, locked_at = NULL "
                    "RETURNING user_id, pin_hash, updated_at, locked_at"
                ),
                {"u": user_id, "h": pin_hash, "t": datetime.now(UTC)},
            ).one()
        return dict(row._mapping)

    def delete(self, user_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(sa.text("DELETE FROM user_phone_pins WHERE user_id = :u"), {"u": user_id})
        return result.rowcount == 1

    def lock(self, user_id: str, now: datetime) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE user_phone_pins SET locked_at = :t WHERE user_id = :u AND locked_at IS NULL"),
                {"u": user_id, "t": now},
            )
        return result.rowcount == 1
