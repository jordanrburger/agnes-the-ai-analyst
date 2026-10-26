from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_SUMMARY_COLUMNS = (
    "id, agent_id, previous_revision_id, source, proposal_id, restored_from_id, created_by, created_at, "
    "length(text) AS chars, left(text, 200) AS preview"
)


class AgentInstructionRevisionsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def list_for_agent(self, agent_id: str, *, limit: int = 50, before_id: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"agent_id": agent_id, "limit": limit}
        cursor_clause = ""
        if before_id:
            cursor_clause = (
                "AND (created_at, id) < (SELECT created_at, id FROM agent_instruction_revisions "
                "WHERE id = :before_id AND agent_id = :agent_id)"
            )
            params["before_id"] = before_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_SUMMARY_COLUMNS} FROM agent_instruction_revisions "
                        f"WHERE agent_id = :agent_id {cursor_clause} "
                        "ORDER BY created_at DESC, id DESC LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def get(self, agent_id: str, revision_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_SUMMARY_COLUMNS}, text FROM agent_instruction_revisions "
                        "WHERE agent_id = :agent_id AND id = :id"
                    ),
                    {"agent_id": agent_id, "id": revision_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def latest(self, agent_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_SUMMARY_COLUMNS}, text FROM agent_instruction_revisions "
                        "WHERE agent_id = :agent_id ORDER BY created_at DESC, id DESC LIMIT 1"
                    ),
                    {"agent_id": agent_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None
