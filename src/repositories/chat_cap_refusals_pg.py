from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class ChatCapRefusalsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record(self, user_id: str, cap_usd: float, spent_usd: float, surface: str | None, harness: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_cap_refusals (id, user_id, cap_usd, spent_usd, surface, harness) "
                    "VALUES (:id, :user_id, :cap_usd, :spent_usd, :surface, :harness)"
                ),
                {
                    "id": str(uuid4()),
                    "user_id": user_id,
                    "cap_usd": cap_usd,
                    "spent_usd": spent_usd,
                    "surface": surface,
                    "harness": harness,
                },
            )

    def delete_for_user(self, user_id: str) -> int:
        if not user_id:
            return 0
        with self._engine.begin() as conn:
            result = conn.execute(sa.text("DELETE FROM chat_cap_refusals WHERE user_id = :uid"), {"uid": user_id})
        return result.rowcount or 0

    def prune_older_than(self, days: int) -> int:
        cutoff = datetime.now(UTC) - timedelta(days=days)
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM chat_cap_refusals WHERE created_at < :cutoff"), {"cutoff": cutoff}
            )
        return result.rowcount or 0
