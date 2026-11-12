from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class GoogleChatBindingsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM google_chat_bindings WHERE user_id = :u"), {"u": user_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def upsert(self, user_id: str, *, directory_id: str, email: str, key_fingerprint: str) -> dict[str, Any]:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """INSERT INTO google_chat_bindings
                             (user_id, directory_id, email, space, key_fingerprint, verified_at, dm_missing_until)
                           VALUES (:u, :d, :e, NULL, :f, :now, NULL)
                           ON CONFLICT (user_id) DO UPDATE SET
                             directory_id = EXCLUDED.directory_id,
                             email = EXCLUDED.email,
                             space = NULL,
                             key_fingerprint = EXCLUDED.key_fingerprint,
                             verified_at = EXCLUDED.verified_at,
                             dm_missing_until = NULL
                           RETURNING *"""
                    ),
                    {"u": user_id, "d": directory_id, "e": email, "f": key_fingerprint, "now": now},
                )
                .mappings()
                .one()
            )
        return dict(row)

    def set_space(self, user_id: str, space: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE google_chat_bindings SET space = :s, dm_missing_until = NULL, verified_at = :now "
                    "WHERE user_id = :u"
                ),
                {"u": user_id, "s": space, "now": datetime.now(UTC)},
            )

    def clear_space(self, user_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("UPDATE google_chat_bindings SET space = NULL WHERE user_id = :u"), {"u": user_id})

    def mark_dm_missing(self, user_id: str, until: datetime) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE google_chat_bindings SET space = NULL, dm_missing_until = :t WHERE user_id = :u"),
                {"u": user_id, "t": until},
            )

    def delete(self, user_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(sa.text("DELETE FROM google_chat_bindings WHERE user_id = :u"), {"u": user_id})
        return bool(result.rowcount)
