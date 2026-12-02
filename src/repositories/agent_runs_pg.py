"""Postgres-backed repository for ``agent_runs`` (0121_agent_runs).

PG-ONLY under the A3 PG-first ratchet (``CLAUDE.md`` -> "Dual-backend
discipline"): there is deliberately no ``src/repositories/agent_runs.py``
DuckDB sibling and no DuckDB ``_REGISTRY`` backend, so resolving
``agent_runs_repo()`` on a DuckDB-backed instance raises
``RequiresPostgresBackend`` and the handler in ``app/main.py`` answers a
typed ``501``.

Wave 1 of ``docs/superpowers/specs/2026-09-09-agent-operations-surface-
design.md``. Vocabularies and derived predicates live in ``src/agent_runs.py``
so the write path, this repo and the read endpoints share one definition.

Two shapes worth knowing before editing:

- **``open_run`` at dispatch, ``close_*`` by the worker.** A run row exists
  from the moment something decided to run the agent, so a queued run is a
  visible run rather than a gap. Only the terminal transition is the
  worker's, and it is guarded (``status`` must still be non-terminal), so
  the several code paths that funnel into it cannot double-close a row.
- **``cost_usd`` is read back as ``float``.** The column is ``NUMERIC(12,6)``
  (money must not be stored binary-float), which SQLAlchemy hands back as
  ``Decimal``; every consumer here is a JSON response body, so the decode
  normalizes once rather than leaving each caller to.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.agent_runs import (
    ACTIVE_STATUSES,
    ATTENTION_STATUSES,
    ATTENTION_TRIGGER_KINDS,
    STUCK_AFTER,
    SUPERSEDED_BY,
    TASK_YIELD,
    TERMINAL_STATUSES,
    WAIT_YIELD,
    WAIT_YIELD_KEY,
    with_wait_marker,
)
from src.product_events.emit import record_agent_run
from src.repositories.jobs_pg import decode_job_row

logger = logging.getLogger(__name__)

_BASE_COLS = (
    "id, agent_id, owner_user_id, trigger_kind, trigger_ref, triggered_by_user_id, "
    "prompt, job_id, session_id, status, summary, outcome_json, attention_reason, attention_tool, "
    "acknowledged_at, acknowledged_by, stuck_dismissed_at, stuck_dismissed_by, error_code, error_message, "
    "tokens_input, tokens_output, tokens_cache_read, tokens_cache_creation, cost_usd, "
    "started_at, finished_at, duration_ms, turn_id, dispatched_at, "
    "cancel_requested_at, cancel_requested_by, cancel_signalled_at, cancel_signal_attempts, cancel_confirmed_at, "
    "completion_verified_at, compactions, end_detail, report_kind, headline, home_session_id, scrubbed_at"
)

_TASK_YIELD_COL = (
    "(SELECT tr.yield_kind FROM agent_task_runs tr WHERE tr.run_id = agent_runs.id AND tr.yielded_at IS NOT NULL "
    "AND (tr.yield_kind = 'ask' OR (tr.yield_kind = 'deliver' AND tr.yield_receipt IS NOT NULL))) AS "
    f"{TASK_YIELD}"
)

_COLS = f"{_BASE_COLS}, {_TASK_YIELD_COL}"

SESSION_PURGE_CANCELLER = "system:session_purge"
ACCOUNT_EMAIL_CHANGE_CANCELLER = "system:account_email_change"
MERGE_CANCELLER = "system:account_merge"
CANCELLED_BY_USER = "cancelled_by_user"
CANCELLED_BY_SESSION_PURGE = "session_purged"

BIND_BOUND = "bound"
BIND_SAME = "same"
BIND_CONFLICT = "conflict"
BIND_CANCELLED = "cancelled"
BIND_FINISHED = "finished"
BIND_MISSING = "missing"
BIND_DISPATCHABLE = frozenset({BIND_BOUND, BIND_SAME})

_TERMINAL_SQL = ", ".join(f"'{s}'" for s in sorted(TERMINAL_STATUSES))
_ACTIVE_SQL = ", ".join(f"'{s}'" for s in sorted(ACTIVE_STATUSES))

RUN_CANCELLED = "run_cancelled"
RUN_RECORD_MISSING = "run_record_missing"
RUN_DISPATCH_REFUSED = "run_dispatch_refused"

CANCEL_MISSING = "missing"
CANCEL_FINISHED = "finished"
CANCEL_ALREADY_CANCELLED = "already_cancelled"
CANCEL_REQUESTED = "requested"
CANCEL_STOPPED = "stopped"

LEGACY_STALE_LEASE = "stale_lease"
LEGACY_REQUEUED = "requeued"
LEGACY_FINALIZED = "finalized"
LEGACY_FINALIZED_CANCELLED = "finalized_cancelled"

LEGACY_AGENT_JOB_KIND = "agent_response"
CHAT_TRIGGER_KIND = "chat"

CANCEL_RETRY_BASE_S = 30
DEFAULT_CANCEL_LOCK_TIMEOUT_MS = 5000
CANCEL_RETRY_MAX_S = 600
_CANCEL_LOCK_ATTEMPTS = 3
_CANCELLED_RUN_FIELDS = (
    "summary",
    "session_id",
    "tokens_input",
    "tokens_output",
    "tokens_cache_read",
    "tokens_cache_creation",
    "cost_usd",
)


class RunDispatchRefused(RuntimeError):
    def __init__(self, outcome: str, run_id: str | None = None) -> None:
        super().__init__(f"agent run {run_id or '(none)'} was not dispatched: {outcome}")
        self.outcome = outcome
        self.run_id = run_id

    @property
    def code(self) -> str:
        if self.outcome == BIND_CANCELLED:
            return RUN_CANCELLED
        if self.outcome == BIND_MISSING:
            return RUN_RECORD_MISSING
        return RUN_DISPATCH_REFUSED


#: ``ATTENTION_STATUSES`` rendered once as a SQL ``IN`` literal — built here
#: rather than hand-copied into each query, so a status added to the shared
#: vocabulary (``src/agent_runs.py``) is picked up by both queries below
#: without touching this file again.
_ATTENTION_STATUSES_SQL = ", ".join(f"'{s}'" for s in sorted(ATTENTION_STATUSES))

_SCRUBBED_CONTENT_SQL = (
    "prompt = '', summary = NULL, outcome_json = NULL, attention_reason = NULL, attention_tool = NULL, "
    "error_message = NULL, "
    "end_detail = NULL, headline = NULL, scrubbed_at = COALESCE(scrubbed_at, :now)"
)

END_WRITTEN = "written"
END_UNBOUND = "unbound"
END_AMBIGUOUS = "ambiguous"
END_MISMATCH = "mismatch"
END_STALE = "stale"
END_ALREADY_FINAL = "already_final"
END_PURGED = "purged"

#: Bound on one PAGE of runs a caller may ask for.
MAX_LIMIT = 200

#: Owner-level attention (the rail badge, `/agent-runs/attention`) counts only
#: runs the activity page can show a row for — see `ATTENTION_TRIGGER_KINDS`.
#: Rendered once as SQL from the one definition, so the count and the list
#: can never filter differently. A schedule run whose schedule has since been
#: DELETED has no row either, so it stops asking the moment the schedule goes:
#: there is nothing left to pause, edit or open, and Dismiss alone is not a
#: reason to interrupt anyone.
_ATTENTION_KINDS_SQL = ", ".join(f"'{k}'" for k in sorted(ATTENTION_TRIGGER_KINDS))
#: A schedule-triggered run asks for attention only while its schedule is
#: still something the owner can see: the schedule row exists AND its agent
#: is live. The Schedules page lists exactly that set (`list_for_owner` joins
#: agents with `deleted_at IS NULL`), so the badge and the table count the
#: same things — a run whose agent was soft-deleted but whose schedule row
#: outlived the cascade would otherwise be a "1" nobody can find.
#:
#: A schedule run a PERSON started (Run now, `triggered_by_user_id` set) is
#: left out: whoever clicked it is watching the result, so its failure is not
#: news to anyone (decision D5 of the scheduled-agents UX plan). Scoped to
#: `schedule` runs on purpose — the sweep opens its runs with NO
#: `triggered_by_user_id`, which is what this rule rests on, while
#: artifact-watch webhook runs DO set it with nobody watching, and a blanket
#: "person-triggered" exclusion would mute them the day `webhook` joins
#: `ATTENTION_TRIGGER_KINDS`.
_ATTENTION_SQL = (
    f"trigger_kind IN ({_ATTENTION_KINDS_SQL}) "
    "AND (trigger_kind <> 'schedule' OR (triggered_by_user_id IS NULL AND EXISTS "
    "(SELECT 1 FROM agent_schedules s JOIN agents a ON a.id = s.agent_id "
    "WHERE s.id = agent_runs.trigger_ref AND a.deleted_at IS NULL)))"
)

_STUCK_SCOPE_SQL = (
    f"status IN ({_ACTIVE_SQL}) AND stuck_dismissed_at IS NULL AND trigger_kind = 'schedule' "
    "AND EXISTS (SELECT 1 FROM agent_schedules s JOIN agents a ON a.id = s.agent_id "
    "WHERE s.id = agent_runs.trigger_ref AND a.deleted_at IS NULL) "
    "AND NOT EXISTS (SELECT 1 FROM agent_runs n WHERE n.trigger_kind = 'schedule' "
    "AND n.trigger_ref = agent_runs.trigger_ref AND (n.started_at, n.id) > (agent_runs.started_at, agent_runs.id))"
)
_STUCK_SQL = f"{_STUCK_SCOPE_SQL} AND started_at < :stuck_before"


def _stuck_before(now: datetime | None = None) -> datetime:
    return (now or datetime.now(UTC)) - STUCK_AFTER


#: Bound on what this repo will actually fetch. Deliberately one more than
#: `MAX_LIMIT`: the endpoint proves `has_more` by asking for one row beyond
#: the page it will return, and clamping both to the same number made that
#: sentinel unrequestable at `limit=MAX_LIMIT` — so a caller on the largest
#: page always saw `has_more: false` and could never reach run 201.
MAX_FETCH = MAX_LIMIT + 1


def _supersede_attention(conn: Any, trigger_kind: str, trigger_ref: str | None, started_at: Any, now: datetime) -> int:
    """A schedule's run succeeded: its EARLIER unseen attention runs stop asking.

    Decision D1 of the scheduled-agents UX plan. The problem answered itself,
    so the owner no longer needs to be told — but what happened is not
    rewritten: the runs stay ``failed``/``needs_attention`` in the history,
    stamped ``acknowledged_by = SUPERSEDED_BY`` so a reader can say "cleared by
    a later run". Written to the column a person's dismissal uses, which is
    what keeps every attention reader in agreement without a second rule.

    Scoped to the owner-level attention kinds: a chat or API run never asked,
    and its ``trigger_ref`` lives in another id namespace. "Earlier" is by
    ``started_at``, strictly: a failure that STARTED after this success is news
    the success does not answer. A person's own dismissal is never
    overwritten (``acknowledged_at IS NULL``). Takes the caller's connection
    so it commits with the close or not at all.
    """
    if trigger_kind not in ATTENTION_TRIGGER_KINDS or not trigger_ref:
        return 0
    res = conn.execute(
        sa.text(
            "UPDATE agent_runs SET acknowledged_at = :now, acknowledged_by = :by "
            "WHERE trigger_kind = :kind AND trigger_ref = :ref AND started_at < :started "
            f"AND status IN ({_ATTENTION_STATUSES_SQL}) AND acknowledged_at IS NULL "
            # A Run now someone watched never asked (D5), so it was never
            # "cleared" either — stamping it would label it as if it had.
            "AND triggered_by_user_id IS NULL"
        ),
        {"now": now, "by": SUPERSEDED_BY, "kind": trigger_kind, "ref": trigger_ref, "started": started_at},
    )
    return int(res.rowcount or 0)


def open_run_on(
    conn: Any,
    id: str,
    agent_id: str,
    owner_user_id: str,
    trigger_kind: str,
    prompt: str,
    *,
    status: str = "queued",
    trigger_ref: str | None = None,
    triggered_by_user_id: str | None = None,
    job_id: str | None = None,
    session_id: str | None = None,
    started_at: datetime | None = None,
    turn_id: str | None = None,
    home_session_id: str | None = None,
) -> None:
    conn.execute(
        sa.text(
            """
            INSERT INTO agent_runs
              (id, agent_id, owner_user_id, trigger_kind, trigger_ref,
               triggered_by_user_id, prompt, job_id, session_id, status, started_at, turn_id, home_session_id)
            VALUES
              (:id, :agent_id, :owner_user_id, :trigger_kind, :trigger_ref,
               :triggered_by_user_id, :prompt, :job_id, :session_id, :status, :started_at, :turn_id,
               :home_session_id)
            """
        ),
        {
            "id": id,
            "agent_id": agent_id,
            "owner_user_id": owner_user_id,
            "trigger_kind": trigger_kind,
            "trigger_ref": trigger_ref,
            "triggered_by_user_id": triggered_by_user_id,
            "prompt": prompt,
            "job_id": job_id,
            "session_id": session_id,
            "status": status,
            "started_at": started_at or datetime.now(UTC),
            "turn_id": turn_id,
            "home_session_id": home_session_id,
        },
    )


def close_run_on(
    conn: Any,
    id: str,
    status: str,
    *,
    summary: str | None = None,
    session_id: str | None = None,
    outcome: Any = None,
    attention_reason: str | None = None,
    attention_tool: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    tokens_input: int | None = None,
    tokens_output: int | None = None,
    tokens_cache_read: int | None = None,
    tokens_cache_creation: int | None = None,
    cost_usd: float | None = None,
    finished_at: datetime | None = None,
    completion_verified: bool = False,
    report_kind: str | None = None,
    headline: str | None = None,
) -> bool:
    return (
        close_run_row_on(
            conn,
            id,
            status,
            summary=summary,
            session_id=session_id,
            outcome=outcome,
            attention_reason=attention_reason,
            attention_tool=attention_tool,
            error_code=error_code,
            error_message=error_message,
            tokens_input=tokens_input,
            tokens_output=tokens_output,
            tokens_cache_read=tokens_cache_read,
            tokens_cache_creation=tokens_cache_creation,
            cost_usd=cost_usd,
            finished_at=finished_at,
            completion_verified=completion_verified,
            report_kind=report_kind,
            headline=headline,
        )
        is not None
    )


NOT_WAITING_SQL = f"COALESCE(CAST(outcome_json AS JSONB) ->> '{WAIT_YIELD_KEY}', '') <> '{WAIT_YIELD}'"

_FENCE_ERROR_CODES = frozenset({"engine_error", "turn_failed", "no_answer", "task_yielded"})
_FENCE_JOB_ERROR_PREFIXES = ("engine_error:", "turn_failed:", "task_yielded:")


def _is_fence_failure(error_code: str | None, error_message: str | None) -> bool:
    if error_code in _FENCE_ERROR_CODES:
        return True
    return error_code == "job_failed" and str(error_message or "").startswith(_FENCE_JOB_ERROR_PREFIXES)


def _yield_kind_on(conn: Any, run_id: str) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT yield_kind FROM agent_task_runs WHERE run_id = :r AND yielded_at IS NOT NULL "
            "AND (yield_kind = 'ask' OR (yield_kind IN ('deliver', 'wait') AND yield_receipt IS NOT NULL))"
        ),
        {"r": run_id},
    ).scalar()


def close_run_row_on(
    conn: Any,
    id: str,
    status: str,
    *,
    summary: str | None = None,
    session_id: str | None = None,
    outcome: Any = None,
    attention_reason: str | None = None,
    attention_tool: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    tokens_input: int | None = None,
    tokens_output: int | None = None,
    tokens_cache_read: int | None = None,
    tokens_cache_creation: int | None = None,
    cost_usd: float | None = None,
    finished_at: datetime | None = None,
    completion_verified: bool = False,
    report_kind: str | None = None,
    headline: str | None = None,
) -> Any:
    done = datetime.now(UTC) if finished_at is None else finished_at
    terminal = _TERMINAL_SQL
    fenced = status == "failed" and _is_fence_failure(error_code, error_message)
    yield_kind = _yield_kind_on(conn, id) if fenced or status == "succeeded" else None
    yielded_on_ask = yield_kind == "ask"
    waiting = yield_kind == WAIT_YIELD
    if fenced and yield_kind is not None:
        status = "succeeded"
        error_code = None
        error_message = None
        attention_reason = None
        report_kind = "none" if waiting else ("question" if yielded_on_ask else "findings")
    if waiting:
        outcome = with_wait_marker(outcome)
    res = conn.execute(
        sa.text(
            f"""
            UPDATE agent_runs SET
              status = CASE WHEN cancel_requested_at IS NOT NULL THEN 'cancelled' ELSE :status END,
              summary = COALESCE(:summary, summary),
              session_id = COALESCE(:session_id, session_id),
              outcome_json = CASE
                WHEN CAST(:outcome AS JSONB) IS NULL THEN outcome_json
                WHEN outcome_json IS NOT NULL
                     AND jsonb_typeof(CAST(outcome_json AS JSONB)) = 'object'
                     AND ((CAST(outcome_json AS JSONB) -> 'external_outcome') IS NOT NULL
                          OR (CAST(outcome_json AS JSONB) -> '_agnes_step_refusal') IS NOT NULL
                          OR (CAST(outcome_json AS JSONB) -> '_agnes_data_reads') IS NOT NULL)
                THEN CAST(
                  (CASE
                     WHEN jsonb_typeof(CAST(:outcome AS JSONB)) = 'object' THEN (CASE WHEN trigger_ref LIKE 'workflow:%' THEN CAST(:outcome AS JSONB) - '_agnes_step_refusal' - '_agnes_data_reads' ELSE CAST(:outcome AS JSONB) END)
                     ELSE jsonb_build_object('value', CAST(:outcome AS JSONB))
                   END)
                  || (CASE WHEN (CAST(outcome_json AS JSONB) -> 'external_outcome') IS NOT NULL
                           THEN jsonb_build_object('external_outcome', CAST(outcome_json AS JSONB) -> 'external_outcome')
                           ELSE '{{}}'::jsonb END)
                  || (CASE WHEN (CAST(outcome_json AS JSONB) -> '_agnes_step_refusal') IS NOT NULL
                           THEN jsonb_build_object('_agnes_step_refusal', CAST(outcome_json AS JSONB) -> '_agnes_step_refusal')
                           ELSE '{{}}'::jsonb END)
                  || (CASE WHEN (CAST(outcome_json AS JSONB) -> '_agnes_data_reads') IS NOT NULL
                           THEN jsonb_build_object('_agnes_data_reads', CAST(outcome_json AS JSONB) -> '_agnes_data_reads')
                           ELSE '{{}}'::jsonb END)
                  AS JSON)
                WHEN jsonb_typeof(CAST(:outcome AS JSONB)) = 'object'
                THEN CAST((CASE WHEN trigger_ref LIKE 'workflow:%' THEN CAST(:outcome AS JSONB) - '_agnes_step_refusal' - '_agnes_data_reads' ELSE CAST(:outcome AS JSONB) END) AS JSON)
                ELSE CAST(:outcome AS JSON)
              END,
              attention_reason = COALESCE(:attention_reason, attention_reason),
              attention_tool = COALESCE(:attention_tool, attention_tool),
              error_code = CASE
                WHEN cancel_requested_at IS NULL THEN :error_code
                WHEN cancel_requested_by = '{SESSION_PURGE_CANCELLER}' THEN '{CANCELLED_BY_SESSION_PURGE}'
                ELSE '{CANCELLED_BY_USER}'
              END,
              error_message = :error_message,
              tokens_input = COALESCE(:tokens_input, tokens_input),
              tokens_output = COALESCE(:tokens_output, tokens_output),
              tokens_cache_read = COALESCE(:tokens_cache_read, tokens_cache_read),
              tokens_cache_creation = COALESCE(:tokens_cache_creation, tokens_cache_creation),
              cost_usd = COALESCE(:cost_usd, cost_usd),
              report_kind = COALESCE(:report_kind, report_kind),
              headline = COALESCE(:headline, headline),
              finished_at = :finished_at,
              duration_ms = CAST(
                  EXTRACT(EPOCH FROM (:finished_at - started_at)) * 1000 AS BIGINT),
              completion_verified_at = CASE
                WHEN CAST(:verified AS BOOLEAN) THEN :finished_at ELSE completion_verified_at
              END,
              cancel_confirmed_at = CASE
                WHEN CAST(:verified AS BOOLEAN) AND cancel_requested_at IS NOT NULL
                THEN COALESCE(cancel_confirmed_at, :finished_at)
                ELSE cancel_confirmed_at
              END
            WHERE id = :id AND status NOT IN ({terminal})
            RETURNING id, agent_id, trigger_kind, trigger_ref, triggered_by_user_id, owner_user_id,
                      session_id, started_at, finished_at, status, error_code, duration_ms,
                      tokens_input, tokens_output, cost_usd
            """
        ),
        {
            "id": id,
            "status": status,
            "summary": summary,
            "session_id": session_id,
            "outcome": json.dumps(outcome) if outcome is not None else None,
            "attention_reason": attention_reason,
            "attention_tool": attention_tool,
            "error_code": error_code,
            "error_message": error_message,
            "tokens_input": tokens_input,
            "tokens_output": tokens_output,
            "tokens_cache_read": tokens_cache_read,
            "tokens_cache_creation": tokens_cache_creation,
            "cost_usd": cost_usd,
            "finished_at": done,
            "verified": bool(completion_verified),
            "report_kind": report_kind,
            "headline": headline,
        },
    )
    closed = res.first()
    if closed is not None:
        record_agent_run(closed._mapping, conn=conn)
        if closed.status == "succeeded" and not yielded_on_ask and not waiting:
            _supersede_attention(conn, closed.trigger_kind, closed.trigger_ref, closed.started_at, done)
    return closed


def close_run_with_fallback_on(conn: Any, run_id: str, status: str, fields: Mapping[str, Any]) -> Any:
    savepoint = conn.begin_nested()
    try:
        closed = close_run_row_on(conn, run_id, status, **fields)
        savepoint.commit()
        return closed
    except sa.exc.DBAPIError:
        savepoint.rollback()
        if fields.get("outcome") is None:
            raise
        return close_run_row_on(conn, run_id, status, **{**fields, "outcome": None})


def lock_run_on(conn: Any, run_id: str) -> dict[str, Any] | None:
    row = (
        conn.execute(sa.text(f"SELECT {_COLS} FROM agent_runs WHERE id = :id FOR UPDATE"), {"id": run_id})
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def lock_run_for_job_on(conn: Any, job_id: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.text(
                f"SELECT {_COLS} FROM agent_runs WHERE job_id = :j ORDER BY started_at DESC, id DESC LIMIT 1 FOR UPDATE"
            ),
            {"j": job_id},
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def lock_job_on(conn: Any, job_id: str) -> dict[str, Any] | None:
    row = conn.execute(sa.text("SELECT * FROM jobs WHERE id = :id FOR UPDATE"), {"id": job_id}).mappings().first()
    return decode_job_row(dict(row)) if row is not None else None


def set_cancel_flag_on(conn: Any, run_id: str, by: str, now: datetime) -> None:
    conn.execute(
        sa.text(
            "UPDATE agent_runs SET cancel_requested_by = CASE WHEN cancel_requested_at IS NULL THEN :by "
            "ELSE cancel_requested_by END, cancel_requested_at = COALESCE(cancel_requested_at, :now) "
            "WHERE id = :id"
        ),
        {"now": now, "by": by, "id": run_id},
    )


def confirm_cancel_on(conn: Any, run_id: str, now: datetime) -> bool:
    res = conn.execute(
        sa.text(
            "UPDATE agent_runs SET cancel_confirmed_at = :now "
            "WHERE id = :id AND cancel_requested_at IS NOT NULL AND cancel_confirmed_at IS NULL"
        ),
        {"now": now, "id": run_id},
    )
    return bool(res.rowcount)


def partial_answer_on(conn: Any, session_id: str | None, turn_id: str | None, *, first: Any = None) -> Any:
    from app.chat.agent_outcome import first_answer

    if first_answer(first) is not None:
        return first
    if not (session_id and turn_id):
        return None
    outcome = conn.execute(
        sa.text("SELECT answer FROM agent_turn_outcomes WHERE chat_id = :c AND turn_id = :t"),
        {"c": session_id, "t": turn_id},
    ).scalar()
    if first_answer(outcome) is not None:
        return outcome
    content = conn.execute(
        sa.text(
            "SELECT content FROM chat_messages WHERE session_id = :c AND turn_id = :t AND role = 'assistant' "
            "ORDER BY created_at DESC, id DESC LIMIT 1"
        ),
        {"c": session_id, "t": turn_id},
    ).scalar()
    return first_answer(content)


def cancelled_terms_for_run_on(
    conn: Any,
    run: Mapping[str, Any],
    *,
    answer: Any = None,
    usage: dict | None = None,
    previous_error: str | None = None,
    previous_result: Any = None,
    session_id: str | None = None,
) -> tuple[str, dict, str]:
    from app.chat.agent_outcome import cancel_code_for, cancelled_terms

    code = cancel_code_for(run.get("cancel_requested_by"))
    sid = run.get("session_id") or session_id
    partial = partial_answer_on(conn, sid, run.get("turn_id"), first=answer)
    error, result = cancelled_terms(
        session_id=sid,
        usage=usage,
        answer=partial,
        previous_error=previous_error,
        previous_result=previous_result,
        code=code,
    )
    return error, result, code


def cancelled_run_fields(code: str, fields: Mapping[str, Any] | None = None) -> dict[str, Any]:
    from app.chat.agent_outcome import cancel_message

    kept = {k: v for k, v in (fields or {}).items() if k in _CANCELLED_RUN_FIELDS}
    kept["error_message"] = cancel_message(code)
    return kept


def fail_job_cancelled_on(conn: Any, job: Mapping[str, Any], error: str, result: dict, now: datetime) -> None:
    payload = dict(job.get("payload_json") or {})
    payload["result"] = result
    conn.execute(
        sa.text(
            """UPDATE jobs
               SET status = 'failed', finished_at = :now, lease_expires_at = NULL, lease_token = NULL,
                   error = :error, payload_json = :payload_json
               WHERE id = :id"""
        ),
        {"now": now, "error": error, "payload_json": json.dumps(payload, default=str), "id": job["id"]},
    )


def insert_job_deliveries_on(conn: Any, job_id: str, deliveries: Iterable[Mapping[str, Any]], now: datetime) -> None:
    from src.repositories.agent_job_protocol_pg import _insert_deliveries

    _insert_deliveries(conn, job_id, deliveries, now)


def cancel_preamble_on(conn: Any, run: Mapping[str, Any], user_id: str, now: datetime) -> str | None:
    if run["cancel_requested_at"] is not None:
        return CANCEL_ALREADY_CANCELLED if run["cancel_confirmed_at"] is not None else CANCEL_REQUESTED
    if run["status"] in TERMINAL_STATUSES:
        if run["completion_verified_at"] is not None:
            return CANCEL_FINISHED
        set_cancel_flag_on(conn, run["id"], user_id, now)
        return CANCEL_REQUESTED
    if run["status"] == "needs_input":
        from app.chat.agent_outcome import cancel_code_for

        set_cancel_flag_on(conn, run["id"], user_id, now)
        close_run_row_on(
            conn, run["id"], "cancelled", **cancelled_run_fields(cancel_code_for(user_id)), finished_at=now
        )
        if run["dispatched_at"] is None:
            confirm_cancel_on(conn, run["id"], now)
            return CANCEL_STOPPED
        return CANCEL_REQUESTED
    return None


def cancel_view_on(conn: Any, run_id: str, state: str) -> dict[str, Any]:
    row = conn.execute(sa.text(f"SELECT {_COLS} FROM agent_runs WHERE id = :id"), {"id": run_id}).mappings().first()
    if row is None:
        return {"state": CANCEL_MISSING, "run_id": run_id}
    return {
        "state": state,
        "run_id": run_id,
        "status": row["status"],
        "session_id": row["session_id"],
        "turn_id": row["turn_id"],
        "job_id": row["job_id"],
        "dispatched": row["dispatched_at"] is not None,
        "completion_verified": row["completion_verified_at"] is not None,
        "confirmed": row["cancel_confirmed_at"] is not None,
    }


def close_reaped_runs(
    conn: Any,
    rows: list[dict[str, Any]],
    *,
    run_terms_for: Callable[[dict[str, Any]], tuple[str, dict[str, Any]] | None] | None = None,
    deliveries_for: Callable[[dict[str, Any], str], Iterable[Mapping[str, Any]]] | None = None,
) -> None:
    now = datetime.now(UTC)
    for row in rows:
        if row.get("kind") != LEGACY_AGENT_JOB_KIND:
            continue
        savepoint = conn.begin_nested()
        try:
            _close_reaped_run(conn, row, now, run_terms_for, deliveries_for)
            savepoint.commit()
        except Exception:
            logger.exception("reaped agent job %s: closing its run in the reap transaction failed", row.get("id"))
            savepoint.rollback()
            for key in ("cancel_won", "run_status"):
                row.pop(key, None)
            row["run_close_failed"] = True


def _close_reaped_run(
    conn: Any,
    row: dict[str, Any],
    now: datetime,
    run_terms_for: Callable[[dict[str, Any]], tuple[str, dict[str, Any]] | None] | None,
    deliveries_for: Callable[[dict[str, Any], str], Iterable[Mapping[str, Any]]] | None,
) -> None:
    run = lock_run_for_job_on(conn, row["id"])
    if run is None or run["status"] in TERMINAL_STATUSES:
        return
    if run["cancel_requested_at"] is not None:
        payload = dict(row.get("payload_json") or {})
        error, result, code = cancelled_terms_for_run_on(
            conn, run, previous_error=row.get("error"), previous_result=payload.get("result")
        )
        fail_job_cancelled_on(conn, row, error, result, now)
        closed = close_run_with_fallback_on(
            conn, run["id"], "cancelled", {**cancelled_run_fields(code), "finished_at": now}
        )
        if deliveries_for is not None:
            insert_job_deliveries_on(conn, row["id"], deliveries_for(row, "failed"), now)
        payload["result"] = result
        row["payload_json"] = payload
        row["error"] = error
        row["cancel_won"] = True
        row["run_status"] = closed.status if closed is not None else None
        return
    terms = run_terms_for(row) if run_terms_for is not None else None
    if terms is None:
        terms = ("failed", {"error_code": "job_failed", "error_message": row.get("error")})
    run_status, fields = terms
    closed = close_run_with_fallback_on(conn, run["id"], run_status, {**fields, "finished_at": now})
    row["run_status"] = closed.status if closed is not None else None


def cancel_lock_timeout_ms() -> int:
    from app.instance_config import get_value

    raw = get_value("agents", "agent_run_cancel_lock_timeout_ms", default=DEFAULT_CANCEL_LOCK_TIMEOUT_MS)
    if raw is None or isinstance(raw, bool):
        return DEFAULT_CANCEL_LOCK_TIMEOUT_MS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_CANCEL_LOCK_TIMEOUT_MS
    return value if value > 0 else DEFAULT_CANCEL_LOCK_TIMEOUT_MS


def set_cancel_lock_timeout(conn: Any) -> None:
    conn.execute(sa.text(f"SET LOCAL lock_timeout = {cancel_lock_timeout_ms()}"))


class CancelClaim:
    def __init__(self, conn: Any, trans: Any) -> None:
        self._conn = conn
        self._trans = trans

    def release(self) -> None:
        try:
            self._trans.rollback()
        finally:
            self._conn.close()


def bind_dispatch_on(conn: Any, run_id: str, session_id: str, turn_id: str, *, job_id: str | None = None) -> str:
    from src.repositories.agent_pauses_pg import PAUSE_CANCELLER, is_paused_on, lock_agent_shared_on

    agent_id = conn.execute(sa.text("SELECT agent_id FROM agent_runs WHERE id = :id"), {"id": run_id}).scalar()
    if agent_id is not None:
        lock_agent_shared_on(conn, agent_id)
    row = conn.execute(
        sa.text("SELECT status, session_id, turn_id, cancel_requested_at FROM agent_runs WHERE id = :id FOR UPDATE"),
        {"id": run_id},
    ).first()
    if row is None:
        return BIND_MISSING
    if row.cancel_requested_at is not None:
        return BIND_CANCELLED
    if row.status not in TERMINAL_STATUSES and agent_id is not None and is_paused_on(conn, agent_id):
        set_cancel_flag_on(conn, run_id, PAUSE_CANCELLER, datetime.now(UTC))
        return BIND_CANCELLED
    if row.status in TERMINAL_STATUSES:
        return BIND_FINISHED
    if row.session_id is None and row.turn_id is None:
        conn.execute(
            sa.text(
                "UPDATE agent_runs SET session_id = :s, turn_id = :t, dispatched_at = :now, "
                "job_id = COALESCE(job_id, :j) WHERE id = :id"
            ),
            {"s": session_id, "t": turn_id, "now": datetime.now(UTC), "j": job_id, "id": run_id},
        )
        return BIND_BOUND
    if row.session_id == session_id and row.turn_id == turn_id:
        return BIND_SAME
    return BIND_CONFLICT


def _decode(row: Any | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    cost = d.get("cost_usd")
    if isinstance(cost, Decimal):
        d["cost_usd"] = float(cost)
    # `outcome_json` is a JSON column, so the driver has ALREADY decoded it: a
    # dict, a list, a number — or, for a JSON string scalar, a plain `str`. A
    # schema-validated answer can be any of those, and parsing a `str` a second
    # time would corrupt one (`"true"` -> True, `"hello"` -> None), so the
    # decoded value is returned as is.
    return d


def _data_reads(outcome: Any) -> list[dict[str, Any]]:
    if isinstance(outcome, str):
        try:
            outcome = json.loads(outcome)
        except ValueError:
            return []
    reads = outcome.get("_agnes_data_reads") if isinstance(outcome, dict) else None
    return [read for read in reads if isinstance(read, dict)] if isinstance(reads, list) else []


class AgentRunsPgRepository:
    """Postgres store for agent runs. No DuckDB twin by design (see module docstring)."""

    def __init__(self, engine: Engine):
        self._engine = engine

    # ── write ───────────────────────────────────────────────────────────
    def open_run(
        self,
        id: str,
        agent_id: str,
        owner_user_id: str,
        trigger_kind: str,
        prompt: str,
        *,
        status: str = "queued",
        trigger_ref: str | None = None,
        triggered_by_user_id: str | None = None,
        job_id: str | None = None,
        session_id: str | None = None,
        started_at: datetime | None = None,
        turn_id: str | None = None,
        home_session_id: str | None = None,
    ) -> None:
        """Record that something decided to run this agent."""
        with self._engine.begin() as conn:
            open_run_on(
                conn,
                id,
                agent_id,
                owner_user_id,
                trigger_kind,
                prompt,
                status=status,
                trigger_ref=trigger_ref,
                triggered_by_user_id=triggered_by_user_id,
                job_id=job_id,
                session_id=session_id,
                started_at=started_at,
                turn_id=turn_id,
                home_session_id=home_session_id,
            )

    def open_run_id_for_session(self, session_id: str) -> str | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT id FROM agent_runs WHERE session_id = :sid AND status = 'running' "
                    "ORDER BY started_at DESC, id DESC LIMIT 1"
                ),
                {"sid": session_id},
            ).first()
        return str(row[0]) if row else None

    def live_run_id_for_session(self, session_id: str) -> str | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    f"SELECT id FROM agent_runs WHERE session_id = :sid AND status NOT IN ({_TERMINAL_SQL}) "
                    "ORDER BY started_at DESC, id DESC LIMIT 1"
                ),
                {"sid": session_id},
            ).first()
        return str(row[0]) if row else None

    def attach_job(self, id: str, job_id: str) -> bool:
        """Bind a run to the job that will execute it; False if none bound.

        Separate from ``open_run`` because the sync ``POST /responses`` path
        only learns its job id if the wait times out and degrades to a
        background job — the run was already open by then.

        The return value matters: ``job_id`` is the ONLY link the worker has
        back to the run (it marks running, closes and reconciles by job id),
        so a binding that silently did not happen leaves a run nothing can
        ever reach. The caller is expected to act on False.
        """
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text("UPDATE agent_runs SET job_id = :job_id WHERE id = :id"),
                {"job_id": job_id, "id": id},
            )
        return bool(res.rowcount)

    def bind_dispatch(self, id: str, session_id: str, turn_id: str, *, job_id: str | None = None) -> str:
        with self._engine.begin() as conn:
            return bind_dispatch_on(conn, id, session_id, turn_id, job_id=job_id)

    def mark_running(self, id: str) -> bool:
        """Move a queued run to ``running``. False if it had already moved on."""
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text("UPDATE agent_runs SET status = 'running' WHERE id = :id AND status = 'queued'"),
                {"id": id},
            )
        return bool(res.rowcount)

    def mark_running_by_job_id(self, job_id: str) -> bool:
        """Move the run bound to ``job_id`` from queued to running.

        Addressed by job id because that is what a worker holds when it wins
        a claim; without this the advertised ``running`` state could never
        occur for a scheduled or background run, which would sit at
        ``queued`` for its whole execution and then jump straight to a
        terminal status.
        """
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text("UPDATE agent_runs SET status = 'running' WHERE job_id = :j AND status = 'queued'"),
                {"j": job_id},
            )
        return bool(res.rowcount)

    def close_run(
        self,
        id: str,
        status: str,
        *,
        summary: str | None = None,
        session_id: str | None = None,
        outcome: Any = None,
        attention_reason: str | None = None,
        attention_tool: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        tokens_input: int | None = None,
        tokens_output: int | None = None,
        tokens_cache_read: int | None = None,
        tokens_cache_creation: int | None = None,
        cost_usd: float | None = None,
        finished_at: datetime | None = None,
        completion_verified: bool = False,
        report_kind: str | None = None,
        headline: str | None = None,
    ) -> bool:
        """Record how the run ended.

        Guarded on the row still being non-terminal, so the several worker
        paths that reach a terminal ``agent_response`` outcome cannot
        double-close one row (and a late shutdown notify cannot overwrite a
        result already committed). Returns whether this call was the one that
        closed it.

        An ``external_outcome`` reported while the run was still active
        (:meth:`merge_outcome`) survives the close: the run's own ``outcome``
        is written with that key carried over (a non-object outcome is kept
        under ``"value"``, as ``merge_outcome`` does), so run history and the
        session-feedback row never disagree about what became of the work.

        ``duration_ms`` is computed in SQL from the row's own ``started_at``
        rather than passed in: the caller does not reliably know when the run
        was opened, and deriving it here keeps the two columns consistent.
        """
        with self._engine.begin() as conn:
            return close_run_on(
                conn,
                id,
                status,
                summary=summary,
                session_id=session_id,
                outcome=outcome,
                attention_reason=attention_reason,
                attention_tool=attention_tool,
                error_code=error_code,
                error_message=error_message,
                tokens_input=tokens_input,
                tokens_output=tokens_output,
                tokens_cache_read=tokens_cache_read,
                tokens_cache_creation=tokens_cache_creation,
                cost_usd=cost_usd,
                finished_at=finished_at,
                completion_verified=completion_verified,
                report_kind=report_kind,
                headline=headline,
            )

    def close_by_job_id(self, job_id: str, status: str, **kwargs: Any) -> bool:
        """``close_run`` addressed by job id — what the worker actually holds.

        Resolves to the run id first (rather than widening ``close_run``'s
        WHERE clause) so the terminal guard, the COALESCE semantics and the
        duration arithmetic all stay in exactly one statement.
        """
        row = self.get_by_job_id(job_id)
        if row is None:
            return False
        return self.close_run(row["id"], status, **kwargs)

    def merge_outcome(self, id: str, patch: dict[str, Any]) -> bool:
        """Add ``patch``'s top-level keys to the run's ``outcome_json``.

        The external-outcome endpoint's write (``{"external_outcome": ...}``,
        autonomous-coding-agents design §G): it lands days after the run
        closed and must not erase what the run itself recorded, so this is
        a JSONB ``||`` merge in one statement rather than a read-modify-write
        (two concurrent reports would otherwise lose one). A later patch of
        the same key replaces it — the latest outcome is the current one.

        Deliberately NOT guarded on status: unlike ``close_run`` this is not a
        lifecycle transition, and reporting what became of the work is only
        meaningful once the run is over. A prior outcome that is not a JSON
        object (a structured-output array) is kept under ``"value"`` rather
        than dropped. Returns whether a row was updated.
        """
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text(
                    """
                    UPDATE agent_runs SET outcome_json = CAST(
                      (CASE
                         WHEN outcome_json IS NULL THEN '{}'::jsonb
                         WHEN jsonb_typeof(CAST(outcome_json AS JSONB)) = 'object' THEN CAST(outcome_json AS JSONB)
                         ELSE jsonb_build_object('value', CAST(outcome_json AS JSONB))
                       END) || CAST(:patch AS JSONB)
                      AS JSON)
                    WHERE id = :id
                    """
                ),
                {"id": id, "patch": json.dumps(patch)},
            )
        return bool(res.rowcount)

    def latch_step_refusal(self, session_id: str, refusal: dict[str, Any]) -> bool:
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text(
                    """
                    UPDATE agent_runs SET outcome_json = CAST(
                      (CASE
                         WHEN outcome_json IS NULL THEN '{}'::jsonb
                         WHEN jsonb_typeof(CAST(outcome_json AS JSONB)) = 'object' THEN CAST(outcome_json AS JSONB)
                         ELSE jsonb_build_object('value', CAST(outcome_json AS JSONB))
                       END) || jsonb_build_object('_agnes_step_refusal', CAST(:refusal AS JSONB))
                      AS JSON)
                    WHERE session_id = :sid
                      AND (outcome_json IS NULL
                           OR jsonb_typeof(CAST(outcome_json AS JSONB)) <> 'object'
                           OR (CAST(outcome_json AS JSONB) -> '_agnes_step_refusal') IS NULL)
                    """
                ),
                {"sid": session_id, "refusal": json.dumps(refusal)},
            )
        return bool(res.rowcount)

    def step_data_reads(self, session_id: str) -> list[dict[str, Any]] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT outcome_json FROM agent_runs WHERE session_id = :sid AND trigger_ref LIKE 'workflow:%' "
                    "ORDER BY started_at DESC NULLS LAST LIMIT 1"
                ),
                {"sid": session_id},
            ).first()
        if row is None:
            return None
        return _data_reads(row[0])

    def record_step_data_read(
        self, session_id: str, entry: dict[str, Any], *, max_queries: int, max_rows: int
    ) -> bool | None:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT id, outcome_json FROM agent_runs WHERE session_id = :sid AND trigger_ref LIKE 'workflow:%' "
                    "ORDER BY started_at DESC NULLS LAST LIMIT 1 FOR UPDATE"
                ),
                {"sid": session_id},
            ).first()
            if row is None:
                return None
            reads = _data_reads(row[1])
            rows_used = sum(int(read.get("rows") or 0) for read in reads)
            if len(reads) >= max_queries or rows_used + int(entry.get("rows") or 0) > max_rows:
                return False
            conn.execute(
                sa.text(
                    """
                    UPDATE agent_runs SET outcome_json = CAST(
                      (CASE
                         WHEN outcome_json IS NULL THEN '{}'::jsonb
                         WHEN jsonb_typeof(CAST(outcome_json AS JSONB)) = 'object' THEN CAST(outcome_json AS JSONB)
                         ELSE jsonb_build_object('value', CAST(outcome_json AS JSONB))
                       END) || jsonb_build_object('_agnes_data_reads', CAST(:reads AS JSONB))
                      AS JSON)
                    WHERE id = :id
                    """
                ),
                {"id": row[0], "reads": json.dumps([*reads, entry], default=str)},
            )
        return True

    def acknowledge(self, id: str, user_id: str) -> bool:
        """Mark that a human has seen this run's question or failure."""
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text(
                    "UPDATE agent_runs SET acknowledged_at = :now, acknowledged_by = :by "
                    "WHERE id = :id AND acknowledged_at IS NULL"
                ),
                {"now": datetime.now(UTC), "by": user_id, "id": id},
            )
        return bool(res.rowcount)

    def unacknowledge(self, id: str, user_id: str) -> bool:
        """Undo this user's own Dismiss of a finished schedule run."""
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text(
                    "UPDATE agent_runs SET acknowledged_at = NULL, acknowledged_by = NULL "
                    "WHERE id = :id AND acknowledged_by = :by AND trigger_kind = 'schedule' "
                    f"AND status IN ({_ATTENTION_STATUSES_SQL}) AND acknowledged_at IS NOT NULL"
                ),
                {"id": id, "by": user_id},
            )
        return bool(res.rowcount)

    def acknowledge_attention_for_owner(
        self, owner_user_id: str, user_id: str, *, trigger_ref: str | None = None
    ) -> int:
        """Dismiss every run currently asking this owner — or one schedule's.

        "Dismiss all" in one statement, not one request per run: a row that
        half-dismissed after a dropped connection used to leave the badge and
        the row disagreeing. The WHERE clause is the owner-level attention
        predicate verbatim (`_ATTENTION_STATUSES_SQL` + `_ATTENTION_SQL`), so
        it can only clear what the badge is counting — never a chat turn's
        failure or a deleted schedule's run nobody can see. Returns how many
        runs stopped asking.
        """
        where = (
            f"owner_user_id = :o AND status IN ({_ATTENTION_STATUSES_SQL}) "
            f"AND acknowledged_at IS NULL AND {_ATTENTION_SQL}"
        )
        params: dict[str, Any] = {"o": owner_user_id, "now": datetime.now(UTC), "by": user_id}
        if trigger_ref is not None:
            where += " AND trigger_ref = :ref"
            params["ref"] = trigger_ref
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text(f"UPDATE agent_runs SET acknowledged_at = :now, acknowledged_by = :by WHERE {where}"),
                params,
            )
            count = int(res.rowcount or 0)
            if trigger_ref is not None:
                conn.execute(
                    sa.text(
                        "UPDATE agent_runs SET acknowledged_at = :now, acknowledged_by = :by "
                        "WHERE acknowledged_at IS NULL AND id = (SELECT id FROM agent_runs "
                        "WHERE owner_user_id = :o AND trigger_kind = 'schedule' AND trigger_ref = :ref "
                        "AND status = 'failed' ORDER BY started_at DESC, id DESC LIMIT 1)"
                    ),
                    params,
                )
        return count

    def delete_for_agent(self, agent_id: str) -> int:
        """Drop an agent's runs — called from the agent-delete cascade, the
        same way ``agent_schedules``/``agent_webhooks`` are cleaned up."""
        with self._engine.begin() as conn:
            res = conn.execute(sa.text("DELETE FROM agent_runs WHERE agent_id = :a"), {"a": agent_id})
        return int(res.rowcount or 0)

    def fence_sessions(
        self, session_ids: list[str], *, user_id: str | None = None, canceller: str = SESSION_PURGE_CANCELLER
    ) -> int:
        wanted = [s for s in dict.fromkeys(session_ids) if s]
        if not wanted and not user_id:
            return 0
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text(
                    "UPDATE agent_runs SET cancel_requested_at = :now, cancel_requested_by = :purge "
                    "WHERE (session_id = ANY(:ids) OR owner_user_id = :u OR triggered_by_user_id = :u) "
                    f"AND status NOT IN ({_TERMINAL_SQL}) AND cancel_requested_at IS NULL"
                ),
                {"ids": wanted, "u": user_id, "now": datetime.now(UTC), "purge": canceller},
            )
        return int(res.rowcount or 0)

    def scrub_sessions(self, session_ids: list[str]) -> int:
        wanted = [s for s in dict.fromkeys(session_ids) if s]
        if not wanted:
            return 0
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text(
                    f"UPDATE agent_runs SET {_SCRUBBED_CONTENT_SQL}, "
                    f"session_id = CASE WHEN status NOT IN ({_TERMINAL_SQL}) OR cancel_requested_at IS NOT NULL "
                    "THEN session_id ELSE NULL END, "
                    f"cancel_requested_by = CASE WHEN status NOT IN ({_TERMINAL_SQL}) AND cancel_requested_at IS NULL "
                    "THEN :purge ELSE cancel_requested_by END, "
                    f"cancel_requested_at = CASE WHEN status NOT IN ({_TERMINAL_SQL}) "
                    "THEN COALESCE(cancel_requested_at, :now) ELSE cancel_requested_at END, "
                    "acknowledged_at = COALESCE(acknowledged_at, :now) WHERE session_id = ANY(:ids)"
                ),
                {"ids": wanted, "now": datetime.now(UTC), "purge": SESSION_PURGE_CANCELLER},
            )
            conn.execute(
                sa.text("UPDATE agent_runs SET home_session_id = NULL WHERE home_session_id = ANY(:ids)"),
                {"ids": wanted},
            )
        return int(res.rowcount or 0)

    def purge_user(self, user_id: str) -> int:
        if not user_id:
            return 0
        with self._engine.begin() as conn:
            deleted = conn.execute(sa.text("DELETE FROM agent_runs WHERE owner_user_id = :u"), {"u": user_id})
            scrubbed = conn.execute(
                sa.text(
                    f"UPDATE agent_runs SET {_SCRUBBED_CONTENT_SQL}, session_id = NULL, "
                    "triggered_by_user_id = NULL, acknowledged_at = COALESCE(acknowledged_at, :now) "
                    "WHERE triggered_by_user_id = :u"
                ),
                {"u": user_id, "now": datetime.now(UTC)},
            )
            conn.execute(
                sa.text("UPDATE agent_runs SET acknowledged_by = NULL WHERE acknowledged_by = :u"), {"u": user_id}
            )
        return int(deleted.rowcount or 0) + int(scrubbed.rowcount or 0)

    def end_detail_for_turn(self, session_id: str, turn_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT end_detail FROM agent_runs WHERE session_id = :sid AND turn_id = :tid "
                    "ORDER BY started_at DESC NULLS LAST, id LIMIT 1"
                ),
                {"sid": session_id, "tid": turn_id},
            ).first()
        return row.end_detail if row is not None and isinstance(row.end_detail, dict) else None

    def run_id_for_turn(self, session_id: str, turn_id: str) -> str | None:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT id FROM agent_runs WHERE session_id = :sid AND turn_id = :tid LIMIT 2"),
                {"sid": session_id, "tid": turn_id},
            ).all()
        return str(rows[0].id) if len(rows) == 1 else None

    def record_end_facts(
        self,
        *,
        session_id: str,
        turn_id: str,
        run_id: str | None,
        compactions: int | None,
        end_detail: dict[str, Any],
    ) -> str:
        with self._engine.begin() as conn:
            if run_id is not None:
                rows = conn.execute(
                    sa.text(
                        "SELECT id, end_detail, scrubbed_at FROM agent_runs "
                        "WHERE id = :rid AND session_id = :sid AND (turn_id IS NULL OR turn_id = :tid) "
                        "FOR UPDATE"
                    ),
                    {"rid": run_id, "sid": session_id, "tid": turn_id},
                ).all()
            else:
                rows = conn.execute(
                    sa.text(
                        "SELECT id, end_detail, scrubbed_at FROM agent_runs "
                        "WHERE session_id = :sid AND turn_id = :tid FOR UPDATE"
                    ),
                    {"sid": session_id, "tid": turn_id},
                ).all()
            if not rows:
                return END_UNBOUND
            if len(rows) > 1:
                return END_AMBIGUOUS
            row = rows[0]
            if row.scrubbed_at is not None:
                return END_PURGED
            stored = row.end_detail if isinstance(row.end_detail, dict) else {}
            stored_turn = stored.get("turn_id")
            if stored_turn and stored_turn != turn_id:
                return END_MISMATCH
            if stored.get("final") is True:
                return END_ALREADY_FINAL
            incoming_seq = end_detail.get("seq")
            stored_seq = stored.get("seq")
            if isinstance(incoming_seq, int) and isinstance(stored_seq, int) and incoming_seq <= stored_seq:
                return END_STALE
            conn.execute(
                sa.text(
                    "UPDATE agent_runs SET "
                    "compactions = CASE WHEN CAST(:c AS INTEGER) IS NULL THEN compactions "
                    "ELSE GREATEST(COALESCE(compactions, 0), CAST(:c AS INTEGER)) END, "
                    "end_detail = CAST(:d AS JSON) WHERE id = :id"
                ),
                {"c": compactions, "d": json.dumps(end_detail), "id": row.id},
            )
        return END_WRITTEN

    def request_cancel(
        self,
        run_id: str,
        user_id: str,
        *,
        deliveries_for: Callable[[dict[str, Any], str], Iterable[Mapping[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            for _ in range(_CANCEL_LOCK_ATTEMPTS):
                savepoint = conn.begin_nested()
                found = conn.execute(sa.text("SELECT job_id FROM agent_runs WHERE id = :id"), {"id": run_id}).first()
                if found is None:
                    savepoint.commit()
                    return {"state": CANCEL_MISSING, "run_id": run_id}
                job = lock_job_on(conn, found[0]) if found[0] else None
                run = lock_run_on(conn, run_id)
                if run is None:
                    savepoint.commit()
                    return {"state": CANCEL_MISSING, "run_id": run_id}
                if run["job_id"] != found[0]:
                    savepoint.rollback()
                    continue
                state = self._decide_legacy_cancel(conn, run, job, user_id, now, deliveries_for)
                savepoint.commit()
                return cancel_view_on(conn, run_id, state)
        raise RuntimeError(f"agent run {run_id}: its job changed while locking")

    @staticmethod
    def _decide_legacy_cancel(
        conn: Any,
        run: dict[str, Any],
        job: dict[str, Any] | None,
        user_id: str,
        now: datetime,
        deliveries_for: Callable[[dict[str, Any], str], Iterable[Mapping[str, Any]]] | None,
    ) -> str:
        state = cancel_preamble_on(conn, run, user_id, now)
        if state is not None:
            return state
        set_cancel_flag_on(conn, run["id"], user_id, now)
        if job is None:
            if run["dispatched_at"] is not None:
                return CANCEL_REQUESTED
            from app.chat.agent_outcome import cancel_code_for

            close_run_row_on(
                conn, run["id"], "cancelled", **cancelled_run_fields(cancel_code_for(user_id)), finished_at=now
            )
            confirm_cancel_on(conn, run["id"], now)
            return CANCEL_STOPPED
        payload = job.get("payload_json") or {}
        undispatched = (
            job["kind"] == LEGACY_AGENT_JOB_KIND
            and job["status"] == "queued"
            and payload.get("mode", "fresh") != "continue"
            and run["dispatched_at"] is None
        )
        if not undispatched:
            return CANCEL_REQUESTED
        flagged = {**run, "cancel_requested_by": user_id}
        error, result, code = cancelled_terms_for_run_on(
            conn, flagged, previous_error=job.get("error"), previous_result=payload.get("result")
        )
        fail_job_cancelled_on(conn, job, error, result, now)
        close_run_row_on(conn, run["id"], "cancelled", **cancelled_run_fields(code), finished_at=now)
        if deliveries_for is not None:
            insert_job_deliveries_on(conn, job["id"], deliveries_for(job, "failed"), now)
        confirm_cancel_on(conn, run["id"], now)
        return CANCEL_STOPPED

    def finalize_legacy_agent_job(
        self,
        job_id: str,
        lease_token: str,
        status: str,
        *,
        result: dict | None = None,
        error: str | None = None,
        retry_in_seconds: int | None = None,
        run_terms: tuple[str, dict[str, Any]] | None = None,
        completion_verified: bool = False,
        answer: Any = None,
        deliveries_for: Callable[[dict[str, Any], str], Iterable[Mapping[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        if status not in ("done", "failed"):
            raise ValueError(f"legacy agent job finalize: unknown status {status!r}")
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            job = lock_job_on(conn, job_id)
            if job is None or job["status"] != "running" or job.get("lease_token") != lease_token:
                return {"outcome": LEGACY_STALE_LEASE}
            run = lock_run_for_job_on(conn, job_id)
            open_run = run is not None and run["status"] not in TERMINAL_STATUSES
            flagged = open_run and run is not None and run["cancel_requested_at"] is not None
            if (
                not flagged
                and status == "failed"
                and retry_in_seconds is not None
                and int(job["attempts"]) < int(job["max_attempts"])
            ):
                conn.execute(
                    sa.text(
                        """UPDATE jobs
                           SET status = 'queued', run_after = :run_after, lease_expires_at = NULL,
                               leased_by = NULL, lease_token = NULL, error = :error
                           WHERE id = :id"""
                    ),
                    {"run_after": now + timedelta(seconds=retry_in_seconds), "error": error, "id": job_id},
                )
                return {"outcome": LEGACY_REQUEUED}
            if flagged and run is not None:
                payload = job.get("payload_json") or {}
                given = result if isinstance(result, dict) else {}
                from app.chat.agent_outcome import first_answer

                cancel_error, cancel_result, code = cancelled_terms_for_run_on(
                    conn,
                    run,
                    answer=first_answer(given.get("answer"), answer),
                    usage=given.get("usage"),
                    previous_error=error,
                    previous_result=result if result is not None else payload.get("result"),
                    session_id=given.get("session_id") or given.get("chat_id"),
                )
                fail_job_cancelled_on(conn, job, cancel_error, cancel_result, now)
                fields = cancelled_run_fields(code, run_terms[1] if run_terms is not None else None)
                close_run_with_fallback_on(
                    conn,
                    run["id"],
                    "cancelled",
                    {**fields, "finished_at": now, "completion_verified": completion_verified},
                )
                if deliveries_for is not None:
                    insert_job_deliveries_on(conn, job_id, deliveries_for(job, "failed"), now)
                return {"outcome": LEGACY_FINALIZED_CANCELLED, "run_status": "cancelled", "error": cancel_error}
            if status == "done":
                payload = dict(job.get("payload_json") or {})
                if result is not None:
                    payload["result"] = dict(result)
                conn.execute(
                    sa.text(
                        """UPDATE jobs
                           SET status = 'done', finished_at = :now, lease_expires_at = NULL,
                               payload_json = :payload_json
                           WHERE id = :id"""
                    ),
                    {"now": now, "payload_json": json.dumps(payload, default=str), "id": job_id},
                )
            else:
                conn.execute(
                    sa.text(
                        """UPDATE jobs
                           SET status = 'failed', finished_at = :now, lease_expires_at = NULL, error = :error
                           WHERE id = :id"""
                    ),
                    {"now": now, "error": error, "id": job_id},
                )
            run_status = None
            if open_run and run is not None and run_terms is not None:
                closed = close_run_with_fallback_on(
                    conn,
                    run["id"],
                    run_terms[0],
                    {**run_terms[1], "finished_at": now, "completion_verified": completion_verified},
                )
                run_status = closed.status if closed is not None else None
            return {"outcome": LEGACY_FINALIZED, "run_status": run_status}

    def confirm_cancel(self, run_id: str) -> bool:
        with self._engine.begin() as conn:
            set_cancel_lock_timeout(conn)
            return confirm_cancel_on(conn, run_id, datetime.now(UTC))

    def confirm_cancels_for_session(self, session_id: str) -> int:
        if not session_id:
            return 0
        with self._engine.begin() as conn:
            set_cancel_lock_timeout(conn)
            res = conn.execute(
                sa.text(
                    "UPDATE agent_runs SET cancel_confirmed_at = :now WHERE session_id = :s "
                    "AND trigger_kind <> :chat AND cancel_requested_at IS NOT NULL AND cancel_confirmed_at IS NULL"
                ),
                {"now": datetime.now(UTC), "s": session_id, "chat": CHAT_TRIGGER_KIND},
            )
        return int(res.rowcount or 0)

    def hold_unresolved_cancel(self, run_id: str, session_id: str, turn_id: str) -> CancelClaim | None:
        conn = self._engine.connect()
        try:
            trans = conn.begin()
            set_cancel_lock_timeout(conn)
            found = conn.execute(
                sa.text(
                    "SELECT 1 FROM agent_runs WHERE id = :id AND session_id = :s AND turn_id = :t "
                    "AND cancel_requested_at IS NOT NULL AND cancel_confirmed_at IS NULL FOR UPDATE"
                ),
                {"id": run_id, "s": session_id, "t": turn_id},
            ).scalar()
        except Exception:
            conn.close()
            raise
        if found is None:
            trans.rollback()
            conn.close()
            return None
        return CancelClaim(conn, trans)

    def cancel_requested(self, run_id: str) -> bool:
        with self._engine.connect() as conn:
            flagged = conn.execute(
                sa.text("SELECT cancel_requested_at IS NOT NULL FROM agent_runs WHERE id = :id"), {"id": run_id}
            ).scalar()
        return bool(flagged)

    def cancelled_run_for_turn(self, session_id: str, turn_id: str) -> str | None:
        if not (session_id and turn_id):
            return None
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text(
                    "SELECT id FROM agent_runs WHERE session_id = :s AND turn_id = :t "
                    "AND cancel_requested_at IS NOT NULL ORDER BY started_at DESC, id DESC LIMIT 1"
                ),
                {"s": session_id, "t": turn_id},
            ).scalar()
        return str(found) if found is not None else None

    def cancelled_run_for_session(self, session_id: str) -> str | None:
        if not session_id:
            return None
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text(
                    "SELECT id FROM agent_runs WHERE session_id = :s AND trigger_kind <> :chat "
                    "AND cancel_requested_at IS NOT NULL AND cancel_confirmed_at IS NULL "
                    "ORDER BY started_at DESC, id DESC LIMIT 1"
                ),
                {"s": session_id, "chat": CHAT_TRIGGER_KIND},
            ).scalar()
        return str(found) if found is not None else None

    def claim_unconfirmed_cancels(self, limit: int, *, now: datetime | None = None) -> list[dict[str, Any]]:
        at = now or datetime.now(UTC)
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """WITH due AS MATERIALIZED (
                               SELECT id FROM agent_runs
                               WHERE cancel_requested_at IS NOT NULL AND cancel_confirmed_at IS NULL
                                 AND cancel_requested_by IS DISTINCT FROM :purge
                                 AND trigger_kind <> :chat
                                 AND (cancel_signalled_at IS NULL
                                      OR cancel_signalled_at + make_interval(
                                           secs => LEAST(:base * power(2, GREATEST(cancel_signal_attempts - 1, 0)), :cap)) <= :now)
                               ORDER BY cancel_signalled_at NULLS FIRST, id
                               LIMIT :limit
                               FOR UPDATE SKIP LOCKED
                           )
                           UPDATE agent_runs r
                           SET cancel_signalled_at = :now, cancel_signal_attempts = r.cancel_signal_attempts + 1,
                               cancel_confirmed_at = CASE WHEN r.dispatched_at IS NULL THEN :now
                                                          ELSE r.cancel_confirmed_at END
                           FROM due
                           WHERE r.id = due.id
                           RETURNING r.id AS run_id, r.session_id, r.turn_id, r.job_id, r.dispatched_at,
                                     r.cancel_signal_attempts - 1 AS attempts"""
                    ),
                    {
                        "purge": SESSION_PURGE_CANCELLER,
                        "chat": CHAT_TRIGGER_KIND,
                        "base": CANCEL_RETRY_BASE_S,
                        "cap": CANCEL_RETRY_MAX_S,
                        "now": at,
                        "limit": max(1, int(limit)),
                    },
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows if r["dispatched_at"] is not None]

    # ── read ────────────────────────────────────────────────────────────
    def get(self, id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text(f"SELECT {_COLS} FROM agent_runs WHERE id = :id"), {"id": id}).mappings().first()
        return _decode(row)

    def get_by_job_id(self, job_id: str) -> dict[str, Any] | None:
        """Newest run bound to this job id.

        Ordered rather than assumed-unique: `job_id` carries no uniqueness
        constraint, and the sync path can attach one to a run after the fact.
        """
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_COLS} FROM agent_runs WHERE job_id = :j ORDER BY started_at DESC, id DESC"),
                    {"j": job_id},
                )
                .mappings()
                .first()
            )
        return _decode(row)

    def list_for_agent(
        self,
        agent_id: str,
        *,
        status: str | None = None,
        trigger_kind: str | None = None,
        trigger_ref: str | None = None,
        triggered_by_user_id: str | None = None,
        limit: int = 50,
        before_started_at: datetime | None = None,
        before_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """One agent's runs, newest first.

        Keyset pagination on ``(started_at, id)`` — the same pair the index
        is on — rather than OFFSET, so a run opened mid-scroll cannot shift
        the page boundary and hide a row.
        """
        clauses = ["agent_id = :agent_id"]
        # `MAX_FETCH`, not `MAX_LIMIT`: the endpoint proves `has_more` by
        # asking for one row beyond the page it returns, so clamping here to
        # the PAGE bound made that sentinel unrequestable at the largest
        # page — `has_more` was then always false and run 201 unreachable.
        params: dict[str, Any] = {"agent_id": agent_id, "limit": max(1, min(int(limit), MAX_FETCH))}
        if status:
            clauses.append("status = :status")
            params["status"] = status
        if trigger_kind:
            clauses.append("trigger_kind = :trigger_kind")
            params["trigger_kind"] = trigger_kind
        if trigger_ref:
            # Narrows to one CAUSE — the runs a single schedule produced,
            # which is what "how has this schedule been doing" means. Callers
            # pair it with `trigger_kind` because the ref's namespace is the
            # kind (a schedule id for `schedule`, a session id for
            # `delegation`); matching on the ref alone would be trusting two
            # id spaces never to collide.
            clauses.append("trigger_ref = :trigger_ref")
            params["trigger_ref"] = trigger_ref
        if triggered_by_user_id:
            clauses.append("triggered_by_user_id = :triggered_by_user_id")
            params["triggered_by_user_id"] = triggered_by_user_id
        if before_started_at is not None and before_id is not None:
            clauses.append("(started_at, id) < (:before_started_at, :before_id)")
            params["before_started_at"] = before_started_at
            params["before_id"] = before_id
        where = " AND ".join(clauses)
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLS} FROM agent_runs WHERE {where} ORDER BY started_at DESC, id DESC LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [d for d in (_decode(r) for r in rows) if d is not None]

    def list_schedule_runs_in_window(
        self,
        agent_id: str,
        owner_user_id: str,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """The owner's schedule runs (cadence and Run now) of one agent whose
        finish time, or start time while still live, lies in ``[start, end)``:
        the newest ``limit`` of them, oldest first."""
        clauses = ["agent_id = :agent_id", "owner_user_id = :owner", "trigger_kind = 'schedule'"]
        params: dict[str, Any] = {"agent_id": agent_id, "owner": owner_user_id, "limit": max(1, min(int(limit), 500))}
        moment = "COALESCE(finished_at, started_at)"
        if start is not None:
            clauses.append(f"{moment} >= :start")
            params["start"] = start
        if end is not None:
            clauses.append(f"{moment} < :end")
            params["end"] = end
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLS} FROM agent_runs WHERE {' AND '.join(clauses)} "
                        f"ORDER BY {moment} DESC, id DESC LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [d for d in (_decode(r) for r in reversed(rows)) if d is not None]

    def list_homed_in(
        self, agent_id: str, owner_user_id: str, session_id: str, *, limit: int = 200
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLS} FROM agent_runs WHERE agent_id = :agent_id AND owner_user_id = :owner "
                        "AND home_session_id = :session_id "
                        "ORDER BY COALESCE(finished_at, started_at) DESC, id DESC LIMIT :limit"
                    ),
                    {
                        "agent_id": agent_id,
                        "owner": owner_user_id,
                        "session_id": session_id,
                        "limit": max(1, min(int(limit), 500)),
                    },
                )
                .mappings()
                .all()
            )
        return [d for d in (_decode(r) for r in reversed(rows)) if d is not None]

    def next_success_id(self, trigger_ref: str, after_started_at: datetime) -> str | None:
        """The first succeeded run of this schedule that started after
        ``after_started_at`` — the run that cleared an earlier failure."""
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text(
                    "SELECT id FROM agent_runs WHERE trigger_kind = 'schedule' AND trigger_ref = :ref "
                    "AND status = 'succeeded' AND report_kind IS DISTINCT FROM 'question' AND started_at > :after ORDER BY started_at ASC, id ASC LIMIT 1"
                ),
                {"ref": trigger_ref, "after": after_started_at},
            ).scalar()

    def latest_run_ends(self, session_ids: list[str]) -> dict[str, dict[str, Any]]:
        wanted = [s for s in session_ids if s]
        if not wanted:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT ON (session_id) id, session_id, trigger_kind, status, error_code, outcome_json, "
                    f"compactions, end_detail, finished_at, {_TASK_YIELD_COL} FROM agent_runs WHERE session_id IN :ids "
                    "ORDER BY session_id, started_at DESC NULLS LAST, id DESC"
                ).bindparams(sa.bindparam("ids", expanding=True)),
                {"ids": wanted},
            ).mappings()
            return {str(row["session_id"]): dict(row) for row in rows}

    def session_ids_for_trigger_kinds(self, session_ids: list[str], trigger_kinds: tuple[str, ...]) -> set[str]:
        """Which of these conversations were produced by an UNATTENDED run.

        The conversation list needs to tell "a schedule did this while you
        slept" from "you are typing this right now in your terminal". Both are
        `Surface.API` sessions owned by the same person, so the transport
        cannot answer it — only the run's own `trigger_kind` can.

        One query for the whole page rather than one per row, and an empty
        `session_ids` short-circuits: this sits on a list endpoint that every
        rail page fetches.
        """
        wanted = [s for s in session_ids if s]
        if not wanted or not trigger_kinds:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT session_id FROM agent_runs WHERE session_id IN :ids AND trigger_kind IN :kinds"
                ).bindparams(
                    sa.bindparam("ids", expanding=True),
                    sa.bindparam("kinds", expanding=True),
                ),
                {"ids": wanted, "kinds": list(trigger_kinds)},
            ).all()
        return {r[0] for r in rows if r[0]}

    def latest_for_trigger(self, trigger_kind: str, trigger_ref: str) -> dict[str, Any] | None:
        """The newest run a given trigger caused — for a schedule, "how did it
        go last time".

        Keyed on ``(trigger_kind, trigger_ref)`` rather than ``trigger_ref``
        alone: the ref is a foreign id whose namespace is the KIND (a schedule
        id for ``schedule``, a session id for ``delegation``), so matching on
        it alone would be trusting two id spaces never to collide.

        Ordered by the same ``(started_at, id)`` pair as every other read here,
        so "newest" means the same thing on every surface — and the tiebreak
        matters, because a sweep that dispatches two ticks inside one second
        would otherwise return an arbitrary one of them.
        """
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLS} FROM agent_runs "
                        "WHERE trigger_kind = :trigger_kind AND trigger_ref = :trigger_ref "
                        "ORDER BY started_at DESC, id DESC LIMIT 1"
                    ),
                    {"trigger_kind": trigger_kind, "trigger_ref": trigger_ref},
                )
                .mappings()
                .first()
            )
        return _decode(row) if row else None

    def latest_for_triggers(self, trigger_kind: str, trigger_refs: list[str]) -> dict[str, dict[str, Any]]:
        refs = [r for r in dict.fromkeys(trigger_refs) if r]
        if not refs:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT DISTINCT ON (trigger_ref) {_COLS} FROM agent_runs "
                        "WHERE trigger_kind = :trigger_kind AND trigger_ref IN :refs "
                        "ORDER BY trigger_ref, started_at DESC, id DESC"
                    ).bindparams(sa.bindparam("refs", expanding=True)),
                    {"trigger_kind": trigger_kind, "refs": refs},
                )
                .mappings()
                .all()
            )
        return {r["trigger_ref"]: _decode(r) for r in rows}

    def recent_succeeded_for_triggers(
        self, trigger_kind: str, trigger_refs: list[str], per: int = 2
    ) -> dict[str, list[dict[str, Any]]]:
        refs = [r for r in dict.fromkeys(trigger_refs) if r]
        if not refs:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_BASE_COLS}, {TASK_YIELD} FROM ("
                        f"SELECT {_COLS}, ROW_NUMBER() OVER ("
                        "PARTITION BY trigger_ref ORDER BY finished_at DESC, id DESC) AS rn "
                        "FROM agent_runs "
                        "WHERE trigger_kind = :trigger_kind AND trigger_ref IN :refs "
                        f"AND status = 'succeeded' AND finished_at IS NOT NULL AND {NOT_WAITING_SQL}"
                        ") ranked WHERE rn <= :per ORDER BY trigger_ref, rn"
                    ).bindparams(sa.bindparam("refs", expanding=True)),
                    {"trigger_kind": trigger_kind, "refs": refs, "per": per},
                )
                .mappings()
                .all()
            )
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(r["trigger_ref"], []).append(_decode(r))
        return out

    def newest_attention_by_schedule(self, owner_user_id: str) -> dict[str, dict[str, Any]]:
        """The newest asking run of EVERY schedule that has one, keyed by
        schedule id — the same predicate as :meth:`list_attention_for_owner`,
        without its cap. The Schedules page's per-schedule summary (what went
        wrong, and the one next step) reads from this: under the capped
        owner-wide list, one schedule's burst of new failures pushed another
        schedule's older problem off the page, and its line kept a count with
        no message and no next step."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT DISTINCT ON (trigger_ref) {_COLS} FROM agent_runs "
                        f"WHERE owner_user_id = :o AND status IN ({_ATTENTION_STATUSES_SQL}) "
                        "AND acknowledged_at IS NULL "
                        f"AND {_ATTENTION_SQL} "
                        "ORDER BY trigger_ref, started_at DESC, id DESC"
                    ),
                    {"o": owner_user_id},
                )
                .mappings()
                .all()
            )
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            d = _decode(r)
            if d is not None and d.get("trigger_ref"):
                out[d["trigger_ref"]] = d
        return out

    def list_attention_for_owner(self, owner_user_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        """Unacknowledged questions and failures across one owner's agents —
        from runs the activity page can show.

        The status filter IS ``src.agent_runs.ATTENTION_STATUSES`` (built into
        the ``IN`` clause below, not hand-copied) so a status added to that
        set is picked up here automatically; the ``acknowledged_at IS NULL``
        half is the same predicate ``needs_attention`` applies per row,
        pushed into SQL so the badge is one query rather than a scan. The
        trigger filter is ``ATTENTION_TRIGGER_KINDS`` plus "its schedule still
        exists": a chat turn that failed in front of the person typing it is
        not news to them, and counting it lit the badge with a run the page
        had no row to show.
        """
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLS} FROM agent_runs "
                        f"WHERE owner_user_id = :o AND status IN ({_ATTENTION_STATUSES_SQL}) "
                        "AND acknowledged_at IS NULL "
                        f"AND {_ATTENTION_SQL} "
                        "ORDER BY started_at DESC, id DESC LIMIT :limit"
                    ),
                    {"o": owner_user_id, "limit": max(1, min(int(limit), MAX_LIMIT))},
                )
                .mappings()
                .all()
            )
        return [d for d in (_decode(r) for r in rows) if d is not None]

    def count_budget_stops_since(self, agent_id: str, since: datetime) -> int:
        sql = (
            "SELECT COUNT(*) FROM agent_runs WHERE agent_id = :a AND finished_at >= :since AND "
            "(error_code = 'run_budget_exhausted' OR "
            "(jsonb_typeof(CAST(outcome_json AS JSONB)) = 'object' "
            "AND (CAST(outcome_json AS JSONB) -> '_agnes_budget_stop') IS NOT NULL))"
        )
        with self._engine.connect() as conn:
            return int(conn.execute(sa.text(sql), {"a": agent_id, "since": since}).scalar() or 0)

    def list_recent_for_owner(
        self, owner_user_id: str, *, since: datetime, limit: int = MAX_LIMIT
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLS} FROM agent_runs WHERE owner_user_id = :o "
                        "AND trigger_kind <> 'chat' "
                        "AND COALESCE(finished_at, started_at) >= :since "
                        "ORDER BY COALESCE(finished_at, started_at) DESC, id DESC LIMIT :limit"
                    ),
                    {"o": owner_user_id, "since": since, "limit": max(1, min(int(limit), MAX_LIMIT))},
                )
                .mappings()
                .all()
            )
        return [d for d in (_decode(r) for r in rows) if d is not None]

    def count_succeeded_since(self, since: datetime, owner_user_id: str | None = None) -> int:
        where = (
            "status = 'succeeded' AND report_kind IS DISTINCT FROM 'question' AND finished_at >= :since "
            f"AND {NOT_WAITING_SQL}"
        )
        params: dict[str, Any] = {"since": since}
        if owner_user_id is not None:
            where += " AND owner_user_id = :o"
            params["o"] = owner_user_id
        with self._engine.connect() as conn:
            return int(conn.execute(sa.text(f"SELECT COUNT(*) FROM agent_runs WHERE {where}"), params).scalar() or 0)

    def count_runs_by_schedule(self, owner_user_id: str) -> dict[str, int]:
        """``{schedule_id: runs recorded}`` for this owner, one query.

        The Schedules page opens a row on its newest few runs and continues
        on request; this is how it says how many are still behind that
        ("Show 6 older runs"), which a `has_more` flag cannot."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT trigger_ref, COUNT(*) AS n FROM agent_runs "
                    "WHERE owner_user_id = :o AND trigger_kind = 'schedule' GROUP BY trigger_ref"
                ),
                {"o": owner_user_id},
            ).all()
        return {str(r[0]): int(r[1]) for r in rows if r[0]}

    def attention_span_by_schedule(self, owner_user_id: str) -> dict[str, tuple[datetime, datetime]]:
        """``{schedule_id: (first, last)}`` — when each schedule's runs still
        asking START and END, over the badge's predicate with no limit.

        What lets the Needs-you panel say "failed 7 times since Monday" about
        a schedule whose oldest unseen failure has scrolled out of the capped
        run list. Same WHERE clause as `count_attention_by_schedule`, so the
        two describe the same runs."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT trigger_ref, MIN(started_at), MAX(started_at) FROM agent_runs WHERE owner_user_id = :o "
                    f"AND status IN ({_ATTENTION_STATUSES_SQL}) AND acknowledged_at IS NULL "
                    f"AND {_ATTENTION_SQL} GROUP BY trigger_ref"
                ),
                {"o": owner_user_id},
            ).all()
        return {str(r[0]): (r[1], r[2]) for r in rows if r[0]}

    def count_attention_by_schedule(self, owner_user_id: str) -> dict[str, int]:
        """``{schedule_id: runs still asking}`` for this owner — the badge's
        predicate, grouped, with no limit.

        The Schedules page marks and counts rows from this, never from the
        capped run LIST (`list_attention_for_owner`): that list is the newest
        N runs across the whole owner, so one schedule failing every five
        minutes could fill it and hide another schedule's week-old failures —
        the tab would then say one thing and the rail another, and the hidden
        row would have nothing to dismiss. Keys are `trigger_ref`; the sum of
        keys equals `count_attention_for_owner` by construction."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT trigger_ref, COUNT(*) AS n FROM agent_runs WHERE owner_user_id = :o "
                    f"AND status IN ({_ATTENTION_STATUSES_SQL}) AND acknowledged_at IS NULL "
                    f"AND {_ATTENTION_SQL} GROUP BY trigger_ref"
                ),
                {"o": owner_user_id},
            ).all()
        return {str(r[0]): int(r[1]) for r in rows if r[0]}

    def schedule_health_for_agents(self, agent_ids: list[str], *, since: datetime) -> dict[str, dict[str, Any]]:
        wanted = sorted({a for a in agent_ids if a})
        if not wanted:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT w.agent_id, c.runs, c.failed, l.started_at AS last_run_at, a.oldest_active_at, a.failed_unhandled, "
                        "l.status AS last_status, f.status AS last_finished_status, "
                        "EXISTS (SELECT 1 FROM agent_schedules ns JOIN agent_runs "
                        "ON agent_runs.trigger_kind = 'schedule' AND agent_runs.trigger_ref = ns.id "
                        "WHERE ns.agent_id = w.agent_id "
                        f"AND agent_runs.status IN ({_ATTENTION_STATUSES_SQL}) AND agent_runs.acknowledged_at IS NULL "
                        f"AND {_ATTENTION_SQL}) AS owner_notified "
                        "FROM unnest(CAST(:ids AS text[])) AS w(agent_id) "
                        "LEFT JOIN LATERAL (SELECT r.started_at, r.status FROM agent_runs r "
                        "WHERE r.agent_id = w.agent_id AND r.trigger_kind = 'schedule' "
                        "ORDER BY r.started_at DESC, r.id DESC LIMIT 1) l ON TRUE "
                        "LEFT JOIN LATERAL (SELECT r.status FROM agent_runs r "
                        "WHERE r.agent_id = w.agent_id AND r.trigger_kind = 'schedule' "
                        f"AND r.status IN ({_TERMINAL_SQL}) "
                        "ORDER BY r.started_at DESC, r.id DESC LIMIT 1) f ON TRUE "
                        "LEFT JOIN LATERAL (SELECT COUNT(*) AS runs, "
                        "COUNT(*) FILTER (WHERE r.status = 'failed') AS failed FROM agent_runs r "
                        "WHERE r.agent_id = w.agent_id AND r.trigger_kind = 'schedule' "
                        "AND r.started_at >= :since) c ON TRUE "
                        f"LEFT JOIN LATERAL (SELECT MIN(lr.started_at) FILTER (WHERE lr.status IN ({_ACTIVE_SQL}) "
                        "AND lr.stuck_dismissed_at IS NULL) "
                        "AS oldest_active_at, BOOL_OR(lr.status = 'failed' AND lr.acknowledged_at IS NULL) "
                        "AS failed_unhandled FROM agent_schedules s "
                        "CROSS JOIN LATERAL (SELECT r.started_at, r.status, r.acknowledged_at, r.stuck_dismissed_at "
                        "FROM agent_runs r "
                        "WHERE r.trigger_kind = 'schedule' AND r.trigger_ref = s.id "
                        "ORDER BY r.started_at DESC, r.id DESC LIMIT 1) lr "
                        "WHERE s.agent_id = w.agent_id) a ON TRUE "
                        "WHERE l.started_at IS NOT NULL"
                    ),
                    {"ids": wanted, "since": since},
                )
                .mappings()
                .all()
            )
        return {
            str(r["agent_id"]): {
                "runs": int(r["runs"] or 0),
                "failed": int(r["failed"] or 0),
                "last_run_at": r["last_run_at"],
                "last_status": r["last_status"],
                "last_finished_status": r["last_finished_status"],
                "oldest_active_at": r["oldest_active_at"],
                "failed_unhandled": bool(r["failed_unhandled"]),
                "owner_notified": bool(r["owner_notified"]),
            }
            for r in rows
        }

    def count_attention_for_owner(self, owner_user_id: str) -> int:
        """How many SCHEDULES have a run still asking for the owner — the
        rail badge's number. Distinct causes, not runs: a schedule that fails
        every night against one expired token is one problem, and a badge
        that climbed to "9+" for it was counting the same broken thing seven
        times. Dismissing a row clears all of its runs (`dismissRow`), so the
        number moves by whole problems too."""
        with self._engine.connect() as conn:
            val = conn.execute(
                sa.text(
                    "SELECT COUNT(DISTINCT trigger_ref) FROM agent_runs WHERE owner_user_id = :o "
                    f"AND ((status IN ({_ATTENTION_STATUSES_SQL}) AND acknowledged_at IS NULL "
                    f"AND {_ATTENTION_SQL}) OR ({_STUCK_SQL}))"
                ),
                {"o": owner_user_id, "stuck_before": _stuck_before()},
            ).scalar()
        return int(val or 0)

    def stuck_by_schedule(self, owner_user_id: str | None = None) -> dict[str, dict[str, Any]]:
        where = _STUCK_SQL + (" AND owner_user_id = :o" if owner_user_id else "")
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT DISTINCT ON (trigger_ref) {_COLS} FROM agent_runs WHERE {where} "
                        "ORDER BY trigger_ref, started_at DESC, id DESC"
                    ),
                    {"o": owner_user_id, "stuck_before": _stuck_before()},
                )
                .mappings()
                .all()
            )
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            d = _decode(r)
            if d is not None and d.get("trigger_ref"):
                out[d["trigger_ref"]] = d
        return out

    def dismiss_stuck(self, run_id: str, owner_user_id: str, user_id: str) -> bool:
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text(
                    "UPDATE agent_runs SET stuck_dismissed_at = :now, stuck_dismissed_by = :by "
                    f"WHERE id = :id AND owner_user_id = :o AND {_STUCK_SCOPE_SQL}"
                ),
                {
                    "now": datetime.now(UTC),
                    "by": user_id,
                    "id": run_id,
                    "o": owner_user_id,
                    "stuck_before": _stuck_before(),
                },
            )
        return bool(res.rowcount)
