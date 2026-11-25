from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX

OPEN_STATES = ("queued", "running", "waiting_for_answer")
TERMINAL_STATES = ("done", "failed", "cancelled")
ALL_STATES = (*OPEN_STATES, *TERMINAL_STATES)

_COLUMNS = (
    "id, agent_id, owner_user_id, subject_id, subject_label, topic_session_id, state, origin_prompt, failures, "
    "dispatch_generation, next_attempt_at, resume_note, arrived_note, result_message_id, end_code, created_at, updated_at, finished_at, outside_origin"
)
_RUN_COLUMNS = "run_id, task_id, generation, bound_at, yielded_at, yield_kind, yield_receipt"
_ACTIVE_RUN_STATUSES = "('queued', 'running')"
TASK_CANCELLER = "system:agent_task_cancelled"


def _task(row: Any) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _task_run(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    receipt = out.get("yield_receipt")
    out["yield_receipt"] = json.loads(receipt) if isinstance(receipt, str) and receipt else None
    return out


def tasks_lock_key(agent_id: str) -> str:
    return f"agent-tasks:{agent_id}"


def lock_agent_tasks_on(conn: Connection, agent_id: str) -> None:
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": tasks_lock_key(agent_id)})


def get_on(conn: Connection, task_id: str, *, lock: bool = False) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.text(f"SELECT {_COLUMNS} FROM agent_tasks WHERE id = :id" + (" FOR UPDATE" if lock else "")),
            {"id": task_id},
        )
        .mappings()
        .first()
    )
    return _task(row)


def open_for_subject_on(conn: Connection, agent_id: str, subject_id: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.text(
                f"SELECT {_COLUMNS} FROM agent_tasks WHERE agent_id = :a AND subject_id = :s "
                "AND state IN ('queued', 'running', 'waiting_for_answer')"
            ),
            {"a": agent_id, "s": subject_id},
        )
        .mappings()
        .first()
    )
    return _task(row)


def running_for_agent_on(conn: Connection, agent_id: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.text(f"SELECT {_COLUMNS} FROM agent_tasks WHERE agent_id = :a AND state = 'running'"),
            {"a": agent_id},
        )
        .mappings()
        .first()
    )
    return _task(row)


def last_topic_for_subject_on(
    conn: Connection, agent_id: str, subject_id: str, *, reuse_outside_text: bool = True
) -> str | None:
    topic = conn.execute(
        sa.text(
            "SELECT topic_session_id FROM agent_tasks WHERE agent_id = :a AND subject_id = :s "
            "ORDER BY created_at DESC, id DESC LIMIT 1"
        ),
        {"a": agent_id, "s": subject_id},
    ).scalar()
    if topic is None or reuse_outside_text:
        return topic
    marked = conn.execute(
        sa.text("SELECT 1 FROM agent_tasks WHERE topic_session_id = :t AND outside_origin IS NOT NULL LIMIT 1"),
        {"t": topic},
    ).scalar()
    return None if marked else topic


def create_on(
    conn: Connection,
    *,
    task_id: str,
    agent_id: str,
    owner_user_id: str,
    subject_id: str,
    subject_label: str,
    topic_session_id: str,
    origin_prompt: str,
    state: str,
    now: datetime,
    outside_origin: str | None = None,
) -> dict[str, Any]:
    generation = 1 if state == "running" else 0
    conn.execute(
        sa.text(
            "INSERT INTO agent_tasks (id, agent_id, owner_user_id, subject_id, subject_label, topic_session_id, "
            "state, origin_prompt, dispatch_generation, next_attempt_at, created_at, updated_at, outside_origin) "
            "VALUES (:id, :a, :o, :s, :l, :t, :state, :p, :g, :now, :now, :now, :oo)"
        ),
        {
            "id": task_id,
            "a": agent_id,
            "o": owner_user_id,
            "s": subject_id,
            "l": subject_label,
            "t": topic_session_id,
            "state": state,
            "p": origin_prompt,
            "g": generation,
            "now": now,
            "oo": outside_origin,
        },
    )
    created = get_on(conn, task_id)
    assert created is not None
    return created


def mark_outside_on(conn: Connection, task_id: str, origin: str) -> None:
    conn.execute(
        sa.text("UPDATE agent_tasks SET outside_origin = COALESCE(outside_origin, :o) WHERE id = :id"),
        {"o": origin, "id": task_id},
    )


