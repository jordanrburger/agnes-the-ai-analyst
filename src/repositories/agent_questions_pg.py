from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.agent_tasks.working_days import add_working_time, working_time, zone_of

OPEN = "open"
ANSWERED = "answered"
EXPIRED = "expired"
CANCELLED = "cancelled"

_COLUMNS = (
    "id, task_id, agent_id, asked_by_run_id, addressee_user_id, question_text, tried_text, timezone, "
    "addressee_message_id, owner_message_id, state, asked_at, remind_at, reminded_at, expires_at, answered_at, "
    "answer_text, late_answer_at, late_answer_text"
)


def _row(row: Any) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def question_on(conn: Connection, question_id: str, *, lock: bool = False) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.text(f"SELECT {_COLUMNS} FROM agent_questions WHERE id = :id" + (" FOR UPDATE" if lock else "")),
            {"id": question_id},
        )
        .mappings()
        .first()
    )
    return _row(row)


def question_for_run_on(conn: Connection, run_id: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.text(f"SELECT {_COLUMNS} FROM agent_questions WHERE asked_by_run_id = :r"),
            {"r": run_id},
        )
        .mappings()
        .first()
    )
    return _row(row)


def all_for_task_on(conn: Connection, task_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            sa.text(
                f"SELECT {_COLUMNS} FROM agent_questions WHERE task_id = :t ORDER BY asked_at ASC, id ASC LIMIT :n"
            ),
            {"t": task_id, "n": int(limit)},
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


def count_for_task_on(conn: Connection, task_id: str) -> int:
    return int(
        conn.execute(sa.text("SELECT COUNT(*) FROM agent_questions WHERE task_id = :t"), {"t": task_id}).scalar() or 0
    )


def insert_on(
    conn: Connection,
    *,
    question_id: str,
    task_id: str,
    agent_id: str,
    run_id: str,
    addressee_user_id: str,
    question_text: str,
    tried_text: str,
    timezone: str,
    asked_at: datetime,
    remind_at: datetime,
    expires_at: datetime,
) -> dict[str, Any]:
    conn.execute(
        sa.text(
            "INSERT INTO agent_questions (id, task_id, agent_id, asked_by_run_id, addressee_user_id, question_text, "
            "tried_text, timezone, asked_at, remind_at, expires_at) "
            "VALUES (:id, :t, :a, :r, :u, :q, :tr, :tz, :asked, :remind, :expires)"
        ),
        {
            "id": question_id,
            "t": task_id,
            "a": agent_id,
            "r": run_id,
            "u": addressee_user_id,
            "q": question_text,
            "tr": tried_text,
            "tz": timezone,
            "asked": asked_at,
            "remind": remind_at,
            "expires": expires_at,
        },
    )
    created = question_on(conn, question_id)
    assert created is not None
    return created


def set_messages_on(
    conn: Connection, question_id: str, *, addressee_message_id: str | None, owner_message_id: str | None
) -> None:
    conn.execute(
        sa.text("UPDATE agent_questions SET addressee_message_id = :am, owner_message_id = :om WHERE id = :id"),
        {"am": addressee_message_id, "om": owner_message_id, "id": question_id},
    )


def answer_on(conn: Connection, question_id: str, *, text: str, now: datetime) -> bool:
    res = conn.execute(
        sa.text(
            "UPDATE agent_questions SET state = 'answered', answered_at = :now, answer_text = :text "
            "WHERE id = :id AND state = 'open'"
        ),
        {"id": question_id, "now": now, "text": text},
    )
    return bool(res.rowcount)


def store_late_answer_on(conn: Connection, question_id: str, *, text: str, now: datetime) -> bool:
    res = conn.execute(
        sa.text(
            "UPDATE agent_questions SET late_answer_at = :now, late_answer_text = :text "
            "WHERE id = :id AND state = 'expired' AND late_answer_at IS NULL"
        ),
        {"id": question_id, "now": now, "text": text},
    )
    return bool(res.rowcount)


def expire_on(conn: Connection, question_id: str) -> bool:
    res = conn.execute(
        sa.text("UPDATE agent_questions SET state = 'expired' WHERE id = :id AND state = 'open'"),
        {"id": question_id},
    )
    return bool(res.rowcount)


def mark_reminded_on(conn: Connection, question_id: str, *, now: datetime) -> bool:
    res = conn.execute(
        sa.text(
            "UPDATE agent_questions SET reminded_at = :now WHERE id = :id AND state = 'open' AND reminded_at IS NULL"
        ),
        {"id": question_id, "now": now},
    )
    return bool(res.rowcount)


def cancel_open_for_task_on(conn: Connection, task_id: str) -> int:
    res = conn.execute(
        sa.text("UPDATE agent_questions SET state = 'cancelled' WHERE task_id = :t AND state = 'open'"),
        {"t": task_id},
    )
    return int(res.rowcount or 0)


def shift_deadlines_on(conn: Connection, agent_id: str, *, paused_at: datetime, now: datetime) -> int:
    rows = (
        conn.execute(
            sa.text(
                "SELECT id, timezone, remind_at, reminded_at, expires_at FROM agent_questions "
                "WHERE agent_id = :a AND state = 'open' FOR UPDATE"
            ),
            {"a": agent_id},
        )
        .mappings()
        .all()
    )
    for row in rows:
        zone = zone_of(row["timezone"])
        expires_at = add_working_time(now, working_time(paused_at, row["expires_at"], zone), zone)
        remind_at = row["remind_at"]
        if row["reminded_at"] is None:
            remind_at = add_working_time(now, working_time(paused_at, row["remind_at"], zone), zone)
        conn.execute(
            sa.text("UPDATE agent_questions SET remind_at = :r, expires_at = :e WHERE id = :id"),
            {"r": remind_at, "e": expires_at, "id": row["id"]},
        )
    return len(rows)


def contact_on(conn: Connection, agent_id: str, user_id: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.text(
                "SELECT agent_id, user_id, added_by_user_id, added_at FROM agent_contacts "
                "WHERE agent_id = :a AND user_id = :u"
            ),
            {"a": agent_id, "u": user_id},
        )
        .mappings()
        .first()
    )
    return _row(row)


