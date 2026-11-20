from __future__ import annotations

import json
import logging
import secrets
import threading
import uuid
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.agent_runs import TERMINAL_STATUSES
from src.repositories.agent_runs_pg import (
    BIND_CANCELLED,
    BIND_DISPATCHABLE,
    BIND_MISSING,
    CANCEL_MISSING,
    CANCEL_REQUESTED,
    CANCEL_STOPPED,
    RunDispatchRefused,
    bind_dispatch_on,
    cancel_preamble_on,
    cancel_view_on,
    cancelled_run_fields,
    cancelled_terms_for_run_on,
    close_run_on,
    confirm_cancel_on,
    lock_run_on,
    open_run_on,
    set_cancel_flag_on,
)
from src.repositories.chat_messages_pg import insert_message_on
from src.repositories.jobs_pg import decode_job_row, insert_job_row, notify_job_waiters, select_live_job_by_key

logger = logging.getLogger(__name__)

DURABLE_AGENT_JOB_KIND = "agent_run"

NOT_STARTED = "not_started"
DISPATCHING = "dispatching"
RUNNING = "running"
TERMINAL = "terminal"

TURN_FINAL = "final"
TURN_INTERRUPTED = "interrupted"
TURN_ERROR = "error"
TURN_KINDS = frozenset({TURN_FINAL, TURN_INTERRUPTED, TURN_ERROR})
SETTLED_TURN_KINDS = frozenset({TURN_FINAL, TURN_ERROR})

OUTCOME_DONE = "done"
OUTCOME_FAILED = "failed"
OUTCOME_UNKNOWN = "unknown"

DESTINATION_WEBHOOK = "webhook"
DESTINATION_WATCH_RELAY = "watch_relay"

NOT_DISPATCHED_ERROR = "agent job ended before its prompt was sent"
UNKNOWN_OUTCOME_ERROR = "agent turn outcome unknown: the prompt may or may not have run"
SERVER_RESTART_ERROR = "Interrupted by a server restart before it finished. Run it again."
UNKNOWN_OUTCOME_ERRORS = frozenset({UNKNOWN_OUTCOME_ERROR, SERVER_RESTART_ERROR})
SERVER_RESTART_INTERRUPTIONS = frozenset({"server_shutdown", "gateway_handover"})

_RUN_STATUS_FOR_JOB_STATUS = {"done": "succeeded", "failed": "failed"}
_CREATE_ATTEMPTS = 4
_BINDING_LOCK_ATTEMPTS = 3


def event_id_for(job_id: str) -> str:
    return f"evt_{job_id}_terminal"


def chat_lock_key(chat_id: str) -> str:
    return f"agent-chat:{chat_id}"


def gateway_worker_id(owner_gateway: str) -> str:
    return f"gateway:{owner_gateway}"


def _now() -> datetime:
    return datetime.now(UTC)


def _lock_chat(conn: Connection, chat_id: str) -> None:
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": chat_lock_key(chat_id)})


def _lock_job(conn: Connection, job_id: str) -> dict[str, Any] | None:
    row = conn.execute(sa.text("SELECT * FROM jobs WHERE id = :id FOR UPDATE"), {"id": job_id}).mappings().first()
    return decode_job_row(dict(row)) if row else None


def _lock_binding(conn: Connection, job_id: str) -> dict[str, Any] | None:
    row = (
        conn.execute(sa.text("SELECT * FROM agent_job_bindings WHERE job_id = :id FOR UPDATE"), {"id": job_id})
        .mappings()
        .first()
    )
    return dict(row) if row else None


