from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class ChatTurnOutputsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def list_for_session(self, session_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT session_id, turn_id, path, name, size_bytes, change_token, recorded_at "
                        "FROM chat_turn_outputs "
                        "WHERE session_id = :session_id ORDER BY recorded_at, path"
                    ),
                    {"session_id": session_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def delete_for_session(self, session_id: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM chat_turn_outputs WHERE session_id = :session_id"), {"session_id": session_id}
            )
        return result.rowcount or 0

    def record(self, session_id: str, turn_id: str, files: list[dict[str, Any]]) -> None:
        if not files:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO chat_turn_outputs (session_id, turn_id, path, name, size_bytes, change_token)
                    VALUES (:session_id, :turn_id, :path, :name, :size_bytes, :change_token)
                    ON CONFLICT (session_id, turn_id, path)
                    DO UPDATE SET size_bytes = EXCLUDED.size_bytes, change_token = EXCLUDED.change_token,
                                  recorded_at = current_timestamp
                    """
                ),
                [
                    {
                        "session_id": session_id,
                        "turn_id": turn_id,
                        "path": f["path"],
                        "name": f["name"],
                        "size_bytes": int(f["size_bytes"]),
                        "change_token": str(f["change_token"]),
                    }
                    for f in files
                ],
            )
