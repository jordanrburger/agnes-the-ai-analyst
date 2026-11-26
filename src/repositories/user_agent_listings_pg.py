from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class UserAgentListingsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def for_user(self, user_id: str, user_email: str) -> dict[str, bool]:
        with self._engine.connect() as conn:
            used = conn.execute(
                sa.text(
                    "SELECT DISTINCT s.agent_id FROM chat_sessions s "
                    "WHERE s.user_email = :e AND s.agent_id IS NOT NULL "
                    "AND s.surface IN ('web', 'slack_dm', 'teams_dm') AND s.delegation_depth = 0 "
                    "AND EXISTS (SELECT 1 FROM chat_messages m WHERE m.session_id = s.id AND m.role = 'user')"
                ),
                {"e": user_email},
            ).all()
            rows = conn.execute(
                sa.text("SELECT agent_id, listed FROM user_agent_listings WHERE user_id = :u"), {"u": user_id}
            ).all()
        return {str(agent_id): True for (agent_id,) in used} | {str(a): bool(listed) for a, listed in rows}

    def set_listed(self, user_id: str, agent_id: str, listed: bool) -> bool:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO user_agent_listings (user_id, agent_id, listed, updated_at)
                       VALUES (:u, :a, :l, :now)
                       ON CONFLICT (user_id, agent_id) DO UPDATE SET
                         listed = EXCLUDED.listed,
                         updated_at = EXCLUDED.updated_at"""
                ),
                {"u": user_id, "a": agent_id, "l": listed, "now": datetime.now(UTC)},
            )
        return listed
