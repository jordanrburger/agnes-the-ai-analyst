from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = (
    "id, reporter_user_id, about_email, field, proposed, note, state, decided_by, decided_at, created_at, "
    "confirmed_by, confirmed_at"
)


class DirectoryCorrectionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def submit(self, row: dict[str, Any], *, per_window: int, since: datetime) -> tuple[str, dict[str, Any] | None]:
        params = {
            "id": row.get("id") or uuid.uuid4().hex,
            "reporter_user_id": row["reporter_user_id"],
            "about_email": row["about_email"],
            "field": row["field"],
            "proposed": row["proposed"],
            "note": row.get("note"),
            "since": since,
        }
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
                {"k": f"directory_corrections:{params['reporter_user_id']}"},
            )
            existing = self._open_row(conn, params)
            if existing is not None:
                return "existing", existing
            recent = conn.execute(
                sa.text(
                    "SELECT count(*) FROM directory_corrections "
                    "WHERE reporter_user_id = :reporter_user_id AND created_at >= :since"
                ),
                params,
            ).scalar()
            if int(recent or 0) >= per_window:
                return "rate_limited", None
            created = (
                conn.execute(
                    sa.text(
                        "INSERT INTO directory_corrections (id, reporter_user_id, about_email, field, proposed, note) "
                        "VALUES (:id, :reporter_user_id, :about_email, :field, :proposed, :note) "
                        "ON CONFLICT (reporter_user_id, about_email, field, proposed) WHERE state = 'open' DO NOTHING "
                        f"RETURNING {_COLUMNS}"
                    ),
                    params,
                )
                .mappings()
                .first()
            )
            if created is not None:
                return "created", dict(created)
            return "existing", self._open_row(conn, params)

    @staticmethod
    def _open_row(conn: sa.Connection, params: dict[str, Any]) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM directory_corrections "
                    "WHERE state = 'open' AND reporter_user_id = :reporter_user_id AND about_email = :about_email "
                    "AND field = :field AND proposed = :proposed ORDER BY created_at, id LIMIT 1"
                ),
                params,
            )
            .mappings()
            .first()
        )
        return dict(row) if row is not None else None

    def get(self, id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text(f"SELECT {_COLUMNS} FROM directory_corrections WHERE id = :id"), {"id": id})
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def confirm(self, id: str, *, confirmed_by: str) -> tuple[str, dict[str, Any] | None]:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM directory_corrections WHERE id = :id FOR UPDATE"), {"id": id}
                )
                .mappings()
                .first()
            )
            if row is None:
                return "not_found", None
            if row["state"] != "open":
                return "decided", dict(row)
            if row["confirmed_by"] is not None:
                return "already", dict(row)
            confirmed = (
                conn.execute(
                    sa.text(
                        "UPDATE directory_corrections SET confirmed_by = :confirmed_by, confirmed_at = now() "
                        f"WHERE id = :id RETURNING {_COLUMNS}"
                    ),
                    {"id": id, "confirmed_by": confirmed_by},
                )
                .mappings()
                .one()
            )
            return "confirmed", dict(confirmed)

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
                        "k.email AS confirmer_email, k.name AS confirmer_name, "
                        "a.id AS about_user_id, a.name AS about_name "
                        "FROM directory_corrections c "
                        "LEFT JOIN users r ON r.id = c.reporter_user_id "
                        "LEFT JOIN users d ON d.id = c.decided_by "
                        "LEFT JOIN users k ON k.id = c.confirmed_by "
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
