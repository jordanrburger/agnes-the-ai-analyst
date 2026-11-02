from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_COLUMNS = (
    "id, owner_user_id, from_agent_id, to_agent_id, origin, goal, context, parent_session_id, from_run_id, "
    "from_task_id, to_task_id, topic_session_id, state, result_message_id, created_at, finished_at"
)
_UPDATABLE = {"from_task_id", "to_task_id", "topic_session_id", "state", "result_message_id", "finished_at"}
OPEN_STATE = "working"


def _row(row: Any) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


class AgentHandoffsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    @staticmethod
    def insert_on(conn: Connection, **fields: Any) -> dict[str, Any]:
        handoff_id = fields.get("id") or f"ho_{uuid.uuid4().hex[:16]}"
        row = (
            conn.execute(
                sa.text(
                    "INSERT INTO agent_handoffs (id, owner_user_id, from_agent_id, to_agent_id, origin, goal, context, "
                    "parent_session_id, from_run_id, from_task_id, to_task_id, topic_session_id) VALUES (:id, :o, :fa, "
                    f":ta, :origin, :goal, :ctx, :ps, :fr, :ft, :tt, :ts) RETURNING {_COLUMNS}"
                ),
                {
                    "id": handoff_id,
                    "o": fields["owner_user_id"],
                    "fa": fields["from_agent_id"],
                    "ta": fields["to_agent_id"],
                    "origin": fields["origin"],
                    "goal": fields["goal"],
                    "ctx": fields.get("context") or "",
                    "ps": fields.get("parent_session_id"),
                    "fr": fields.get("from_run_id"),
                    "ft": fields.get("from_task_id"),
                    "tt": fields.get("to_task_id"),
                    "ts": fields.get("topic_session_id"),
                },
            )
            .mappings()
            .one()
        )
        return dict(row)

    @staticmethod
    def update_on(conn: Connection, handoff_id: str, **fields: Any) -> None:
        sets = []
        params: dict[str, Any] = {"id": handoff_id}
        for name, value in fields.items():
            if name not in _UPDATABLE:
                raise ValueError(f"agent_handoffs.{name} is not updatable")
            sets.append(f"{name} = :{name}")
            params[name] = value
        if sets:
            conn.execute(sa.text(f"UPDATE agent_handoffs SET {', '.join(sets)} WHERE id = :id"), params)

    def get(self, handoff_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text(f"SELECT {_COLUMNS} FROM agent_handoffs WHERE id = :id"), {"id": handoff_id})
                .mappings()
                .first()
            )

    def count_open_from(self, from_agent_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT COUNT(*) FROM agent_handoffs WHERE from_agent_id = :a AND state = :s"),
                    {"a": from_agent_id, "s": OPEN_STATE},
                ).scalar()
                or 0
            )

    def count_since_from(self, from_agent_id: str, since: datetime) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT COUNT(*) FROM agent_handoffs WHERE from_agent_id = :a AND created_at >= :t"),
                    {"a": from_agent_id, "t": since},
                ).scalar()
                or 0
            )

    def list_for(self, *, owner_user_id: str, agent_id: str | None, limit: int = 20) -> list[dict[str, Any]]:
        where = "h.owner_user_id = :o" + (" AND (h.from_agent_id = :a OR h.to_agent_id = :a)" if agent_id else "")
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT h.*, t.state AS task_state, t.failures AS task_failures, "
                        "t.next_attempt_at AS task_next_attempt_at, m.content AS result_text FROM agent_handoffs h "
                        "LEFT JOIN agent_tasks t ON t.id = h.to_task_id "
                        "LEFT JOIN chat_messages m ON m.id = COALESCE(h.result_message_id, t.result_message_id) "
                        f"WHERE {where} ORDER BY h.created_at DESC LIMIT :n"
                    ),
                    {"o": owner_user_id, "a": agent_id, "n": int(limit)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def is_handoff_session(self, session_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM agent_runs r JOIN agent_task_runs tr ON tr.run_id = r.id "
                        "JOIN agent_tasks t ON t.id = tr.task_id WHERE r.session_id = :s "
                        "AND t.subject_id LIKE 'handoff:%' LIMIT 1"
                    ),
                    {"s": session_id},
                ).first()
                is not None
            )

    @staticmethod
    def finished_on(conn: Connection, *, limit: int) -> list[dict[str, Any]]:
        rows = (
            conn.execute(
                sa.text(
                    "SELECT h.*, t.state AS task_state, t.end_code AS task_end_code, "
                    "t.result_message_id AS task_result_message_id, m.content AS result_text FROM agent_handoffs h "
                    "JOIN agent_tasks t ON t.id = h.to_task_id "
                    "LEFT JOIN chat_messages m ON m.id = t.result_message_id "
                    "WHERE h.state = :s AND t.state IN ('done', 'failed', 'cancelled') "
                    "ORDER BY h.created_at LIMIT :n FOR UPDATE OF h SKIP LOCKED"
                ),
                {"s": OPEN_STATE, "n": int(limit)},
            )
            .mappings()
            .all()
        )
        return [dict(r) for r in rows]
