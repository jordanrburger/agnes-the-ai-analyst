from __future__ import annotations

from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.engine import Engine


@dataclass(frozen=True)
class TeamsThreadSession:
    chat_id: str
    user_email: str


class TeamsThreadsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def open_sessions(self, conversation_id: str) -> list[TeamsThreadSession]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT t.chat_id, t.user_email FROM teams_threads t "
                    "JOIN chat_sessions s ON s.id = t.chat_id "
                    "WHERE t.conversation_id = :c AND s.archived = FALSE "
                    "ORDER BY s.started_at, s.id"
                ),
                {"c": conversation_id},
            ).all()
        return [TeamsThreadSession(chat_id=row[0], user_email=row[1]) for row in rows]

    def record(self, *, chat_id: str, conversation_id: str, user_email: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO teams_threads (chat_id, conversation_id, user_email) "
                    "VALUES (:id, :c, :e) ON CONFLICT (chat_id) DO NOTHING"
                ),
                {"id": chat_id, "c": conversation_id, "e": user_email},
            )
