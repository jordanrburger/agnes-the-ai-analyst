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
    "answer_text, late_answer_at, late_answer_text, answered_by_user_id, handover_at"
)


_ANSWERER = "COALESCE(q.answered_by_user_id, q.addressee_user_id)"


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
    handover_at: datetime | None = None,
) -> dict[str, Any]:
    conn.execute(
        sa.text(
            "INSERT INTO agent_questions (id, task_id, agent_id, asked_by_run_id, addressee_user_id, question_text, "
            "tried_text, timezone, asked_at, remind_at, expires_at, handover_at) "
            "VALUES (:id, :t, :a, :r, :u, :q, :tr, :tz, :asked, :remind, :expires, :handover)"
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
            "handover": handover_at,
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


def answer_on(conn: Connection, question_id: str, *, text: str, now: datetime, answered_by: str | None = None) -> bool:
    res = conn.execute(
        sa.text(
            "UPDATE agent_questions SET state = 'answered', answered_at = :now, answer_text = :text, "
            "answered_by_user_id = :by WHERE id = :id AND state = 'open'"
        ),
        {"id": question_id, "now": now, "text": text, "by": answered_by},
    )
    return bool(res.rowcount)


def store_late_answer_on(
    conn: Connection, question_id: str, *, text: str, now: datetime, answered_by: str | None = None
) -> bool:
    res = conn.execute(
        sa.text(
            "UPDATE agent_questions SET late_answer_at = :now, late_answer_text = :text, "
            "answered_by_user_id = COALESCE(:by, answered_by_user_id) "
            "WHERE id = :id AND state = 'expired' AND late_answer_at IS NULL"
        ),
        {"id": question_id, "now": now, "text": text, "by": answered_by},
    )
    return bool(res.rowcount)


def add_hop_on(
    conn: Connection,
    question_id: str,
    *,
    user_id: str,
    role: str,
    reason: str | None,
    handed_at: datetime,
    card_message_id: str | None = None,
) -> int:
    seq = int(
        conn.execute(
            sa.text("SELECT COALESCE(MAX(seq) + 1, 0) FROM agent_question_hops WHERE question_id = :q"),
            {"q": question_id},
        ).scalar()
        or 0
    )
    conn.execute(
        sa.text(
            "INSERT INTO agent_question_hops (question_id, seq, user_id, role, reason, handed_at, card_message_id) "
            "VALUES (:q, :seq, :u, :role, :reason, :at, :card)"
        ),
        {
            "q": question_id,
            "seq": seq,
            "u": user_id,
            "role": role,
            "reason": reason,
            "at": handed_at,
            "card": card_message_id,
        },
    )
    return seq


def set_hop_card_on(conn: Connection, question_id: str, seq: int, card_message_id: str | None) -> None:
    conn.execute(
        sa.text("UPDATE agent_question_hops SET card_message_id = :c WHERE question_id = :q AND seq = :s"),
        {"c": card_message_id, "q": question_id, "s": seq},
    )


def hops_on(conn: Connection, question_id: str) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            sa.text(
                "SELECT h.question_id, h.seq, h.user_id, h.role, h.reason, h.handed_at, h.card_message_id, "
                "u.email, u.name FROM agent_question_hops h JOIN users u ON u.id = h.user_id "
                "WHERE h.question_id = :q ORDER BY h.seq"
            ),
            {"q": question_id},
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


def hops_for_questions_on(conn: Connection, question_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not question_ids:
        return {}
    rows = (
        conn.execute(
            sa.text(
                "SELECT h.question_id, h.seq, h.user_id, h.role, h.reason, h.handed_at, u.email, u.name "
                "FROM agent_question_hops h JOIN users u ON u.id = h.user_id "
                "WHERE h.question_id = ANY(CAST(:ids AS text[])) ORDER BY h.question_id, h.seq"
            ),
            {"ids": list(question_ids)},
        )
        .mappings()
        .all()
    )
    out: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        out.setdefault(r["question_id"], []).append(dict(r))
    return out


def is_in_hops_on(conn: Connection, question_id: str, user_id: str) -> bool:
    return (
        conn.execute(
            sa.text("SELECT 1 FROM agent_question_hops WHERE question_id = :q AND user_id = :u"),
            {"q": question_id, "u": user_id},
        ).first()
        is not None
    )


def set_handover_on(
    conn: Connection,
    question_id: str,
    *,
    addressee_user_id: str,
    handover_at: datetime | None,
    addressee_message_id: str | None,
) -> bool:
    res = conn.execute(
        sa.text(
            "UPDATE agent_questions SET addressee_user_id = :u, handover_at = :at, "
            "addressee_message_id = :m WHERE id = :id AND state = 'open'"
        ),
        {"u": addressee_user_id, "at": handover_at, "m": addressee_message_id, "id": question_id},
    )
    return bool(res.rowcount)


def clear_handover_on(conn: Connection, question_id: str) -> None:
    conn.execute(sa.text("UPDATE agent_questions SET handover_at = NULL WHERE id = :id"), {"id": question_id})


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
                "SELECT id, timezone, addressee_user_id, remind_at, reminded_at, expires_at, handover_at "
                "FROM agent_questions "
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
        handover_at = row["handover_at"]
        if handover_at is not None:
            from src.agent_tasks.questions import addressee_timezone

            handover_zone = zone_of(addressee_timezone(str(row["addressee_user_id"])))
            handover_at = add_working_time(now, working_time(paused_at, handover_at, handover_zone), handover_zone)
        conn.execute(
            sa.text("UPDATE agent_questions SET remind_at = :r, expires_at = :e, handover_at = :h WHERE id = :id"),
            {"r": remind_at, "e": expires_at, "h": handover_at, "id": row["id"]},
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

    def received_since(self, since: datetime, user_ids: Iterable[str] | None = None) -> dict[str, Any]:
        wanted = None if user_ids is None else sorted({u for u in user_ids if u})
        if wanted is not None and not wanted:
            return {"by_user": {}, "median_answer_seconds": None}
        scope = "" if wanted is None else "AND r.user_id = ANY(:ids)"
        params: dict[str, Any] = {"since": since}
        if wanted is not None:
            params["ids"] = wanted
        recipients = (
            "WITH recipients AS ("
            "SELECT id AS question_id, addressee_user_id AS user_id FROM agent_questions WHERE asked_at >= :since "
            "UNION SELECT h.question_id, h.user_id FROM agent_question_hops h "
            "JOIN agent_questions q ON q.id = h.question_id WHERE q.asked_at >= :since) "
        )
        with self._engine.connect() as conn:
            counts = conn.execute(
                sa.text(
                    f"{recipients}SELECT r.user_id, count(*) FROM recipients r WHERE true {scope} GROUP BY r.user_id"
                ),
                params,
            ).all()
            median = conn.execute(
                sa.text(
                    f"{recipients}SELECT percentile_cont(0.5) WITHIN GROUP "
                    "(ORDER BY extract(epoch FROM q.answered_at - q.asked_at)) "
                    "FROM agent_questions q WHERE q.asked_at >= :since AND q.answered_at IS NOT NULL "
                    f"AND EXISTS (SELECT 1 FROM recipients r WHERE r.question_id = q.id {scope})"
                ),
                params,
            ).scalar()
        return {
            "by_user": {r[0]: int(r[1]) for r in counts},
            "median_answer_seconds": float(median) if median is not None else None,
        }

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
                        "SELECT m.message_id AS addressee_message_id, m.why, q.id, q.state, q.expires_at, "
                        "q.answered_at, q.late_answer_at, (p.agent_id IS NOT NULL) AS paused, "
                        "(a.owner_user_id = :u) AS for_owner "
                        "FROM ("
                        "SELECT h.card_message_id AS message_id, h.question_id, h.reason AS why "
                        "FROM agent_question_hops h "
                        "WHERE h.card_message_id = ANY(CAST(:ids AS text[])) AND h.user_id = :u "
                        "UNION ALL "
                        "SELECT q2.addressee_message_id, q2.id, NULL FROM agent_questions q2 "
                        "WHERE q2.addressee_message_id = ANY(CAST(:ids AS text[])) AND q2.addressee_user_id = :u"
                        ") m JOIN agent_questions q ON q.id = m.question_id "
                        "LEFT JOIN agent_pauses p ON p.agent_id = q.agent_id "
                        "LEFT JOIN agents a ON a.id = q.agent_id"
                    ),
                    {"ids": ids, "u": addressee_user_id},
                )
                .mappings()
                .all()
            )
        found: dict[str, dict[str, Any]] = {}
        for r in rows:
            held = found.get(r["addressee_message_id"])
            if held is None or (r["why"] and not held["why"]):
                found[r["addressee_message_id"]] = dict(r)
        return found

    def hops(self, question_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return hops_on(conn, question_id)

    def handover_candidates(self, limit: int, *, now: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM agent_questions q "
                        "WHERE q.state = 'open' AND q.handover_at IS NOT NULL AND q.handover_at <= :now "
                        "AND q.expires_at > :now "
                        "AND NOT EXISTS (SELECT 1 FROM agent_pauses p WHERE p.agent_id = q.agent_id) "
                        "ORDER BY q.handover_at, q.id LIMIT :n"
                    ),
                    {"now": now, "n": int(limit)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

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
            f"{_ANSWERER} IS NOT NULL",
            f"ag.owner_user_id <> {_ANSWERER}",
            live_person_sql("ag.owner_user_id"),
        ]
        params: dict[str, Any] = {"since": since, "limit": max(1, int(limit))}
        if holder_id is not None:
            clauses.append(f"{_ANSWERER} = :holder")
            params["holder"] = holder_id
        if receiver_id is not None:
            clauses.append("ag.owner_user_id = :receiver")
            params["receiver"] = receiver_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT q.id AS ref, {_ANSWERER} AS holder_id, ag.owner_user_id AS receiver_user_id, "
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
