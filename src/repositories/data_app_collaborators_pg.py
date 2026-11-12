from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = "app_id, principal_type, principal_id, role, granted_by, granted_at"


class DataAppCollaboratorsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def list_for_app(self, app_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM data_app_collaborators WHERE app_id = :app_id "
                        "ORDER BY principal_type, granted_at, principal_id"
                    ),
                    {"app_id": app_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def replace_for_app(
        self, app_id: str, principals: list[tuple[str, str]], granted_by: str
    ) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        wanted = set(principals)
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:app_id, 2))"), {"app_id": app_id})
            current = {
                (r[0], r[1])
                for r in conn.execute(
                    sa.text("SELECT principal_type, principal_id FROM data_app_collaborators WHERE app_id = :app_id"),
                    {"app_id": app_id},
                ).all()
            }
            added = sorted(wanted - current)
            removed = sorted(current - wanted)
            for principal_type, principal_id in removed:
                conn.execute(
                    sa.text(
                        "DELETE FROM data_app_collaborators WHERE app_id = :app_id "
                        "AND principal_type = :ptype AND principal_id = :pid"
                    ),
                    {"app_id": app_id, "ptype": principal_type, "pid": principal_id},
                )
            for principal_type, principal_id in added:
                conn.execute(
                    sa.text(
                        "INSERT INTO data_app_collaborators (app_id, principal_type, principal_id, role, granted_by) "
                        "VALUES (:app_id, :ptype, :pid, 'collaborator', :granted_by)"
                    ),
                    {"app_id": app_id, "ptype": principal_type, "pid": principal_id, "granted_by": granted_by},
                )
        return added, removed

    def is_collaborator(self, app_id: str, user_id: str, group_ids: list[str]) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM data_app_collaborators WHERE app_id = :app_id AND ("
                    "(principal_type = 'user' AND principal_id = :user_id) "
                    "OR (principal_type = 'group' AND principal_id = ANY(:group_ids))) LIMIT 1"
                ),
                {"app_id": app_id, "user_id": user_id, "group_ids": list(group_ids)},
            ).first()
        return row is not None

    def app_ids_for_user(self, user_id: str, group_ids: list[str]) -> set[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT app_id FROM data_app_collaborators WHERE "
                    "(principal_type = 'user' AND principal_id = :user_id) "
                    "OR (principal_type = 'group' AND principal_id = ANY(:group_ids))"
                ),
                {"user_id": user_id, "group_ids": list(group_ids)},
            ).all()
        return {r[0] for r in rows}

    def delete_for_app(self, app_id: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM data_app_collaborators WHERE app_id = :app_id"), {"app_id": app_id}
            )
        return result.rowcount or 0
