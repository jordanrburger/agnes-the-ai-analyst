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

    def find_open(self, reporter_user_id: str, about_email: str, field: str, proposed: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM directory_corrections "
                        "WHERE state = 'open' AND reporter_user_id = :reporter AND about_email = :about "
                        "AND field = :field AND proposed = :proposed ORDER BY created_at, id LIMIT 1"
                    ),
                    {"reporter": reporter_user_id, "about": about_email, "field": field, "proposed": proposed},
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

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

    def list(
        self, state: str | None, *, limit: int = 200, offset: int = 0
    ) -> tuple[builtins.list[dict[str, Any]], int]:
        where = "WHERE c.state = :state " if state else ""
        columns = ", ".join(f"c.{c.strip()}" for c in _COLUMNS.split(","))
        params: dict[str, Any] = {"limit": limit, "offset": offset, **({"state": state} if state else {})}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {columns}, r.email AS reporter_email, r.name AS reporter_name, "
                        "d.email AS decider_email, d.name AS decider_name, "
                        "a.id AS about_user_id, a.name AS about_name "
                        "FROM directory_corrections c "
                        "LEFT JOIN users r ON r.id = c.reporter_user_id "
                        "LEFT JOIN users d ON d.id = c.decided_by "
                        "LEFT JOIN LATERAL (SELECT u.id, u.name FROM users u WHERE lower(u.email) = lower(c.about_email) "
                        "ORDER BY u.created_at NULLS LAST, u.id LIMIT 1) a ON true "
                        f"{where}ORDER BY (c.state = 'open') DESC, c.created_at DESC, c.id LIMIT :limit OFFSET :offset"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
            total = conn.execute(
                sa.text(f"SELECT count(*) FROM directory_corrections c {where}"),
                {"state": state} if state else {},
            ).scalar_one()
        return [{**dict(r), "_joined": True} for r in rows], int(total)
