from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.service_accounts import is_person

MEMBER_SOURCE = "owner"

_COUNT_MEMBERS = "(SELECT count(*) FROM user_group_members x WHERE x.group_id = g.id) AS member_count"


class GroupNameTaken(Exception):
    def __init__(self, name: str):
        self.name = name
        super().__init__(f"a group named {name!r} already exists")


class OwnedGroupsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        with self._engine.begin() as conn:
            yield conn

    def create(
        self, conn: Connection, name: str, description: str | None, owner_id: str, created_by: str | None
    ) -> dict[str, Any]:
        group_id = uuid4().hex
        row = (
            conn.execute(
                sa.text(
                    "INSERT INTO user_groups (id, name, description, is_system, created_by, owner_id) "
                    "VALUES (:id, :name, :description, FALSE, :created_by, :owner) "
                    "ON CONFLICT (name) DO NOTHING RETURNING id, name, description, owner_id"
                ),
                {"id": group_id, "name": name, "description": description, "created_by": created_by, "owner": owner_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise GroupNameTaken(name)
        return dict(row)

    def get_owned(self, conn: Connection, group_id: str, owner_id: str) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "SELECT id, name, description, owner_id FROM user_groups WHERE id = :g AND owner_id = :o FOR UPDATE"
                ),
                {"g": group_id, "o": owner_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def list_owned(self, owner_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT g.id, g.name, g.description, {_COUNT_MEMBERS} "
                        "FROM user_groups g WHERE g.owner_id = :o ORDER BY g.name"
                    ),
                    {"o": owner_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def member_ids(self, conn: Connection, group_id: str) -> list[str]:
        rows = conn.execute(
            sa.text("SELECT user_id FROM user_group_members WHERE group_id = :g ORDER BY user_id"),
            {"g": group_id},
        ).all()
        return [r[0] for r in rows]

    def add_members(
        self, conn: Connection, group_id: str, user_ids: Iterable[str], added_by: str
    ) -> tuple[list[str], list[str]]:
        wanted = sorted(set(user_ids))
        if not wanted:
            return [], []
        rows = (
            conn.execute(
                sa.text("SELECT id, email, kind FROM users WHERE id IN :ids AND active IS NOT FALSE").bindparams(
                    sa.bindparam("ids", expanding=True)
                ),
                {"ids": wanted},
            )
            .mappings()
            .all()
        )
        people = {r["id"] for r in rows if is_person(r)}
        added = []
        for user_id in sorted(people):
            inserted = conn.execute(
                sa.text(
                    "INSERT INTO user_group_members (user_id, group_id, source, added_by) "
                    "VALUES (:u, :g, :s, :b) ON CONFLICT (user_id, group_id) DO NOTHING RETURNING user_id"
                ),
                {"u": user_id, "g": group_id, "s": MEMBER_SOURCE, "b": added_by},
            ).first()
            if inserted:
                added.append(user_id)
        return added, [u for u in wanted if u not in people]

    def remove_members(self, conn: Connection, group_id: str, user_ids: Iterable[str]) -> list[str]:
        ids = sorted(set(user_ids))
        if not ids:
            return []
        rows = conn.execute(
            sa.text(
                "DELETE FROM user_group_members WHERE group_id = :g AND user_id IN :ids RETURNING user_id"
            ).bindparams(sa.bindparam("ids", expanding=True)),
            {"g": group_id, "ids": ids},
        ).all()
        return sorted(r[0] for r in rows)

    def delete_group(self, conn: Connection, group_id: str) -> None:
        for table in ("resource_grants", "user_group_members"):
            conn.execute(sa.text(f"DELETE FROM {table} WHERE group_id = :g"), {"g": group_id})
        conn.execute(sa.text("DELETE FROM user_groups WHERE id = :g"), {"g": group_id})

    def count_owned(self, owner_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT count(*) FROM user_groups WHERE owner_id = :o"), {"o": owner_id}
                ).scalar_one()
            )

    def delete_all_owned(self, owner_id: str) -> list[dict[str, Any]]:
        with self._engine.begin() as conn:
            groups = (
                conn.execute(
                    sa.text("SELECT id, name FROM user_groups WHERE owner_id = :o ORDER BY name FOR UPDATE"),
                    {"o": owner_id},
                )
                .mappings()
                .all()
            )
            for group in groups:
                self.delete_group(conn, group["id"])
        return [dict(g) for g in groups]
