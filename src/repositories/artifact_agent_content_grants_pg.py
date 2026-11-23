from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine


class ArtifactAgentContentGrantsPgRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def list_grants(self, artifact_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_agent_content_grants WHERE artifact_id = :id ORDER BY created_at, agent_id"
                    ),
                    {"id": artifact_id},
                ).mappings()
            ]

    def get(self, artifact_id: str, agent_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_agent_content_grants WHERE artifact_id = :id AND agent_id = :agent"
                    ),
                    {"id": artifact_id, "agent": agent_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def granted_by_many(self, artifact_ids: list[str], agent_id: str) -> dict[str, str]:
        if not artifact_ids:
            return {}
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT artifact_id, granted_by FROM artifact_agent_content_grants "
                    "WHERE artifact_id = ANY(CAST(:ids AS varchar[])) AND agent_id = :agent"
                ),
                {"ids": list(dict.fromkeys(artifact_ids)), "agent": agent_id},
            ).mappings()
            return {str(row["artifact_id"]): str(row["granted_by"]) for row in rows}

    def grant(self, artifact_id: str, agent_id: str, granted_by: str) -> dict[str, Any]:
        with self.engine.begin() as conn:
            conn.execute(sa.text("SELECT id FROM artifacts WHERE id = :id FOR UPDATE"), {"id": artifact_id})
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_agent_content_grants (artifact_id, agent_id, granted_by) SELECT id, CAST(:agent AS varchar), CAST(:by AS varchar) FROM artifacts WHERE id = :id AND owner_user_id = :by AND status <> 'trashed' AND import_state IS NULL ON CONFLICT (artifact_id, agent_id) DO UPDATE SET granted_by = EXCLUDED.granted_by, created_at = now() RETURNING *"
                    ),
                    {"id": artifact_id, "agent": agent_id, "by": granted_by},
                )
                .mappings()
                .first()
            )
        if row is None:
            raise LookupError("Artifact ownership changed")
        return dict(row)

    def revoke(self, artifact_id: str, agent_id: str, granted_by: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(sa.text("SELECT id FROM artifacts WHERE id = :id FOR UPDATE"), {"id": artifact_id})
            conn.execute(
                sa.text(
                    "DELETE FROM artifact_agent_content_grants g USING artifacts a WHERE g.artifact_id = a.id AND a.id = :id AND a.owner_user_id = :by AND g.agent_id = :agent"
                ),
                {"id": artifact_id, "agent": agent_id, "by": granted_by},
            )

    def delete_granted_by_in(self, conn: Connection, artifact_id: str, granted_by: str) -> int:
        return int(
            conn.execute(
                sa.text("DELETE FROM artifact_agent_content_grants WHERE artifact_id = :id AND granted_by = :by"),
                {"id": artifact_id, "by": granted_by},
            ).rowcount
        )
