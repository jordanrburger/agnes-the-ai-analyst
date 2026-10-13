from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class PersonalAgentRulesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def live(self, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM personal_agent_rules WHERE user_id = :uid AND superseded_at IS NULL ORDER BY version"
                ),
                {"uid": user_id},
            ).mappings()
            return [dict(row) for row in rows]