def _enter(conn: Connection, job_id: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    job: dict[str, Any] | None = None
    binding: dict[str, Any] | None = None
    for _ in range(_BINDING_LOCK_ATTEMPTS):
        savepoint = conn.begin_nested()
        chat_id = conn.execute(
            sa.text("SELECT chat_id FROM agent_job_bindings WHERE job_id = :id"), {"id": job_id}
        ).scalar()
        if chat_id is not None:
            _lock_chat(conn, chat_id)
        job = _lock_job(conn, job_id)
        binding = _lock_binding(conn, job_id)
        if binding is None or binding["chat_id"] == chat_id:
            savepoint.commit()
            return job, binding
        savepoint.rollback()
    raise RuntimeError(f"agent job {job_id}: binding chat changed while locking")


def _bound_turn_is_current(
    binding: dict[str, Any] | None, chat_id: str, turn_id: str, job_id: str, generation: int
) -> bool:
    return (
        binding is not None
        and binding["job_id"] == job_id
        and binding["state"] in (DISPATCHING, RUNNING)
        and binding["chat_id"] == chat_id
        and binding["turn_id"] == turn_id
        and binding["generation"] == generation
    )


def _write_outcome(
    conn: Connection,
    *,
    chat_id: str,
    turn_id: str,
    job_id: str,
    generation: int,
    kind: str,
    answer: str | None = None,
    error_kind: str | None = None,
    error_message: str | None = None,
    unattended_denials: int | None = None,
    unattended_denied_tool: str | None = None,
) -> bool:
    if kind not in TURN_KINDS:
        raise ValueError(f"unknown turn outcome kind {kind!r}")
    params = {
        "chat_id": chat_id,
        "turn_id": turn_id,
        "job_id": job_id,
        "generation": generation,
        "kind": kind,
        "answer": answer,
        "error_kind": error_kind,
        "error_message": error_message,
        "unattended_denials": unattended_denials,
        "unattended_denied_tool": unattended_denied_tool,
        "now": _now(),
    }
    existing = conn.execute(
        sa.text("SELECT kind FROM agent_turn_outcomes WHERE chat_id = :chat_id AND turn_id = :turn_id FOR UPDATE"),
        params,
    ).scalar()
    if existing is None:
        inserted = conn.execute(
            sa.text(
                """INSERT INTO agent_turn_outcomes
                   (chat_id, turn_id, job_id, generation, kind, answer, error_kind, error_message,
                    unattended_denials, unattended_denied_tool, recorded_at)
                   VALUES (:chat_id, :turn_id, :job_id, :generation, :kind, :answer, :error_kind,
                           :error_message, :unattended_denials, :unattended_denied_tool, :now)
                   ON CONFLICT (chat_id, turn_id) DO NOTHING
                   RETURNING turn_id"""
            ),
            params,
        ).first()
        return inserted is not None
    if existing in SETTLED_TURN_KINDS or kind == TURN_INTERRUPTED:
        return False
    conn.execute(
        sa.text(
            """UPDATE agent_turn_outcomes
               SET job_id = :job_id, generation = :generation, kind = :kind, answer = :answer,
                   error_kind = :error_kind, error_message = :error_message,
                   unattended_denials = :unattended_denials, unattended_denied_tool = :unattended_denied_tool,
                   recorded_at = :now
               WHERE chat_id = :chat_id AND turn_id = :turn_id AND kind = 'interrupted'"""
        ),
        params,
    )
    return True


def _close_bound_run(conn: Connection, run_id: str, run_status: str, fields: dict[str, Any]) -> None:
    savepoint = conn.begin_nested()
    try:
        close_run_on(conn, run_id, run_status, **fields)
        savepoint.commit()
    except sa.exc.DBAPIError:
        savepoint.rollback()
        if fields.get("outcome") is None:
            raise
        close_run_on(conn, run_id, run_status, **{**fields, "outcome": None})


def _insert_deliveries(conn: Connection, job_id: str, deliveries: Iterable[Mapping[str, Any]], now: datetime) -> None:
    event_id = event_id_for(job_id)
    for delivery in deliveries:
        payload = dict(delivery.get("payload") or {})
        payload.setdefault("ts", now.isoformat())
        payload["event_id"] = event_id
        conn.execute(
            sa.text(
                """INSERT INTO agent_job_deliveries
                   (id, job_id, event_id, destination_type, destination_id, payload_json,
                    status, attempts, next_attempt_at, created_at)
                   VALUES (:id, :job_id, :event_id, :destination_type, :destination_id, :payload_json,
                           'pending', 0, :now, :now)
                   ON CONFLICT (event_id, destination_type, destination_id) DO NOTHING"""
            ),
            {
                "id": uuid.uuid4().hex,
                "job_id": job_id,
                "event_id": event_id,
                "destination_type": delivery["destination_type"],
                "destination_id": delivery["destination_id"],
                "payload_json": json.dumps(payload, sort_keys=True),
                "now": now,
            },
        )


def _decode_delivery(row: Any) -> dict[str, Any]:
    d = dict(row)
    raw = d.get("payload_json")
    d["payload_json"] = json.loads(raw) if isinstance(raw, str) and raw else {}
    return d


class AgentJobRoutingClaim:
    def __init__(self, conn: Connection, transaction: Any, snapshot: dict[str, Any]) -> None:
        self._conn: Connection | None = conn
        self._transaction = transaction
        self._release_lock = threading.Lock()
        self.snapshot = snapshot

    def release(self) -> None:
        with self._release_lock:
            conn, self._conn = self._conn, None
        if conn is not None:
            try:
                self._transaction.rollback()
            finally:
                conn.close()


class AgentJobProtocolPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(
        self,
        job_kind: str,
        payload: dict,
        *,
        run: Mapping[str, Any] | None = None,
        run_id: str | None = None,
        idempotency_key: str | None = None,
        max_attempts: int = 3,
        priority: int = 0,
        run_after: datetime | None = None,
        require_sql: str | None = None,
        require_params: dict | None = None,
        lock_key: str | None = None,
        lock_shared: bool = False,
        in_txn: Callable[[Connection, dict[str, Any]], None] | None = None,
        bind: bool = True,
    ) -> dict[str, Any] | None:
        if job_kind == DURABLE_AGENT_JOB_KIND and run is None and run_id is None:
            raise ValueError("a durable agent job needs its run")
        if not bind and job_kind == DURABLE_AGENT_JOB_KIND:
            raise ValueError("a durable agent job is always bound")
        new_run_id = run["id"] if run is not None else run_id
        if not bind and new_run_id is not None:
            payload = {**payload, "run_id": new_run_id}
        now = _now()
        with self._engine.begin() as conn:
            if lock_key is not None:
                if lock_key.startswith("copilot-background:"):
                    from src.repositories.copilot_background_runs_pg import lock_privacy_on

                    lock_privacy_on(conn)
                lock_fn = "pg_advisory_xact_lock_shared" if lock_shared else "pg_advisory_xact_lock"
                conn.execute(sa.text(f"SELECT {lock_fn}(hashtext(:k))"), {"k": lock_key})
            row = None
            deduped = False
            for _ in range(_CREATE_ATTEMPTS):
                row = insert_job_row(
                    conn,
                    kind=job_kind,
                    payload=payload,
                    priority=priority,
                    run_after=run_after,
                    max_attempts=max_attempts,
                    idempotency_key=idempotency_key,
                    created_at=now,
                    guard_where=f"WHERE ({require_sql})" if require_sql else "",
                    guard_params=require_params,
                )
                if row is not None or idempotency_key is None:
                    break
                if (
                    require_sql
                    and conn.execute(sa.text(f"SELECT 1 WHERE ({require_sql})"), require_params or {}).first() is None
                ):
                    return None
                row = select_live_job_by_key(conn, idempotency_key)
                if row is not None:
                    deduped = True
                    break
            if row is None and require_sql:
                return None
            if row is None:
                raise RuntimeError(f"agent job create: could not insert or find idempotency_key={idempotency_key!r}")
            job = decode_job_row(dict(row))
            if deduped:
                bound_run_id = self._existing_run_id(conn, job["id"])
            else:
                bound_run_id = new_run_id
                if run is not None:
                    open_run_on(conn, **{**run, "job_id": job["id"]})
                elif run_id is not None:
                    attached = conn.execute(
                        sa.text("UPDATE agent_runs SET job_id = :job_id WHERE id = :id"),
                        {"job_id": job["id"], "id": run_id},
                    )
                    if attached.rowcount != 1:
                        raise RuntimeError(f"agent job create: run {run_id} does not exist")
                if bind:
                    conn.execute(
                        sa.text(
                            """INSERT INTO agent_job_bindings
                               (job_id, run_id, generation, state, created_at, updated_at)
                               VALUES (:job_id, :run_id, 0, 'not_started', :now, :now)"""
                        ),
                        {"job_id": job["id"], "run_id": bound_run_id, "now": now},
                    )
                if in_txn is not None:
                    in_txn(conn, {**job, "run_id": bound_run_id})
        if not deduped:
            notify_job_waiters(self._engine)
        job["deduped"] = deduped
        job["run_id"] = bound_run_id
        return job

    @staticmethod
    def _existing_run_id(conn: Connection, job_id: str) -> str | None:
        bound = conn.execute(sa.text("SELECT run_id FROM agent_job_bindings WHERE job_id = :j"), {"j": job_id}).scalar()
        if bound is not None:
            return str(bound)
        newest = conn.execute(
            sa.text("SELECT id FROM agent_runs WHERE job_id = :j ORDER BY started_at DESC, id DESC LIMIT 1"),
            {"j": job_id},
        ).scalar()
        return str(newest) if newest is not None else None

    def get_binding(self, job_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM agent_job_bindings WHERE job_id = :j"), {"j": job_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_binding_for_turn(self, chat_id: str, turn_id: str) -> dict[str, Any] | None:
        rows = self._select(
            "SELECT * FROM agent_job_bindings WHERE chat_id = :c AND turn_id = :t",
            {"c": chat_id, "t": turn_id},
        )
        return rows[0] if rows else None

    def hold_routing_turn(
        self,
        chat_id: str,
        turn_id: str,
        agent_id: str,
        owner_gateway: str,
        *,
        expected_generation: int | None = None,
        idle_timeout_ms: int = 60000,
    ) -> AgentJobRoutingClaim | None:
        from src.repositories.agent_pauses_pg import is_paused_on, lock_agent_shared_on

        conn = self._engine.connect()
        transaction = None
        retained = False
        try:
            transaction = conn.begin()
            conn.execute(sa.text("SET LOCAL lock_timeout = 2000"))
            conn.execute(sa.text("SET LOCAL statement_timeout = 2000"))
            conn.execute(sa.text(f"SET LOCAL idle_in_transaction_session_timeout = {int(idle_timeout_ms)}"))
            _lock_chat(conn, chat_id)
            job_id = conn.execute(
                sa.text("SELECT job_id FROM agent_job_bindings WHERE chat_id = :chat AND turn_id = :turn"),
                {"chat": chat_id, "turn": turn_id},
            ).scalar()
            if job_id is None:
                return None
            job = _lock_job(conn, job_id)
            binding = _lock_binding(conn, job_id)
            if (
                job is None
                or binding is None
                or job["kind"] != DURABLE_AGENT_JOB_KIND
                or job["status"] != "running"
                or binding["chat_id"] != chat_id
                or binding["turn_id"] != turn_id
                or binding["owner_gateway"] != owner_gateway
                or binding["state"] not in (DISPATCHING, RUNNING)
                or (expected_generation is not None and binding["generation"] != expected_generation)
                or binding["run_id"] is None
            ):
                return None
            lock_agent_shared_on(conn, agent_id)
            run = lock_run_on(conn, binding["run_id"])
            if (
                run is None
                or run["job_id"] != job_id
                or run["session_id"] != chat_id
                or run["turn_id"] != turn_id
                or run["agent_id"] != agent_id
                or run["status"] not in ("queued", "running")
                or run["cancel_requested_at"] is not None
                or is_paused_on(conn, agent_id)
                or conn.execute(
                    sa.text("SELECT 1 FROM agent_turn_outcomes WHERE chat_id = :chat AND turn_id = :turn"),
                    {"chat": chat_id, "turn": turn_id},
                ).first()
                is not None
            ):
                return None
            now = conn.execute(sa.text("SELECT clock_timestamp()")).scalar_one()
            if binding["state"] == DISPATCHING:
                live_lease = (
                    job["lease_token"] is not None
                    and job["lease_expires_at"] is not None
                    and job["lease_expires_at"] > now
                )
            else:
                live_lease = (
                    binding["owner_lease_expires_at"] is not None
                    and binding["owner_lease_expires_at"] > now
                    and binding["lease_token"] is not None
                    and binding["lease_token"] == job["lease_token"]
                    and job["leased_by"] == gateway_worker_id(owner_gateway)
                )
            if not live_lease:
                return None
            snapshot = {
                "job_id": job_id,
                "run_id": binding["run_id"],
                "chat_id": chat_id,
                "turn_id": turn_id,
                "generation": binding["generation"],
                "state": binding["state"],
                "owner_gateway": owner_gateway,
                "agent_id": agent_id,
            }
            retained = True
            return AgentJobRoutingClaim(conn, transaction, snapshot)
        finally:
            if not retained:
                try:
                    if transaction is not None:
                        transaction.rollback()
                finally:
                    conn.close()

    def get_open_binding_for_chat(self, chat_id: str) -> dict[str, Any] | None:
        rows = self._select(
            """SELECT * FROM agent_job_bindings
               WHERE chat_id = :c AND state <> 'terminal'
               ORDER BY updated_at DESC, job_id
               LIMIT 1""",
            {"c": chat_id},
        )
        return rows[0] if rows else None

    def get_turn_outcome(self, chat_id: str, turn_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM agent_turn_outcomes WHERE chat_id = :c AND turn_id = :t"),
                    {"c": chat_id, "t": turn_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def begin_dispatch(
        self,
        job_id: str,
        lease_token: str,
        chat_id: str,
        turn_id: str,
        owner_gateway: str,
        *,
        deliveries_for: Callable[[str], Iterable[Mapping[str, Any]]] | None = None,
    ) -> int | None:
        refused: RunDispatchRefused | None = None
        with self._engine.begin() as conn:
            from src.repositories.copilot_background_runs_pg import lock_job_root_on

            lock_job_root_on(conn, job_id)
            _lock_chat(conn, chat_id)
            job = _lock_job(conn, job_id)
            if job is None or job["status"] != "running" or job["lease_token"] != lease_token:
                return None
            binding = _lock_binding(conn, job_id)
            if binding is None or binding["state"] != NOT_STARTED:
                return None
            taken = conn.execute(
                sa.text("SELECT 1 FROM agent_job_bindings WHERE chat_id = :c AND turn_id = :t"),
                {"c": chat_id, "t": turn_id},
            ).first()
            if taken is not None:
                return None
            run_id = binding["run_id"]
            bind = BIND_MISSING if run_id is None else bind_dispatch_on(conn, run_id, chat_id, turn_id, job_id=job_id)
            if bind not in BIND_DISPATCHABLE:
                refused = RunDispatchRefused(bind, run_id)
                self._finalize_locked(
                    conn,
                    job,
                    binding,
                    None,
                    "failed",
                    result=None,
                    error=f"{refused.code}: {refused}",
                    outcome=OUTCOME_FAILED,
                    run_status="cancelled" if bind == BIND_CANCELLED else None,
                    run_fields={"error_code": refused.code, "error_message": str(refused)},
                    deliveries=(),
                    deliveries_for=deliveries_for,
                )
                generation = None
            else:
                generation = conn.execute(
                    sa.text(
                        """UPDATE agent_job_bindings
                       SET state = 'dispatching', chat_id = :c, turn_id = :t, owner_gateway = :o,
                           generation = generation + 1, updated_at = :now
                       WHERE job_id = :j
                       RETURNING generation"""
                    ),
                    {"c": chat_id, "t": turn_id, "o": owner_gateway, "now": _now(), "j": job_id},
                ).scalar_one()
        if refused is not None:
            raise refused
        return int(generation)

    def hand_off(
        self, job_id: str, old_lease_token: str, generation: int, owner_gateway: str, binding_lease_s: int
    ) -> str | None:
        now = _now()
        with self._engine.begin() as conn:
            job, binding = _enter(conn, job_id)
            if job is None or job["status"] != "running" or job["lease_token"] != old_lease_token:
                return None
            if (
                binding is None
                or binding["state"] != DISPATCHING
                or binding["generation"] != generation
                or binding["owner_gateway"] != owner_gateway
            ):
                return None
            token = uuid.uuid4().hex
            conn.execute(
                sa.text("UPDATE jobs SET lease_token = :t, leased_by = :by, lease_expires_at = NULL WHERE id = :j"),
                {"t": token, "by": gateway_worker_id(owner_gateway), "j": job_id},
            )
            conn.execute(
                sa.text(
                    """UPDATE agent_job_bindings
                       SET state = 'running', lease_token = :t, owner_lease_expires_at = :exp, updated_at = :now
                       WHERE job_id = :j"""
                ),
                {"t": token, "exp": now + timedelta(seconds=binding_lease_s), "now": now, "j": job_id},
            )
        return token

    def renew(self, job_id: str, generation: int, owner_gateway: str, binding_lease_s: int) -> bool:
        now = _now()
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    """UPDATE agent_job_bindings
                       SET owner_lease_expires_at = :exp, updated_at = :now
                       WHERE job_id = :j AND generation = :g AND owner_gateway = :o
                         AND state IN ('dispatching', 'running')
                       RETURNING job_id"""
                ),
                {
                    "exp": now + timedelta(seconds=binding_lease_s),
                    "now": now,
                    "j": job_id,
                    "g": generation,
                    "o": owner_gateway,
                },
            ).first()
        return row is not None

    def rebind_chat(
        self, chat_id: str, owner_gateway: str, binding_lease_s: int, *, interrupt_turns: bool = True
    ) -> list[dict[str, Any]] | None:
        now = _now()
        with self._engine.begin() as conn:
            _lock_chat(conn, chat_id)
            job_ids = [
                r[0]
                for r in conn.execute(
                    sa.text(
                        "SELECT job_id FROM agent_job_bindings WHERE chat_id = :c AND state <> 'terminal' ORDER BY job_id"
                    ),
                    {"c": chat_id},
                ).all()
            ]
            jobs = {job_id: _lock_job(conn, job_id) for job_id in job_ids}
            bindings = [_lock_binding(conn, job_id) for job_id in job_ids]
            open_bindings = [b for b in bindings if b is not None and b["state"] != TERMINAL]
            if any(b["state"] == DISPATCHING for b in open_bindings):
                return None
            moved: list[dict[str, Any]] = []
            for binding in open_bindings:
                job = jobs.get(binding["job_id"])
                if job is None or job["status"] != "running":
                    continue
                token = uuid.uuid4().hex
                generation = binding["generation"] + 1
                conn.execute(
                    sa.text(
                        """UPDATE agent_job_bindings
                           SET generation = :g, owner_gateway = :o, lease_token = :t,
                               owner_lease_expires_at = :exp, updated_at = :now
                           WHERE job_id = :j"""
                    ),
                    {
                        "g": generation,
                        "o": owner_gateway,
                        "t": token,
                        "exp": now + timedelta(seconds=binding_lease_s),
                        "now": now,
                        "j": binding["job_id"],
                    },
                )
                conn.execute(
                    sa.text("UPDATE jobs SET lease_token = :t, leased_by = :by, lease_expires_at = NULL WHERE id = :j"),
                    {"t": token, "by": gateway_worker_id(owner_gateway), "j": binding["job_id"]},
                )
                if interrupt_turns and binding["turn_id"]:
                    _write_outcome(
                        conn,
                        chat_id=chat_id,
                        turn_id=binding["turn_id"],
                        job_id=binding["job_id"],
                        generation=generation,
                        kind=TURN_INTERRUPTED,
                    )
                moved.append(
                    {
                        "job_id": binding["job_id"],
                        "turn_id": binding["turn_id"],
                        "generation": generation,
                        "lease_token": token,
                    }
                )
        return moved

    def record_outcome(
        self,
        chat_id: str,
        turn_id: str,
        job_id: str,
        generation: int,
        kind: str,
        *,
        answer: str | None = None,
        error_kind: str | None = None,
        error_message: str | None = None,
        unattended_denials: int | None = None,
        unattended_denied_tool: str | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            _lock_chat(conn, chat_id)
            binding = _lock_binding(conn, job_id)
            if not _bound_turn_is_current(binding, chat_id, turn_id, job_id, generation):
                return False
            return _write_outcome(
                conn,
                chat_id=chat_id,
                turn_id=turn_id,
                job_id=job_id,
                generation=generation,
                kind=kind,
                answer=answer,
                error_kind=error_kind,
                error_message=error_message,
                unattended_denials=unattended_denials,
                unattended_denied_tool=unattended_denied_tool,
            )

    def record_final_answer(
        self,
        chat_id: str,
        turn_id: str,
        job_id: str,
        generation: int,
        *,
        content: str,
        tool_calls: list[dict] | None = None,
        parts: list[dict] | None = None,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
        cache_read_tokens: int | None = None,
        cache_creation_tokens: int | None = None,
        llm_calls: int | None = None,
        llm_duration_ms: int | None = None,
        llm_ttfb_ms: int | None = None,
        model: str | None = None,
        spend_usd: float | None = None,
        unattended_denials: int | None = None,
        unattended_denied_tool: str | None = None,
        error_kind: str | None = None,
        error_message: str | None = None,
    ) -> str | None:
        now = _now()
        outcome_kind = TURN_ERROR if error_kind else TURN_FINAL
        with self._engine.begin() as conn:
            _lock_chat(conn, chat_id)
            binding = _lock_binding(conn, job_id)
            if not _bound_turn_is_current(binding, chat_id, turn_id, job_id, generation):
                return None
            existing = conn.execute(
                sa.text("SELECT kind FROM agent_turn_outcomes WHERE chat_id = :c AND turn_id = :t FOR UPDATE"),
                {"c": chat_id, "t": turn_id},
            ).scalar()
            if existing == outcome_kind:
                has_message = conn.execute(
                    sa.text(
                        "SELECT 1 FROM chat_messages "
                        "WHERE session_id = :c AND turn_id = :t AND role = 'assistant' LIMIT 1"
                    ),
                    {"c": chat_id, "t": turn_id},
                ).scalar()
                if has_message:
                    return None
            elif existing in SETTLED_TURN_KINDS:
                return None
            message_id = f"msg_{secrets.token_hex(6)}"
            insert_message_on(
                conn,
                msg_id=message_id,
                now=now,
                session_id=chat_id,
                role="assistant",
                content=content,
                tool_calls=tool_calls,
                parts=parts,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cache_read_tokens=cache_read_tokens,
                cache_creation_tokens=cache_creation_tokens,
                llm_calls=llm_calls,
                llm_duration_ms=llm_duration_ms,
                llm_ttfb_ms=llm_ttfb_ms,
                model=model,
                sender_email=None,
                turn_id=turn_id,
                client_msg_id=None,
                spend_usd=spend_usd,
            )
            _write_outcome(
                conn,
                chat_id=chat_id,
                turn_id=turn_id,
                job_id=job_id,
                generation=generation,
                kind=outcome_kind,
                answer=None if error_kind else content,
                error_kind=error_kind,
                error_message=error_message,
                unattended_denials=unattended_denials,
                unattended_denied_tool=unattended_denied_tool,
            )
        return message_id

    def finalize(
        self,
        job_id: str,
        generation: int | None,
        status: str,
        *,
        result: dict | None = None,
        error: str | None = None,
        outcome: str | None = None,
        run_status: str | None = None,
        run_fields: Mapping[str, Any] | None = None,
        deliveries: Iterable[Mapping[str, Any]] = (),
        deliveries_for: Callable[[str], Iterable[Mapping[str, Any]]] | None = None,
        lease_token: str | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            job, binding = _enter(conn, job_id)
            if lease_token is not None and (job is None or job["lease_token"] != lease_token):
                return False
            return self._finalize_locked(
                conn,
                job,
                binding,
                generation,
                status,
                result=result,
                error=error,
                outcome=outcome,
                run_status=run_status,
                run_fields=run_fields,
                deliveries=deliveries,
                deliveries_for=deliveries_for,
            )

    @classmethod
    def _finalize_locked(
        cls,
        conn: Connection,
        job: dict[str, Any] | None,
        binding: dict[str, Any] | None,
        generation: int | None,
        status: str,
        *,
        result: dict | None,
        error: str | None,
        outcome: str | None,
        run_status: str | None,
        run_fields: Mapping[str, Any] | None,
        deliveries: Iterable[Mapping[str, Any]],
        deliveries_for: Callable[[str], Iterable[Mapping[str, Any]]] | None = None,
    ) -> bool:
        return (
            cls._finalize_decided(
                conn,
                job,
                binding,
                generation,
                status,
                result=result,
                error=error,
                outcome=outcome,
                run_status=run_status,
                run_fields=run_fields,
                deliveries=deliveries,
                deliveries_for=deliveries_for,
            )
            is not None
        )

    @staticmethod
    def _finalize_decided(
        conn: Connection,
        job: dict[str, Any] | None,
        binding: dict[str, Any] | None,
        generation: int | None,
        status: str,
        *,
        result: dict | None,
        error: str | None,
        outcome: str | None,
        run_status: str | None,
        run_fields: Mapping[str, Any] | None,
        deliveries: Iterable[Mapping[str, Any]],
        deliveries_for: Callable[[str], Iterable[Mapping[str, Any]]] | None = None,
    ) -> dict[str, Any] | None:
        if status not in _RUN_STATUS_FOR_JOB_STATUS:
            raise ValueError(f"agent job finalize: unknown status {status!r}")
        if job is None or binding is None or job["status"] not in ("queued", "running"):
            return None
        if binding["state"] == TERMINAL:
            return None
        if generation is not None and binding["generation"] != generation:
            return None
        now = _now()
        final_outcome = outcome or (OUTCOME_DONE if status == "done" else OUTCOME_FAILED)
        payload = dict(job.get("payload_json") or {})
        fields = dict(run_fields or {})
        run = lock_run_on(conn, binding["run_id"]) if binding["run_id"] else None
        if run is not None and run["cancel_requested_at"] is not None and run["status"] not in TERMINAL_STATUSES:
            given = result if isinstance(result, dict) else {}
            error, result, code = cancelled_terms_for_run_on(
                conn,
                run,
                answer=given.get("answer"),
                usage=given.get("usage"),
                previous_error=error,
                previous_result=result if result is not None else payload.get("result"),
                session_id=binding["chat_id"],
            )
            status = "failed"
            final_outcome = OUTCOME_FAILED
            run_status = "cancelled"
            fields = {
                **cancelled_run_fields(code, fields),
                "completion_verified": bool(fields.get("completion_verified")),
            }
        if result is not None:
            payload["result"] = result
        conn.execute(
            sa.text(
                """UPDATE jobs
                   SET status = :status, finished_at = :now, lease_expires_at = NULL, lease_token = NULL,
                       payload_json = :payload_json, error = COALESCE(:error, error)
                   WHERE id = :j"""
            ),
            {
                "status": status,
                "now": now,
                "payload_json": json.dumps(payload, default=str),
                "error": error if status == "failed" else None,
                "j": job["id"],
            },
        )
        conn.execute(
            sa.text(
                """UPDATE agent_job_bindings
                   SET state = 'terminal', outcome = :outcome, owner_lease_expires_at = NULL,
                       lease_token = NULL, updated_at = :now
                   WHERE job_id = :j"""
            ),
            {"outcome": final_outcome, "now": now, "j": job["id"]},
        )
        if binding["run_id"]:
            if status == "failed":
                fields.setdefault("error_code", "outcome_unknown" if final_outcome == OUTCOME_UNKNOWN else "job_failed")
                fields.setdefault("error_message", error)
            _close_bound_run(
                conn,
                binding["run_id"],
                run_status or _RUN_STATUS_FOR_JOB_STATUS[status],
                {"finished_at": now, **fields},
            )
        _insert_deliveries(conn, job["id"], deliveries_for(status) if deliveries_for is not None else deliveries, now)
        return {"status": status, "outcome": final_outcome, "error": error, "result": result}

    def resolve(
        self,
        job_id: str,
        *,
        generation: int | None = None,
        require_expired: bool = False,
        run_fields: Mapping[str, Any] | None = None,
        deliveries_for: Callable[[str], Iterable[Mapping[str, Any]]] | None = None,
        only_without_outcome: bool = False,
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            job, binding = _enter(conn, job_id)
            if job is None or binding is None or binding["state"] == TERMINAL:
                return None
            if job["status"] not in ("queued", "running"):
                return None
            if generation is not None and binding["generation"] != generation:
                return None
            if require_expired and not self._expired(job, binding, _now()):
                return None
            if only_without_outcome and self._has_settled_outcome(conn, binding):
                return {"job_id": job_id, "has_outcome": True}
            decision = self._decide(conn, binding)
            final = self._finalize_decided(
                conn,
                job,
                binding,
                None,
                decision["status"],
                result=decision.get("result"),
                error=decision.get("error"),
                outcome=decision["outcome"],
                run_status=None,
                run_fields=run_fields,
                deliveries=(),
                deliveries_for=deliveries_for,
            )
        return {"job_id": job_id, **final} if final is not None else None

    def request_run_cancel(
        self,
        job_id: str,
        run_id: str,
        user_id: str,
        *,
        deliveries_for: Callable[[str], Iterable[Mapping[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        now = _now()
        with self._engine.begin() as conn:
            from src.repositories.copilot_background_runs_pg import lock_job_root_on

            lock_job_root_on(conn, job_id)
            job, binding = _enter(conn, job_id)
            run = lock_run_on(conn, run_id)
            if run is None or binding is None or binding["run_id"] != run_id:
                return {"state": CANCEL_MISSING, "run_id": run_id}
            state = cancel_preamble_on(conn, run, user_id, now)
            if state is None:
                set_cancel_flag_on(conn, run_id, user_id, now)
                state = CANCEL_REQUESTED
            if (
                state == CANCEL_REQUESTED
                and job is not None
                and job["status"] in ("queued", "running")
                and binding["state"] == NOT_STARTED
                and run["dispatched_at"] is None
            ):
                self._finalize_decided(
                    conn,
                    job,
                    binding,
                    None,
                    "failed",
                    result=None,
                    error=NOT_DISPATCHED_ERROR,
                    outcome=OUTCOME_FAILED,
                    run_status=None,
                    run_fields=None,
                    deliveries=(),
                    deliveries_for=deliveries_for,
                )
                confirm_cancel_on(conn, run_id, now)
                state = CANCEL_STOPPED
            return cancel_view_on(conn, run_id, state)

    @staticmethod
    def _expired(job: dict[str, Any], binding: dict[str, Any], now: datetime) -> bool:
        if binding["state"] == RUNNING:
            lease = binding["owner_lease_expires_at"]
        else:
            lease = job["lease_expires_at"] if job["status"] == "running" else None
        return lease is not None and lease < now

    @staticmethod
    def _bound_outcome(conn: Connection, binding: dict[str, Any]) -> Any:
        if not (binding["chat_id"] and binding["turn_id"]):
            return None
        return (
            conn.execute(
                sa.text("SELECT * FROM agent_turn_outcomes WHERE chat_id = :c AND turn_id = :t AND job_id = :j"),
                {"c": binding["chat_id"], "t": binding["turn_id"], "j": binding["job_id"]},
            )
            .mappings()
            .first()
        )

    @classmethod
    def _has_settled_outcome(cls, conn: Connection, binding: dict[str, Any]) -> bool:
        row = cls._bound_outcome(conn, binding)
        return row is not None and row["kind"] in SETTLED_TURN_KINDS

    @classmethod
    def _decide(cls, conn: Connection, binding: dict[str, Any]) -> dict[str, Any]:
        if binding["state"] == NOT_STARTED:
            return {"status": "failed", "outcome": OUTCOME_FAILED, "error": NOT_DISPATCHED_ERROR}
        row = cls._bound_outcome(conn, binding)
        if row is not None and row["kind"] == TURN_FINAL:
            result: dict[str, Any] = {"answer": row["answer"], "session_id": binding["chat_id"]}
            if row["unattended_denials"] is not None:
                result["unattended_denials"] = row["unattended_denials"]
            if row["unattended_denied_tool"] is not None:
                result["unattended_denied_tool"] = row["unattended_denied_tool"]
            return {"status": "done", "outcome": OUTCOME_DONE, "result": result}
        if row is not None and row["kind"] == TURN_ERROR:
            kind = row["error_kind"] or "turn_failed"
            message = row["error_message"] or kind
            return {"status": "failed", "outcome": OUTCOME_FAILED, "error": f"{kind}: {message}"}
        restarted = row is None or row["error_kind"] is None or row["error_kind"] in SERVER_RESTART_INTERRUPTIONS
        error = SERVER_RESTART_ERROR if restarted else UNKNOWN_OUTCOME_ERROR
        return {"status": "failed", "outcome": OUTCOME_UNKNOWN, "error": error}

    def reconcile_terminal(
        self, job_id: str, *, deliveries_for: Callable[[str], Iterable[Mapping[str, Any]]] | None = None
    ) -> bool:
        with self._engine.begin() as conn:
            job, binding = _enter(conn, job_id)
            if job is None or binding is None or binding["state"] == TERMINAL:
                return False
            if job["status"] not in ("done", "failed"):
                return False
            now = _now()
            outcome = OUTCOME_DONE if job["status"] == "done" else OUTCOME_FAILED
            conn.execute(
                sa.text(
                    """UPDATE agent_job_bindings
                       SET state = 'terminal', outcome = :outcome, owner_lease_expires_at = NULL,
                           lease_token = NULL, updated_at = :now
                       WHERE job_id = :j"""
                ),
                {"outcome": outcome, "now": now, "j": job_id},
            )
            if binding["run_id"]:
                fields: dict[str, Any] = {"finished_at": now}
                if outcome == OUTCOME_FAILED:
                    fields.update(error_code="job_failed", error_message=job.get("error"))
                _close_bound_run(conn, binding["run_id"], _RUN_STATUS_FOR_JOB_STATUS[job["status"]], fields)
            if deliveries_for is not None:
                _insert_deliveries(conn, job_id, deliveries_for(job["status"]), now)
        return True

    def list_expired(self, limit: int) -> list[dict[str, Any]]:
        return self._select(
            """SELECT b.job_id, b.generation, b.chat_id, b.turn_id, b.state
               FROM agent_job_bindings b JOIN jobs j ON j.id = b.job_id
               WHERE j.status = 'running' AND (
                   (b.state = 'running' AND b.owner_lease_expires_at < :now)
                   OR (b.state = 'dispatching' AND j.lease_expires_at < :now)
                   OR (b.state = 'not_started' AND j.lease_expires_at < :now AND j.attempts >= j.max_attempts)
               )
               ORDER BY b.updated_at, b.job_id
               LIMIT :limit""",
            {"now": _now(), "limit": limit},
        )

    def list_stuck_with_outcome(self, older_than: timedelta, limit: int) -> list[dict[str, Any]]:
        return self._select(
            """SELECT b.job_id, b.generation, b.chat_id, b.turn_id, o.kind
               FROM agent_job_bindings b
               JOIN agent_turn_outcomes o ON o.chat_id = b.chat_id AND o.turn_id = b.turn_id AND o.job_id = b.job_id
               WHERE b.state IN ('dispatching', 'running')
                 AND o.kind IN ('final', 'error')
                 AND o.recorded_at < :cutoff
               ORDER BY o.recorded_at, b.job_id
               LIMIT :limit""",
            {"cutoff": _now() - older_than, "limit": limit},
        )

    def list_terminal_jobs_with_open_bindings(self, limit: int) -> list[dict[str, Any]]:
        return self._select(
            """SELECT b.job_id, b.generation, b.chat_id, b.turn_id, j.status AS job_status
               FROM agent_job_bindings b JOIN jobs j ON j.id = b.job_id
               WHERE b.state <> 'terminal' AND j.status IN ('done', 'failed')
               ORDER BY j.finished_at, b.job_id
               LIMIT :limit""",
            {"limit": limit},
        )

    def _select(self, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(sa.text(sql), params).mappings().all()]

    def lease_due_deliveries(
        self, limit: int, lease_seconds: int, max_attempts: int | None = None
    ) -> list[dict[str, Any]]:
        from src.repositories.copilot_background_runs_pg import scrub_orphans_on

        try:
            with self._engine.begin() as conn:
                scrub_orphans_on(conn)
        except sa.exc.OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) != "55P03":
                raise
            logger.warning("Background orphan cleanup hit lock contention; retrying on the next delivery tick")
        now = _now()
        with self._engine.begin() as conn:
            if max_attempts is not None:
                conn.execute(
                    sa.text(
                        """UPDATE agent_job_deliveries
                           SET status = 'dead', claim_token = NULL, lease_expires_at = NULL,
                               last_error = 'lease expired after max attempts'
                           WHERE status = 'pending' AND attempts >= :max
                             AND lease_expires_at IS NOT NULL AND lease_expires_at < :now"""
                    ),
                    {"max": max_attempts, "now": now},
                )
            rows = (
                conn.execute(
                    sa.text(
                        """WITH due AS MATERIALIZED (
                               SELECT id FROM agent_job_deliveries
                               WHERE status = 'pending' AND next_attempt_at <= :now
                                 AND (lease_expires_at IS NULL OR lease_expires_at < :now)
                                 AND (CAST(:max AS INTEGER) IS NULL OR attempts < :max)
                               ORDER BY next_attempt_at, id
                               LIMIT :limit
                               FOR UPDATE SKIP LOCKED
                           )
                           UPDATE agent_job_deliveries d
                           SET claim_token = md5(random()::text || d.id || clock_timestamp()::text),
                               lease_expires_at = :lease, attempts = d.attempts + 1
                           FROM due
                           WHERE d.id = due.id
                           RETURNING d.*"""
                    ),
                    {
                        "now": now,
                        "limit": limit,
                        "lease": now + timedelta(seconds=lease_seconds),
                        "max": max_attempts,
                    },
                )
                .mappings()
                .all()
            )
        return [_decode_delivery(r) for r in rows]

    def mark_delivered(self, delivery_id: str, claim_token: str) -> bool:
        return self._settle_delivery(
            delivery_id,
            claim_token,
            "status = 'delivered', delivered_at = :now, last_error = NULL",
            {"now": _now()},
        )

    def mark_retry(self, delivery_id: str, claim_token: str, next_attempt_at: datetime, error: str) -> bool:
        return self._settle_delivery(
            delivery_id,
            claim_token,
            "next_attempt_at = :next, last_error = :error",
            {"next": next_attempt_at, "error": error[:2000]},
        )

    def mark_deferred(self, delivery_id: str, claim_token: str, next_attempt_at: datetime) -> bool:
        return self._settle_delivery(
            delivery_id,
            claim_token,
            "next_attempt_at = :next, attempts = GREATEST(attempts - 1, 0), last_error = 'delivery_paused'",
            {"next": next_attempt_at},
        )

    def mark_dead(self, delivery_id: str, claim_token: str, error: str) -> bool:
        return self._settle_delivery(
            delivery_id, claim_token, "status = 'dead', last_error = :error", {"error": error[:2000]}
        )

    def _settle_delivery(self, delivery_id: str, claim_token: str, set_sql: str, params: dict[str, Any]) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    f"""UPDATE agent_job_deliveries
                        SET {set_sql}, claim_token = NULL, lease_expires_at = NULL
                        WHERE id = :id AND claim_token = :token AND status = 'pending'
                        RETURNING id"""
                ),
                {**params, "id": delivery_id, "token": claim_token},
            ).first()
        return row is not None
