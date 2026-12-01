from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.models.user_preferences import (
    APPROVAL_LEVELS,
    ARTIFACT_COMMENT_EMAILS,
    ARTIFACT_LIVE_CURSORS,
    PREFERRED_LANGUAGES,
)


class UserPreferencesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_language(self, user_id: str) -> str | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT language FROM user_preferences WHERE user_id = :u"), {"u": user_id}
            ).scalar()
        return value if value in PREFERRED_LANGUAGES else None

    def recent_user_texts(self, user_id: str, *, limit: int = 20) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT m.content FROM chat_messages m JOIN chat_sessions s ON s.id = m.session_id "
                    "JOIN users u ON lower(u.email) = lower(s.user_email) WHERE u.id = :u AND m.role = 'user' "
                    "AND s.surface <> 'api' AND s.delegated_from IS NULL "
                    "AND m.created_at > now() - interval '30 days' ORDER BY m.created_at DESC LIMIT :n"
                ),
                {"u": user_id, "n": int(limit)},
            ).all()
        return [str(r[0] or "") for r in rows]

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

    def get_artifact_comment_emails(self, user_id: str) -> str:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT artifact_comment_emails FROM user_preferences WHERE user_id = :u"), {"u": user_id}
            ).scalar()
        return value if value in ARTIFACT_COMMENT_EMAILS else "all"

    def set_artifact_comment_emails(self, user_id: str, value: str) -> str:
        if value not in ARTIFACT_COMMENT_EMAILS:
            raise ValueError("unsupported_artifact_comment_emails")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO user_preferences (user_id, artifact_comment_emails, updated_at)
                       VALUES (:u, :v, :now)
                       ON CONFLICT (user_id) DO UPDATE SET
                         artifact_comment_emails = EXCLUDED.artifact_comment_emails,
                         updated_at = EXCLUDED.updated_at"""
                ),
                {"u": user_id, "v": value, "now": datetime.now(UTC)},
            )
        return value

    def get_question_offers(self, user_id: str) -> bool:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT question_offers FROM user_preferences WHERE user_id = :u"), {"u": user_id}
            ).scalar()
        return value is not False

    def set_question_offers(self, user_id: str, enabled: bool) -> bool:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO user_preferences (user_id, question_offers, updated_at)
                       VALUES (:u, :v, :now)
                       ON CONFLICT (user_id) DO UPDATE SET
                         question_offers = EXCLUDED.question_offers,
                         updated_at = EXCLUDED.updated_at"""
                ),
                {"u": user_id, "v": enabled, "now": datetime.now(UTC)},
            )
        return enabled

    def get_decision_offers(self, user_id: str) -> bool:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT decision_offers FROM user_preferences WHERE user_id = :u"), {"u": user_id}
            ).scalar()
        return value is not False

    def set_decision_offers(self, user_id: str, enabled: bool) -> bool:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO user_preferences (user_id, decision_offers, updated_at)
                       VALUES (:u, :v, :now)
                       ON CONFLICT (user_id) DO UPDATE SET
                         decision_offers = EXCLUDED.decision_offers,
                         updated_at = EXCLUDED.updated_at"""
                ),
                {"u": user_id, "v": enabled, "now": datetime.now(UTC)},
            )
        return enabled

    def get_google_chat_notifications(self, user_id: str) -> bool:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT google_chat_notifications FROM user_preferences WHERE user_id = :u"), {"u": user_id}
            ).scalar()
        return value is not False

    def set_google_chat_notifications(self, user_id: str, enabled: bool) -> bool:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO user_preferences (user_id, google_chat_notifications, updated_at)
                       VALUES (:u, :v, :now)
                       ON CONFLICT (user_id) DO UPDATE SET
                         google_chat_notifications = EXCLUDED.google_chat_notifications,
                         updated_at = EXCLUDED.updated_at"""
                ),
                {"u": user_id, "v": bool(enabled), "now": datetime.now(UTC)},
            )
        return bool(enabled)

    def get_artifact_live_cursors(self, user_id: str) -> str:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT artifact_live_cursors FROM user_preferences WHERE user_id = :u"), {"u": user_id}
            ).scalar()
        return value if value in ARTIFACT_LIVE_CURSORS else "unset"

    def get_artifact_live_cursors_many(self, user_ids: list[str]) -> dict[str, str]:
        if not user_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT user_id, artifact_live_cursors FROM user_preferences WHERE user_id = ANY(:u)"),
                {"u": list(user_ids)},
            ).all()
        found = {str(row[0]): row[1] for row in rows}
        return {
            user_id: found[user_id] if found.get(user_id) in ARTIFACT_LIVE_CURSORS else "unset" for user_id in user_ids
        }

    def set_artifact_live_cursors(self, user_id: str, value: str) -> str:
        if value not in ARTIFACT_LIVE_CURSORS:
            raise ValueError("unsupported_artifact_live_cursors")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO user_preferences (user_id, artifact_live_cursors, updated_at)
                       VALUES (:u, :v, :now)
                       ON CONFLICT (user_id) DO UPDATE SET
                         artifact_live_cursors = EXCLUDED.artifact_live_cursors,
                         updated_at = EXCLUDED.updated_at"""
                ),
                {"u": user_id, "v": value, "now": datetime.now(UTC)},
            )
        return value

    def get_approval_level(self, user_id: str) -> str:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT approval_level FROM user_preferences WHERE user_id = :u"), {"u": user_id}
            ).scalar()
        return value if value in APPROVAL_LEVELS else "ask"

    def set_approval_level(self, user_id: str, level: str) -> str:
        if level not in APPROVAL_LEVELS:
            raise ValueError("unsupported_approval_level")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO user_preferences (user_id, approval_level, updated_at)
                       VALUES (:u, :v, :now)
                       ON CONFLICT (user_id) DO UPDATE SET
                         approval_level = EXCLUDED.approval_level,
                         updated_at = EXCLUDED.updated_at"""
                ),
                {"u": user_id, "v": level, "now": datetime.now(UTC)},
            )
        return level

    def get_agent_approval_level(self, user_id: str, agent_id: str) -> str | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT level FROM user_agent_approval_levels WHERE user_id = :u AND agent_id = :a"),
                {"u": user_id, "a": agent_id},
            ).scalar()
        return value if value in APPROVAL_LEVELS else None

    def set_agent_approval_level(self, user_id: str, agent_id: str, level: str | None) -> str | None:
        if level is not None and level not in APPROVAL_LEVELS:
            raise ValueError("unsupported_approval_level")
        with self._engine.begin() as conn:
            if level is None:
                conn.execute(
                    sa.text("DELETE FROM user_agent_approval_levels WHERE user_id = :u AND agent_id = :a"),
                    {"u": user_id, "a": agent_id},
                )
                return None
            conn.execute(
                sa.text(
                    """INSERT INTO user_agent_approval_levels (user_id, agent_id, level, updated_at)
                       VALUES (:u, :a, :v, :now)
                       ON CONFLICT (user_id, agent_id) DO UPDATE SET
                         level = EXCLUDED.level,
                         updated_at = EXCLUDED.updated_at"""
                ),
                {"u": user_id, "a": agent_id, "v": level, "now": datetime.now(UTC)},
            )
        return level

    def get_agent_admin_tools(self, user_id: str, agent_id: str) -> bool | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT enabled FROM user_agent_admin_tools WHERE user_id = :u AND agent_id = :a"),
                {"u": user_id, "a": agent_id},
            ).scalar()
        return None if value is None else bool(value)

    def get_default_agent_admin_tools(self, user_id: str) -> bool | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text(
                    "SELECT t.enabled FROM user_agent_admin_tools t JOIN agents a ON a.id = t.agent_id "
                    "WHERE t.user_id = :u AND a.owner_user_id = :u AND a.is_default AND a.deleted_at IS NULL"
                ),
                {"u": user_id},
            ).scalar()
        return None if value is None else bool(value)

    def set_agent_admin_tools(self, user_id: str, agent_id: str, enabled: bool) -> bool:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO user_agent_admin_tools (user_id, agent_id, enabled, updated_at)
                       VALUES (:u, :a, :e, :now)
                       ON CONFLICT (user_id, agent_id) DO UPDATE SET
                         enabled = EXCLUDED.enabled,
                         updated_at = EXCLUDED.updated_at"""
                ),
                {"u": user_id, "a": agent_id, "e": bool(enabled), "now": datetime.now(UTC)},
            )
        return bool(enabled)

    def effective_approval_level(self, user_id: str, agent_id: str | None) -> str:
        return self.chosen_approval_level(user_id, agent_id) or "ask"

    def chosen_approval_level(self, user_id: str, agent_id: str | None) -> str | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    """SELECT
                         (SELECT level FROM user_agent_approval_levels WHERE user_id = :u AND agent_id = :a),
                         (SELECT approval_level FROM user_preferences WHERE user_id = :u)"""
                ),
                {"u": user_id, "a": agent_id or ""},
            ).one()
        for value in row:
            if value in APPROVAL_LEVELS:
                return value
        return None