def claim_on(conn: Connection, task_id: str, *, now: datetime, due_only: bool = False) -> int | None:
    row = conn.execute(
        sa.text(
            "UPDATE agent_tasks SET state = 'running', dispatch_generation = dispatch_generation + 1, "
            "arrived_note = NULL, updated_at = :now WHERE id = :id AND state = 'queued'"
            + (" AND next_attempt_at <= :now" if due_only else "")
            + " RETURNING dispatch_generation"
        ),
        {"id": task_id, "now": now},
    ).first()
    return int(row[0]) if row is not None else None


def bind_run_on(conn: Connection, *, run_id: str, task_id: str, generation: int, now: datetime) -> None:
    conn.execute(
        sa.text("INSERT INTO agent_task_runs (run_id, task_id, generation, bound_at) VALUES (:r, :t, :g, :now)"),
        {"r": run_id, "t": task_id, "g": generation, "now": now},
    )


def unbind_run_on(conn: Connection, *, run_id: str, task_id: str) -> bool:
    res = conn.execute(
        sa.text("DELETE FROM agent_task_runs WHERE run_id = :r AND task_id = :t AND yielded_at IS NULL"),
        {"r": run_id, "t": task_id},
    )
    return bool(res.rowcount)


def task_run_on(conn: Connection, run_id: str, *, lock: bool = False) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.text(f"SELECT {_RUN_COLUMNS} FROM agent_task_runs WHERE run_id = :r" + (" FOR UPDATE" if lock else "")),
            {"r": run_id},
        )
        .mappings()
        .first()
    )
    return _task_run(row)


def current_run_on(conn: Connection, task: dict[str, Any]) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.text(f"SELECT {_RUN_COLUMNS} FROM agent_task_runs WHERE task_id = :t AND generation = :g"),
            {"t": task["id"], "g": task["dispatch_generation"]},
        )
        .mappings()
        .first()
    )
    return _task_run(row)


def mark_yielded_on(conn: Connection, *, run_id: str, kind: str, receipt: dict[str, Any], now: datetime) -> None:
    conn.execute(
        sa.text(
            "UPDATE agent_task_runs SET yielded_at = :now, yield_kind = :k, yield_receipt = :r "
            "WHERE run_id = :id AND yielded_at IS NULL"
        ),
        {"now": now, "k": kind, "r": json.dumps(receipt, sort_keys=True), "id": run_id},
    )


def set_done_on(conn: Connection, task_id: str, *, message_id: str, now: datetime) -> bool:
    res = conn.execute(
        sa.text(
            "UPDATE agent_tasks SET state = 'done', result_message_id = :m, end_code = NULL, finished_at = :now, "
            "updated_at = :now WHERE id = :id AND state = 'running'"
        ),
        {"m": message_id, "now": now, "id": task_id},
    )
    return bool(res.rowcount)


def requeue_on(conn: Connection, task_id: str, *, failures: int, next_attempt_at: datetime, now: datetime) -> bool:
    res = conn.execute(
        sa.text(
            "UPDATE agent_tasks SET state = 'queued', failures = :f, next_attempt_at = :next, updated_at = :now "
            "WHERE id = :id AND state = 'running'"
        ),
        {"f": failures, "next": next_attempt_at, "now": now, "id": task_id},
    )
    return bool(res.rowcount)


def hold_on(conn: Connection, task_id: str, *, until: datetime, note: str, now: datetime) -> bool:
    res = conn.execute(
        sa.text(
            "UPDATE agent_tasks SET state = 'queued', next_attempt_at = :until, resume_note = :note, arrived_note = NULL, "
            "updated_at = :now WHERE id = :id AND state = 'running'"
        ),
        {"until": until, "note": note or None, "now": now, "id": task_id},
    )
    return bool(res.rowcount)


