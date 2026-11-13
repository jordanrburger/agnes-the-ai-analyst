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

    def upsert(self, user_id: str, *, directory_id: str, email: str, key_fingerprint: str) -> dict[str, Any] | None:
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
                             space = CASE
                               WHEN google_chat_bindings.directory_id = EXCLUDED.directory_id
                                AND google_chat_bindings.key_fingerprint = EXCLUDED.key_fingerprint
                               THEN google_chat_bindings.space END,
                             key_fingerprint = EXCLUDED.key_fingerprint,
                             verified_at = EXCLUDED.verified_at,
                             dm_missing_until = CASE
                               WHEN google_chat_bindings.directory_id = EXCLUDED.directory_id
                                AND google_chat_bindings.key_fingerprint = EXCLUDED.key_fingerprint
                               THEN google_chat_bindings.dm_missing_until END
                           WHERE google_chat_bindings.email <> EXCLUDED.email
                              OR google_chat_bindings.directory_id = EXCLUDED.directory_id
                           RETURNING *"""
                    ),
                    {"u": user_id, "d": directory_id, "e": email, "f": key_fingerprint, "now": now},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def set_space(self, binding: dict[str, Any], space: str) -> bool:
        return self._update_bound(binding, "space = :s, dm_missing_until = NULL", {"s": space})

    def clear_space(self, binding: dict[str, Any]) -> bool:
        return self._update_bound(binding, "space = NULL", {})

    def mark_dm_missing(self, binding: dict[str, Any], until: datetime) -> bool:
        return self._update_bound(binding, "space = NULL, dm_missing_until = :t", {"t": until})

    def _update_bound(self, binding: dict[str, Any], assignments: str, params: dict[str, Any]) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    f"UPDATE google_chat_bindings SET {assignments} "
                    "WHERE user_id = :u AND directory_id = :d AND email = :e AND key_fingerprint = :f"
                ),
                {
                    "u": binding["user_id"],
                    "d": binding["directory_id"],
                    "e": binding["email"],
                    "f": binding["key_fingerprint"],
                    **params,
                },
            )
        return bool(result.rowcount)

    def delete(self, user_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(sa.text("DELETE FROM google_chat_bindings WHERE user_id = :u"), {"u": user_id})
        return bool(result.rowcount)
