from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.powerbi_sync.names import SYNC_CREATOR
from src.service_accounts import is_person

MEMBER_SOURCE = "powerbi_sync"

_OWNED_GROUPS = (
    "FROM user_groups g JOIN powerbi_sync_models m "
    "ON (g.name = 'pbi:' || m.model_id OR g.name LIKE 'pbi:' || m.model_id || ':%') "
    "WHERE m.owner_id = :o AND g.created_by = :creator"
)


class PowerBiSyncGroupsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        with self._engine.begin() as conn:
            yield conn

    def claim_models(self, conn: Connection, owner_id: str, model_ids: Iterable[str]) -> dict[str, str]:
        ids = sorted(set(model_ids))
        if not ids:
            return {}
        for model_id in ids:
            conn.execute(
                sa.text(
                    "INSERT INTO powerbi_sync_models (model_id, owner_id) VALUES (:m, :o) "
                    "ON CONFLICT (model_id) DO NOTHING"
                ),
                {"m": model_id, "o": owner_id},
            )
        rows = conn.execute(
            sa.text("SELECT model_id, owner_id FROM powerbi_sync_models WHERE model_id IN :ids").bindparams(
                sa.bindparam("ids", expanding=True)
            ),
            {"ids": ids},
        ).all()
        return {r[0]: r[1] for r in rows}

    def groups_by_names(self, conn: Connection, names: Iterable[str]) -> dict[str, dict[str, Any]]:
        wanted = sorted(set(names))
        if not wanted:
            return {}
        rows = (
            conn.execute(
                sa.text(
                    "SELECT id, name, created_by FROM user_groups WHERE name IN :names ORDER BY name FOR UPDATE"
                ).bindparams(sa.bindparam("names", expanding=True)),
                {"names": wanted},
            )
            .mappings()
            .all()
        )
        return {r["name"]: dict(r) for r in rows}

    def create_group(self, conn: Connection, name: str, description: str | None) -> str:
        group_id = uuid4().hex
        conn.execute(
            sa.text(
                "INSERT INTO user_groups (id, name, description, is_system, created_by) "
                "VALUES (:id, :name, :description, FALSE, :creator)"
            ),
            {"id": group_id, "name": name, "description": description, "creator": SYNC_CREATOR},
        )
        return group_id

    def member_ids(self, conn: Connection, group_id: str) -> set[str]:
        rows = conn.execute(
            sa.text("SELECT user_id FROM user_group_members WHERE group_id = :g"),
            {"g": group_id},
        ).all()
        return {r[0] for r in rows}

    def add_members(self, conn: Connection, group_id: str, user_ids: Iterable[str], added_by: str) -> None:
        for user_id in sorted(set(user_ids)):
            conn.execute(
                sa.text(
                    "INSERT INTO user_group_members (user_id, group_id, source, added_by) "
                    "VALUES (:u, :g, :s, :b) ON CONFLICT (user_id, group_id) DO NOTHING"
                ),
                {"u": user_id, "g": group_id, "s": MEMBER_SOURCE, "b": added_by},
            )

    def remove_members(self, conn: Connection, group_id: str, user_ids: Iterable[str]) -> None:
        ids = sorted(set(user_ids))
        if not ids:
            return
        conn.execute(
            sa.text("DELETE FROM user_group_members WHERE group_id = :g AND user_id IN :ids").bindparams(
                sa.bindparam("ids", expanding=True)
            ),
            {"g": group_id, "ids": ids},
        )

    def delete_group(self, conn: Connection, group_id: str) -> None:
        for table in ("resource_grants", "user_group_members"):
            conn.execute(sa.text(f"DELETE FROM {table} WHERE group_id = :g"), {"g": group_id})
        conn.execute(sa.text("DELETE FROM user_groups WHERE id = :g"), {"g": group_id})

    def resolve_people(
        self, conn: Connection, provider_type: str, tenant_id: str, subjects: Iterable[str]
    ) -> dict[str, str]:
        wanted = sorted({s.strip().lower() for s in subjects if s and s.strip()})
        if not wanted:
            return {}
        rows = (
            conn.execute(
                sa.text(
                    "SELECT lower(i.subject) AS subject, u.id, u.email, u.kind "
                    "FROM user_external_identities i JOIN users u ON u.id = i.user_id "
                    "WHERE i.provider_type = :p AND lower(i.tenant_id) = :t AND lower(i.subject) IN :subjects"
                ).bindparams(sa.bindparam("subjects", expanding=True)),
                {"p": provider_type, "t": tenant_id.lower(), "subjects": wanted},
            )
            .mappings()
            .all()
        )
        return {r["subject"]: r["id"] for r in rows if is_person(r)}

    def list_owned(self, owner_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT g.id, g.name, g.description, m.model_id, "
                        "(SELECT count(*) FROM user_group_members x WHERE x.group_id = g.id) AS member_count "
                        f"{_OWNED_GROUPS} ORDER BY g.name"
                    ),
                    {"o": owner_id, "creator": SYNC_CREATOR},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def count_owned(self, owner_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(f"SELECT count(*) {_OWNED_GROUPS}"),
                    {"o": owner_id, "creator": SYNC_CREATOR},
                ).scalar_one()
            )

    def delete_all_owned(self, owner_id: str) -> list[dict[str, Any]]:
        with self._engine.begin() as conn:
            groups = (
                conn.execute(
                    sa.text(f"SELECT g.id, g.name {_OWNED_GROUPS} ORDER BY g.name FOR UPDATE OF g"),
                    {"o": owner_id, "creator": SYNC_CREATOR},
                )
                .mappings()
                .all()
            )
            for group in groups:
                self.delete_group(conn, group["id"])
            conn.execute(sa.text("DELETE FROM powerbi_sync_models WHERE owner_id = :o"), {"o": owner_id})
        return [dict(g) for g in groups]