def finish_on(
    conn: Connection, task_id: str, *, state: str, end_code: str, now: datetime, failures: int | None = None
) -> bool:
    res = conn.execute(
        sa.text(
            "UPDATE agent_tasks SET state = :state, end_code = :code, finished_at = :now, updated_at = :now, "
            "failures = COALESCE(:f, failures) WHERE id = :id AND state IN ('queued', 'running', 'waiting_for_answer')"
        ),
        {"state": state, "code": end_code, "now": now, "f": failures, "id": task_id},
    )
    finished = bool(res.rowcount)
    if finished:
        withdrawn = [
            r[0]
            for r in conn.execute(
                sa.text(
                    "UPDATE agent_questions SET state = 'cancelled' WHERE task_id = :id AND state = 'open' RETURNING id"
                ),
                {"id": task_id},
            )
        ]
        if withdrawn:
            from src.repositories import notifications_inbox_repo

            notifications_inbox_repo().resolve_targets_on(
                conn, "agent_question", "agent_question", withdrawn, resolution="Withdrawn"
            )
    return finished


def append_note_and_resume_on(conn: Connection, task_id: str, text: str, *, now: datetime) -> str | None:
    row = conn.execute(
        sa.text(
            "UPDATE agent_tasks SET resume_note = left(concat_ws(E'\\n', resume_note, CAST(:text AS TEXT)), 4000), "
            "arrived_note = CASE WHEN state = 'running' "
            "THEN left(concat_ws(E'\\n', arrived_note, CAST(:text AS TEXT)), 4000) ELSE arrived_note END, "
            "next_attempt_at = CASE WHEN state = 'queued' THEN :now ELSE next_attempt_at END, updated_at = :now "
            "WHERE id = :id AND state IN ('queued', 'running') RETURNING state"
        ),
        {"text": text, "now": now, "id": task_id},
    ).first()
    return None if row is None else str(row[0])


def set_waiting_on(conn: Connection, task_id: str, *, now: datetime) -> bool:
    res = conn.execute(
        sa.text(
            "UPDATE agent_tasks SET state = 'waiting_for_answer', updated_at = :now "
            "WHERE id = :id AND state = 'running'"
        ),
        {"now": now, "id": task_id},
    )
    return bool(res.rowcount)


def resume_waiting_on(conn: Connection, task_id: str, *, now: datetime) -> bool:
    res = conn.execute(
        sa.text(
            "UPDATE agent_tasks SET state = 'queued', next_attempt_at = :now, updated_at = :now "
            "WHERE id = :id AND state = 'waiting_for_answer'"
        ),
        {"now": now, "id": task_id},
    )
    return bool(res.rowcount)


def reopen_failed_on(conn: Connection, task_id: str, *, now: datetime) -> bool:
    res = conn.execute(
        sa.text(
            "UPDATE agent_tasks SET state = 'queued', failures = 0, end_code = NULL, finished_at = NULL, "
            "next_attempt_at = :now, updated_at = :now WHERE id = :id AND state = 'failed'"
        ),
        {"now": now, "id": task_id},
    )
    return bool(res.rowcount)


def agent_id_of_run_on(conn: Connection, run_id: str) -> str | None:
    return conn.execute(sa.text("SELECT agent_id FROM agent_runs WHERE id = :id"), {"id": run_id}).scalar()


def topic_title_on(conn: Connection, session_id: str) -> str | None:
    return conn.execute(sa.text("SELECT title FROM chat_sessions WHERE id = :id"), {"id": session_id}).scalar()


def user_email_on(conn: Connection, user_id: str) -> str | None:
    return conn.execute(sa.text("SELECT email FROM users WHERE id = :id"), {"id": user_id}).scalar()


def session_of_message_on(conn: Connection, message_id: str) -> str | None:
    return conn.execute(sa.text("SELECT session_id FROM chat_messages WHERE id = :id"), {"id": message_id}).scalar()


def task_run_id_for_job_on(conn: Connection, job_id: str) -> str | None:
    return conn.execute(
        sa.text("SELECT tr.run_id FROM agent_task_runs tr JOIN agent_runs r ON r.id = tr.run_id WHERE r.job_id = :j"),
        {"j": job_id},
    ).scalar()


def agent_has_active_task_run_on(conn: Connection, agent_id: str, *, except_run_id: str) -> bool:
    return (
        conn.execute(
            sa.text(
                "SELECT 1 FROM agent_task_runs tr JOIN agent_runs r ON r.id = tr.run_id "
                f"WHERE r.agent_id = :a AND r.status IN {_ACTIVE_RUN_STATUSES} AND tr.run_id <> :new LIMIT 1"
            ),
            {"a": agent_id, "new": except_run_id},
        ).first()
        is not None
    )


