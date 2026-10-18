from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_MEMBER_FIELDS = ("manager_email", "manager_name", "tribe", "team", "leader", "title")

_HEADER_COLUMNS = "source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count"


class OrgSnapshotPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def replace(
        self,
        *,
        source: str,
        generated_at: datetime,
        members: list[dict[str, Any]],
        row_count: int,
        matched_count: int,
        unmatched_count: int,
        imported_by: str | None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO org_snapshots
                         (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count)
                       VALUES (:source, :generated_at, now(), :imported_by, :row_count, :matched_count, :unmatched_count)
                       ON CONFLICT (source) DO UPDATE SET
                         generated_at = EXCLUDED.generated_at,
                         imported_at = EXCLUDED.imported_at,
                         imported_by = EXCLUDED.imported_by,
                         row_count = EXCLUDED.row_count,
                         matched_count = EXCLUDED.matched_count,
                         unmatched_count = EXCLUDED.unmatched_count"""
                ),
                {
                    "source": source,
                    "generated_at": generated_at,
                    "imported_by": imported_by,
                    "row_count": row_count,
                    "matched_count": matched_count,
                    "unmatched_count": unmatched_count,
                },
            )
            conn.execute(sa.text("DELETE FROM org_snapshot_members WHERE source = :source"), {"source": source})
            if members:
                conn.execute(
                    sa.text(
                        """INSERT INTO org_snapshot_members
                             (user_id, source, manager_email, manager_name, tribe, team, leader, title, generated_at)
                           VALUES (:user_id, :source, :manager_email, :manager_name, :tribe, :team, :leader, :title,
                                   :generated_at)
                           ON CONFLICT (user_id) DO UPDATE SET
                             source = EXCLUDED.source,
                             manager_email = EXCLUDED.manager_email,
                             manager_name = EXCLUDED.manager_name,
                             tribe = EXCLUDED.tribe,
                             team = EXCLUDED.team,
                             leader = EXCLUDED.leader,
                             title = EXCLUDED.title,
                             generated_at = EXCLUDED.generated_at"""
                    ),
                    [
                        {
                            "user_id": m["user_id"],
                            "source": source,
                            "generated_at": generated_at,
                            **{field: m.get(field) for field in _MEMBER_FIELDS},
                        }
                        for m in sorted(members, key=lambda m: m["user_id"])
                    ],
                )
            row = (
                conn.execute(
                    sa.text(f"SELECT {_HEADER_COLUMNS} FROM org_snapshots WHERE source = :source"), {"source": source}
                )
                .mappings()
                .one()
            )
        return dict(row)

    def list_snapshots(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(sa.text(f"SELECT {_HEADER_COLUMNS} FROM org_snapshots ORDER BY source")).mappings().all()
            )
        return [dict(r) for r in rows]

    def members_by_user(self) -> dict[str, dict[str, Any]]:
        with self._engine.connect() as conn:
            return self._members_by_user(conn)

    def read_snapshot(self) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        with self._engine.connect() as conn:
            conn.execution_options(isolation_level="REPEATABLE READ")
            with conn.begin():
                headers = (
                    conn.execute(sa.text(f"SELECT {_HEADER_COLUMNS} FROM org_snapshots ORDER BY source"))
                    .mappings()
                    .all()
                )
                members = self._members_by_user(conn) if headers else {}
        return [dict(h) for h in headers], members

    @staticmethod
    def _members_by_user(conn) -> dict[str, dict[str, Any]]:
        rows = (
            conn.execute(
                sa.text(
                    "SELECT user_id, source, manager_email, manager_name, tribe, team, leader, title, generated_at "
                    "FROM org_snapshot_members"
                )
            )
            .mappings()
            .all()
        )
        return {r["user_id"]: dict(r) for r in rows}
