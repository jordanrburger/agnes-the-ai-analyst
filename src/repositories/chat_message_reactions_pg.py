from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class ChatMessageReactionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def set(
        self,
        *,
        session_id: str,
        turn_id: str,
        anchor: str,
        user_id: str,
        emoji: str | None,
        excerpt: str,
    ) -> None:
        key = {"session_id": session_id, "turn_id": turn_id, "anchor": anchor, "user_id": user_id}
        with self._engine.begin() as conn:
            if emoji is None:
                conn.execute(
                    sa.text(
                        "DELETE FROM chat_message_reactions WHERE session_id = :session_id AND turn_id = :turn_id "
                        "AND anchor = :anchor AND user_id = :user_id AND told_at IS NULL"
                    ),
                    key,
                )
                conn.execute(
                    sa.text(
                        "UPDATE chat_message_reactions SET emoji = NULL, updated_at = clock_timestamp() "
                        "WHERE session_id = :session_id AND turn_id = :turn_id AND anchor = :anchor "
                        "AND user_id = :user_id AND emoji IS NOT NULL"
                    ),
                    key,
                )
                return
            conn.execute(
                sa.text(
                    """
                    INSERT INTO chat_message_reactions
                      (id, session_id, turn_id, anchor, user_id, emoji, excerpt, created_at, updated_at)
                    VALUES
                      (:id, :session_id, :turn_id, :anchor, :user_id, :emoji, :excerpt,
                       clock_timestamp(), clock_timestamp())
                    ON CONFLICT (session_id, turn_id, anchor, user_id) DO UPDATE
                      SET emoji = EXCLUDED.emoji,
                          excerpt = EXCLUDED.excerpt,
                          updated_at = clock_timestamp()
                    """
                ),
                {**key, "id": str(uuid4()), "emoji": emoji, "excerpt": excerpt},
            )

    def list_for_session(self, session_id: str, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT turn_id, anchor, emoji, updated_at FROM chat_message_reactions "
                        "WHERE session_id = :session_id AND user_id = :user_id AND emoji IS NOT NULL "
                        "ORDER BY updated_at"
                    ),
                    {"session_id": session_id, "user_id": user_id},
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def untold(self, session_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, turn_id, anchor, user_id, emoji, excerpt, updated_at, told_at "
                        "FROM chat_message_reactions WHERE session_id = :session_id "
                        "AND (told_at IS NULL OR updated_at > told_at) ORDER BY updated_at LIMIT :limit"
                    ),
                    {"session_id": session_id, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def mark_told(self, session_id: str, told: list[tuple[str, datetime]]) -> None:
        if not told:
            return
        with self._engine.begin() as conn:
            for reaction_id, updated_at in told:
                conn.execute(
                    sa.text(
                        "UPDATE chat_message_reactions SET told_at = updated_at "
                        "WHERE id = :id AND session_id = :session_id AND updated_at = :updated_at"
                    ),
                    {"id": reaction_id, "session_id": session_id, "updated_at": updated_at},
                )
            conn.execute(
                sa.text(
                    "DELETE FROM chat_message_reactions WHERE session_id = :session_id "
                    "AND emoji IS NULL AND told_at IS NOT NULL AND told_at >= updated_at"
                ),
                {"session_id": session_id},
            )
