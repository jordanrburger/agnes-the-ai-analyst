"""Postgres-backed repository for ``agent_memories`` (v98, agent-api V1c).

Mirrors ``src/repositories/agent_memories.py`` (the DuckDB impl) on the
``AgentMemoriesRepository`` public surface. Cross-engine parity is covered
by ``tests/db_pg/test_agent_memories_contract.py``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class AgentMemoriesPgRepository:
    """Postgres twin of ``AgentMemoriesRepository``."""

    def __init__(self, engine: Engine):
        self._engine = engine

    def create(
        self,
        id: str,
        agent_id: str,
        owner_user_id: str,
        content: str,
        source_session_id: Optional[str],
        status: str = "pending",
        source_turn_id: Optional[str] = None,
        source_message_id: Optional[str] = None,
        origin: Optional[str] = None,
        reason: Optional[str] = None,
        replaces_id: Optional[str] = None,
    ) -> None:
        now = datetime.now(timezone.utc)
        activated_at = now if status == "active" else None
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO agent_memories
                      (id, agent_id, owner_user_id, content, source_session_id, status, created_at, activated_at,
                       source_turn_id, source_message_id, origin, reason, replaces_id)
                    VALUES
                      (:id, :agent_id, :owner_user_id, :content, :source_session_id, :status, :created_at, :activated_at,
                       :source_turn_id, :source_message_id, :origin, :reason, :replaces_id)
                    """
                ),
                {
                    "id": id,
                    "agent_id": agent_id,
                    "owner_user_id": owner_user_id,
                    "content": content,
                    "source_session_id": source_session_id,
                    "status": status,
                    "created_at": now,
                    "activated_at": activated_at,
                    "source_turn_id": source_turn_id,
                    "source_message_id": source_message_id,
                    "origin": origin,
                    "reason": reason,
                    "replaces_id": replaces_id,
                },
            )
            if status == "active" and replaces_id:
                conn.execute(
                    sa.text(
                        """
                        UPDATE agent_memories
                        SET status = 'archived', archived_at = :now
                        WHERE id = :replaced AND agent_id = :agent_id AND status = 'active'
                        """
                    ),
                    {"now": now, "replaced": replaces_id, "agent_id": agent_id},
                )

    def get(self, id: str) -> Optional[Dict[str, Any]]:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT * FROM agent_memories WHERE id = :id"), {"id": id}).mappings().first()
        return dict(row) if row else None

    def list_active(self, agent_id: str) -> List[Dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        SELECT * FROM agent_memories
                        WHERE agent_id = :agent_id AND status = 'active' AND archived_at IS NULL
                        ORDER BY created_at DESC, id DESC
                        """
                    ),
                    {"agent_id": agent_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_for_agent(self, agent_id: str, status: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._engine.connect() as conn:
            if status is not None:
                rows = (
                    conn.execute(
                        sa.text(
                            """
                            SELECT * FROM agent_memories
                            WHERE agent_id = :agent_id AND status = :status
                            ORDER BY created_at DESC
                            """
                        ),
                        {"agent_id": agent_id, "status": status},
                    )
                    .mappings()
                    .all()
                )
            else:
                rows = (
                    conn.execute(
                        sa.text("SELECT * FROM agent_memories WHERE agent_id = :agent_id ORDER BY created_at DESC"),
                        {"agent_id": agent_id},
                    )
                    .mappings()
                    .all()
                )
        return [dict(r) for r in rows]

    def approve(self, id: str, content: Optional[str] = None) -> None:
        """Activate a pending note; a note that replaces another archives it
        in the same transaction, when that one is an active note of the same
        agent. Approving an already-active note changes nothing."""
        now = datetime.now(timezone.utc)
        with self._engine.begin() as conn:
            activated = (
                conn.execute(
                    sa.text(
                        """
                        UPDATE agent_memories
                        SET status = 'active', activated_at = :now, content = COALESCE(:content, content)
                        WHERE id = :id AND status = 'pending'
                        RETURNING agent_id, replaces_id
                        """
                    ),
                    {"now": now, "id": id, "content": content},
                )
                .mappings()
                .first()
            )
            if activated is None or not activated["replaces_id"]:
                return
            conn.execute(
                sa.text(
                    """
                    UPDATE agent_memories
                    SET status = 'archived', archived_at = :now
                    WHERE id = :replaced AND agent_id = :agent_id AND status = 'active'
                    """
                ),
                {"now": now, "replaced": activated["replaces_id"], "agent_id": activated["agent_id"]},
            )

    def revert(self, id: str) -> None:
        """Return an active note to pending; the note it replaced, when it is
        still an archived note of the same agent, goes back to active in the
        same transaction."""
        with self._engine.begin() as conn:
            reverted = (
                conn.execute(
                    sa.text(
                        """
                        UPDATE agent_memories
                        SET status = 'pending', activated_at = NULL
                        FROM (
                            SELECT id AS note_id, activated_at AS was_activated_at
                            FROM agent_memories
                            WHERE id = :id AND status = 'active'
                            FOR UPDATE
                        ) AS prior
                        WHERE agent_memories.id = prior.note_id
                        RETURNING agent_memories.agent_id, agent_memories.replaces_id, prior.was_activated_at
                        """
                    ),
                    {"id": id},
                )
                .mappings()
                .first()
            )
            if reverted is None or not reverted["replaces_id"] or reverted["was_activated_at"] is None:
                return
            conn.execute(
                sa.text(
                    """
                    UPDATE agent_memories
                    SET status = 'active', archived_at = NULL
                    WHERE id = :replaced AND agent_id = :agent_id AND status = 'archived'
                      AND archived_at = :retired_at
                    """
                ),
                {
                    "replaced": reverted["replaces_id"],
                    "agent_id": reverted["agent_id"],
                    "retired_at": reverted["was_activated_at"],
                },
            )

    def archive(self, id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_memories SET status = 'archived', archived_at = :archived_at WHERE id = :id"),
                {"archived_at": datetime.now(timezone.utc), "id": id},
            )

    def delete(self, id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM agent_memories WHERE id = :id"), {"id": id})

    def delete_for_agent(self, agent_id: str) -> None:
        """See `AgentMemoriesRepository.delete_for_agent`'s docstring."""
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM agent_memories WHERE agent_id = :agent_id"), {"agent_id": agent_id})

    def count_recent(self, agent_id: str, since: datetime) -> int:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT COUNT(*) FROM agent_memories WHERE agent_id = :agent_id AND created_at > :since"),
                {"agent_id": agent_id, "since": since},
            ).first()
        return int(row[0]) if row else 0

    def count_pending(self, agent_id: str) -> int:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT COUNT(*) FROM agent_memories WHERE agent_id = :agent_id AND status = 'pending'"),
                {"agent_id": agent_id},
            ).first()
        return int(row[0]) if row else 0

    def list_for_sessions(self, session_ids: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        """Every memory write attributed to ``session_ids`` (``source_session_id``),
        grouped by session and ordered oldest-first -- the conversation-corpus
        export's bulk read (design 2026-09-08 §3.12), one query for a whole
        page of sessions rather than one lookup per memory.
        """
        if not session_ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM agent_memories "
                        "WHERE source_session_id = ANY(:session_ids) "
                        "ORDER BY source_session_id ASC, created_at ASC"
                    ),
                    {"session_ids": list(session_ids)},
                )
                .mappings()
                .all()
            )
        out: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(r["source_session_id"], []).append(dict(r))
        return out
