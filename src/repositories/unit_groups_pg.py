from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.directory import unit_groups
from src.directory.derive import lock_all

_COLUMNS = "g.group_id, g.unit_path, g.include_below, g.created_at, g.created_by"


def _row(mapping: Any) -> dict[str, Any]:
    row = dict(mapping)
    path = row["unit_path"]
    row["unit_path"] = json.loads(path) if isinstance(path, str) else list(path)
    return row


class UnitGroupsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, group_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text(f"SELECT {_COLUMNS} FROM unit_groups g WHERE g.group_id = :g"), {"g": group_id})
                .mappings()
                .first()
            )
        return _row(row) if row else None

    def by_group_ids(self, group_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        wanted = sorted({str(g) for g in group_ids if g})
        if not wanted:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(sa.text(f"SELECT {_COLUMNS} FROM unit_groups g WHERE g.group_id = ANY(:g)"), {"g": wanted})
                .mappings()
                .all()
            )
        return {r["group_id"]: _row(r) for r in rows}

    def list_all(self) -> dict[str, dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(f"SELECT {_COLUMNS} FROM unit_groups g")).mappings().all()
        return {r["group_id"]: _row(r) for r in rows}

    def preview(self, unit_path: list[str], include_below: bool) -> dict[str, Any]:
        with self._engine.connect() as conn:
            return unit_groups.preview(conn, unit_path, include_below)

    def members_by_group(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return unit_groups.members_by_group(conn)

    def create(
        self, name: str, description: str | None, unit_path: list[str], include_below: bool, created_by: str | None
    ) -> dict[str, Any]:
        group_id = uuid4().hex
        with self._engine.begin() as conn:
            lock_all(conn)
            conn.execute(
                sa.text(
                    "INSERT INTO user_groups (id, name, description, is_system, created_at, created_by) "
                    "VALUES (:id, :name, :description, false, :at, :by)"
                ),
                {"id": group_id, "name": name, "description": description, "at": datetime.now(UTC), "by": created_by},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO unit_groups (group_id, unit_path, include_below, created_by) "
                    "VALUES (:g, CAST(:path AS jsonb), :below, :by)"
                ),
                {"g": group_id, "path": json.dumps(unit_path), "below": include_below, "by": created_by},
            )
            joined, _ = unit_groups.sync_group(conn, group_id)
        return {"group_id": group_id, "joined": joined}

    def repoint(self, group_id: str, unit_path: list[str], include_below: bool) -> dict[str, int] | None:
        with self._engine.begin() as conn:
            lock_all(conn)
            updated = conn.execute(
                sa.text(
                    "UPDATE unit_groups SET unit_path = CAST(:path AS jsonb), include_below = :below "
                    "WHERE group_id = :g"
                ),
                {"g": group_id, "path": json.dumps(unit_path), "below": include_below},
            ).rowcount
            if not updated:
                return None
            joined, left = unit_groups.sync_group(conn, group_id)
        return {"joined": joined, "left": left}
