"""Postgres-backed repository for ``agent_artifacts`` (v97, agent-api V1b).

Mirrors ``src/repositories/agent_artifacts.py`` (the DuckDB impl) on the
``AgentArtifactsRepository`` public surface. Cross-engine parity is
covered by ``tests/db_pg/test_agent_artifacts_contract.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class AgentArtifactsPgRepository:
    """Postgres twin of ``AgentArtifactsRepository``."""

    def __init__(self, engine: Engine):
        self._engine = engine

    def create(
        self,
        id: str,
        session_id: str,
        agent_id: str | None,
        owner_user_id: str,
        filename: str,
        object_key: str,
        size_bytes: int,
        content_type: str | None,
        md5: str | None,
        turn_id: str | None = None,
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO agent_artifacts
                      (id, session_id, agent_id, owner_user_id, filename, object_key,
                       size_bytes, content_type, md5, turn_id, created_at)
                    VALUES
                      (:id, :session_id, :agent_id, :owner_user_id, :filename, :object_key,
                       :size_bytes, :content_type, :md5, :turn_id, :created_at)
                    """
                ),
                {
                    "id": id,
                    "session_id": session_id,
                    "agent_id": agent_id,
                    "owner_user_id": owner_user_id,
                    "filename": filename,
                    "object_key": object_key,
                    "size_bytes": size_bytes,
                    "content_type": content_type,
                    "md5": md5,
                    "turn_id": turn_id,
                    "created_at": datetime.now(UTC),
                },
            )

    def get(self, id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT * FROM agent_artifacts WHERE id = :id"), {"id": id}).mappings().first()
        return dict(row) if row else None

    def list_for_session(self, session_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    # `id` breaks ties on `created_at` — see the DuckDB
                    # sibling: the listing route pages on this order.
                    sa.text("SELECT * FROM agent_artifacts WHERE session_id = :session_id ORDER BY created_at, id"),
                    {"session_id": session_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def page_for_session(
        self,
        session_id: str,
        *,
        limit: int,
        after: tuple | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """See `AgentArtifactsRepository.page_for_session`'s docstring."""
        sql = "SELECT * FROM agent_artifacts WHERE session_id = :session_id"
        params: dict[str, Any] = {"session_id": session_id, "limit": limit + 1}
        if after is not None:
            sql += " AND (created_at > :after_ts OR (created_at = :after_ts AND id > :after_id))"
            params["after_ts"] = after[0]
            params["after_id"] = after[1]
        sql += " ORDER BY created_at, id LIMIT :limit"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        page = [dict(r) for r in rows]
        has_more = len(page) > limit
        return page[:limit], has_more

    def list_for_agent(self, agent_id: str) -> list[dict[str, Any]]:
        """See `AgentArtifactsRepository.list_for_agent`'s docstring."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM agent_artifacts WHERE agent_id = :agent_id ORDER BY created_at"),
                    {"agent_id": agent_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def delete_for_agent(self, agent_id: str) -> None:
        """See `AgentArtifactsRepository.delete_for_agent`'s docstring."""
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM agent_artifacts WHERE agent_id = :agent_id"), {"agent_id": agent_id})
