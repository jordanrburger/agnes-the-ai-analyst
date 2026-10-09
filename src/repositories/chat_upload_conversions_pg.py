from __future__ import annotations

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

    def enter_pending(self, upload_id: str, *, owner_email: str, expected_status: str, max_pending: int) -> bool:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"chat-pdf:{owner_email}"})
            pending = conn.execute(
                sa.text(
                    "SELECT count(*) FROM chat_upload_conversions "
                    "WHERE owner_email = :owner_email AND status = 'pending'"
                ),
                {"owner_email": owner_email},
            ).scalar_one()
            if int(pending) >= max_pending:
                return False
            result = conn.execute(
                sa.text(
                    """
                    UPDATE chat_upload_conversions
                       SET status = 'pending', error_class = NULL, derived_name = NULL,
                           updated_at = current_timestamp
                     WHERE upload_id = :id AND owner_email = :owner_email AND status = :expected
                    """
                ),
                {"id": upload_id, "owner_email": owner_email, "expected": expected_status},
            )
        return result.rowcount > 0

    def finish(
        self,
        upload_id: str,
        status: str,
        *,
        error_class: str | None = None,
        derived_name: str | None = None,
    ) -> bool:
        if status not in STATUSES - {"pending"}:
            raise ValueError(f"unknown conversion status: {status}")
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    """
                    UPDATE chat_upload_conversions
                       SET status = :status, error_class = :error_class, derived_name = :derived_name,
                           updated_at = current_timestamp
                     WHERE upload_id = :id AND status = 'pending'
                    """
                ),
                {"id": upload_id, "status": status, "error_class": error_class, "derived_name": derived_name},
            )
        return result.rowcount > 0

    def fail_if_pending(self, upload_id: str, error_class: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    """
                    UPDATE chat_upload_conversions
                       SET status = 'failed', error_class = :error_class, derived_name = NULL,
                           updated_at = current_timestamp
                     WHERE upload_id = :id AND status = 'pending'
                    """
                ),
                {"id": upload_id, "error_class": error_class},
            )
        return result.rowcount > 0

    def pending_rows(self, owner_email: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_upload_conversions WHERE owner_email = :owner_email AND status = 'pending'"
                    ),
                    {"owner_email": owner_email},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def try_start(self, *, upload_id: str, owner_email: str, chat_id: str | None, max_pending: int) -> bool:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"chat-pdf:{owner_email}"})
            pending = conn.execute(
                sa.text(
                    "SELECT count(*) FROM chat_upload_conversions "
                    "WHERE owner_email = :owner_email AND status = 'pending'"
                ),
                {"owner_email": owner_email},
            ).scalar_one()
            if int(pending) >= max_pending:
                return False
            inserted = conn.execute(
                sa.text(
                    """
                    INSERT INTO chat_upload_conversions (upload_id, owner_email, chat_id, status)
                    VALUES (:id, :owner_email, :chat_id, 'pending')
                    ON CONFLICT (upload_id) DO NOTHING
                    RETURNING upload_id
                    """
                ),
                {"id": upload_id, "owner_email": owner_email, "chat_id": chat_id},
            ).first()
            if inserted is not None:
                return True
            existing = conn.execute(
                sa.text("SELECT status FROM chat_upload_conversions WHERE upload_id = :id"), {"id": upload_id}
            ).scalar_one_or_none()
        return existing == "pending"

    def delete(self, upload_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM chat_upload_conversions WHERE upload_id = :id"), {"id": upload_id})
