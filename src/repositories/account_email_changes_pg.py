from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine


class AccountEmailChangesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record_pending(self, conn: Connection, *, user_id: str, old_email: str, new_email: str) -> str:
        return conn.execute(
            sa.text(
                "INSERT INTO account_email_changes (user_id, old_email, new_email, files_status) "
                "VALUES (:id, :old, :new, 'pending') "
                "ON CONFLICT (user_id) DO UPDATE SET "
                "old_email = CASE WHEN account_email_changes.files_status = 'done' "
                "THEN EXCLUDED.old_email ELSE account_email_changes.old_email END, "
                "new_email = EXCLUDED.new_email, files_status = 'pending', "
                "files_report = '{}'::jsonb, updated_at = now() "
                "RETURNING old_email"
            ),
            {"id": user_id, "old": old_email, "new": new_email},
        ).scalar_one()

    def get(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM account_email_changes WHERE user_id = :id"), {"id": user_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def set_files(self, user_id: str, status: str, files_report: dict[str, Any]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE account_email_changes SET files_status = :status, "
                    "files_report = CAST(:report AS JSONB), updated_at = now() WHERE user_id = :id"
                ),
                {"status": status, "report": json.dumps(files_report), "id": user_id},
            )
