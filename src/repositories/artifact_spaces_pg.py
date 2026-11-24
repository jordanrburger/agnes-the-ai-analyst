from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine


class SpaceNotEmpty(Exception):
    pass


class SpaceNotFound(Exception):
    pass


class ArtifactSpacesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get(
        self, artifact_id: str, *, conn: Connection | None = None, for_update: bool = False, for_share: bool = False
    ) -> dict[str, Any] | None:
        if conn is None:
            with self._engine.connect() as opened:
                return self.get(artifact_id, conn=opened, for_update=for_update, for_share=for_share)
        row = (
            conn.execute(
                sa.text(
                    "SELECT * FROM artifact_spaces WHERE artifact_id = :id"
                    + (" FOR UPDATE" if for_update else " FOR SHARE" if for_share else "")
                ),
                {"id": artifact_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row is not None else None

    def has_member(self, space_artifact_id: str, member_artifact_id: str, *, conn: Connection | None = None) -> bool:
        if conn is None:
            with self._engine.connect() as opened:
                return self.has_member(space_artifact_id, member_artifact_id, conn=opened)
        return (
            conn.execute(
                sa.text(
                    "SELECT 1 FROM artifact_space_members WHERE space_artifact_id = :space AND member_artifact_id = :member"
                ),
                {"space": space_artifact_id, "member": member_artifact_id},
            ).first()
            is not None
        )

    def containing(self, artifact_id: str, candidate_ids: list[str], *, conn: Connection | None = None) -> list[str]:
        if not candidate_ids:
            return []
        if conn is None:
            with self._engine.connect() as opened:
                return self.containing(artifact_id, candidate_ids, conn=opened)
        rows = conn.execute(
            sa.text(
                "WITH RECURSIVE up(id) AS ("
                "SELECT space_artifact_id FROM artifact_space_members WHERE member_artifact_id = :target "
                "UNION SELECT m.space_artifact_id FROM artifact_space_members m JOIN up ON m.member_artifact_id = up.id) "
                "SELECT id FROM up WHERE id = ANY(:candidates)"
            ),
            {"candidates": candidate_ids, "target": artifact_id},
        )
        found = {row[0] for row in rows}
        return [key for key in candidate_ids if key in found]

    def lock_nesting(self, *, conn: Connection) -> None:
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('artifact_space_nesting'))"))

    def enable(self, artifact_id: str, created_by: str | None, *, conn: Connection | None = None) -> dict[str, Any]:
        if conn is None:
            with self._engine.begin() as opened:
                return self.enable(artifact_id, created_by, conn=opened)
        conn.execute(
            sa.text(
                "INSERT INTO artifact_spaces (artifact_id, created_by, created_at) VALUES (:id, :by, clock_timestamp()) "
                "ON CONFLICT (artifact_id) DO NOTHING"
            ),
            {"id": artifact_id, "by": created_by},
        )
        row = (
            conn.execute(sa.text("SELECT * FROM artifact_spaces WHERE artifact_id = :id"), {"id": artifact_id})
            .mappings()
            .one()
        )
        return dict(row)

    def disable(self, artifact_id: str, *, conn: Connection | None = None) -> None:
        if conn is None:
            with self._engine.begin() as opened:
                return self.disable(artifact_id, conn=opened)
        row = conn.execute(
            sa.text("SELECT artifact_id FROM artifact_spaces WHERE artifact_id = :id FOR UPDATE"),
            {"id": artifact_id},
        ).first()
        if row is None:
            return
        if (
            conn.execute(
                sa.text("SELECT 1 FROM artifact_space_members WHERE space_artifact_id = :id LIMIT 1"),
                {"id": artifact_id},
            ).first()
            is not None
        ):
            raise SpaceNotEmpty()
        conn.execute(sa.text("DELETE FROM artifact_spaces WHERE artifact_id = :id"), {"id": artifact_id})

    def list_members(self, artifact_id: str, *, conn: Connection | None = None) -> list[dict[str, Any]]:
        if conn is None:
            with self._engine.connect() as opened:
                return self.list_members(artifact_id, conn=opened)
        rows = (
            conn.execute(
                sa.text(
                    "SELECT * FROM artifact_space_members WHERE space_artifact_id = :id "
                    "ORDER BY position, created_at, member_artifact_id"
                ),
                {"id": artifact_id},
            )
            .mappings()
            .all()
        )
        return [dict(row) for row in rows]

    def list_index_members(self, artifact_id: str, *, conn: Connection | None = None) -> list[dict[str, Any]]:
        if conn is None:
            with self._engine.connect() as opened:
                return self.list_index_members(artifact_id, conn=opened)
        return [
            dict(row)
            for row in conn.execute(
                sa.text(
                    "SELECT * FROM artifact_space_members WHERE space_artifact_id = :id ORDER BY position, created_at, member_artifact_id LIMIT 1001"
                ),
                {"id": artifact_id},
            ).mappings()
        ]

    def index_state(self, artifact_id: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        with self._engine.begin() as conn:
            space = self.get(artifact_id, conn=conn, for_share=True)
            return space, self.list_index_members(artifact_id, conn=conn) if space is not None else []

    def list_summaries(self, artifact_ids: list[str]) -> dict[str, Any]:
        if not artifact_ids:
            return {"spaces": set(), "counts": {}, "memberships": {}}
        with self._engine.connect() as conn:
            spaces = {
                row[0]
                for row in conn.execute(
                    sa.text("SELECT artifact_id FROM artifact_spaces WHERE artifact_id = ANY(:ids)"),
                    {"ids": artifact_ids},
                )
            }
            counts: dict[str, list[str]] = {}
            for space, member in conn.execute(
                sa.text(
                    "SELECT space_artifact_id, member_artifact_id FROM artifact_space_members "
                    "WHERE space_artifact_id = ANY(:ids) ORDER BY space_artifact_id, position"
                ),
                {"ids": artifact_ids},
            ):
                counts.setdefault(space, []).append(member)
            memberships: dict[str, list[str]] = {}
            for member, space in conn.execute(
                sa.text(
                    "SELECT member_artifact_id, space_artifact_id FROM artifact_space_members "
                    "WHERE member_artifact_id = ANY(:ids) ORDER BY created_at, space_artifact_id"
                ),
                {"ids": artifact_ids},
            ):
                memberships.setdefault(member, []).append(space)
        return {"spaces": spaces, "counts": counts, "memberships": memberships}

    def list_spaces(self, member_artifact_id: str, *, limit: int | None = None) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_space_members WHERE member_artifact_id = :id "
                        "ORDER BY created_at, space_artifact_id LIMIT :limit"
                    ),
                    {"id": member_artifact_id, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def navigation_members(
        self, artifact_id: str, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], bool]:
        if not 1 <= limit <= 100 or not 0 <= offset <= 100000:
            raise ValueError("Invalid space navigation page")
        with self._engine.connect() as conn:
            rows = [
                dict(row)
                for row in conn.execute(
                    sa.text(
                        "SELECT m.* FROM artifact_space_members m JOIN artifacts a ON a.id = m.member_artifact_id "
                        "JOIN artifact_versions v ON v.artifact_id = a.id AND v.number = a.head_version "
                        "WHERE m.space_artifact_id = :id AND a.status <> 'trashed' AND a.import_state IS NULL AND v.state = 'live' "
                        "ORDER BY m.position, m.created_at, m.member_artifact_id LIMIT :limit OFFSET :offset"
                    ),
                    {"id": artifact_id, "limit": limit + 1, "offset": offset},
                ).mappings()
            ]
        return rows[:limit], len(rows) > limit

    def navigation_spaces(
        self, member_artifact_id: str, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], bool]:
        if not 1 <= limit <= 100 or not 0 <= offset <= 100000:
            raise ValueError("Invalid space navigation page")
        with self._engine.connect() as conn:
            rows = [
                dict(row)
                for row in conn.execute(
                    sa.text(
                        "SELECT m.* FROM artifact_space_members m JOIN artifacts a ON a.id = m.space_artifact_id "
                        "JOIN artifact_versions v ON v.artifact_id = a.id AND v.number = a.head_version "
                        "WHERE m.member_artifact_id = :id AND a.status <> 'trashed' AND a.import_state IS NULL AND v.state = 'live' "
                        "ORDER BY m.created_at, m.space_artifact_id LIMIT :limit OFFSET :offset"
                    ),
                    {"id": member_artifact_id, "limit": limit + 1, "offset": offset},
                ).mappings()
            ]
        return rows[:limit], len(rows) > limit

    def put_member(
        self,
        space_artifact_id: str,
        member_artifact_id: str,
        *,
        position: int | None,
        created_by: str | None,
        group_label: str | None = None,
        conn: Connection | None = None,
    ) -> dict[str, Any]:
        params = {"space": space_artifact_id, "member": member_artifact_id, "by": created_by, "label": group_label}
        if conn is None:
            with self._engine.begin() as opened:
                return self.put_member(
                    space_artifact_id,
                    member_artifact_id,
                    position=position,
                    created_by=created_by,
                    group_label=group_label,
                    conn=opened,
                )
        if (
            conn.execute(
                sa.text("SELECT artifact_id FROM artifact_spaces WHERE artifact_id = :space FOR UPDATE"),
                params,
            ).first()
            is None
        ):
            raise SpaceNotFound()
        existing = conn.execute(
            sa.text(
                "SELECT position, group_label FROM artifact_space_members "
                "WHERE space_artifact_id = :space AND member_artifact_id = :member"
            ),
            params,
        ).first()
        current = existing[0] if existing is not None else None
        if position is None:
            position = (
                current
                if current is not None
                else conn.execute(
                    sa.text(
                        "SELECT COALESCE(MAX(position), -1) + 1 FROM artifact_space_members "
                        "WHERE space_artifact_id = :space"
                    ),
                    params,
                ).scalar_one()
            )
        row = (
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_space_members "
                    "(space_artifact_id, member_artifact_id, position, created_by, group_label) "
                    "VALUES (:space, :member, :position, :by, :label) "
                    "ON CONFLICT (space_artifact_id, member_artifact_id) "
                    "DO UPDATE SET position = EXCLUDED.position, "
                    "group_label = COALESCE(EXCLUDED.group_label, artifact_space_members.group_label) RETURNING *"
                ),
                {**params, "position": position},
            )
            .mappings()
            .one()
        )
        if existing is None or current != position or (group_label is not None and existing[1] != group_label):
            self.bump_revision(space_artifact_id, conn=conn)
        return dict(row)

    def remove_member(self, space_artifact_id: str, member_artifact_id: str, *, conn: Connection | None = None) -> bool:
        if conn is None:
            with self._engine.begin() as opened:
                return self.remove_member(space_artifact_id, member_artifact_id, conn=opened)
        if self.get(space_artifact_id, conn=conn) is None:
            return False
        conn.execute(
            sa.text("SELECT artifact_id FROM artifact_spaces WHERE artifact_id = :id FOR UPDATE"),
            {"id": space_artifact_id},
        )
        result = conn.execute(
            sa.text(
                "DELETE FROM artifact_space_members WHERE space_artifact_id = :space AND member_artifact_id = :member"
            ),
            {"space": space_artifact_id, "member": member_artifact_id},
        )
        if result.rowcount:
            self.bump_revision(space_artifact_id, conn=conn)
        return bool(result.rowcount)

    def bump_revision(self, artifact_id: str, *, conn: Connection) -> None:
        conn.execute(
            sa.text("UPDATE artifact_spaces SET revision = revision + 1 WHERE artifact_id = :id"),
            {"id": artifact_id},
        )

    def replace_curation(
        self,
        artifact_id: str,
        *,
        home_mode: str,
        index_layout: str,
        members: list[dict],
        created_by: str | None,
        conn: Connection,
        navigation_enabled: bool | None = None,
        map_initially_open: bool | None = None,
    ) -> bool:
        current = self.get(artifact_id, conn=conn, for_update=True)
        if current is None:
            raise SpaceNotFound()
        existing = self.list_members(artifact_id, conn=conn)
        before = [(row["member_artifact_id"], row["position"], row["group_label"]) for row in existing]
        after = [(row["id"], position, row.get("group_label")) for position, row in enumerate(members)]
        navigation = current["navigation_enabled"] if navigation_enabled is None else navigation_enabled
        map_open = current["map_initially_open"] if map_initially_open is None else map_initially_open
        if (
            current["home_mode"] == home_mode
            and current["index_layout"] == index_layout
            and current["navigation_enabled"] == navigation
            and current["map_initially_open"] == map_open
            and before == after
        ):
            return False
        wanted = {row["id"] for row in members}
        for row in existing:
            if row["member_artifact_id"] not in wanted:
                conn.execute(
                    sa.text(
                        "DELETE FROM artifact_space_members WHERE space_artifact_id = :id AND member_artifact_id = :member"
                    ),
                    {"id": artifact_id, "member": row["member_artifact_id"]},
                )
        for position, row in enumerate(members):
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_space_members (space_artifact_id, member_artifact_id, position, group_label, created_by) "
                    "VALUES (:id, :member, :position, :label, :by) ON CONFLICT (space_artifact_id, member_artifact_id) "
                    "DO UPDATE SET position = EXCLUDED.position, group_label = EXCLUDED.group_label"
                ),
                {
                    "id": artifact_id,
                    "member": row["id"],
                    "position": position,
                    "label": row.get("group_label"),
                    "by": created_by,
                },
            )
        conn.execute(
            sa.text(
                "UPDATE artifact_spaces SET home_mode = :mode, index_layout = :layout, navigation_enabled = :navigation, map_initially_open = :map_open, revision = revision + 1 WHERE artifact_id = :id"
            ),
            {
                "id": artifact_id,
                "mode": home_mode,
                "layout": index_layout,
                "navigation": navigation,
                "map_open": map_open,
            },
        )
        return True
