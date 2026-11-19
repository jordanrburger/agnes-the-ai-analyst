from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = "id, user_id, kind, app_slug, tab_id, position, created_at"


class NavPinLimitReached(Exception):
    pass


class NavPinsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def list_for_user(self, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM nav_pins WHERE user_id = :u ORDER BY position, created_at, id"),
                {"u": user_id},
            ).mappings()
            return [dict(row) for row in rows]

    def add(
        self, user_id: str, kind: str, app_slug: str, tab_id: str | None, *, limit: int
    ) -> tuple[dict[str, Any], bool]:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"nav_pins:{user_id}"})
            existing = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM nav_pins WHERE user_id = :u AND kind = :k AND app_slug = :s "
                        "AND coalesce(tab_id, '') = coalesce(:t, '')"
                    ),
                    {"u": user_id, "k": kind, "s": app_slug, "t": tab_id},
                )
                .mappings()
                .first()
            )
            if existing is not None:
                return dict(existing), False
            count, top = conn.execute(
                sa.text("SELECT COUNT(*), COALESCE(MAX(position), -1) FROM nav_pins WHERE user_id = :u"),
                {"u": user_id},
            ).one()
            if count >= limit:
                raise NavPinLimitReached
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO nav_pins (id, user_id, kind, app_slug, tab_id, position) "
                        f"VALUES (:id, :u, :k, :s, :t, :p) RETURNING {_COLUMNS}"
                    ),
                    {
                        "id": str(uuid.uuid4()),
                        "u": user_id,
                        "k": kind,
                        "s": app_slug,
                        "t": tab_id,
                        "p": int(top) + 1,
                    },
                )
                .mappings()
                .one()
            )
            return dict(row), True

    def delete(self, user_id: str, pin_id: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(f"DELETE FROM nav_pins WHERE id = :id AND user_id = :u RETURNING {_COLUMNS}"),
                    {"id": pin_id, "u": user_id},
                )
                .mappings()
                .first()
            )
            return dict(row) if row else None

    def delete_many(self, user_id: str, pin_ids: list[str]) -> int:
        if not pin_ids:
            return 0
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM nav_pins WHERE user_id = :u AND id = ANY(:ids)"),
                {"u": user_id, "ids": pin_ids},
            )
            return result.rowcount
