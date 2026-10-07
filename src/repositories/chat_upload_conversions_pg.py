from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

STATUSES = frozenset({"pending", "ready", "failed", "refused", "unavailable"})


class ChatUploadConversionsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get(self, upload_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM chat_upload_conversions WHERE upload_id = :id"), {"id": upload_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def statuses(self, owner_email: str, upload_ids: list[str]) -> dict[str, str]:
        if not upload_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT upload_id, status FROM chat_upload_conversions "
                    "WHERE owner_email = :owner_email AND upload_id = ANY(:ids)"
                ),
                {"owner_email": owner_email, "ids": list(upload_ids)},
            ).all()
        return {r[0]: r[1] for r in rows}

    def start(self, *, upload_id: str, owner_email: str, chat_id: str | None) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO chat_upload_conversions (upload_id, owner_email, chat_id, status)
                    VALUES (:id, :owner_email, :chat_id, 'pending')
                    ON CONFLICT (upload_id) DO NOTHING
                    """
                ),
                {"id": upload_id, "owner_email": owner_email, "chat_id": chat_id},
            )
        row = self.get(upload_id)
        assert row is not None
        return row

    def reset(self, upload_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    UPDATE chat_upload_conversions
                       SET status = 'pending', error_class = NULL, derived_name = NULL,
                           updated_at = current_timestamp
                     WHERE upload_id = :id
                    """
                ),
                {"id": upload_id},
            )

    def finish(
        self,
        upload_id: str,
        status: str,
        *,
        error_class: str | None = None,
        derived_name: str | None = None,
    ) -> None:
        if status not in STATUSES - {"pending"}:
            raise ValueError(f"unknown conversion status: {status}")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    UPDATE chat_upload_conversions
                       SET status = :status, error_class = :error_class, derived_name = :derived_name,
                           updated_at = current_timestamp
                     WHERE upload_id = :id
                    """
                ),
                {"id": upload_id, "status": status, "error_class": error_class, "derived_name": derived_name},
            )

    def pending_count(self, owner_email: str, *, since: datetime) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        """
                        SELECT count(*) FROM chat_upload_conversions
                         WHERE owner_email = :owner_email AND status = 'pending' AND updated_at >= :since
                        """
                    ),
                    {"owner_email": owner_email, "since": since},
                ).scalar_one()
            )

    def delete(self, upload_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM chat_upload_conversions WHERE upload_id = :id"), {"id": upload_id})
