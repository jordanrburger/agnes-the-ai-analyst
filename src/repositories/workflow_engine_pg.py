from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.repositories.workflow_locks import lock_root
from src.workflows.errors import new_id
from src.workflows.fence import Fence, assert_fence

TERMINAL = ("rejected", "failed", "cancelled", "succeeded")
OPEN_RUN_STATES = ("queued", "running", "waiting_for_approval", "blocked", "outcome_unknown")


def _rows(result: Any) -> list[dict[str, Any]]:
    return [dict(r) for r in result.mappings()]


def _row(mapping: Any) -> dict[str, Any] | None:
    return dict(mapping) if mapping is not None else None


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest_of(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def finish_step_in(
    conn: Connection, step_run_id: str, state: str, decision: dict[str, Any] | None, output: Any
) -> bool:
    result = conn.execute(
        sa.text(
            "UPDATE workflow_step_runs SET state = :state, decision = CAST(:decision AS jsonb), "
            "output = CAST(:output AS jsonb), output_digest = :digest, finished_at = CURRENT_TIMESTAMP, "
            "started_at = COALESCE(started_at, CURRENT_TIMESTAMP) WHERE id = :id AND finished_at IS NULL"
        ),
        {
            "id": step_run_id,
            "state": state,
            "decision": json.dumps(decision) if decision is not None else None,
            "output": json.dumps(output) if output is not None else None,
            "digest": digest_of(output) if output is not None else None,
        },
    )
    return bool(result.rowcount)


class WorkflowEnginePgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text("SELECT * FROM workflow_runs WHERE id = :id"), {"id": run_id}).mappings().first()
            )

    def tree(self, root_run_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text("SELECT * FROM workflow_runs WHERE root_run_id = :root ORDER BY depth, created_at, id"),
                    {"root": root_run_id},
                )
            )

    def steps_for_root(self, root_run_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT s.* FROM workflow_step_runs s JOIN workflow_runs r ON r.id = s.run_id "
                        "WHERE r.root_run_id = :root ORDER BY r.depth, s.started_at NULLS LAST, s.id"
                    ),
                    {"root": root_run_id},
                )
            )

    def open_step_runs(self, root_run_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT s.*, r.mode, r.artifact_id, r.activation_id, r.owner_user_id, r.initiator_user_id, "
                        "r.authority_epoch, r.depth FROM workflow_step_runs s JOIN workflow_runs r ON r.id = s.run_id "
                        "WHERE r.root_run_id = :root AND s.finished_at IS NULL AND s.started_at IS NOT NULL"
                    ),
                    {"root": root_run_id},
                )
            )

    def definition_for(self, activation_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT a.id AS activation_id, a.artifact_id, a.version_number, a.definition_digest, "
                        "a.state AS activation_state, a.authority_epoch AS activation_epoch, a.execution_snapshot, "
                        "a.owner_user_id, v.definition, v.digest AS version_digest, v.contract_fingerprints, "
                        "w.authority_epoch AS current_epoch, w.paused_at, w.paused_reason "
                        "FROM workflow_activations a JOIN workflow_versions v "
                        "ON v.artifact_id = a.artifact_id AND v.version_number = a.version_number "
                        "JOIN workflows w ON w.artifact_id = a.artifact_id WHERE a.id = :id"
                    ),
                    {"id": activation_id},
                )
                .mappings()
                .first()
            )
        return _row(row)

    def previous_success_at(self, artifact_id: str, started_at: datetime, exclude_run_id: str) -> datetime | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text(
                    "SELECT MAX(finished_at) FROM workflow_runs WHERE artifact_id = :a AND parent_run_id IS NULL "
                    "AND mode = 'live' AND state = 'succeeded' AND id <> :ex AND finished_at <= :started"
                ),
                {"a": artifact_id, "ex": exclude_run_id, "started": started_at},
            ).scalar()

    def cancelling_roots(self, limit: int = 500) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(
                        "SELECT id FROM workflow_runs WHERE parent_run_id IS NULL AND cancel_requested_at IS NOT NULL "
                        "AND state = ANY(CAST(:states AS VARCHAR[])) ORDER BY created_at LIMIT :limit"
                    ),
                    {"states": list(OPEN_RUN_STATES), "limit": limit},
                )
                .scalars()
                .all()
            )

    def wake_job(self, idempotency_key: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE jobs SET run_after = NULL WHERE idempotency_key = :key AND status = 'queued' "
                    "AND run_after IS NOT NULL"
                ),
                {"key": idempotency_key},
            )
        return bool(result.rowcount)

    def open_roots(self, limit: int = 500) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(
                        "SELECT id FROM workflow_runs WHERE parent_run_id IS NULL "
                        "AND state = ANY(CAST(:states AS VARCHAR[])) ORDER BY created_at LIMIT :limit"
                    ),
                    {"states": list(OPEN_RUN_STATES), "limit": limit},
                )
                .scalars()
                .all()
            )

    def schedule_candidates(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT a.id AS activation_id, a.artifact_id, a.activated_at, a.owner_user_id, "
                        "v.definition->'trigger'->>'schedule' AS schedule, v.definition->'budget'->>'usd' AS budget_usd "
                        "FROM workflow_activations a "
                        "JOIN workflows w ON w.artifact_id = a.artifact_id "
                        "JOIN workflow_versions v ON v.artifact_id = a.artifact_id "
                        "AND v.version_number = a.version_number WHERE a.state = 'active' AND w.paused_at IS NULL "
                        "AND v.definition->'trigger'->>'schedule' IS NOT NULL ORDER BY a.activated_at"
                    )
                )
            )

    def has_open_run(self, activation_id: str, trigger_kind: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM workflow_runs WHERE activation_id = :a AND trigger_kind = :k "
                        "AND parent_run_id IS NULL AND state = ANY(CAST(:states AS VARCHAR[])) LIMIT 1"
                    ),
                    {"a": activation_id, "k": trigger_kind, "states": list(OPEN_RUN_STATES)},
                ).first()
                is not None
            )

    def inflight_attempts(self, root_run_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT a.id, a.state, a.invocation_id, a.worker, i.invocation_key, i.effect "
                        "FROM workflow_attempts a JOIN workflow_invocations i ON i.id = a.invocation_id "
                        "WHERE i.root_run_id = :root AND a.state IN ('claimed', 'sent') ORDER BY a.claimed_at"
                    ),
                    {"root": root_run_id},
                )
            )

    def open_reservations(self, root_run_id: str) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(
                        "SELECT id FROM workflow_budget_reservations WHERE root_run_id = :root AND state = 'reserved'"
                    ),
                    {"root": root_run_id},
                )
                .scalars()
                .all()
            )

    def step_claim_state(self, run_id: str, step_run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        "SELECT r.state AS run_state, r.cancel_requested_at AS run_cancel, "
                        "r.authority_epoch AS run_epoch, r.mode AS mode, root.state AS root_state, "
                        "root.cancel_requested_at AS root_cancel, w.authority_epoch AS workflow_epoch, "
                        "w.paused_at AS workflow_paused, s.state AS step_state, "
                        "s.decision ->> 'open_attempt' AS open_attempt, s.finished_at AS step_finished "
                        "FROM workflow_runs r JOIN workflow_runs root ON root.id = r.root_run_id "
                        "JOIN workflows w ON w.artifact_id = r.artifact_id "
                        "JOIN workflow_step_runs s ON s.run_id = r.id AND s.id = :step WHERE r.id = :run"
                    ),
                    {"run": run_id, "step": step_run_id},
                )
                .mappings()
                .first()
            )

    def find_reservation(self, root_run_id: str, kind: str, invocation_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        "SELECT id, state, reserved_usd FROM workflow_budget_reservations WHERE root_run_id = :root "
                        "AND kind = :kind AND invocation_id = :inv ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"root": root_run_id, "kind": kind, "inv": invocation_id},
                )
                .mappings()
                .first()
            )

    def reservation_state(self, reservation_id: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT state FROM workflow_budget_reservations WHERE id = :id"), {"id": reservation_id}
            ).scalar()

    def event_status(self, artifact_id: str, source: str, event_key: str, revision: str) -> dict[str, bool]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT notified_at IS NOT NULL FROM workflow_event_revisions WHERE artifact_id = :a "
                    "AND source = :s AND event_key = :k AND revision = :r"
                ),
                {"a": artifact_id, "s": source, "k": event_key, "r": revision},
            ).first()
        return {"seen": row is not None, "notified": bool(row[0]) if row else False}

    def invocations_for_root(self, root_run_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            invocations = _rows(
                conn.execute(
                    sa.text("SELECT * FROM workflow_invocations WHERE root_run_id = :root ORDER BY created_at, id"),
                    {"root": root_run_id},
                )
            )
            attempts = _rows(
                conn.execute(
                    sa.text(
                        "SELECT a.* FROM workflow_attempts a JOIN workflow_invocations i ON i.id = a.invocation_id "
                        "WHERE i.root_run_id = :root ORDER BY a.invocation_id, a.attempt_no"
                    ),
                    {"root": root_run_id},
                )
            )
            receipts = _rows(
                conn.execute(
                    sa.text(
                        "SELECT q.* FROM workflow_receipts q JOIN workflow_invocations i ON i.id = q.invocation_id "
                        "WHERE i.root_run_id = :root ORDER BY q.recorded_at, q.id"
                    ),
                    {"root": root_run_id},
                )
            )
            events = _rows(
                conn.execute(
                    sa.text(
                        "SELECT e.* FROM workflow_receipt_events e JOIN workflow_receipts q ON q.id = e.receipt_id "
                        "JOIN workflow_invocations i ON i.id = q.invocation_id WHERE i.root_run_id = :root "
                        "ORDER BY e.receipt_id, e.seq"
                    ),
                    {"root": root_run_id},
                )
            )
        by_receipt: dict[str, list[dict[str, Any]]] = {}
        for event in events:
            by_receipt.setdefault(event["receipt_id"], []).append(event)
        for receipt in receipts:
            receipt["history"] = by_receipt.get(receipt["id"], [])
        by_invocation: dict[str, dict[str, Any]] = {}
        for inv in invocations:
            inv["attempts"] = []
            inv["receipts"] = []
            by_invocation[inv["id"]] = inv
        for attempt in attempts:
            by_invocation[attempt["invocation_id"]]["attempts"].append(attempt)
        for receipt in receipts:
            by_invocation[receipt["invocation_id"]]["receipts"].append(receipt)
        return invocations

    def any_run(self) -> bool:
        with self._engine.connect() as conn:
            return conn.execute(sa.text("SELECT 1 FROM workflow_runs LIMIT 1")).first() is not None

    def set_run_state(
        self,
        root_run_id: str,
        run_id: str,
        from_states: tuple[str, ...],
        to_state: str,
        *,
        error: str | None = None,
        clear_error: bool = False,
        fence: Fence | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_runs SET state = CAST(:to AS VARCHAR), "
                    "error = CASE WHEN CAST(:clear AS BOOLEAN) THEN CAST(:error AS TEXT) "
                    "ELSE COALESCE(CAST(:error AS TEXT), error) END, "
                    "started_at = CASE WHEN CAST(:to AS VARCHAR) = 'running' THEN COALESCE(started_at, CURRENT_TIMESTAMP) "
                    "ELSE started_at END, "
                    "finished_at = CASE WHEN CAST(:to AS VARCHAR) = ANY(CAST(:terminal AS VARCHAR[])) "
                    "THEN CURRENT_TIMESTAMP ELSE finished_at END "
                    "WHERE id = :id AND state = ANY(CAST(:from AS VARCHAR[])) "
                    "AND (CAST(:to AS VARCHAR) <> 'running' OR cancel_requested_at IS NULL)"
                ),
                {
                    "id": run_id,
                    "to": to_state,
                    "error": error,
                    "clear": clear_error,
                    "from": list(from_states),
                    "terminal": list(TERMINAL),
                },
            )
        return bool(result.rowcount)

    def ensure_step(
        self,
        root_run_id: str,
        run_id: str,
        step_path: str,
        branch: str,
        iteration: int,
        max_attempts: int,
        *,
        fence: Fence | None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            conn.execute(
                sa.text(
                    "INSERT INTO workflow_step_runs (id, run_id, step_path, invocation_key, branch, iteration, "
                    "max_attempts) VALUES (:id, :run, :path, :key, :branch, :iteration, :max_attempts) "
                    "ON CONFLICT (run_id, step_path, branch, iteration) DO NOTHING"
                ),
                {
                    "id": new_id("wfs"),
                    "run": run_id,
                    "path": step_path,
                    "key": f"{step_path}#{branch}#{iteration}",
                    "branch": branch,
                    "iteration": iteration,
                    "max_attempts": max_attempts,
                },
            )
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM workflow_step_runs WHERE run_id = :run AND step_path = :path "
                        "AND branch = :branch AND iteration = :iteration"
                    ),
                    {"run": run_id, "path": step_path, "branch": branch, "iteration": iteration},
                )
                .mappings()
                .one()
            )
        return dict(row)

    def update_step(
        self,
        root_run_id: str,
        step_run_id: str,
        *,
        fence: Fence | None,
        state: str | None = None,
        decision: dict[str, Any] | None = None,
        keep_decision: bool = False,
        agent_run_id: str | None = None,
        deadline_at: datetime | None = None,
        set_deadline: bool = False,
        attempts_delta: int = 0,
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE workflow_step_runs SET state = COALESCE(CAST(:state AS VARCHAR), state), "
                        "decision = CASE WHEN CAST(:keep AS BOOLEAN) THEN decision ELSE CAST(:decision AS jsonb) END, "
                        "agent_run_id = COALESCE(CAST(:agent AS VARCHAR), agent_run_id), "
                        "deadline_at = CASE WHEN CAST(:set_deadline AS BOOLEAN) THEN CAST(:deadline AS TIMESTAMPTZ) "
                        "ELSE deadline_at END, attempts = attempts + :delta, "
                        "started_at = COALESCE(started_at, CURRENT_TIMESTAMP) "
                        "WHERE id = :id AND finished_at IS NULL AND (:delta = 0 OR attempts < max_attempts) "
                        "RETURNING *"
                    ),
                    {
                        "id": step_run_id,
                        "state": state,
                        "keep": keep_decision,
                        "decision": json.dumps(decision) if decision is not None else None,
                        "agent": agent_run_id,
                        "set_deadline": set_deadline,
                        "deadline": deadline_at,
                        "delta": attempts_delta,
                    },
                )
                .mappings()
                .first()
            )
        return _row(row)

    def finish_step(
        self,
        root_run_id: str,
        step_run_id: str,
        state: str,
        decision: dict[str, Any] | None,
        output: Any,
        *,
        fence: Fence | None,
        in_txn: Callable[[Connection], None] | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            done = finish_step_in(conn, step_run_id, state, decision, output)
            if done and in_txn is not None:
                in_txn(conn)
        return done

    def get_step(self, step_run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text("SELECT * FROM workflow_step_runs WHERE id = :id"), {"id": step_run_id})
                .mappings()
                .first()
            )

    def finalize_cancel(self, root_run_id: str, *, fence: Fence | None) -> list[str]:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            ids = list(
                conn.execute(
                    sa.text(
                        "UPDATE workflow_runs SET state = 'cancelled', finished_at = CURRENT_TIMESTAMP, "
                        "error = COALESCE(error, 'cancelled') WHERE root_run_id = :root "
                        "AND state <> ALL(CAST(:terminal AS VARCHAR[])) RETURNING id"
                    ),
                    {"root": root_run_id, "terminal": list(TERMINAL)},
                )
                .scalars()
                .all()
            )
            conn.execute(
                sa.text(
                    "UPDATE workflow_step_runs s SET state = CASE WHEN s.started_at IS NULL THEN 'skipped' "
                    "ELSE 'failed' END, decision = COALESCE(s.decision, CAST('{}' AS jsonb)) || "
                    "CAST('{\"cancelled\": true}' AS jsonb), finished_at = CURRENT_TIMESTAMP "
                    "FROM workflow_runs r WHERE r.id = s.run_id AND r.root_run_id = :root AND s.finished_at IS NULL"
                ),
                {"root": root_run_id},
            )
            conn.execute(
                sa.text(
                    "UPDATE workflow_invocations SET state = 'cancelled', updated_at = CURRENT_TIMESTAMP "
                    "WHERE root_run_id = :root AND state = 'planned'"
                ),
                {"root": root_run_id},
            )
        return ids
