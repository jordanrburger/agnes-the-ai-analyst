from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = "id, reporter_user_id, about_email, field, proposed, note, state, decided_by, decided_at, created_at"


class DirectoryCorrectionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(self, row: dict[str, Any]) -> dict[str, Any]:
        params = {
            "id": row.get("id") or uuid.uuid4().hex,
            "reporter_user_id": row["reporter_user_id"],
            "about_email": row["about_email"],
            "field": row["field"],
            "proposed": row["proposed"],
            "note": row.get("note"),
        }
        with self._engine.begin() as conn:
            created = (
                conn.execute(
                    sa.text(
                        "INSERT INTO directory_corrections (id, reporter_user_id, about_email, field, proposed, note) "
                        "VALUES (:id, :reporter_user_id, :about_email, :field, :proposed, :note) "
                        f"RETURNING {_COLUMNS}"
                    ),
                    params,
                )
                .mappings()
                .one()
            )
        return dict(created)

    def count_since(self, reporter_user_id: str, since: datetime) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT count(*) FROM directory_corrections "
                        "WHERE reporter_user_id = :reporter AND created_at >= :since"
                    ),
                    {"reporter": reporter_user_id, "since": since},
                ).scalar()
                or 0
            )

    def get(self, id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text(f"SELECT {_COLUMNS} FROM directory_corrections WHERE id = :id"), {"id": id})
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def open_count(self) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(sa.text("SELECT count(*) FROM directory_corrections WHERE state = 'open'")).scalar() or 0
            )

    def decide(
        self,
        id: str,
        *,
        state: str,
        decided_by: str,
        then: Callable[[sa.Connection, dict[str, Any]], None] | None = None,
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE directory_corrections SET state = :state, decided_by = :decided_by, decided_at = now() "
                        f"WHERE id = :id AND state = 'open' RETURNING {_COLUMNS}"
                    ),
                    {"id": id, "state": state, "decided_by": decided_by},
                )
                .mappings()
                .first()
            )
            decided = dict(row) if row is not None else None
            if decided is not None and then is not None:
                then(conn, decided)
        return decided

    def list(self, state: str | None) -> builtins.list[dict[str, Any]]:
        where = "WHERE state = :state " if state else ""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM directory_corrections {where}"
                        "ORDER BY (state = 'open') DESC, created_at DESC, id"
                    ),
                    {"state": state} if state else {},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]
