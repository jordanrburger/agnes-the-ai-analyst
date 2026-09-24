"""Postgres-backed repository for ``agent_runs`` (0121_agent_runs).

PG-ONLY under the A3 PG-first ratchet (``CLAUDE.md`` -> "Dual-backend
discipline"): there is deliberately no ``src/repositories/agent_runs.py``
DuckDB sibling and no DuckDB ``_REGISTRY`` backend, so resolving
``agent_runs_repo()`` on a DuckDB-backed instance raises
``RequiresPostgresBackend`` and the handler in ``app/main.py`` answers a
typed ``501``. Every WRITE call site treats this repo as best-effort for the
same reason — recording a run must never be able to break the run itself.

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
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.agent_runs import ATTENTION_STATUSES, TERMINAL_STATUSES

_COLS = (
    "id, agent_id, owner_user_id, trigger_kind, trigger_ref, triggered_by_user_id, "
    "prompt, job_id, session_id, status, summary, outcome_json, attention_reason, "
    "acknowledged_at, acknowledged_by, error_code, error_message, "
    "tokens_input, tokens_output, tokens_cache_read, tokens_cache_creation, cost_usd, "
    "started_at, finished_at, duration_ms"
)

#: ``ATTENTION_STATUSES`` rendered once as a SQL ``IN`` literal — built here
#: rather than hand-copied into each query, so a status added to the shared
#: vocabulary (``src/agent_runs.py``) is picked up by both queries below
#: without touching this file again.
_ATTENTION_STATUSES_SQL = ", ".join(f"'{s}'" for s in sorted(ATTENTION_STATUSES))

#: Bound on one PAGE of runs a caller may ask for.
MAX_LIMIT = 200

#: Bound on what this repo will actually fetch. Deliberately one more than
#: `MAX_LIMIT`: the endpoint proves `has_more` by asking for one row beyond
#: the page it will return, and clamping both to the same number made that
#: sentinel unrequestable at `limit=MAX_LIMIT` — so a caller on the largest
#: page always saw `has_more: false` and could never reach run 201.
MAX_FETCH = MAX_LIMIT + 1


def _decode(row: Any | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    cost = d.get("cost_usd")
    if isinstance(cost, Decimal):
        d["cost_usd"] = float(cost)
    outcome = d.get("outcome_json")
    if isinstance(outcome, str):
        # A JSON column round-trips as dict on PG; a text-typed value can
        # still arrive from a hand-written backfill, so decode defensively
        # rather than handing a caller a string where it expects a mapping.
        try:
            d["outcome_json"] = json.loads(outcome)
        except (TypeError, ValueError):
            d["outcome_json"] = None
    return d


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
    ) -> None:
        """Record that something decided to run this agent."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO agent_runs
                      (id, agent_id, owner_user_id, trigger_kind, trigger_ref,
                       triggered_by_user_id, prompt, job_id, session_id, status, started_at)
                    VALUES
                      (:id, :agent_id, :owner_user_id, :trigger_kind, :trigger_ref,
                       :triggered_by_user_id, :prompt, :job_id, :session_id, :status, :started_at)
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
                },
            )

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
        outcome: dict[str, Any] | None = None,
        attention_reason: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        tokens_input: int | None = None,
        tokens_output: int | None = None,
        tokens_cache_read: int | None = None,
        tokens_cache_creation: int | None = None,
        cost_usd: float | None = None,
        finished_at: datetime | None = None,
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
        done = datetime.now(UTC) if finished_at is None else finished_at
        terminal = ", ".join(f"'{s}'" for s in sorted(TERMINAL_STATUSES))
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text(
                    f"""
                    UPDATE agent_runs SET
                      status = :status,
                      summary = COALESCE(:summary, summary),
                      session_id = COALESCE(:session_id, session_id),
                      outcome_json = CASE
                        WHEN CAST(:outcome AS JSONB) IS NULL THEN outcome_json
                        WHEN outcome_json IS NOT NULL
                             AND jsonb_typeof(CAST(outcome_json AS JSONB)) = 'object'
                             AND (CAST(outcome_json AS JSONB) -> 'external_outcome') IS NOT NULL
                        THEN CAST(
                          (CASE
                             WHEN jsonb_typeof(CAST(:outcome AS JSONB)) = 'object' THEN CAST(:outcome AS JSONB)
                             ELSE jsonb_build_object('value', CAST(:outcome AS JSONB))
                           END)
                          || jsonb_build_object('external_outcome', CAST(outcome_json AS JSONB) -> 'external_outcome')
                          AS JSON)
                        ELSE CAST(:outcome AS JSON)
                      END,
                      attention_reason = COALESCE(:attention_reason, attention_reason),
                      error_code = :error_code,
                      error_message = :error_message,
                      tokens_input = COALESCE(:tokens_input, tokens_input),
                      tokens_output = COALESCE(:tokens_output, tokens_output),
                      tokens_cache_read = COALESCE(:tokens_cache_read, tokens_cache_read),
                      tokens_cache_creation = COALESCE(:tokens_cache_creation, tokens_cache_creation),
                      cost_usd = COALESCE(:cost_usd, cost_usd),
                      finished_at = :finished_at,
                      duration_ms = CAST(
                          EXTRACT(EPOCH FROM (:finished_at - started_at)) * 1000 AS BIGINT)
                    WHERE id = :id AND status NOT IN ({terminal})
                    """
                ),
                {
                    "id": id,
                    "status": status,
                    "summary": summary,
                    "session_id": session_id,
                    "outcome": json.dumps(outcome) if outcome is not None else None,
                    "attention_reason": attention_reason,
                    "error_code": error_code,
                    "error_message": error_message,
                    "tokens_input": tokens_input,
                    "tokens_output": tokens_output,
                    "tokens_cache_read": tokens_cache_read,
                    "tokens_cache_creation": tokens_cache_creation,
                    "cost_usd": cost_usd,
                    "finished_at": done,
                },
            )
        return bool(res.rowcount)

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

    def delete_for_agent(self, agent_id: str) -> int:
        """Drop an agent's runs — called from the agent-delete cascade, the
        same way ``agent_schedules``/``agent_webhooks`` are cleaned up."""
        with self._engine.begin() as conn:
            res = conn.execute(sa.text("DELETE FROM agent_runs WHERE agent_id = :a"), {"a": agent_id})
        return int(res.rowcount or 0)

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

    def list_attention_for_owner(self, owner_user_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        """Unacknowledged questions and failures across one owner's agents.

        The status filter IS ``src.agent_runs.ATTENTION_STATUSES`` (built into
        the ``IN`` clause below, not hand-copied) so a status added to that
        set is picked up here automatically; the ``acknowledged_at IS NULL``
        half is the same predicate ``needs_attention`` applies per row,
        pushed into SQL so the badge is one query rather than a scan.
        """
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLS} FROM agent_runs "
                        f"WHERE owner_user_id = :o AND status IN ({_ATTENTION_STATUSES_SQL}) "
                        "AND acknowledged_at IS NULL "
                        "ORDER BY started_at DESC, id DESC LIMIT :limit"
                    ),
                    {"o": owner_user_id, "limit": max(1, min(int(limit), MAX_LIMIT))},
                )
                .mappings()
                .all()
            )
        return [d for d in (_decode(r) for r in rows) if d is not None]

    def count_attention_for_owner(self, owner_user_id: str) -> int:
        with self._engine.connect() as conn:
            val = conn.execute(
                sa.text(
                    f"SELECT COUNT(*) FROM agent_runs WHERE owner_user_id = :o "
                    f"AND status IN ({_ATTENTION_STATUSES_SQL}) AND acknowledged_at IS NULL"
                ),
                {"o": owner_user_id},
            ).scalar()
        return int(val or 0)
