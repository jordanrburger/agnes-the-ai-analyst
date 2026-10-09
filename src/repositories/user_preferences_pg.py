from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.models.user_preferences import PREFERRED_LANGUAGES


class UserPreferencesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_language(self, user_id: str) -> str | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT language FROM user_preferences WHERE user_id = :u"), {"u": user_id}
            ).scalar()
        return value if value in PREFERRED_LANGUAGES else None

    def set_language(self, user_id: str, language: str | None) -> str | None:
        if language is not None and language not in PREFERRED_LANGUAGES:
            raise ValueError("unsupported_language")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO user_preferences (user_id, language, updated_at)
                       VALUES (:u, :l, :now)
                       ON CONFLICT (user_id) DO UPDATE SET
                         language = EXCLUDED.language,
                         updated_at = EXCLUDED.updated_at"""
                ),
                {"u": user_id, "l": language, "now": datetime.now(UTC)},
            )
        return language
