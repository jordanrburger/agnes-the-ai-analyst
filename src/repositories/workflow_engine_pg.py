from __future__ import annotations

import contextlib
import hashlib
import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.repositories.jobs_pg import WOKEN_WHILE_RUNNING
from src.repositories.workflow_event_webhooks_pg import EVENT_FINISHED, EVENT_STARTED, enqueue_run_event_in
from src.workflows.engine import telemetry
from src.workflows.errors import FEATURE_DISABLED, SWITCH_OFF_ERROR, WorkflowError, new_id
from src.workflows.fence import Fence, assert_fence
from src.workflows.locks import activation_replaced, chain_gates, chain_problem, lock_root, run_chain_ids

TERMINAL = ("rejected", "failed", "cancelled", "succeeded")
OPEN_RUN_STATES = ("queued", "running", "waiting_for_approval", "blocked", "outcome_unknown")
WATCHED_STATES = ("failed", "blocked", "outcome_unknown")
RUN_JOB_PREFIX = "workflow-run:"
CHANGED_WATCH_ITEM = (
    "(workflow_watch_items.outcome <> EXCLUDED.outcome OR workflow_watch_items.seen_error <> EXCLUDED.seen_error "
    "OR (workflow_watch_items.handled_at IS NOT NULL "
    "AND workflow_watch_items.last_seen_at < CURRENT_TIMESTAMP - interval '10 minutes'))"
)
REOPEN_WATCH_ITEM = (
    "(workflow_watch_items.outcome <> EXCLUDED.outcome OR (workflow_watch_items.handled_at IS NOT NULL AND "
    "(workflow_watch_items.last_seen_at < CURRENT_TIMESTAMP - interval '10 minutes' "
    "OR workflow_watch_items.seen_error <> EXCLUDED.seen_error)))"
)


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
            "UPDATE workflow_step_runs SET state = :state, decision = CASE WHEN jsonb_exists(decision, 'send_record') "
            "THEN COALESCE(CAST(:decision AS jsonb), '{}'::jsonb) || jsonb_build_object('send_record', "
            "decision -> 'send_record') ELSE CAST(:decision AS jsonb) END, "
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


def merge_step_decision_in(conn: Connection, step_run_id: str, patch: dict[str, Any]) -> None:
    conn.execute(
        sa.text(
            "UPDATE workflow_step_runs SET decision = COALESCE(decision, '{}'::jsonb) || CAST(:patch AS jsonb) "
            "WHERE id = :id AND finished_at IS NULL"
        ),
        {"id": step_run_id, "patch": json.dumps(patch)},
    )


class CancelPending(WorkflowError):
    code = "cancel_pending"


class AlreadyNotified(WorkflowError):
    code = "already_notified"


def cancel_requested_in(conn: Connection, root_run_id: str) -> bool:
    return (
        conn.execute(
            sa.text("SELECT cancel_requested_at IS NOT NULL FROM workflow_runs WHERE id = :id"), {"id": root_run_id}
        ).scalar()
        is True
    )


class EventsBusy(WorkflowError):
    code = "events_busy"


class EventsPartial(WorkflowError):
    code = "events_partial"


class OpenRunExists(WorkflowError):
    code = "run_already_open"


PENDING = "pending"
EVENT_LOCK_CLASS = 0x5746454B
WORKFLOW_EVENT_SOURCE = "workflow"
STEP_EVENT_SOURCE_PREFIX = "agnes:step:"


def step_event_source(step: str) -> str:
    return f"{STEP_EVENT_SOURCE_PREFIX}{step}"


def step_key_sources(step: str) -> tuple[str, tuple[str, ...]]:
    return step_event_source(step), (WORKFLOW_EVENT_SOURCE,)


def lock_source(source: str) -> str:
    return WORKFLOW_EVENT_SOURCE if source.startswith(STEP_EVENT_SOURCE_PREFIX) else source


def lock_event(conn: Connection, artifact_id: str, source: str, key: str) -> None:
    conn.execute(
        sa.text("SELECT pg_advisory_xact_lock(:class_id, hashtext(CAST(:key AS TEXT)))"),
        {"class_id": EVENT_LOCK_CLASS, "key": f"{artifact_id}|{lock_source(source)}|{key}"},
    )


