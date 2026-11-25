"""Saved logins of a computer (``computer_logins``) - Postgres-only.

A row holds the site, the label and the username; the password lives in the
vault (``system_secrets``) under ``secret_ref`` and never passes through this module.
"""

from __future__ import annotations

import uuid
from contextlib import AbstractContextManager
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_COLUMNS = "id, computer_id, origin, label, username, secret_ref, created_by, created_at, last_used_at"


def _row(r: Any) -> dict[str, Any]:
    m = dict(r._mapping)
    for key in ("created_at", "last_used_at"):
        m[key] = m[key].isoformat() if m[key] is not None else None
    return m


class ComputerLoginsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def begin(self) -> AbstractContextManager[Connection]:
        return self._engine.begin()

    def create(
        self,
        computer_id: str,
        origin: str,
        label: str,
        username: str,
        created_by: str | None,
        *,
        conn: Connection,
    ) -> dict[str, Any]:
        login_id = uuid.uuid4().hex
        row = conn.execute(
            sa.text(
                f"INSERT INTO computer_logins (id, computer_id, origin, label, username, secret_ref, created_by) "
                f"VALUES (:id, :computer_id, :origin, :label, :username, :secret_ref, :created_by) "
                f"RETURNING {_COLUMNS}"
            ),
            {
                "id": login_id,
                "computer_id": computer_id,
                "origin": origin,
                "label": label,
                "username": username,
                "secret_ref": f"computer_login/{login_id}",
                "created_by": created_by,
            },
        ).one()
        return _row(row)

    def get(self, login_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM computer_logins WHERE id = :id"), {"id": login_id}
            ).fetchone()
        return _row(row) if row is not None else None

    def list_for_computer(self, computer_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM computer_logins WHERE computer_id = :c ORDER BY origin, username"),
                {"c": computer_id},
            ).fetchall()
        return [_row(r) for r in rows]

    def delete(self, login_id: str, *, conn: Connection) -> None:
        conn.execute(sa.text("DELETE FROM computer_logins WHERE id = :id"), {"id": login_id})

    def touch_used(self, login_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("UPDATE computer_logins SET last_used_at = now() WHERE id = :id"), {"id": login_id})
