from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class AccessPolicyWritersPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get(self, table_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT table_id, account_id, granted_at FROM access_policy_writers WHERE table_id = :id"),
                    {"id": table_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_for_account(self, account_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT w.table_id, r.name AS table_name, w.granted_at FROM access_policy_writers w "
                        "JOIN table_registry r ON r.id = w.table_id WHERE w.account_id = :account_id "
                        "ORDER BY r.name, w.table_id"
                    ),
                    {"account_id": account_id},
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def grant(self, table_id: str, account_id: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO access_policy_writers (table_id, account_id) VALUES (:table_id, :account_id) "
                    "ON CONFLICT (table_id) DO NOTHING"
                ),
                {"table_id": table_id, "account_id": account_id},
            )
            row = (
                conn.execute(
                    sa.text("SELECT table_id, account_id, granted_at FROM access_policy_writers WHERE table_id = :id"),
                    {"id": table_id},
                )
                .mappings()
                .one()
            )
        return dict(row)

    def revoke(self, table_id: str, account_id: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "DELETE FROM access_policy_writers WHERE table_id = :id AND account_id = :account_id "
                    "RETURNING table_id"
                ),
                {"id": table_id, "account_id": account_id},
            ).first()
        return row is not None

    def allowed_at(self, account_id: str, created_at: datetime, table_id: str | None = None) -> bool:
        sql = "SELECT 1 FROM access_policy_writers WHERE account_id = :account_id AND granted_at <= :created_at"
        params: dict[str, Any] = {"account_id": account_id, "created_at": created_at}
        if table_id is not None:
            sql += " AND table_id = :table_id"
            params["table_id"] = table_id
        with self._engine.connect() as conn:
            return conn.execute(sa.text(sql + " LIMIT 1"), params).first() is not None
