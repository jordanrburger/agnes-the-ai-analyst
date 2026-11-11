"""Postgres-backed user-groups repository.

Mirrors ``src/repositories/user_groups.py``.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.powerbi_sync.names import refuse_reserved

# Re-export the canonical exception class from the DuckDB module so callers
# can catch one ``SystemGroupProtected`` regardless of which backend is
# active. Both implementations raise the same class.
from src.repositories.user_groups import SystemGroupProtected  # noqa: F401

logger = logging.getLogger(__name__)


class UserGroupsPgRepository:
    _SELECT_COLS = "id, name, description, is_system, created_at, created_by"

    def __init__(self, engine: Engine):
        self._engine = engine

    def list_all(self) -> List[Dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(f"SELECT {self._SELECT_COLS} FROM user_groups ORDER BY name")).mappings().all()
        return [dict(r) for r in rows]

    def get(self, group_id: str) -> Optional[Dict[str, Any]]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {self._SELECT_COLS} FROM user_groups WHERE id = :id"),
                    {"id": group_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_by_name(self, name: str, *, conn: Connection | None = None) -> Dict[str, Any] | None:
        statement = sa.text(f"SELECT {self._SELECT_COLS} FROM user_groups WHERE name = :name")
        if conn is not None:
            row = conn.execute(statement, {"name": name}).mappings().first()
        else:
            with self._engine.connect() as own:
                row = own.execute(statement, {"name": name}).mappings().first()
        return dict(row) if row else None

    def create_if_absent(
        self,
        name: str,
        description: str | None,
        created_by: str | None,
        is_system: bool,
        *,
        conn: Connection,
    ) -> str | None:
        refuse_reserved(name, created_by)
        row = conn.execute(
            sa.text(
                """INSERT INTO user_groups (id, name, description, is_system, created_at, created_by)
                   VALUES (:id, :name, :description, :is_system, :created_at, :created_by)
                   ON CONFLICT (name) DO NOTHING RETURNING id"""
            ),
            {
                "id": uuid4().hex,
                "name": name,
                "description": description,
                "is_system": is_system,
                "created_at": datetime.now(timezone.utc),
                "created_by": created_by,
            },
        ).first()
        return row[0] if row else None

    def list_names_by_ids(self, group_ids: Iterable[str]) -> List[str]:
        """PG mirror of ``UserGroupsRepository.list_names_by_ids``."""
        gids = list(group_ids)
        if not gids:
            return []
        gid_keys: List[str] = []
        params: Dict[str, Any] = {}
        for i, gid in enumerate(gids):
            k = f"g_{i}"
            gid_keys.append(f":{k}")
            params[k] = gid
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT name FROM user_groups WHERE id IN ({','.join(gid_keys)}) ORDER BY name"),
                params,
            ).all()
        return [r[0] for r in rows]

    def create(
        self,
        name: str,
        description: Optional[str] = None,
        created_by: Optional[str] = None,
        is_system: bool = False,
    ) -> Dict[str, Any]:
        refuse_reserved(name, created_by)
        group_id = uuid4().hex
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO user_groups
                       (id, name, description, is_system, created_at, created_by)
                       VALUES (:id, :name, :description, :is_system, :created_at, :created_by)"""
                ),
                {
                    "id": group_id,
                    "name": name,
                    "description": description,
                    "is_system": is_system,
                    "created_at": datetime.now(timezone.utc),
                    "created_by": created_by,
                },
            )

        return self.get(group_id)  # type: ignore[return-value]

    def ensure(
        self,
        name: str,
        description: Optional[str] = None,
        created_by: str = "system:google-sync",
    ) -> Dict[str, Any]:
        refuse_reserved(name, created_by)
        existing = self.get_by_name(name)
        if existing:
            return existing
        return self.create(
            name=name,
            description=description or "Auto-created from Google Workspace claim",
            created_by=created_by,
        )

    def ensure_system(self, name: str, description: str) -> Dict[str, Any]:
        existing = self.get_by_name(name)
        if existing:
            if not existing.get("is_system"):
                with self._engine.begin() as conn:
                    conn.execute(
                        sa.text("UPDATE user_groups SET is_system = TRUE WHERE id = :id"),
                        {"id": existing["id"]},
                    )
                existing = self.get(existing["id"])  # type: ignore[assignment]
            return existing  # type: ignore[return-value]
        return self.create(name=name, description=description, is_system=True)

    def ensure_system_strict(self, name: str, description: str) -> Optional[Dict[str, Any]]:
        existing = self.get_by_name(name)
        if existing is None:
            return self.create(name=name, description=description, is_system=True)
        if existing.get("is_system"):
            return existing
        logger.error("system group %r not seeded: a non-system group already holds the name", name)
        return None

    def update(
        self,
        group_id: str,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
    ) -> None:
        existing = self.get(group_id)
        if name is not None and (existing is None or name != existing["name"]):
            refuse_reserved(name, None)
        if existing and existing.get("is_system") and name is not None and name != existing["name"]:
            raise SystemGroupProtected(f"group {existing.get('name')!r} is a system group and cannot be renamed")
        sets: List[str] = []
        params: Dict[str, Any] = {"id": group_id}
        if name is not None:
            sets.append("name = :name")
            params["name"] = name
        if description is not None:
            sets.append("description = :description")
            params["description"] = description
        if not sets:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(f"UPDATE user_groups SET {', '.join(sets)} WHERE id = :id"),
                params,
            )

    def delete(self, group_id: str) -> None:
        existing = self.get(group_id)
        if existing and existing.get("is_system"):
            raise SystemGroupProtected(f"group {existing.get('name')!r} is a system group and cannot be deleted")
        with self._engine.begin() as conn:
            from src.repositories.artifact_access_ends_pg import ArtifactAccessEndsPgRepository

            ArtifactAccessEndsPgRepository(self._engine).delete_target_in(conn, "group", group_id)
            conn.execute(
                sa.text("DELETE FROM user_groups WHERE id = :id"),
                {"id": group_id},
            )
