from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.source_access.session_origin import AGENT_EXCHANGE_ORIGIN

OPEN_STATES = ("asked", "proposed")
_ANSWER_CHAIN_MAX_DEPTH = 16


_EXCHANGE_COLUMNS = (
    "id, channel_id, thread_id, question_message_id, asker_agent_id, asker_user_id, answerer_agent_id, "
    "answerer_user_id, question, why, state, answer_task_id, draft, reasoning, consulted, approval_question_id, "
    "reply_message_id, asker_session_id, checkin_at, checkins, options, approval, created_at, updated_at"
)
_WATCH_COLUMNS = "id, thread_id, agent_id, owner_user_id, task_id, after_seq, created_at, expires_at, fired_at"
_EXCHANGE_UPDATABLE = {
    "question_message_id",
    "state",
    "answer_task_id",
    "draft",
    "reasoning",
    "consulted",
    "approval_question_id",
    "reply_message_id",
    "options",
}


def _row(row: Any) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def pair_key(user_a: str, user_b: str) -> tuple[str, str]:
    return (user_a, user_b) if user_a <= user_b else (user_b, user_a)


class AgentExchangesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def policy_get(self, owner_user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text("SELECT * FROM agent_exchange_policies WHERE owner_user_id = :o"),
                    {"o": owner_user_id},
                )
                .mappings()
                .first()
            )

    @staticmethod
    def policy_on(conn: Connection, owner_user_id: str) -> dict[str, Any] | None:
        return _row(
            conn.execute(
                sa.text("SELECT * FROM agent_exchange_policies WHERE owner_user_id = :o FOR SHARE"),
                {"o": owner_user_id},
            )
            .mappings()
            .first()
        )

    def policy_set(
        self,
        *,
        owner_user_id: str,
        agent_id: str,
        accept_from: str,
        allowed_emails: list[str],
        consult_agent_ids: list[str],
        rules: str,
        updated_by: str,
        approval: str | None = None,
    ) -> dict[str, Any]:
        approval_column, approval_value, approval_set = (
            (", approval", ", :approval", ", approval = :approval") if approval else ("", "", "")
        )
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO agent_exchange_policies (owner_user_id, agent_id, accept_from, allowed_emails, "
                        f"consult_agent_ids, rules, updated_by{approval_column}) VALUES (:o, :a, :f, "
                        f"CAST(:e AS jsonb), CAST(:c AS jsonb), :r, :u{approval_value}) ON CONFLICT (owner_user_id) "
                        "DO UPDATE SET agent_id = :a, accept_from = :f, allowed_emails = CAST(:e AS jsonb), "
                        f"consult_agent_ids = CAST(:c AS jsonb), rules = :r, updated_by = :u{approval_set}, "
                        "updated_at = now() RETURNING *"
                    ),
                    {
                        "o": owner_user_id,
                        "a": agent_id,
                        "f": accept_from,
                        "e": json.dumps(allowed_emails),
                        "c": json.dumps(consult_agent_ids),
                        "r": rules,
                        "u": updated_by,
                        "approval": approval,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def policy_delete(self, owner_user_id: str) -> bool:
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text("DELETE FROM agent_exchange_policies WHERE owner_user_id = :o"), {"o": owner_user_id}
            )
        return bool(res.rowcount)

    def pair_channel_id(self, user_a: str, user_b: str) -> str | None:
        low, high = pair_key(user_a, user_b)
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text(
                    "SELECT p.channel_id FROM agent_channels p JOIN chat_channels c ON c.id = p.channel_id "
                    "WHERE p.user_low = :l AND p.user_high = :h AND c.archived_at IS NULL"
                ),
                {"l": low, "h": high},
            ).scalar()
        return str(value) if value else None

    def record_pair_channel(self, channel_id: str, user_a: str, user_b: str) -> str:
        low, high = pair_key(user_a, user_b)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM agent_channels WHERE user_low = :l AND user_high = :h"), {"l": low, "h": high}
            )
            conn.execute(
                sa.text("INSERT INTO agent_channels (channel_id, user_low, user_high) VALUES (:c, :l, :h)"),
                {"c": channel_id, "l": low, "h": high},
            )
        return channel_id

    def agent_channel_ids(self, channel_ids: list[str]) -> set[str]:
        if not channel_ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT channel_id FROM agent_channels WHERE channel_id = ANY(:ids)"),
                {"ids": list(channel_ids)},
            ).all()
        return {str(r[0]) for r in rows}

    def is_agent_channel(self, channel_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(sa.text("SELECT 1 FROM agent_channels WHERE channel_id = :c"), {"c": channel_id}).first()
                is not None
            )

    def insert_exchange(self, **fields: Any) -> dict[str, Any]:
        exchange_id = f"ax_{uuid.uuid4().hex[:16]}"
        with self._engine.begin() as conn:
            policy = self.policy_on(conn, fields["answerer_user_id"])
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO agent_exchanges (id, channel_id, thread_id, question_message_id, asker_agent_id, "
                        "asker_user_id, answerer_agent_id, answerer_user_id, question, why, state, asker_session_id, "
                        "checkin_at, approval) VALUES (:id, :c, :t, :m, :aa, :au, :ba, :bu, :q, :w, 'asked', :s, :k, "
                        f":ap) RETURNING {_EXCHANGE_COLUMNS}"
                    ),
                    {
                        "ap": (policy or {}).get("approval") or "always",
                        "id": exchange_id,
                        "c": fields["channel_id"],
                        "t": fields["thread_id"],
                        "m": fields.get("question_message_id"),
                        "aa": fields["asker_agent_id"],
                        "au": fields["asker_user_id"],
                        "ba": fields["answerer_agent_id"],
                        "bu": fields["answerer_user_id"],
                        "q": fields["question"],
                        "w": fields.get("why") or "",
                        "s": fields.get("asker_session_id"),
                        "k": fields.get("checkin_at"),
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def get(self, exchange_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return self.get_on(conn, exchange_id)

    @staticmethod
    def get_on(conn: Connection, exchange_id: str, *, lock: bool = False) -> dict[str, Any] | None:
        return _row(
            conn.execute(
                sa.text(
                    f"SELECT {_EXCHANGE_COLUMNS} FROM agent_exchanges WHERE id = :id" + (" FOR UPDATE" if lock else "")
                ),
                {"id": exchange_id},
            )
            .mappings()
            .first()
        )

    def for_approval_question(self, question_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(f"SELECT {_EXCHANGE_COLUMNS} FROM agent_exchanges WHERE approval_question_id = :q"),
                    {"q": question_id},
                )
                .mappings()
                .first()
            )

    def open_in_thread(self, thread_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        f"SELECT {_EXCHANGE_COLUMNS} FROM agent_exchanges WHERE thread_id = :t AND state IN "
                        f"{OPEN_STATES} ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"t": thread_id},
                )
                .mappings()
                .first()
            )

    def open_for_task(self, task_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        f"SELECT {_EXCHANGE_COLUMNS} FROM agent_exchanges WHERE answer_task_id = :t AND state IN "
                        f"{OPEN_STATES} ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"t": task_id},
                )
                .mappings()
                .first()
            )

    def open_for_asker_session(self, session_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_EXCHANGE_COLUMNS} FROM agent_exchanges WHERE asker_session_id = :s AND state IN "
                        f"{OPEN_STATES} ORDER BY created_at"
                    ),
                    {"s": session_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    @staticmethod
    def topic_closed_on(conn: Connection, session_id: str) -> bool:
        return (
            conn.execute(
                sa.text("SELECT 1 FROM chat_sessions WHERE id = :id AND thread_closed_at IS NOT NULL"),
                {"id": session_id},
            ).first()
            is not None
        )

    def thread_history(self, thread_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_EXCHANGE_COLUMNS} FROM agent_exchanges WHERE thread_id = :t "
                        "ORDER BY created_at DESC LIMIT :n"
                    ),
                    {"t": thread_id, "n": int(limit)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in reversed(rows)]

    def count_in_thread_by_asker(self, thread_id: str, asker_agent_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT COUNT(*) FROM agent_exchanges WHERE thread_id = :t AND asker_agent_id = :a"),
                    {"t": thread_id, "a": asker_agent_id},
                ).scalar()
                or 0
            )

    def count_since_by_asker(self, asker_agent_id: str, since: datetime) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT COUNT(*) FROM agent_exchanges WHERE asker_agent_id = :a AND created_at >= :s"),
                    {"a": asker_agent_id, "s": since},
                ).scalar()
                or 0
            )

    def list_for_user(self, user_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_EXCHANGE_COLUMNS} FROM agent_exchanges WHERE asker_user_id = :u OR "
                        "answerer_user_id = :u ORDER BY created_at DESC LIMIT :n"
                    ),
                    {"u": user_id, "n": int(limit)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_for_agent(self, *, owner_user_id: str, agent_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_EXCHANGE_COLUMNS} FROM agent_exchanges WHERE "
                        "(asker_agent_id = :a AND asker_user_id = :u) OR (answerer_agent_id = :a AND answerer_user_id = :u) "
                        "ORDER BY created_at DESC LIMIT :n"
                    ),
                    {"u": owner_user_id, "a": agent_id, "n": int(limit)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_asked(self, *, asker_user_id: str, asker_agent_id: str | None, limit: int = 20) -> list[dict[str, Any]]:
        where = "asker_user_id = :u" + (" AND asker_agent_id = :a" if asker_agent_id else "")
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_EXCHANGE_COLUMNS} FROM agent_exchanges WHERE {where} "
                        "ORDER BY created_at DESC LIMIT :n"
                    ),
                    {"u": asker_user_id, "a": asker_agent_id, "n": int(limit)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def task_progress(self, task_ids: list[str]) -> dict[str, dict[str, Any]]:
        ids = sorted({str(t) for t in task_ids if t})
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT t.id, t.state, t.failures, t.next_attempt_at, t.updated_at, r.status AS run_status, "
                        "r.error_message AS run_error, r.started_at AS run_started_at FROM agent_tasks t "
                        "LEFT JOIN LATERAL (SELECT status, error_message, started_at FROM agent_runs "
                        "WHERE trigger_kind = 'task' AND trigger_ref = t.id ORDER BY started_at DESC LIMIT 1) r ON TRUE "
                        "WHERE t.id = ANY(:ids)"
                    ),
                    {"ids": ids},
                )
                .mappings()
                .all()
            )
        return {str(r["id"]): dict(r) for r in rows}

    @staticmethod
    def due_checkins_on(conn: Connection, *, now: datetime, limit: int) -> list[dict[str, Any]]:
        rows = (
            conn.execute(
                sa.text(
                    f"SELECT {_EXCHANGE_COLUMNS} FROM agent_exchanges WHERE checkin_at IS NOT NULL AND checkin_at <= :now "
                    "ORDER BY checkin_at LIMIT :n FOR UPDATE SKIP LOCKED"
                ),
                {"now": now, "n": int(limit)},
            )
            .mappings()
            .all()
        )
        return [dict(r) for r in rows]

    def session_messages(self, session_id: str, *, limit: int = 40) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT role, content, created_at FROM (SELECT role, content, created_at, id FROM chat_messages "
                        "WHERE session_id = :s ORDER BY created_at DESC, id DESC LIMIT :n) recent "
                        "ORDER BY created_at, id"
                    ),
                    {"s": session_id, "n": int(limit)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def recent_user_texts(self, user_id: str, *, limit: int = 20) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT m.content FROM chat_messages m JOIN chat_sessions s ON s.id = m.session_id "
                    "JOIN users u ON lower(u.email) = lower(s.user_email) WHERE u.id = :u AND m.role = 'user' "
                    "AND s.surface <> 'api' AND s.delegated_from IS NULL "
                    "AND m.created_at > now() - interval '30 days' ORDER BY m.created_at DESC LIMIT :n"
                ),
                {"u": user_id, "n": int(limit)},
            ).all()
        return [str(r[0] or "") for r in rows]

    @staticmethod
    def open_agent_thread_on(conn: Connection, session_id: str, *, user_email: str, agent_id: str) -> str | None:
        row = conn.execute(
            sa.text(
                "SELECT id FROM chat_sessions WHERE id = :id AND user_email = :e AND agent_id = :a "
                "AND agent_thread IS NOT NULL AND thread_closed_at IS NULL AND archived = FALSE"
            ),
            {"id": session_id, "e": user_email, "a": agent_id},
        ).first()
        return str(row[0]) if row else None

    @staticmethod
    def set_checkin_on(conn: Connection, exchange_id: str, *, checkin_at: datetime | None, checkins: int) -> None:
        conn.execute(
            sa.text("UPDATE agent_exchanges SET checkin_at = :k, checkins = :c WHERE id = :id"),
            {"k": checkin_at, "c": int(checkins), "id": exchange_id},
        )

    @staticmethod
    def update_on(conn: Connection, exchange_id: str, **fields: Any) -> None:
        sets = []
        params: dict[str, Any] = {"id": exchange_id}
        for name, value in fields.items():
            if name not in _EXCHANGE_UPDATABLE:
                raise ValueError(f"agent_exchanges.{name} is not updatable")
            if name in ("consulted", "options"):
                sets.append(f"{name} = CAST(:{name} AS jsonb)")
                params[name] = json.dumps(value)
            else:
                sets.append(f"{name} = :{name}")
                params[name] = value
        if not sets:
            return
        conn.execute(
            sa.text(f"UPDATE agent_exchanges SET {', '.join(sets)}, updated_at = now() WHERE id = :id"), params
        )

    def update(self, exchange_id: str, **fields: Any) -> None:
        with self._engine.begin() as conn:
            self.update_on(conn, exchange_id, **fields)

    def add_consult(self, exchange_id: str, agent_ref: str, *, limit: int) -> int | None:
        with self._engine.begin() as conn:
            row = self.get_on(conn, exchange_id, lock=True)
            if row is None:
                return None
            consulted = list(row.get("consulted") or [])
            if len(consulted) >= limit:
                return None
            consulted.append(agent_ref)
            self.update_on(conn, exchange_id, consulted=consulted)
            return len(consulted)

    def add_watch(
        self,
        *,
        thread_id: str,
        agent_id: str,
        owner_user_id: str,
        task_id: str | None,
        after_seq: int,
        expires_at: datetime,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            if task_id:
                conn.execute(
                    sa.text(
                        "UPDATE agent_thread_watches SET fired_at = now() WHERE task_id = :k AND thread_id = :t "
                        "AND fired_at IS NULL"
                    ),
                    {"k": task_id, "t": thread_id},
                )
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO agent_thread_watches (id, thread_id, agent_id, owner_user_id, task_id, after_seq, "
                        f"expires_at) VALUES (:id, :t, :a, :o, :k, :s, :e) RETURNING {_WATCH_COLUMNS}"
                    ),
                    {
                        "id": f"atw_{uuid.uuid4().hex[:16]}",
                        "t": thread_id,
                        "a": agent_id,
                        "o": owner_user_id,
                        "k": task_id,
                        "s": int(after_seq),
                        "e": expires_at,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    @staticmethod
    def open_watches_on(conn: Connection, thread_id: str, *, now: datetime) -> list[dict[str, Any]]:
        rows = (
            conn.execute(
                sa.text(
                    f"SELECT {_WATCH_COLUMNS} FROM agent_thread_watches WHERE thread_id = :t AND fired_at IS NULL "
                    "AND expires_at > :now ORDER BY created_at FOR UPDATE SKIP LOCKED"
                ),
                {"t": thread_id, "now": now},
            )
            .mappings()
            .all()
        )
        return [dict(r) for r in rows]

    @staticmethod
    def undelivered_watches_on(conn: Connection, *, now: datetime, limit: int) -> list[dict[str, Any]]:
        rows = (
            conn.execute(
                sa.text(
                    "SELECT w.id, w.thread_id, w.agent_id, w.owner_user_id, w.task_id, w.after_seq, w.created_at, "
                    "w.expires_at, w.fired_at FROM agent_thread_watches w "
                    "JOIN chat_channel_threads t ON t.id = w.thread_id "
                    "WHERE w.task_id IS NULL AND w.fired_at IS NULL AND w.expires_at > :now "
                    "AND t.message_seq > w.after_seq ORDER BY w.created_at LIMIT :n FOR UPDATE OF w SKIP LOCKED"
                ),
                {"now": now, "n": int(limit)},
            )
            .mappings()
            .all()
        )
        return [dict(r) for r in rows]

    @staticmethod
    def fire_watch_on(conn: Connection, watch_id: str, *, now: datetime) -> None:
        conn.execute(
            sa.text("UPDATE agent_thread_watches SET fired_at = :now WHERE id = :id"), {"now": now, "id": watch_id}
        )

    def is_answer_session(self, session_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text(
                        "WITH RECURSIVE chain(id, delegated_from, origin, depth) AS ("
                        "SELECT id, delegated_from, origin, 0 FROM chat_sessions WHERE id = :s "
                        "UNION ALL SELECT c.id, c.delegated_from, c.origin, chain.depth + 1 FROM chat_sessions c "
                        "JOIN chain ON c.id = chain.delegated_from WHERE chain.depth < :max_depth) "
                        "SELECT 1 FROM chain WHERE chain.origin = :origin "
                        "UNION ALL SELECT 1 FROM chain WHERE chain.depth >= :max_depth "
                        "AND chain.delegated_from IS NOT NULL "
                        "UNION ALL SELECT 1 FROM chain JOIN agent_runs r ON r.session_id = chain.id "
                        "JOIN agent_task_runs tr ON tr.run_id = r.id JOIN agent_tasks t ON t.id = tr.task_id "
                        "WHERE t.subject_id LIKE 'agent-thread:%' LIMIT 1"
                    ),
                    {"s": session_id, "origin": AGENT_EXCHANGE_ORIGIN, "max_depth": _ANSWER_CHAIN_MAX_DEPTH},
                ).first()
                is not None
            )

    def answer_task_for_session(self, session_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        "SELECT t.id AS task_id, t.agent_id, t.owner_user_id, t.subject_id FROM agent_runs r "
                        "JOIN agent_task_runs tr ON tr.run_id = r.id JOIN agent_tasks t ON t.id = tr.task_id "
                        "WHERE r.session_id = :s AND t.subject_id LIKE 'agent-thread:%' "
                        "ORDER BY tr.bound_at DESC LIMIT 1"
                    ),
                    {"s": session_id},
                )
                .mappings()
                .first()
            )

    def capability_evidence(
        self, *, since: datetime, limit: int, agent_id: str | None = None, receiver_id: str | None = None
    ) -> list[dict[str, Any]]:
        from src.repositories.capability_evidence_pg import live_person_sql

        clauses = [
            "x.state = 'answered'",
            "x.updated_at >= :since",
            "x.asker_user_id IS NOT NULL",
            "x.answerer_agent_id IS NOT NULL",
            "x.asker_user_id IS DISTINCT FROM x.answerer_user_id",
            live_person_sql("x.asker_user_id"),
        ]
        params: dict[str, Any] = {"since": since, "limit": max(1, int(limit))}
        if agent_id is not None:
            clauses.append("x.answerer_agent_id = :agent")
            params["agent"] = agent_id
        if receiver_id is not None:
            clauses.append("x.asker_user_id = :receiver")
            params["receiver"] = receiver_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT x.id AS ref, x.answerer_agent_id AS holder_id, x.asker_user_id AS receiver_user_id, "
                        "x.updated_at AS occurred_at, t.topic_session_id AS thread_id "
                        "FROM agent_exchanges x LEFT JOIN agent_tasks t ON t.id = x.answer_task_id "
                        f"WHERE {' AND '.join(clauses)} ORDER BY x.updated_at DESC, x.id LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]
