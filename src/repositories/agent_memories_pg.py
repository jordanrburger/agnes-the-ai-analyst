"""Postgres-backed repository for ``agent_memories`` (v98, agent-api V1c).

Mirrors ``src/repositories/agent_memories.py`` (the DuckDB impl) on the
``AgentMemoriesRepository`` public surface. Cross-engine parity is covered
by ``tests/db_pg/test_agent_memories_contract.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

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
        source_session_id: str | None,
        status: str = "pending",
        source_turn_id: str | None = None,
        source_message_id: str | None = None,
        origin: str | None = None,
        reason: str | None = None,
        replaces_id: str | None = None,
        written_by_user_id: str | None = None,
        client: str | None = None,
        client_session_id: str | None = None,
    ) -> None:
        with self._engine.begin() as conn:
            if status == "active" and replaces_id:
                _lock_agent_memories(conn, agent_id)
            now = datetime.now(UTC)
            activated_at = now if status == "active" else None
            conn.execute(
                sa.text(
                    """
                    INSERT INTO agent_memories
                      (id, agent_id, owner_user_id, content, source_session_id, status, created_at, activated_at,
                       source_turn_id, source_message_id, origin, reason, replaces_id, written_by_user_id,
                       client, client_session_id)
                    VALUES
                      (:id, :agent_id, :owner_user_id, :content, :source_session_id, :status, :created_at, :activated_at,
                       :source_turn_id, :source_message_id, :origin, :reason, :replaces_id, :written_by_user_id,
                       :client, :client_session_id)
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
                    "written_by_user_id": written_by_user_id,
                    "client": client,
                    "client_session_id": client_session_id,
                },
            )
            if status == "active" and replaces_id:
                _retire_lineage(conn, agent_id=agent_id, replaced=replaces_id, keep_id=id, now=now)

    def get(self, id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT * FROM agent_memories WHERE id = :id"), {"id": id}).mappings().first()
        return dict(row) if row else None

    def list_active(self, agent_id: str) -> list[dict[str, Any]]:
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

    def list_for_agent(self, agent_id: str, status: str | None = None) -> list[dict[str, Any]]:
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

    def approve(self, id: str, content: str | None = None) -> None:
        with self._engine.begin() as conn:
            owner = conn.execute(sa.text("SELECT agent_id FROM agent_memories WHERE id = :id"), {"id": id}).scalar()
            if owner is None:
                return
            _lock_agent_memories(conn, owner)
            now = datetime.now(UTC)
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
            _retire_lineage(
                conn, agent_id=activated["agent_id"], replaced=activated["replaces_id"], keep_id=id, now=now
            )

    def revert(self, id: str) -> None:
        with self._engine.begin() as conn:
            _revert_with_lineage(conn, id)

    def undo(self, id: str) -> bool:
        with self._engine.begin() as conn:
            if not _revert_with_lineage(conn, id):
                return False
            _archive(conn, id)
        return True

    def archive(self, id: str) -> None:
        with self._engine.begin() as conn:
            _archive(conn, id)

    def restore(self, id: str) -> bool:
        with self._engine.begin() as conn:
            owner = conn.execute(sa.text("SELECT agent_id FROM agent_memories WHERE id = :id"), {"id": id}).scalar()
            if owner is None:
                return False
            _lock_agent_memories(conn, owner)
            now = datetime.now(UTC)
            restored = (
                conn.execute(
                    sa.text(
                        """
                        WITH RECURSIVE descendants(id) AS (
                            SELECT m.id FROM agent_memories m
                            WHERE m.replaces_id = :id AND m.agent_id = :agent_id
                            UNION
                            SELECT m.id FROM agent_memories m
                            JOIN descendants d ON m.replaces_id = d.id
                            WHERE m.agent_id = :agent_id
                        )
                        UPDATE agent_memories
                        SET status = 'active', activated_at = :now, archived_at = NULL
                        WHERE id = :id AND status = 'archived'
                          AND NOT EXISTS (
                            SELECT 1 FROM agent_memories r
                            WHERE r.id IN (SELECT id FROM descendants) AND r.status = 'active'
                          )
                        RETURNING agent_id, replaces_id
                        """
                    ),
                    {"now": now, "id": id, "agent_id": owner},
                )
                .mappings()
                .first()
            )
            if restored is not None and restored["replaces_id"]:
                _retire_lineage(
                    conn, agent_id=restored["agent_id"], replaced=restored["replaces_id"], keep_id=id, now=now
                )
        return restored is not None

    def set_shared(self, id: str, shared: bool) -> bool:
        with self._engine.begin() as conn:
            updated = conn.execute(
                sa.text(
                    "UPDATE agent_memories SET shared_at = CASE WHEN :shared THEN COALESCE(shared_at, :now) END "
                    "WHERE id = :id RETURNING id"
                ),
                {"shared": shared, "now": datetime.now(UTC), "id": id},
            ).first()
        return updated is not None

    def update_content(self, id: str, content: str) -> bool:
        with self._engine.begin() as conn:
            updated = conn.execute(
                sa.text(
                    "UPDATE agent_memories SET content = :content WHERE id = :id AND status = 'active' RETURNING id"
                ),
                {"content": content, "id": id},
            ).first()
        return updated is not None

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

    def list_for_sessions(self, session_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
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
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(r["source_session_id"], []).append(dict(r))
        return out


def _lock_agent_memories(conn: Any, agent_id: str) -> None:
    conn.execute(
        sa.text("SELECT pg_advisory_xact_lock(hashtext('agent-memories:' || :agent_id))"), {"agent_id": agent_id}
    )


def _retire_lineage(conn: Any, *, agent_id: str, replaced: str, keep_id: str, now: datetime) -> None:
    conn.execute(
        sa.text(
            """
            WITH RECURSIVE lineage(id) AS (
                SELECT CAST(:replaced AS TEXT)
                UNION
                SELECT m.id FROM agent_memories m
                JOIN lineage l ON m.replaces_id = l.id
                WHERE m.agent_id = :agent_id
            )
            UPDATE agent_memories
            SET status = 'archived', archived_at = :now
            WHERE agent_id = :agent_id AND status = 'active' AND id <> :keep_id
              AND id IN (SELECT id FROM lineage)
            """
        ),
        {"now": now, "replaced": replaced, "agent_id": agent_id, "keep_id": keep_id},
    )


def _archive(conn: Any, id: str) -> None:
    conn.execute(
        sa.text("UPDATE agent_memories SET status = 'archived', archived_at = :archived_at WHERE id = :id"),
        {"archived_at": datetime.now(UTC), "id": id},
    )


def _revert_with_lineage(conn: Any, id: str) -> bool:
    owner = conn.execute(sa.text("SELECT agent_id FROM agent_memories WHERE id = :id"), {"id": id}).scalar()
    if owner is None:
        return False
    _lock_agent_memories(conn, owner)
    reverted = _revert_to_pending(conn, id)
    if reverted is None:
        return False
    if reverted["replaces_id"] and reverted["was_activated_at"] is not None:
        _reactivate_replaced(
            conn,
            agent_id=reverted["agent_id"],
            replaced=reverted["replaces_id"],
            retired_at=reverted["was_activated_at"],
            keep_id=id,
        )
    return True


def _revert_to_pending(conn: Any, id: str) -> Any:
    return (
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


def _reactivate_replaced(conn: Any, *, agent_id: str, replaced: str, retired_at: datetime, keep_id: str) -> None:
    conn.execute(
        sa.text(
            """
            WITH RECURSIVE lineage(id) AS (
                SELECT CAST(:replaced AS TEXT)
                UNION
                SELECT m.id FROM agent_memories m
                JOIN lineage l ON m.replaces_id = l.id
                WHERE m.agent_id = :agent_id
            )
            UPDATE agent_memories
            SET status = 'active', archived_at = NULL
            WHERE agent_id = :agent_id AND status = 'archived' AND id <> :id
              AND archived_at = :retired_at
              AND id IN (SELECT id FROM lineage)
            """
        ),
        {"replaced": replaced, "agent_id": agent_id, "retired_at": retired_at, "id": keep_id},
    )
