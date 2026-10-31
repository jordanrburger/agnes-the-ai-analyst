from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine


class CollectionNotEmpty(Exception):
    pass


class CollectionNotFound(Exception):
    pass


class ArtifactCollectionsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get(self, artifact_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM artifact_collections WHERE artifact_id = :id"), {"id": artifact_id})
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def enable(self, artifact_id: str, created_by: str | None, *, conn: Connection | None = None) -> dict[str, Any]:
        if conn is None:
            with self._engine.begin() as opened:
                return self.enable(artifact_id, created_by, conn=opened)
        conn.execute(
            sa.text(
                "INSERT INTO artifact_collections (artifact_id, created_by) VALUES (:id, :by) "
                "ON CONFLICT (artifact_id) DO NOTHING"
            ),
            {"id": artifact_id, "by": created_by},
        )
        row = (
            conn.execute(sa.text("SELECT * FROM artifact_collections WHERE artifact_id = :id"), {"id": artifact_id})
            .mappings()
            .one()
        )
        return dict(row)

    def disable(self, artifact_id: str, *, conn: Connection | None = None) -> None:
        if conn is None:
            with self._engine.begin() as opened:
                return self.disable(artifact_id, conn=opened)
        row = conn.execute(
            sa.text("SELECT artifact_id FROM artifact_collections WHERE artifact_id = :id FOR UPDATE"),
            {"id": artifact_id},
        ).first()
        if row is None:
            return
        if (
            conn.execute(
                sa.text("SELECT 1 FROM artifact_collection_members WHERE collection_artifact_id = :id LIMIT 1"),
                {"id": artifact_id},
            ).first()
            is not None
        ):
            raise CollectionNotEmpty()
        conn.execute(sa.text("DELETE FROM artifact_collections WHERE artifact_id = :id"), {"id": artifact_id})

    def list_members(self, artifact_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_collection_members WHERE collection_artifact_id = :id "
                        "ORDER BY position, created_at, member_artifact_id"
                    ),
                    {"id": artifact_id},
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def list_collections(self, member_artifact_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_collection_members WHERE member_artifact_id = :id "
                        "ORDER BY created_at, collection_artifact_id"
                    ),
                    {"id": member_artifact_id},
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def put_member(
        self,
        collection_artifact_id: str,
        member_artifact_id: str,
        *,
        position: int | None,
        created_by: str | None,
        conn: Connection | None = None,
    ) -> dict[str, Any]:
        params = {"collection": collection_artifact_id, "member": member_artifact_id, "by": created_by}
        if conn is None:
            with self._engine.begin() as opened:
                return self.put_member(
                    collection_artifact_id, member_artifact_id, position=position, created_by=created_by, conn=opened
                )
        if (
            conn.execute(
                sa.text("SELECT artifact_id FROM artifact_collections WHERE artifact_id = :collection FOR UPDATE"),
                params,
            ).first()
            is None
        ):
            raise CollectionNotFound()
        current = conn.execute(
            sa.text(
                "SELECT position FROM artifact_collection_members "
                "WHERE collection_artifact_id = :collection AND member_artifact_id = :member"
            ),
            params,
        ).scalar_one_or_none()
        if position is None:
            position = (
                current
                if current is not None
                else conn.execute(
                    sa.text(
                        "SELECT COALESCE(MAX(position), -1) + 1 FROM artifact_collection_members "
                        "WHERE collection_artifact_id = :collection"
                    ),
                    params,
                ).scalar_one()
            )
        row = (
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_collection_members "
                    "(collection_artifact_id, member_artifact_id, position, created_by) "
                    "VALUES (:collection, :member, :position, :by) "
                    "ON CONFLICT (collection_artifact_id, member_artifact_id) "
                    "DO UPDATE SET position = EXCLUDED.position RETURNING *"
                ),
                {**params, "position": position},
            )
            .mappings()
            .one()
        )
        return dict(row)

    def remove_member(
        self, collection_artifact_id: str, member_artifact_id: str, *, conn: Connection | None = None
    ) -> bool:
        if conn is None:
            with self._engine.begin() as opened:
                return self.remove_member(collection_artifact_id, member_artifact_id, conn=opened)
        result = conn.execute(
            sa.text(
                "DELETE FROM artifact_collection_members "
                "WHERE collection_artifact_id = :collection AND member_artifact_id = :member"
            ),
            {"collection": collection_artifact_id, "member": member_artifact_id},
        )
        return bool(result.rowcount)