def contacts_on(conn: Connection, agent_id: str) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            sa.text(
                "SELECT u.email, u.name FROM agent_contacts c JOIN users u ON u.id = c.user_id "
                "WHERE c.agent_id = :a AND u.active ORDER BY lower(u.email)"
            ),
            {"a": agent_id},
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


def clear_backup_on(conn: Connection, agent_id: str, keep_user_id: str | None = None) -> None:
    conn.execute(
        sa.text(
            "DELETE FROM agent_contacts WHERE agent_id = :a AND is_backup AND NOT added_as_contact "
            "AND user_id IS DISTINCT FROM :keep"
        ),
        {"a": agent_id, "keep": keep_user_id},
    )
    conn.execute(
        sa.text(
            "UPDATE agent_contacts SET is_backup = false WHERE agent_id = :a AND is_backup AND user_id IS DISTINCT FROM :keep"
        ),
        {"a": agent_id, "keep": keep_user_id},
    )


class AgentQuestionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get(self, question_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return question_on(conn, question_id)

    def list_contacts(self, agent_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT c.agent_id, c.user_id, u.email, u.name, c.added_by_user_id, c.added_at, c.is_backup "
                        "FROM agent_contacts c JOIN users u ON u.id = c.user_id "
                        "WHERE c.agent_id = :a ORDER BY lower(u.email)"
                    ),
                    {"a": agent_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def contact(self, agent_id: str, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return contact_on(conn, agent_id, user_id)

    def add_contact(self, agent_id: str, user_id: str, added_by_user_id: str, *, now: datetime) -> bool:
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text(
                    "INSERT INTO agent_contacts (agent_id, user_id, added_by_user_id, added_at) "
                    "VALUES (:a, :u, :by, :now) ON CONFLICT (agent_id, user_id) "
                    "DO UPDATE SET added_as_contact = true WHERE NOT agent_contacts.added_as_contact"
                ),
                {"a": agent_id, "u": user_id, "by": added_by_user_id, "now": now},
            )
        return bool(res.rowcount)

    def remove_contact(self, agent_id: str, user_id: str) -> bool:
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text("DELETE FROM agent_contacts WHERE agent_id = :a AND user_id = :u"),
                {"a": agent_id, "u": user_id},
            )
        return bool(res.rowcount)

    def backups_for(self, agent_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        ids = sorted({a for a in agent_ids if a})
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT c.agent_id, c.user_id, u.email, u.name "
                        "FROM agent_contacts c JOIN users u ON u.id = c.user_id "
                        "WHERE c.is_backup AND u.active AND c.agent_id = ANY(:ids) ORDER BY c.agent_id, c.added_at"
                    ),
                    {"ids": ids},
                )
                .mappings()
                .all()
            )
        found: dict[str, dict[str, Any]] = {}
        for r in rows:
            found.setdefault(r["agent_id"], {"user_id": r["user_id"], "email": r["email"], "name": r["name"]})
        return found

    def set_backup(self, agent_id: str, user_id: str | None, *, added_by_user_id: str, now: datetime) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"agent_backup:{agent_id}"})
            clear_backup_on(conn, agent_id, keep_user_id=user_id)
            if user_id:
                conn.execute(
                    sa.text(
                        "INSERT INTO agent_contacts "
                        "(agent_id, user_id, added_by_user_id, added_at, is_backup, added_as_contact) "
                        "VALUES (:a, :u, :by, :now, true, false) "
                        "ON CONFLICT (agent_id, user_id) DO UPDATE SET is_backup = true"
                    ),
                    {"a": agent_id, "u": user_id, "by": added_by_user_id, "now": now},
                )

    def clear_backups_of_user(self, user_id: str) -> list[str]:
        with self._engine.begin() as conn:
            removed = conn.execute(
                sa.text(
                    "DELETE FROM agent_contacts WHERE user_id = :u AND is_backup AND NOT added_as_contact "
                    "RETURNING agent_id"
                ),
                {"u": user_id},
            ).all()
            kept = conn.execute(
                sa.text(
                    "UPDATE agent_contacts SET is_backup = false WHERE user_id = :u AND is_backup RETURNING agent_id"
                ),
                {"u": user_id},
            ).all()
        return sorted({r[0] for r in [*removed, *kept]})

    def delete_for_agent(self, agent_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM agent_contacts WHERE agent_id = :a"), {"a": agent_id})

    def for_messages(self, message_ids: Iterable[str], *, addressee_user_id: str) -> dict[str, dict[str, Any]]:
        ids = [m for m in message_ids if m]
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT q.addressee_message_id, q.id, q.state, q.expires_at, q.answered_at, q.late_answer_at, "
                        "(p.agent_id IS NOT NULL) AS paused, (a.owner_user_id = q.addressee_user_id) AS for_owner "
                        "FROM agent_questions q LEFT JOIN agent_pauses p ON p.agent_id = q.agent_id "
                        "LEFT JOIN agents a ON a.id = q.agent_id "
                        "WHERE q.addressee_message_id = ANY(CAST(:ids AS text[])) AND q.addressee_user_id = :u"
                    ),
                    {"ids": ids, "u": addressee_user_id},
                )
                .mappings()
                .all()
            )
        return {r["addressee_message_id"]: dict(r) for r in rows}

    def remind_candidates(self, limit: int, *, now: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM agent_questions q "
                        "WHERE q.state = 'open' AND q.reminded_at IS NULL AND q.remind_at <= :now "
                        "AND q.expires_at > :now "
                        "AND NOT EXISTS (SELECT 1 FROM agent_pauses p WHERE p.agent_id = q.agent_id) "
                        "ORDER BY q.remind_at, q.id LIMIT :n"
                    ),
                    {"now": now, "n": int(limit)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def expire_candidates(self, limit: int, *, now: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM agent_questions q "
                        "WHERE q.state = 'open' AND q.expires_at <= :now "
                        "AND NOT EXISTS (SELECT 1 FROM agent_pauses p WHERE p.agent_id = q.agent_id) "
                        "ORDER BY q.expires_at, q.id LIMIT :n"
                    ),
                    {"now": now, "n": int(limit)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def capability_evidence(
        self, *, since: datetime, limit: int, holder_id: str | None = None, receiver_id: str | None = None
    ) -> list[dict[str, Any]]:
        from src.repositories.capability_evidence_pg import live_person_sql

        clauses = [
            "q.state = 'answered'",
            "q.answered_at >= :since",
            "q.addressee_user_id IS NOT NULL",
            "ag.owner_user_id <> q.addressee_user_id",
            live_person_sql("ag.owner_user_id"),
        ]
        params: dict[str, Any] = {"since": since, "limit": max(1, int(limit))}
        if holder_id is not None:
            clauses.append("q.addressee_user_id = :holder")
            params["holder"] = holder_id
        if receiver_id is not None:
            clauses.append("ag.owner_user_id = :receiver")
            params["receiver"] = receiver_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT q.id AS ref, q.addressee_user_id AS holder_id, ag.owner_user_id AS receiver_user_id, "
                        "q.answered_at AS occurred_at, r.session_id AS thread_id "
                        "FROM agent_questions q JOIN agents ag ON ag.id = q.agent_id "
                        "LEFT JOIN agent_runs r ON r.id = q.asked_by_run_id "
                        f"WHERE {' AND '.join(clauses)} ORDER BY q.answered_at DESC, q.id LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]
