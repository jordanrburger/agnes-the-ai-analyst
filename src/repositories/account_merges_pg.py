from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine


class AccountMergesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def insert(
        self,
        conn: Connection,
        *,
        merged_user_id: str,
        survivor_user_id: str,
        merged_by: str,
        kept_email: str,
        report: dict[str, Any],
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO account_merges "
                "(merged_user_id, survivor_user_id, merged_by, kept_email, report, files_status) "
                "VALUES (:merged, :survivor, :by, :kept, CAST(:report AS JSONB), 'pending')"
            ),
            {
                "merged": merged_user_id,
                "survivor": survivor_user_id,
                "by": merged_by,
                "kept": kept_email,
                "report": json.dumps(report),
            },
        )

    def get(self, merged_user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM account_merges WHERE merged_user_id = :id"),
                    {"id": merged_user_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def merged_into(self, user_id: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT survivor_user_id FROM account_merges WHERE merged_user_id = :id"),
                {"id": user_id},
            ).scalar()

    def is_merged(self, user_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text("SELECT 1 FROM account_merges WHERE merged_user_id = :id"),
                    {"id": user_id},
                ).first()
                is not None
            )

    def last_merged_into(self, user_ids: list[str]) -> datetime | None:
        if not user_ids:
            return None
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT max(merged_at) FROM account_merges WHERE survivor_user_id = ANY(:ids)"),
                {"ids": list(user_ids)},
            ).scalar()

    def merged_into_many(self, user_ids: list[str]) -> dict[str, str]:
        if not user_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT merged_user_id, survivor_user_id FROM account_merges WHERE merged_user_id = ANY(:ids) "
                    "AND survivor_user_id IS NOT NULL"
                ),
                {"ids": list(user_ids)},
            ).all()
        return {row.merged_user_id: row.survivor_user_id for row in rows}

    def set_files(self, merged_user_id: str, status: str, files_report: dict[str, Any], *, duration_ms: int) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE account_merges SET files_status = :status, files_report = CAST(:report AS JSONB), "
                    "report = jsonb_set(jsonb_set(report, '{duration_ms}', "
                    "coalesce(report->'duration_ms', '{}'::jsonb) || jsonb_build_object('files', CAST(:ms AS integer))), "
                    "'{files_status}', to_jsonb(CAST(:status AS text))) "
                    "WHERE merged_user_id = :id"
                ),
                {"status": status, "report": json.dumps(files_report), "ms": duration_ms, "id": merged_user_id},
            )
