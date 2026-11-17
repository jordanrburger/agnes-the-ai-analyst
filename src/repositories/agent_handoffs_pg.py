from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_COLUMNS = (
    "id, owner_user_id, from_agent_id, to_agent_id, origin, goal, context, parent_session_id, from_run_id, "
    "from_task_id, to_task_id, topic_session_id, state, result_message_id, created_at, finished_at, chain_id, "
    "chain_agent_ids, permission_message_id"
)
_UPDATABLE = {
    "from_task_id",
    "to_task_id",
    "topic_session_id",
    "state",
    "result_message_id",
    "finished_at",
    "permission_message_id",
}
OPEN_STATE = "working"
AWAITING_STATE = "awaiting_permission"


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
                    "parent_session_id, from_run_id, from_task_id, to_task_id, topic_session_id, state, chain_id, "
                    "chain_agent_ids) VALUES (:id, :o, :fa, :ta, :origin, :goal, :ctx, :ps, :fr, :ft, :tt, :ts, :st, "
                    f":ch, CAST(:chain AS jsonb)) RETURNING {_COLUMNS}"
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
                    "st": fields.get("state") or OPEN_STATE,
                    "ch": fields.get("chain_id"),
                    "chain": json.dumps(fields["chain_agent_ids"]) if fields.get("chain_agent_ids") else None,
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

    @staticmethod
    def get_on(conn: Connection, handoff_id: str, *, lock: bool = False) -> dict[str, Any] | None:
        suffix = " FOR UPDATE" if lock else ""
        return _row(
            conn.execute(sa.text(f"SELECT {_COLUMNS} FROM agent_handoffs WHERE id = :id{suffix}"), {"id": handoff_id})
            .mappings()
            .first()
        )

    def handoff_id_for_session(self, session_id: str) -> str | None:
        with self._engine.connect() as conn:
            subject = conn.execute(
                sa.text(
                    "SELECT t.subject_id FROM agent_runs r JOIN agent_task_runs tr ON tr.run_id = r.id "
                    "JOIN agent_tasks t ON t.id = tr.task_id WHERE r.session_id = :s "
                    "AND t.subject_id LIKE 'handoff:%' ORDER BY r.started_at DESC LIMIT 1"
                ),
                {"s": session_id},
            ).scalar()
        return str(subject).split(":", 1)[1] if subject else None

    def permitted(self, owner_user_id: str, from_agent_id: str, to_agent_id: str) -> bool:
        with self._engine.connect() as conn:
            return self.permitted_on(conn, owner_user_id, from_agent_id, to_agent_id)

    @staticmethod
    def permitted_on(conn: Connection, owner_user_id: str, from_agent_id: str, to_agent_id: str) -> bool:
        return (
            conn.execute(
                sa.text(
                    "SELECT 1 FROM agent_handoff_permissions WHERE owner_user_id = :o AND from_agent_id = :f "
                    "AND to_agent_id = :t"
                ),
                {"o": owner_user_id, "f": from_agent_id, "t": to_agent_id},
            ).first()
            is not None
        )

    @staticmethod
    def adopt_as_chain_root_on(conn: Connection, handoff_id: str) -> None:
        conn.execute(
            sa.text(
                "UPDATE agent_handoffs SET chain_id = id, "
                "chain_agent_ids = jsonb_build_array(from_agent_id, to_agent_id) "
                "WHERE id = :id AND chain_id IS NULL"
            ),
            {"id": handoff_id},
        )

    @staticmethod
    def permit_on(conn: Connection, owner_user_id: str, from_agent_id: str, to_agent_id: str) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO agent_handoff_permissions (owner_user_id, from_agent_id, to_agent_id) "
                "VALUES (:o, :f, :t) ON CONFLICT DO NOTHING"
            ),
            {"o": owner_user_id, "f": from_agent_id, "t": to_agent_id},
        )

    def permissions_for(self, owner_user_id: str, *, from_agent_id: str | None = None) -> list[dict[str, Any]]:
        where = "owner_user_id = :o" + (" AND from_agent_id = :f" if from_agent_id else "")
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT owner_user_id, from_agent_id, to_agent_id, allowed_at FROM agent_handoff_permissions "
                        f"WHERE {where} ORDER BY allowed_at, to_agent_id"
                    ),
                    {"o": owner_user_id, "f": from_agent_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    @staticmethod
    def revoke_on(conn: Connection, owner_user_id: str, from_agent_id: str, to_agent_id: str) -> bool:
        return (
            conn.execute(
                sa.text(
                    "DELETE FROM agent_handoff_permissions WHERE owner_user_id = :o AND from_agent_id = :f "
                    "AND to_agent_id = :t RETURNING owner_user_id"
                ),
                {"o": owner_user_id, "f": from_agent_id, "t": to_agent_id},
            ).first()
            is not None
        )

    @staticmethod
    def drop_permissions_of_agent_on(conn: Connection, agent_id: str) -> None:
        conn.execute(
            sa.text("DELETE FROM agent_handoff_permissions WHERE from_agent_id = :a OR to_agent_id = :a"),
            {"a": agent_id},
        )

    def awaiting_for(
        self,
        owner_user_id: str,
        *,
        from_agent_id: str | None = None,
        to_agent_id: str | None = None,
        limit: int | None = 20,
    ) -> list[dict[str, Any]]:
        where = ["owner_user_id = :o", "state = :awaiting"]
        if from_agent_id:
            where.append("from_agent_id = :f")
        if to_agent_id:
            where.append("to_agent_id = :t")
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM agent_handoffs WHERE {' AND '.join(where)} "
                        "ORDER BY created_at DESC" + ("" if limit is None else " LIMIT :n")
                    ),
                    {"o": owner_user_id, "f": from_agent_id, "t": to_agent_id, "awaiting": AWAITING_STATE, "n": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def chain(self, chain_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT h.*, t.state AS task_state, t.failures AS task_failures, t.end_code AS task_end_code, "
                        "t.next_attempt_at AS task_next_attempt_at, m.content AS result_text FROM agent_handoffs h "
                        "LEFT JOIN agent_tasks t ON t.id = h.to_task_id "
                        "LEFT JOIN chat_messages m ON m.id = COALESCE(h.result_message_id, t.result_message_id) "
                        "WHERE h.chain_id = :c ORDER BY h.created_at, h.id"
                    ),
                    {"c": chain_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    @staticmethod
    def chain_on(conn: Connection, chain_id: str) -> list[dict[str, Any]]:
        rows = (
            conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM agent_handoffs WHERE chain_id = :c ORDER BY created_at FOR UPDATE"),
                {"c": chain_id},
            )
            .mappings()
            .all()
        )
        return [dict(r) for r in rows]

    def get_many(self, handoff_ids: list[str], owner_user_id: str) -> dict[str, dict[str, Any]]:
        if not handoff_ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM agent_handoffs WHERE id = ANY(:ids) AND owner_user_id = :o"),
                    {"ids": list(handoff_ids), "o": owner_user_id},
                )
                .mappings()
                .all()
            )
        return {str(r["id"]): dict(r) for r in rows}

    def chain_ids_for(
        self, owner_user_id: str, *, session_id: str | None = None, agent_id: str | None = None, limit: int = 20
    ) -> list[str]:
        where = ["owner_user_id = :o", "chain_id IS NOT NULL"]
        if session_id:
            where.append("parent_session_id = :s")
        if agent_id:
            where.append("(from_agent_id = :a OR to_agent_id = :a)")
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT chain_id FROM agent_handoffs WHERE {' AND '.join(where)} "
                    "GROUP BY chain_id ORDER BY MAX(created_at) DESC LIMIT :n"
                ),
                {"o": owner_user_id, "s": session_id, "a": agent_id, "n": int(limit)},
            ).all()
        return [str(r[0]) for r in rows]

    def count_open_from(self, from_agent_id: str, *, pending_since: datetime | None = None) -> int:
        with self._engine.connect() as conn:
            return self.count_open_on(conn, from_agent_id, pending_since=pending_since)

    @staticmethod
    def lock_sender_on(conn: Connection, from_agent_id: str) -> None:
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('agent_handoffs:' || :a))"), {"a": from_agent_id})

    @staticmethod
    def count_open_on(conn: Connection, from_agent_id: str, *, pending_since: datetime | None = None) -> int:
        live = (
            "state = :open"
            if pending_since is None
            else "(state = :open OR (state = :awaiting AND created_at >= :since))"
        )
        return int(
            conn.execute(
                sa.text(f"SELECT COUNT(*) FROM agent_handoffs WHERE from_agent_id = :a AND {live}"),
                {"a": from_agent_id, "open": OPEN_STATE, "awaiting": AWAITING_STATE, "since": pending_since},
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