def claim_events_in(
    conn: Connection, artifact_id: str, source: str, keys: list[str], owner: str, also: tuple[str, ...] = ()
) -> list[str]:
    mine: list[str] = []
    done: list[str] = []
    foreign: list[str] = []
    unique = sorted(set(keys))
    for scope, key in sorted({(lock_source(s), k) for s in (source, *also) for k in unique}):
        lock_event(conn, artifact_id, scope, key)
    for key in unique:
        params = {
            "a": artifact_id,
            "s": source,
            "k": key,
            "owner": owner,
            "p": PENDING,
            "sources": [source, *also],
            "also": list(also),
        }
        notified = conn.execute(
            sa.text(
                "SELECT bool_or(notified_at IS NOT NULL) FROM workflow_event_revisions WHERE artifact_id = :a "
                "AND source = ANY(CAST(:sources AS VARCHAR[])) AND event_key = :k AND revision = ''"
            ),
            params,
        ).scalar()
        if notified:
            done.append(key)
            continue
        if (
            also
            and conn.execute(
                sa.text(
                    "SELECT 1 FROM workflow_event_revisions WHERE artifact_id = :a "
                    "AND source = ANY(CAST(:also AS VARCHAR[])) AND event_key = :k AND revision = :p "
                    "AND first_run_id IS DISTINCT FROM :owner LIMIT 1"
                ),
                params,
            ).first()
        ):
            foreign.append(key)
            continue
        inserted = conn.execute(
            sa.text(
                "INSERT INTO workflow_event_revisions (artifact_id, source, event_key, revision, first_run_id) "
                "VALUES (:a, :s, :k, :p, :owner) ON CONFLICT (artifact_id, source, event_key, revision) "
                "DO NOTHING RETURNING event_key"
            ),
            params,
        ).first()
        holder: str | None = owner
        if inserted is None:
            holder = conn.execute(
                sa.text(
                    "SELECT first_run_id FROM workflow_event_revisions WHERE artifact_id = :a AND source = :s "
                    "AND event_key = :k AND revision = :p"
                ),
                params,
            ).scalar()
        (mine if holder == owner else foreign).append(key)
    if keys and len(mine) == len(set(keys)):
        return mine
    if foreign:
        raise EventsBusy("another run is notifying some of these events")
    if done and not mine:
        raise AlreadyNotified("every event of this step was already notified")
    raise EventsPartial(f"{len(done)} of these events were already notified by another run")


def settle_pending_in(conn: Connection, owner: str, notified: bool) -> None:
    held = conn.execute(
        sa.text(
            "SELECT artifact_id, source, event_key FROM workflow_event_revisions "
            "WHERE revision = :p AND first_run_id = :owner ORDER BY artifact_id, source, event_key"
        ),
        {"p": PENDING, "owner": owner},
    ).all()
    for artifact_id, scope, event_key in sorted({(r[0], lock_source(r[1]), r[2]) for r in held}):
        lock_event(conn, artifact_id, scope, event_key)
    rows = conn.execute(
        sa.text(
            "DELETE FROM workflow_event_revisions WHERE revision = :p AND first_run_id = :owner "
            "RETURNING artifact_id, source, event_key"
        ),
        {"p": PENDING, "owner": owner},
    ).all()
    if not notified:
        return
    for artifact_id, source, event_key in rows:
        conn.execute(
            sa.text(
                "INSERT INTO workflow_event_revisions (artifact_id, source, event_key, revision, first_run_id, "
                "notified_at) VALUES (:a, :s, :k, '', :owner, CURRENT_TIMESTAMP) "
                "ON CONFLICT (artifact_id, source, event_key, revision) DO UPDATE SET "
                "notified_at = COALESCE(workflow_event_revisions.notified_at, CURRENT_TIMESTAMP)"
            ),
            {"a": artifact_id, "s": source, "k": event_key, "owner": owner},
        )


RETIRING_SQL = (
    "EXISTS (SELECT 1 FROM workflow_step_runs c WHERE c.run_id = s.run_id "
    "AND c.decision ->> 'phase' = 'retiring' "
    "AND starts_with(s.branch, c.branch || c.step_path || '~' || (c.decision ->> 'iteration') || '/'))"
)


def iteration_retiring_in(conn: Connection, step_run_id: str) -> bool:
    return bool(
        conn.execute(
            sa.text(f"SELECT {RETIRING_SQL} FROM workflow_step_runs s WHERE s.id = :id"), {"id": step_run_id}
        ).scalar()
    )


def cancel_planned_in(conn: Connection, root_run_id: str) -> None:
    conn.execute(
        sa.text(
            "UPDATE workflow_invocations SET state = 'cancelled', updated_at = CURRENT_TIMESTAMP "
            "WHERE root_run_id = :root AND state = 'planned'"
        ),
        {"root": root_run_id},
    )


def retire_in(conn: Connection, run_id: str, branch_prefix: str) -> dict[str, Any]:
    invocations = [
        dict(row)
        for row in conn.execute(
            sa.text(
                "SELECT i.id, i.state FROM workflow_invocations i "
                "JOIN workflow_step_runs s ON s.id = i.step_run_id "
                "WHERE s.run_id = :run AND starts_with(s.branch, :prefix) ORDER BY i.id"
            ),
            {"run": run_id, "prefix": branch_prefix},
        ).mappings()
    ]
    ids = [i["id"] for i in invocations]
    if ids:
        conn.execute(
            sa.text(
                "SELECT id FROM workflow_approvals WHERE invocation_id = ANY(CAST(:ids AS VARCHAR[])) "
                "AND state IN ('pending', 'approved') ORDER BY id FOR UPDATE"
            ),
            {"ids": ids},
        ).all()
        conn.execute(
            sa.text(
                "UPDATE workflow_approvals SET state = 'cancelled' "
                "WHERE invocation_id = ANY(CAST(:ids AS VARCHAR[])) AND state IN ('pending', 'approved')"
            ),
            {"ids": ids},
        )
        conn.execute(
            sa.text(
                "UPDATE workflow_invocations SET state = 'cancelled', updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ANY(CAST(:ids AS VARCHAR[])) AND state IN ('planned', 'failed')"
            ),
            {"ids": ids},
        )
    states = {
        row["id"]: row["state"]
        for row in conn.execute(
            sa.text("SELECT id, state FROM workflow_invocations WHERE id = ANY(CAST(:ids AS VARCHAR[]))"),
            {"ids": ids},
        ).mappings()
    }
    open_steps = _rows(
        conn.execute(
            sa.text(
                "SELECT s.*, r.mode, r.artifact_id, r.activation_id, r.owner_user_id, r.initiator_user_id, "
                "r.authority_epoch, r.depth, "
                "(SELECT i.id FROM workflow_invocations i WHERE i.step_run_id = s.id AND i.state = 'succeeded' "
                "LIMIT 1) AS accepted_invocation_id, "
                "(SELECT q.provider_ref FROM workflow_receipts q JOIN workflow_invocations i ON i.id = q.invocation_id "
                "WHERE i.step_run_id = s.id AND i.state = 'succeeded' ORDER BY q.recorded_at DESC LIMIT 1) "
                "AS accepted_ref "
                "FROM workflow_step_runs s JOIN workflow_runs r ON r.id = s.run_id "
                "WHERE s.run_id = :run AND starts_with(s.branch, :prefix) AND s.finished_at IS NULL "
                "ORDER BY s.id"
            ),
            {"run": run_id, "prefix": branch_prefix},
        )
    )
    return {
        "inflight": [i for i, state in states.items() if state in ("claimed", "sent")],
        "unknown": [i for i, state in states.items() if state == "outcome_unknown"],
        "open_steps": open_steps,
    }


