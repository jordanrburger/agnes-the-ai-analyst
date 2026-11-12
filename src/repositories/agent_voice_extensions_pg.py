from __future__ import annotations

import secrets
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.engine import Engine

EXTENSION_MIN = 1000
EXTENSION_MAX = 9999
RANDOM_TRIES = 16


class ExtensionsExhausted(Exception):
    pass


def _random_extension() -> int:
    return EXTENSION_MIN + secrets.randbelow(EXTENSION_MAX - EXTENSION_MIN + 1)


class AgentVoiceExtensionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, agent_id: str) -> int | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT extension FROM agent_voice_extensions WHERE agent_id = :a"), {"a": agent_id}
            ).scalar()
        return None if value is None else int(value)

    def agent_for(self, extension: int) -> str | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT agent_id FROM agent_voice_extensions WHERE extension = :e"), {"e": extension}
            ).scalar()
        return None if value is None else str(value)

    def _free_extension(self, conn: sa.Connection) -> int | None:
        value = conn.execute(
            sa.text(
                "SELECT g FROM generate_series(CAST(:lo AS integer), CAST(:hi AS integer)) AS g "
                "WHERE NOT EXISTS (SELECT 1 FROM agent_voice_extensions e WHERE e.extension = g) "
                "ORDER BY random() LIMIT 1"
            ),
            {"lo": EXTENSION_MIN, "hi": EXTENSION_MAX},
        ).scalar()
        return None if value is None else int(value)

    def _try_insert(self, conn: sa.Connection, agent_id: str, extension: int) -> bool:
        inserted = conn.execute(
            sa.text(
                "INSERT INTO agent_voice_extensions (extension, agent_id, assigned_at) VALUES (:e, :a, :t) "
                "ON CONFLICT DO NOTHING RETURNING extension"
            ),
            {"e": extension, "a": agent_id, "t": datetime.now(UTC)},
        ).scalar()
        return inserted is not None

    def _owned(self, conn: sa.Connection, agent_id: str) -> int | None:
        value = conn.execute(
            sa.text("SELECT extension FROM agent_voice_extensions WHERE agent_id = :a"), {"a": agent_id}
        ).scalar()
        return None if value is None else int(value)

    def ensure(self, agent_id: str) -> int:
        with self._engine.begin() as conn:
            for _ in range(RANDOM_TRIES):
                owned = self._owned(conn, agent_id)
                if owned is not None:
                    return owned
                extension = _random_extension()
                if self._try_insert(conn, agent_id, extension):
                    return extension
            while True:
                owned = self._owned(conn, agent_id)
                if owned is not None:
                    return owned
                candidate = self._free_extension(conn)
                if candidate is None:
                    raise ExtensionsExhausted(agent_id)
                if self._try_insert(conn, agent_id, candidate):
                    return candidate