def run_row_on(conn: Connection, run_id: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.text(
                "SELECT id, agent_id, owner_user_id, trigger_kind, prompt, status, job_id, session_id, turn_id, "
                "dispatched_at, error_code, cancel_requested_by, cancel_requested_at "
                "FROM agent_runs WHERE id = :id"
            ),
            {"id": run_id},
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def binding_outcome_on(conn: Connection, job_id: str | None) -> str | None:
    if not job_id:
        return None
    return conn.execute(
        sa.text("SELECT outcome FROM agent_job_bindings WHERE job_id = :j AND state = 'terminal'"), {"j": job_id}
    ).scalar()


def history_on(conn: Connection, agent_id: str, subject_id: str, *, limit: int) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            sa.text(
                "SELECT t.id, t.state, t.end_code, t.finished_at, t.outside_origin, m.content AS result "
                "FROM agent_tasks t LEFT JOIN chat_messages m ON m.id = t.result_message_id "
                "WHERE t.agent_id = :a AND t.subject_id = :s AND t.state IN ('done', 'failed', 'cancelled') "
                "ORDER BY t.finished_at DESC NULLS LAST, t.id DESC LIMIT :n"
            ),
            {"a": agent_id, "s": subject_id, "n": limit},
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


def cancel_open_for_topic_on(conn: Connection, topic_session_id: str, *, by: str, now: datetime) -> list[str]:
    tasks = (
        conn.execute(
            sa.text(
                f"SELECT {_COLUMNS} FROM agent_tasks WHERE topic_session_id = :t "
                "AND state IN ('queued', 'running', 'waiting_for_answer') FOR UPDATE"
            ),
            {"t": topic_session_id},
        )
        .mappings()
        .all()
    )
    flagged: list[str] = []
    for row in tasks:
        task = dict(row)
        finish_on(conn, task["id"], state="cancelled", end_code="topic_closed", now=now)
        if task["state"] == "running":
            current = current_run_on(conn, task)
            if current is not None and flag_run_on(conn, current["run_id"], by=by, now=now):
                flagged.append(current["run_id"])
    return flagged


def flag_run_on(conn: Connection, run_id: str, *, by: str, now: datetime) -> bool:
    from src.repositories.agent_runs_pg import set_cancel_flag_on

    status = conn.execute(sa.text("SELECT status FROM agent_runs WHERE id = :id FOR UPDATE"), {"id": run_id}).scalar()
    if status is None or status not in ("queued", "running"):
        return False
    set_cancel_flag_on(conn, run_id, by, now)
    return True


class AgentTasksPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get(self, task_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return get_on(conn, task_id)

    def still_waiting_runs(self, run_ids: Iterable[str]) -> set[str]:
        ids = list(run_ids)
        if not ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT tr.run_id FROM agent_task_runs tr JOIN agent_tasks t ON t.id = tr.task_id "
                    "WHERE tr.run_id IN :ids AND tr.yield_kind = 'wait' AND t.state = 'queued' "
                    "AND t.dispatch_generation = tr.generation"
                ).bindparams(sa.bindparam("ids", expanding=True)),
                {"ids": ids},
            ).all()
        return {str(r.run_id) for r in rows}

    def delivered_results(self, run_ids: Iterable[str]) -> dict[str, tuple[str, str]]:
        ids = [r for r in run_ids if r]
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT tr.run_id, m.session_id, m.content FROM agent_task_runs tr "
                    "JOIN agent_tasks t ON t.id = tr.task_id "
                    "JOIN chat_messages m ON m.id = CAST(tr.yield_receipt AS jsonb) ->> 'message_id' "
                    "AND m.session_id = t.topic_session_id AND m.role = 'assistant' "
                    "AND m.client_msg_id = :prefix || t.id || ':' || tr.generation || :suffix "
                    "WHERE tr.run_id IN :ids AND tr.yield_kind = 'deliver' AND tr.yielded_at IS NOT NULL"
                ).bindparams(sa.bindparam("ids", expanding=True)),
                {"ids": ids, "prefix": f"{AGENT_POST_KEY_PREFIX}task:", "suffix": ":final"},
            ).all()
        return {str(r.run_id): (str(r.session_id), str(r.content)) for r in rows if r.content}

    def task_for_run(self, run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            link = task_run_on(conn, run_id)
            if link is None:
                return None
            task = get_on(conn, link["task_id"])
        return {"task": task, "link": link} if task is not None else None

    def list_for_agent(
        self, agent_id: str, *, states: Iterable[str] | None = None, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        wanted = list(states) if states else list(ALL_STATES)
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM agent_tasks WHERE agent_id = :a AND state = ANY(CAST(:states AS text[])) "
                        "ORDER BY created_at DESC, id DESC LIMIT :n OFFSET :o"
                    ),
                    {"a": agent_id, "states": wanted, "n": int(limit), "o": int(offset)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def links_for_runs(self, run_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        ids = [r for r in run_ids if r]
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT tr.run_id, tr.generation, tr.yield_kind, t.id AS task_id, t.state, t.subject_label, "
                        "t.topic_session_id, s.title AS topic_title "
                        "FROM agent_task_runs tr JOIN agent_tasks t ON t.id = tr.task_id "
                        "LEFT JOIN chat_sessions s ON s.id = t.topic_session_id "
                        "WHERE tr.run_id = ANY(CAST(:ids AS text[]))"
                    ),
                    {"ids": ids},
                )
                .mappings()
                .all()
            )
        return {r["run_id"]: dict(r) for r in rows}

    def settle_candidates(self, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT t.id AS task_id, tr.run_id FROM agent_tasks t "
                        "JOIN agent_task_runs tr ON tr.task_id = t.id AND tr.generation = t.dispatch_generation "
                        "JOIN agent_runs r ON r.id = tr.run_id "
                        "WHERE t.state = 'running' AND r.status NOT IN ('queued', 'running', 'needs_input') "
                        "ORDER BY t.updated_at LIMIT :n"
                    ),
                    {"n": int(limit)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def dispatch_candidates(self, limit: int, *, now: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM (SELECT DISTINCT ON (t.agent_id) "
                        f"{_COLUMNS} FROM agent_tasks t WHERE t.state = 'queued' AND t.next_attempt_at <= :now "
                        "AND NOT EXISTS (SELECT 1 FROM agent_tasks x WHERE x.agent_id = t.agent_id AND x.state = 'running') "
                        "AND NOT EXISTS (SELECT 1 FROM agent_pauses p WHERE p.agent_id = t.agent_id) "
                        "AND NOT EXISTS (SELECT 1 FROM agent_task_runs tr JOIN agent_runs ar ON ar.id = tr.run_id "
                        f"WHERE ar.agent_id = t.agent_id AND ar.status IN {_ACTIVE_RUN_STATUSES}) "
                        "AND EXISTS (SELECT 1 FROM agents a WHERE a.id = t.agent_id AND a.deleted_at IS NULL "
                        "AND COALESCE(a.status, '') <> 'draft') "
                        "AND EXISTS (SELECT 1 FROM users u WHERE u.id = t.owner_user_id AND u.active) "
                        "ORDER BY t.agent_id, t.next_attempt_at, t.created_at, t.id) due "
                        "ORDER BY due.next_attempt_at, due.created_at, due.id LIMIT :n"
                    ),
                    {"now": now, "n": int(limit)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def runs_cancelled_for_topic(self, topic_session_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT r.id AS run_id, r.session_id, r.turn_id FROM agent_tasks t "
                        "JOIN agent_task_runs tr ON tr.task_id = t.id AND tr.generation = t.dispatch_generation "
                        "JOIN agent_runs r ON r.id = tr.run_id "
                        "WHERE t.topic_session_id = :t AND t.state = 'cancelled' "
                        f"AND r.status IN {_ACTIVE_RUN_STATUSES} AND r.cancel_requested_at IS NOT NULL "
                        "AND r.dispatched_at IS NOT NULL AND r.session_id IS NOT NULL"
                    ),
                    {"t": topic_session_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def session_run_yielded(self, session_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM agent_task_runs tr JOIN agent_runs r ON r.id = tr.run_id "
                        f"WHERE r.session_id = :s AND r.status IN {_ACTIVE_RUN_STATUSES} AND tr.yielded_at IS NOT NULL "
                        "LIMIT 1"
                    ),
                    {"s": session_id},
                ).first()
                is not None
            )