class _Pinned:
    def __init__(self, conn: Connection):
        self._conn = conn

    def connect(self) -> Any:
        return contextlib.nullcontext(self._conn)


class WorkflowEnginePgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def snapshot(self, root_run_id: str, *, console: bool = False) -> dict[str, Any]:
        with self._engine.connect() as raw:
            conn = raw.execution_options(isolation_level="REPEATABLE READ")
            pinned = WorkflowEnginePgRepository(_Pinned(conn))  # type: ignore[arg-type]
            tree = pinned.tree(root_run_id)
            out: dict[str, Any] = {
                "tree": tree,
                "steps": pinned.steps_for_root(root_run_id),
                "invocations": pinned.invocations_for_root(root_run_id),
                "definition": pinned.definition_for(tree[0]["activation_id"]) if tree else None,
            }
            if console:
                out.update(pinned.console_rows(root_run_id))
            return out

    def console_rows(self, root_run_id: str) -> dict[str, Any]:
        from src.repositories.workflow_budget_pg import budget_totals_in

        with self._engine.connect() as conn:
            approvals = _rows(
                conn.execute(
                    sa.text(
                        "SELECT a.id, a.state, a.stage, a.created_at, a.decided_at, i.run_id, i.step_run_id "
                        "FROM workflow_approvals a JOIN workflow_invocations i ON i.id = a.invocation_id "
                        "WHERE a.root_run_id = :root ORDER BY a.created_at, a.id"
                    ),
                    {"root": root_run_id},
                )
            )
            tasks = _rows(
                conn.execute(
                    sa.text(
                        "SELECT id, state, run_id, step_run_id, created_at, answered_at "
                        "FROM workflow_human_tasks WHERE root_run_id = :root ORDER BY created_at, id"
                    ),
                    {"root": root_run_id},
                )
            )
            budget = budget_totals_in(conn, [root_run_id]).get(root_run_id)
        return {"approvals": approvals, "tasks": tasks, "budget": budget}

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text("SELECT * FROM workflow_runs WHERE id = :id"), {"id": run_id}).mappings().first()
            )

    def root_input(self, run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT input FROM workflow_run_inputs WHERE run_id = :id"), {"id": run_id}
            ).scalar()
        return value if isinstance(value, dict) else None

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

    def unknown_step_reservations_due(self, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT b.id, b.root_run_id, b.invocation_id, b.reserved_usd, b.created_at "
                        "FROM workflow_budget_reservations b JOIN workflow_runs r ON r.id = b.root_run_id "
                        "WHERE b.kind = 'step' AND b.state = 'unknown' AND b.invocation_id IS NOT NULL "
                        "AND r.state <> ALL(CAST(:open AS VARCHAR[])) "
                        "ORDER BY b.checked_at ASC NULLS FIRST, b.created_at LIMIT :limit"
                    ),
                    {"open": list(OPEN_RUN_STATES), "limit": limit},
                )
            )

    def mark_reservations_checked(self, ids: list[str]) -> None:
        if not ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE workflow_budget_reservations SET checked_at = CURRENT_TIMESTAMP "
                    "WHERE id = ANY(CAST(:ids AS VARCHAR[]))"
                ),
                {"ids": ids},
            )

    def wake_job(self, idempotency_key: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE jobs SET run_after = CASE WHEN status = 'queued' THEN NULL ELSE :woken END "
                    "WHERE idempotency_key = :key "
                    "AND ((status = 'queued' AND run_after IS NOT NULL) OR status = 'running')"
                ),
                {"key": idempotency_key, "woken": WOKEN_WHILE_RUNNING},
            )
        return bool(result.rowcount)

    def open_roots(self, page: int = 500) -> list[str]:
        found: list[str] = []
        after = ""
        while True:
            with self._engine.connect() as conn:
                batch = list(
                    conn.execute(
                        sa.text(
                            "SELECT r.id FROM workflow_runs r WHERE r.parent_run_id IS NULL AND r.id > :after "
                            "AND r.state = ANY(CAST(:states AS VARCHAR[])) AND (r.state <> 'outcome_unknown' OR "
                            "EXISTS (SELECT 1 FROM workflow_invocations i JOIN workflow_step_runs s "
                            "ON s.id = i.step_run_id WHERE i.root_run_id = r.id "
                            "AND i.state IN ('succeeded', 'failed') AND s.finished_at IS NULL)) "
                            "AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.idempotency_key = :job_prefix || r.id "
                            "AND j.status IN ('queued', 'running')) "
                            "ORDER BY r.id LIMIT :limit"
                        ),
                        {"states": list(OPEN_RUN_STATES), "limit": page, "after": after, "job_prefix": RUN_JOB_PREFIX},
                    )
                    .scalars()
                    .all()
                )
            found.extend(batch)
            if len(batch) < page:
                return found
            after = batch[-1]

    def proceed_problem(self, root_run_id: str, run_id: str, *, fence: Fence | None) -> str | None:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            gates = chain_gates(conn, run_chain_ids(conn, run_id))
            problem = chain_problem(gates)
            return "replaced" if problem == "authority" and activation_replaced(gates) else problem

    def observe_and_finish(
        self,
        root_run_id: str,
        step_run_id: str,
        *,
        artifact_id: str,
        source: str,
        keys: list[str],
        run_id: str,
        fence: Fence | None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            if cancel_requested_in(conn, root_run_id):
                raise CancelPending("a cancel is pending")
            existing = conn.execute(
                sa.text("SELECT finished_at, output FROM workflow_step_runs WHERE id = :id"), {"id": step_run_id}
            ).first()
            if existing is not None and existing[0] is not None:
                return dict(existing[1] or {})
            fresh: list[str] = []
            unchanged: list[str] = []
            for key in sorted(set(keys)):
                params = {"a": artifact_id, "s": source, "k": key, "run": run_id}
                inserted = conn.execute(
                    sa.text(
                        "INSERT INTO workflow_event_keys (artifact_id, source, event_key, revision, first_run_id, "
                        "last_run_id) VALUES (:a, :s, :k, '', :run, :run) ON CONFLICT DO NOTHING RETURNING event_key"
                    ),
                    params,
                ).first()
                conn.execute(
                    sa.text(
                        "INSERT INTO workflow_event_revisions (artifact_id, source, event_key, revision, first_run_id) "
                        "VALUES (:a, :s, :k, '', :run) ON CONFLICT DO NOTHING"
                    ),
                    params,
                )
                conn.execute(
                    sa.text(
                        "UPDATE workflow_event_keys SET last_seen_at = CURRENT_TIMESTAMP, last_run_id = :run "
                        "WHERE artifact_id = :a AND source = :s AND event_key = :k"
                    ),
                    params,
                )
                (fresh if inserted is not None else unchanged).append(key)
            output = {"keys": sorted(set(keys)), "new": fresh, "unchanged": unchanged}
            finished = finish_step_in(conn, step_run_id, "succeeded", {"observed": len(keys)}, output)
        if finished:
            telemetry.steps_finished(self, [step_run_id])
        return output

    def schedule_candidates(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT a.id AS activation_id, a.artifact_id, a.activated_at, a.owner_user_id, "
                        "v.definition->'trigger'->>'schedule' AS schedule, "
                        "v.definition->'trigger'->>'timezone' AS timezone, v.definition->'budget'->>'usd' AS budget_usd, "
                        "(SELECT h.last_finished_at FROM workflow_run_history h "
                        "WHERE h.artifact_id = a.artifact_id) AS last_finished_at, a.skipped_slot_at "
                        "FROM workflow_activations a "
                        "JOIN workflows w ON w.artifact_id = a.artifact_id "
                        "JOIN users u ON u.id = w.owner_user_id AND u.active IS NOT FALSE "
                        "JOIN workflow_versions v ON v.artifact_id = a.artifact_id "
                        "AND v.version_number = a.version_number WHERE a.state = 'active' AND w.paused_at IS NULL "
                        "AND v.definition->'trigger'->>'schedule' IS NOT NULL ORDER BY a.activated_at"
                    )
                )
            )

    def has_open_live_run(self, artifact_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM workflow_runs WHERE artifact_id = :a AND mode = 'live' "
                        "AND parent_run_id IS NULL AND state = ANY(CAST(:states AS VARCHAR[])) LIMIT 1"
                    ),
                    {"a": artifact_id, "states": list(OPEN_RUN_STATES)},
                ).first()
                is not None
            )

    def last_live_finish(self, artifact_id: str) -> datetime | None:
        from src.repositories.workflow_runs_pg import last_live_finish_in

        with self._engine.connect() as conn:
            return last_live_finish_in(conn, artifact_id)

    def inflight_attempts(self, root_run_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT a.id, a.state, a.invocation_id, a.worker, i.invocation_key, i.effect, i.retry, i.contract_name, "
                        "i.step_run_id "
                        "FROM workflow_attempts a JOIN workflow_invocations i ON i.id = a.invocation_id "
                        "WHERE i.root_run_id = :root AND a.state IN ('claimed', 'sent') ORDER BY a.claimed_at"
                    ),
                    {"root": root_run_id},
                )
            )

    def begin_tick(self, root_run_id: str, *, fence: Fence | None) -> int:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            lost = conn.execute(
                sa.text(
                    "UPDATE workflow_runs SET lost_ticks = lost_ticks + "
                    "CASE WHEN tick_started_at IS NULL THEN 0 ELSE 1 END, tick_started_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id AND parent_run_id IS NULL AND state <> ALL(CAST(:terminal AS VARCHAR[])) "
                    "RETURNING lost_ticks"
                ),
                {"id": root_run_id, "terminal": list(TERMINAL)},
            ).scalar()
        return int(lost or 0)

    def end_tick(self, root_run_id: str, *, completed: bool, fence: Fence | None) -> None:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            conn.execute(
                sa.text(
                    "UPDATE workflow_runs SET tick_started_at = NULL, "
                    "lost_ticks = CASE WHEN CAST(:completed AS BOOLEAN) THEN 0 ELSE lost_ticks END WHERE id = :id"
                ),
                {"id": root_run_id, "completed": completed},
            )

    def open_run_stats(self) -> dict[str, Any]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT state, COUNT(*) AS runs, "
                        "MIN(CASE WHEN state = 'blocked' THEN COALESCE(blocked_since, created_at) "
                        "ELSE created_at END) AS oldest "
                        "FROM workflow_runs WHERE parent_run_id IS NULL AND mode = 'live' "
                        "AND state = ANY(CAST(:states AS VARCHAR[])) GROUP BY state"
                    ),
                    {"states": list(OPEN_RUN_STATES)},
                )
                .mappings()
                .all()
            )
            unknown = conn.execute(
                sa.text(
                    "SELECT COUNT(*) FROM workflow_invocations i JOIN workflow_runs r ON r.id = i.run_id "
                    "WHERE i.state = 'outcome_unknown' AND r.mode = 'live'"
                )
            ).scalar()
        return {"runs": [dict(row) for row in rows], "unknown_outcomes": int(unknown or 0)}

    def open_roots_for(self, artifact_id: str) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(
                        "SELECT id FROM workflow_runs WHERE artifact_id = :a AND parent_run_id IS NULL "
                        "AND state = ANY(CAST(:states AS VARCHAR[]))"
                    ),
                    {"a": artifact_id, "states": list(OPEN_RUN_STATES)},
                )
                .scalars()
                .all()
            )

    def roots_pinned_to_activation(self, activation_id: str, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT root.* FROM workflow_runs root WHERE root.parent_run_id IS NULL "
                        "AND root.state = ANY(CAST(:states AS VARCHAR[])) AND root.cancel_requested_at IS NULL "
                        "AND EXISTS (SELECT 1 FROM workflow_runs r WHERE r.root_run_id = root.id "
                        "AND r.activation_id = :activation AND r.state = ANY(CAST(:states AS VARCHAR[]))) "
                        "ORDER BY root.created_at DESC, root.id DESC LIMIT :limit"
                    ),
                    {"activation": activation_id, "states": list(OPEN_RUN_STATES), "limit": limit},
                )
            )

    def wake_switched_off(self) -> int:
        with self._engine.begin() as conn:
            return conn.execute(
                sa.text(
                    "UPDATE jobs SET run_after = NULL WHERE status = 'queued' AND run_after IS NOT NULL "
                    "AND idempotency_key IN (SELECT :job_prefix || r.id FROM workflow_runs r "
                    "WHERE r.parent_run_id IS NULL AND r.state = 'blocked' AND r.error_code = :code)"
                ),
                {"job_prefix": RUN_JOB_PREFIX, "code": FEATURE_DISABLED},
            ).rowcount

    def record_skipped_slot(self, activation_id: str, slot: datetime, reason: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_activations SET skipped_slot_at = :slot, skipped_slot_reason = :reason, "
                    "skipped_slots = skipped_slots + 1 WHERE id = :id "
                    "AND (skipped_slot_at IS NULL OR skipped_slot_at < :slot)"
                ),
                {"id": activation_id, "slot": slot, "reason": reason},
            )
        return bool(result.rowcount)

    def run_job(self, root_run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT status, run_after, attempts, max_attempts, error, created_at, started_at "
                        "FROM jobs WHERE idempotency_key = :key AND status IN ('queued', 'running')"
                    ),
                    {"key": RUN_JOB_PREFIX + root_run_id},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        job = dict(row)
        due = job.pop("run_after")
        job["due_at"] = None if job["status"] == "running" or due == WOKEN_WHILE_RUNNING else due
        return job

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
                        "WITH RECURSIVE chain AS ("
                        "SELECT id, parent_run_id, artifact_id, activation_id, authority_epoch, state, cancel_requested_at, "
                        "mode FROM workflow_runs WHERE id = :run "
                        "UNION ALL SELECT p.id, p.parent_run_id, p.artifact_id, p.activation_id, p.authority_epoch, "
                        "p.state, p.cancel_requested_at, p.mode "
                        "FROM workflow_runs p JOIN chain c ON p.id = c.parent_run_id) "
                        "SELECT r.state AS run_state, r.cancel_requested_at AS run_cancel, "
                        "r.authority_epoch AS run_epoch, r.mode AS mode, root.state AS root_state, "
                        "root.cancel_requested_at AS root_cancel, "
                        "(SELECT COALESCE(bool_or(w.paused_at IS NOT NULL), FALSE) FROM chain c "
                        "JOIN workflows w ON w.artifact_id = c.artifact_id) AS workflow_paused, "
                        "(SELECT COALESCE(bool_or(w.authority_epoch <> c.authority_epoch), FALSE) FROM chain c "
                        "JOIN workflows w ON w.artifact_id = c.artifact_id) AS epoch_moved, "
                        "(SELECT COALESCE(bool_or(NOT (a.state = 'active' OR (a.state = 'test' AND c.mode = 'test')) "
                        "OR a.authority_epoch <> c.authority_epoch), FALSE) "
                        "FROM chain c JOIN workflow_activations a ON a.id = c.activation_id) AS activation_inactive, "
                        "(SELECT COALESCE(bool_or(c.cancel_requested_at IS NOT NULL OR c.state = 'cancelled'), FALSE) "
                        "FROM chain c) AS chain_cancelled, "
                        "s.state AS step_state, s.decision ->> 'open_attempt' AS open_attempt, "
                        "s.finished_at AS step_finished, " + RETIRING_SQL + " AS retiring "
                        "FROM workflow_runs r JOIN workflow_runs root ON root.id = r.root_run_id "
                        "JOIN workflow_step_runs s ON s.run_id = r.id AND s.id = :step WHERE r.id = :run"
                    ),
                    {"run": run_id, "step": step_run_id},
                )
                .mappings()
                .first()
            )

    def unknown_step_reservations(self, root_run_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT id, invocation_id, reserved_usd FROM workflow_budget_reservations WHERE root_run_id = :root "
                        "AND kind = 'step' AND state = 'unknown' AND invocation_id IS NOT NULL ORDER BY created_at"
                    ),
                    {"root": root_run_id},
                )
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

    def settle_pending(self, owner: str, notified: bool, *, fence: Fence | None) -> None:
        with self._engine.begin() as conn:
            assert_fence(conn, fence)
            settle_pending_in(conn, owner, notified)

    def invocation_exists(self, root_run_id: str, invocation_key: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text("SELECT 1 FROM workflow_invocations WHERE root_run_id = :r AND invocation_key = :k"),
                    {"r": root_run_id, "k": invocation_key},
                ).first()
                is not None
            )

    def unconfirmed_stops(self, root_run_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM workflow_step_runs s JOIN workflow_runs r ON r.id = s.run_id "
                        "WHERE r.root_run_id = :r AND s.decision->>'stop_unconfirmed' = 'true' LIMIT 1"
                    ),
                    {"r": root_run_id},
                ).first()
                is not None
            )

    def withdraw_attempt(self, root_run_id: str, attempt_id: str, *, fence: Fence | None) -> bool:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            attempt = (
                conn.execute(
                    sa.text(
                        "SELECT a.invocation_id FROM workflow_attempts a WHERE a.id = :id "
                        "AND a.state IN ('claimed', 'sent') AND NOT EXISTS "
                        "(SELECT 1 FROM workflow_receipts q WHERE q.attempt_id = a.id) FOR UPDATE"
                    ),
                    {"id": attempt_id},
                )
                .mappings()
                .first()
            )
            if attempt is None:
                return False
            conn.execute(
                sa.text(
                    "UPDATE workflow_approvals SET state = 'approved', consumed_at = NULL, "
                    "consumed_by_attempt_id = NULL WHERE consumed_by_attempt_id = :id AND state = 'consumed'"
                ),
                {"id": attempt_id},
            )
            conn.execute(sa.text("DELETE FROM workflow_attempts WHERE id = :id"), {"id": attempt_id})
            conn.execute(
                sa.text(
                    "UPDATE workflow_step_runs SET attempts = GREATEST(attempts - 1, 0) WHERE id = "
                    "(SELECT step_run_id FROM workflow_invocations WHERE id = :inv)"
                ),
                {"inv": attempt["invocation_id"]},
            )
            conn.execute(
                sa.text(
                    "UPDATE workflow_invocations SET state = 'planned', updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"id": attempt["invocation_id"]},
            )
            settle_pending_in(conn, attempt["invocation_id"], False)
        return True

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
        error_code: str | None = None,
        clear_error: bool = False,
        fence: Fence | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            first_start = (
                to_state == "running"
                and run_id == root_run_id
                and conn.execute(
                    sa.text("SELECT started_at IS NULL FROM workflow_runs WHERE id = :id"), {"id": run_id}
                ).scalar()
                is True
            )
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_runs SET state = CAST(:to AS VARCHAR), "
                    "error = CASE WHEN CAST(:clear AS BOOLEAN) THEN CAST(:error AS TEXT) "
                    "ELSE COALESCE(CAST(:error AS TEXT), error) END, "
                    "error_code = CASE WHEN CAST(:to AS VARCHAR) IN ('failed', 'blocked') THEN CAST(:code AS VARCHAR) "
                    "WHEN CAST(:clear AS BOOLEAN) THEN NULL ELSE error_code END, "
                    "error_at = CASE WHEN CAST(:to AS VARCHAR) IN ('failed', 'blocked', 'outcome_unknown') "
                    "THEN CURRENT_TIMESTAMP WHEN CAST(:clear AS BOOLEAN) THEN NULL ELSE error_at END, "
                    "started_at = CASE WHEN CAST(:to AS VARCHAR) = 'running' THEN COALESCE(started_at, CURRENT_TIMESTAMP) "
                    "ELSE started_at END, "
                    "finished_at = CASE WHEN CAST(:to AS VARCHAR) = ANY(CAST(:terminal AS VARCHAR[])) "
                    "THEN CURRENT_TIMESTAMP ELSE finished_at END, "
                    "blocked_since = CASE WHEN CAST(:to AS VARCHAR) = 'blocked' THEN CASE WHEN blocked_since IS NOT NULL "
                    "AND blocked_code IS NOT DISTINCT FROM CAST(:code AS VARCHAR) THEN blocked_since "
                    "ELSE CURRENT_TIMESTAMP END "
                    "WHEN CAST(:to AS VARCHAR) = 'running' AND state = 'blocked' THEN blocked_since ELSE NULL END, "
                    "blocked_code = CASE WHEN CAST(:to AS VARCHAR) = 'blocked' THEN CAST(:code AS VARCHAR) "
                    "WHEN CAST(:to AS VARCHAR) = 'running' AND state = 'blocked' THEN blocked_code ELSE NULL END, "
                    "previous_success_at = CASE WHEN CAST(:to AS VARCHAR) = 'running' AND started_at IS NULL "
                    "THEN (SELECT h.last_succeeded_at FROM workflow_run_history h "
                    "WHERE h.artifact_id = workflow_runs.artifact_id) ELSE previous_success_at END, "
                    "previous_success_recorded = previous_success_recorded "
                    "OR (CAST(:to AS VARCHAR) = 'running' AND started_at IS NULL) "
                    "WHERE id = :id AND state = ANY(CAST(:from AS VARCHAR[])) "
                    "AND (CAST(:to AS VARCHAR) NOT IN ('running', 'succeeded', 'failed', 'rejected') "
                    "OR cancel_requested_at IS NULL)"
                ),
                {
                    "id": run_id,
                    "to": to_state,
                    "error": error,
                    "code": error_code,
                    "clear": clear_error,
                    "from": list(from_states),
                    "terminal": list(TERMINAL),
                },
            )
            if (
                result.rowcount
                and run_id == root_run_id
                and to_state in WATCHED_STATES
                and not (to_state == "blocked" and error == SWITCH_OFF_ERROR)
            ):
                from app.auth.system_users import AGNES_INSTANCE_USER_EMAIL
                from src.service_accounts import SYSTEM_IDENTITY_KIND

                conn.execute(
                    sa.text(
                        (
                            "INSERT INTO workflow_watch_items (run_id, artifact_id, outcome, last_seen_at, seen_error) "
                            "SELECT id, artifact_id, CAST(:outcome AS VARCHAR), CURRENT_TIMESTAMP, "
                            "md5(COALESCE(error, '')) FROM workflow_runs WHERE id = :id AND mode = 'live' "
                            "AND NOT EXISTS (SELECT 1 FROM workflows w JOIN users u ON u.id = w.owner_user_id "
                            "WHERE w.artifact_id = workflow_runs.artifact_id AND u.email = :instance_email "
                            "AND u.kind = :system_kind) "
                            "ON CONFLICT (run_id) DO UPDATE SET outcome = EXCLUDED.outcome, "
                            "handled_at = CASE WHEN {reopen} THEN NULL ELSE workflow_watch_items.handled_at END, "
                            "batch_key = CASE WHEN {reopen} THEN NULL ELSE workflow_watch_items.batch_key END, "
                            "created_at = CASE WHEN {reopen} THEN CURRENT_TIMESTAMP "
                            "ELSE workflow_watch_items.created_at END, "
                            "generation = workflow_watch_items.generation + CASE WHEN {changed} THEN 1 ELSE 0 END, "
                            "last_seen_at = CURRENT_TIMESTAMP, seen_error = EXCLUDED.seen_error"
                        )
                        .replace("{reopen}", REOPEN_WATCH_ITEM)
                        .replace("{changed}", CHANGED_WATCH_ITEM)
                    ),
                    {
                        "id": run_id,
                        "outcome": to_state,
                        "instance_email": AGNES_INSTANCE_USER_EMAIL,
                        "system_kind": SYSTEM_IDENTITY_KIND,
                    },
                )
            if result.rowcount and run_id == root_run_id:
                if first_start:
                    enqueue_run_event_in(conn, root_run_id, EVENT_STARTED)
                elif to_state in TERMINAL:
                    enqueue_run_event_in(conn, root_run_id, EVENT_FINISHED)
        if result.rowcount and to_state in TERMINAL:
            telemetry.runs_finished(self, [run_id])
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
                        "decision = CASE WHEN CAST(:keep AS BOOLEAN) THEN decision "
                        "WHEN jsonb_exists(decision, 'send_record') OR jsonb_exists(decision, 'phone_pins') "
                        "THEN COALESCE(CAST(:decision AS jsonb), '{}'::jsonb) "
                        "|| CASE WHEN jsonb_exists(decision, 'send_record') "
                        "THEN jsonb_build_object('send_record', decision -> 'send_record') ELSE '{}'::jsonb END "
                        "|| CASE WHEN jsonb_exists(decision, 'phone_pins') "
                        "THEN jsonb_build_object('phone_pins', decision -> 'phone_pins') ELSE '{}'::jsonb END "
                        "ELSE CAST(:decision AS jsonb) END, "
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

    def merge_step_decision(
        self, root_run_id: str, step_run_id: str, patch: dict[str, Any], *, fence: Fence | None
    ) -> bool:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            row = conn.execute(
                sa.text(
                    "UPDATE workflow_step_runs SET decision = COALESCE(decision, '{}'::jsonb) || CAST(:patch AS jsonb) "
                    "WHERE id = :id AND finished_at IS NULL RETURNING id"
                ),
                {"id": step_run_id, "patch": json.dumps(patch)},
            ).first()
        return row is not None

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
        respect_cancel: bool = True,
        during_retirement: bool = False,
    ) -> bool:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            if respect_cancel and cancel_requested_in(conn, root_run_id):
                raise CancelPending("a cancel is pending")
            if not during_retirement and iteration_retiring_in(conn, step_run_id):
                return False
            done = finish_step_in(conn, step_run_id, state, decision, output)
            if done and in_txn is not None:
                in_txn(conn)
        if done:
            telemetry.steps_finished(self, [step_run_id])
        return done

    def step_spans(self, step_run_ids: list[str]) -> None:
        telemetry.steps_finished(self, step_run_ids)

    def run_span_rows(self, run_ids: list[str]) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT r.id, r.root_run_id, r.parent_run_id, r.depth, r.artifact_id, r.trigger_kind, "
                        "r.mode, r.state, r.started_at, r.finished_at, a.version_number FROM workflow_runs r "
                        "LEFT JOIN workflow_activations a ON a.id = r.activation_id "
                        "WHERE r.id = ANY(CAST(:ids AS VARCHAR[])) AND r.finished_at IS NOT NULL"
                    ),
                    {"ids": run_ids},
                )
            )

    def step_span_rows(self, step_run_ids: list[str]) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _rows(
                conn.execute(
                    sa.text(
                        "SELECT s.id, s.run_id, s.step_path, s.attempts, s.state, s.started_at, s.finished_at, "
                        "s.agent_run_id, r.root_run_id, r.parent_run_id, r.depth, r.artifact_id, r.trigger_kind, "
                        "r.mode, a.version_number FROM workflow_step_runs s JOIN workflow_runs r ON r.id = s.run_id "
                        "LEFT JOIN workflow_activations a ON a.id = r.activation_id "
                        "WHERE s.id = ANY(CAST(:ids AS VARCHAR[])) AND s.finished_at IS NOT NULL"
                    ),
                    {"ids": step_run_ids},
                )
            )

    def retire_iteration(
        self, root_run_id: str, run_id: str, branch_prefix: str, *, fence: Fence | None
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            return retire_in(conn, run_id, branch_prefix)

    def start_retirement(
        self,
        root_run_id: str,
        run_id: str,
        control_step_id: str,
        decision: dict[str, Any],
        branch_prefix: str,
        *,
        fence: Fence | None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            if cancel_requested_in(conn, root_run_id):
                raise CancelPending("a cancel is pending")
            conn.execute(
                sa.text(
                    "UPDATE workflow_step_runs SET state = 'running', decision = CAST(:decision AS jsonb), "
                    "started_at = COALESCE(started_at, CURRENT_TIMESTAMP) WHERE id = :id AND finished_at IS NULL"
                ),
                {"id": control_step_id, "decision": json.dumps(decision)},
            )
            return retire_in(conn, run_id, branch_prefix)

    def advance_iteration(
        self, root_run_id: str, control_step_id: str, decision: dict[str, Any], *, fence: Fence | None
    ) -> bool:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            if cancel_requested_in(conn, root_run_id):
                raise CancelPending("a cancel is pending")
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_step_runs SET state = 'running', decision = CAST(:decision AS jsonb), "
                    "started_at = COALESCE(started_at, CURRENT_TIMESTAMP) WHERE id = :id AND finished_at IS NULL"
                ),
                {"id": control_step_id, "decision": json.dumps(decision)},
            )
        return bool(result.rowcount)

    def accepted_write_before(
        self, root_run_id: str, run_id: str, step_path: str, block_prefix: str, before_iteration: int
    ) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        "SELECT s.iteration, s.output, i.id AS invocation_id, i.payload_hash "
                        "FROM workflow_step_runs s JOIN workflow_invocations i ON i.step_run_id = s.id "
                        "WHERE s.run_id = :run AND s.step_path = :path AND starts_with(s.branch, :prefix) "
                        "AND s.iteration < :before AND s.state = 'succeeded' AND i.state = 'succeeded' "
                        "AND i.root_run_id = :root ORDER BY s.iteration DESC LIMIT 1"
                    ),
                    {
                        "run": run_id,
                        "path": step_path,
                        "prefix": block_prefix,
                        "before": before_iteration,
                        "root": root_run_id,
                    },
                )
                .mappings()
                .first()
            )

    def get_step(self, step_run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text("SELECT * FROM workflow_step_runs WHERE id = :id"), {"id": step_run_id})
                .mappings()
                .first()
            )

    def cancel_planned_invocations(self, root_run_id: str, *, fence: Fence | None) -> None:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            cancel_planned_in(conn, root_run_id)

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
            step_ids = list(
                conn.execute(
                    sa.text(
                        "UPDATE workflow_step_runs s SET state = CASE WHEN s.started_at IS NULL THEN 'skipped' "
                        "ELSE 'failed' END, decision = COALESCE(s.decision, CAST('{}' AS jsonb)) || "
                        "CAST('{\"cancelled\": true}' AS jsonb), finished_at = CURRENT_TIMESTAMP "
                        "FROM workflow_runs r WHERE r.id = s.run_id AND r.root_run_id = :root "
                        "AND s.finished_at IS NULL RETURNING s.id"
                    ),
                    {"root": root_run_id},
                )
                .scalars()
                .all()
            )
            cancel_planned_in(conn, root_run_id)
            if root_run_id in ids:
                enqueue_run_event_in(conn, root_run_id, EVENT_FINISHED)
        telemetry.steps_finished(self, step_ids)
        telemetry.runs_finished(self, ids)
        return ids
