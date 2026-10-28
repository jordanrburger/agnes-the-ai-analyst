from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from src.repositories.workflow_event_webhooks_pg import EVENT_FINISHED, EVENT_STARTED, enqueue_run_event_in
from src.workflows.dsl import MAX_NESTING_DEPTH
from src.workflows.errors import (
    ActivationInactive,
    NestingTooDeep,
    ReplayRefused,
    RunCancelled,
    SeedNotAllowed,
    WorkflowPaused,
    new_id,
)
from src.workflows.fence import Fence, assert_fence
from src.workflows.grants import ReplayGrant, SeedGrant
from src.workflows.locks import (
    chain_gates,
    chain_problem,
    lock_root,
    lock_workflow,
    require_root_of_run,
    root_of_run,
    run_chain_ids,
)

_TERMINAL = ("rejected", "failed", "cancelled", "succeeded")


def _row(mapping: Any) -> dict[str, Any] | None:
    return dict(mapping) if mapping is not None else None


class WorkflowRunsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def _runnable_activation(self, conn: Connection, activation_id: str) -> dict[str, Any]:
        artifact_id = conn.execute(
            sa.text("SELECT artifact_id FROM workflow_activations WHERE id = :id"), {"id": activation_id}
        ).scalar()
        if artifact_id is not None:
            lock_workflow(conn, artifact_id)
        row = (
            conn.execute(
                sa.text(
                    "SELECT a.id, a.artifact_id, a.owner_user_id, a.authority_epoch, a.state AS activation_state, "
                    "w.authority_epoch AS current_epoch, w.paused_at FROM workflow_activations a "
                    "JOIN workflows w ON w.artifact_id = a.artifact_id WHERE a.id = :id FOR SHARE OF w"
                ),
                {"id": activation_id},
            )
            .mappings()
            .first()
        )
        if row is None or row["activation_state"] != "active" or row["current_epoch"] != row["authority_epoch"]:
            raise ActivationInactive("the activation is not active at the current authority epoch")
        if row["paused_at"] is not None:
            raise WorkflowPaused("the workflow is paused")
        return dict(row)

    def create_root_run(
        self,
        *,
        activation_id: str,
        initiator_user_id: str | None,
        trigger_kind: str,
        trigger_key: str | None,
        mode: str = "live",
        budget_cap_usd: Decimal | None = None,
        guard: Callable[[Connection, dict[str, Any]], None] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        return self._create_root_run(
            activation_id=activation_id,
            initiator_user_id=initiator_user_id,
            trigger_kind=trigger_kind,
            trigger_key=trigger_key,
            mode=mode,
            budget_cap_usd=budget_cap_usd,
            guard=guard,
        )

    def create_seeded_test_run(
        self, *, grant: SeedGrant, activation_id: str, seed_run_id: str, trigger_key: str
    ) -> tuple[dict[str, Any], bool]:
        if not isinstance(grant, SeedGrant):
            raise SeedNotAllowed("a seeded run needs a grant issued for the authenticated caller")
        return self._create_root_run(
            activation_id=activation_id,
            initiator_user_id=grant.reader_user_id,
            trigger_kind="rerun",
            trigger_key=trigger_key,
            mode="test",
            budget_cap_usd=None,
            seed_run_id=seed_run_id,
            grant=grant,
        )

    def create_replay_run(
        self,
        *,
        grant: ReplayGrant,
        activation_id: str,
        trigger_key: str,
        budget_cap_usd: Decimal | None,
        expected_activation_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        if not isinstance(grant, ReplayGrant):
            raise ReplayRefused("replay_not_allowed", "a replay needs a grant issued for the authenticated caller")
        return self._create_root_run(
            activation_id=activation_id,
            initiator_user_id=grant.reader_user_id,
            trigger_kind="replay",
            trigger_key=trigger_key,
            mode="test",
            budget_cap_usd=budget_cap_usd,
            replay_grant=grant,
            expected_activation_id=expected_activation_id,
        )

    def insert_root_run_in(
        self,
        conn: Connection,
        *,
        activation_id: str,
        initiator_user_id: str | None,
        trigger_kind: str,
        trigger_key: str | None,
        mode: str,
        budget_cap_usd: Decimal | None,
        seed_run_id: str | None = None,
        grant: SeedGrant | None = None,
        guard: Callable[[Connection, dict[str, Any]], None] | None = None,
        input_value: dict[str, Any] | None = None,
        replay_grant: ReplayGrant | None = None,
        expected_activation_id: str | None = None,
    ) -> str:
        run_id = new_id("wfr")
        activation = self._runnable_activation(conn, activation_id)
        if guard is not None:
            guard(conn, activation)
        replay_context: dict[str, Any] | None = None
        replayed_from: str | None = None
        if seed_run_id is not None and grant is not None:
            replay_context = self._check_seed(conn, seed_run_id, activation, grant)
        if replay_grant is not None:
            replay_context = self._check_replay(conn, activation, replay_grant, expected_activation_id)
            replayed_from = replay_grant.source_run_id
        conn.execute(
            sa.text(
                "INSERT INTO workflow_runs (id, root_run_id, depth, artifact_id, activation_id, owner_user_id, "
                "initiator_user_id, mode, trigger_kind, trigger_key, authority_epoch, budget_cap_usd, "
                "seeded_from_run_id, replayed_from_run_id, replay_context) VALUES (:id, :id, 0, :artifact_id, "
                ":activation_id, :owner, :initiator, :mode, :kind, :key, :epoch, :cap, :seeded, :replayed, "
                "CAST(:context AS jsonb))"
            ),
            {
                "id": run_id,
                "artifact_id": activation["artifact_id"],
                "activation_id": activation_id,
                "owner": activation["owner_user_id"],
                "initiator": initiator_user_id,
                "mode": mode,
                "kind": trigger_kind,
                "key": trigger_key,
                "epoch": activation["authority_epoch"],
                "cap": budget_cap_usd,
                "seeded": seed_run_id,
                "replayed": replayed_from,
                "context": json.dumps(replay_context) if replay_context is not None else None,
            },
        )
        copy_from = replayed_from or seed_run_id
        if copy_from is not None:
            conn.execute(
                sa.text(
                    "INSERT INTO workflow_run_inputs (run_id, input) "
                    "SELECT :id, input FROM workflow_run_inputs WHERE run_id = :seed"
                ),
                {"id": run_id, "seed": copy_from},
            )
        if input_value is not None:
            conn.execute(
                sa.text("INSERT INTO workflow_run_inputs (run_id, input) VALUES (:id, CAST(:input AS jsonb))"),
                {"id": run_id, "input": json.dumps(input_value)},
            )
        return run_id

    def _create_root_run(
        self,
        *,
        activation_id: str,
        initiator_user_id: str | None,
        trigger_kind: str,
        trigger_key: str | None,
        mode: str,
        budget_cap_usd: Decimal | None,
        seed_run_id: str | None = None,
        grant: SeedGrant | None = None,
        guard: Callable[[Connection, dict[str, Any]], None] | None = None,
        replay_grant: ReplayGrant | None = None,
        expected_activation_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        try:
            with self._engine.begin() as conn:
                run_id = self.insert_root_run_in(
                    conn,
                    activation_id=activation_id,
                    initiator_user_id=initiator_user_id,
                    trigger_kind=trigger_kind,
                    trigger_key=trigger_key,
                    mode=mode,
                    budget_cap_usd=budget_cap_usd,
                    seed_run_id=seed_run_id,
                    grant=grant,
                    guard=guard,
                    replay_grant=replay_grant,
                    expected_activation_id=expected_activation_id,
                )
        except IntegrityError:
            if trigger_key is None:
                raise
            existing = self.find_by_trigger(activation_id, trigger_kind, trigger_key)
            if existing is None:
                raise
            return existing, False
        created = self.get(run_id)
        assert created is not None
        return created, True

    @staticmethod
    def _check_seed(
        conn: Connection, seed_run_id: str, activation: dict[str, Any], grant: SeedGrant
    ) -> dict[str, Any] | None:
        seed = (
            conn.execute(
                sa.text("SELECT artifact_id, replay_context FROM workflow_runs WHERE id = :id FOR SHARE"),
                {"id": seed_run_id},
            )
            .mappings()
            .first()
        )
        if seed is None or seed["artifact_id"] != activation["artifact_id"] or grant.artifact_id != seed["artifact_id"]:
            raise SeedNotAllowed("the seed run belongs to another workflow")
        return seed["replay_context"]

    @staticmethod
    def _check_replay(
        conn: Connection, activation: dict[str, Any], grant: ReplayGrant, expected_activation_id: str | None
    ) -> dict[str, Any]:
        if activation["owner_user_id"] != grant.reader_user_id:
            raise ReplayRefused("not_owner", "only the workflow's owner starts a run", 403)
        if expected_activation_id is not None and expected_activation_id != activation["id"]:
            raise ReplayRefused("version_changed", "the workflow's active version changed; reload and retry", 409)
        source = (
            conn.execute(
                sa.text(
                    "SELECT id, artifact_id, parent_run_id, trigger_kind, started_at, created_at, replay_context "
                    "FROM workflow_runs WHERE id = :id FOR SHARE"
                ),
                {"id": grant.source_run_id},
            )
            .mappings()
            .first()
        )
        if source is None:
            raise ReplayRefused("run_not_found", "no such run", 404)
        if (
            source["artifact_id"] != activation["artifact_id"]
            or grant.artifact_id != source["artifact_id"]
            or source["parent_run_id"] is not None
        ):
            raise ReplayRefused("replay_not_allowed", "only a run of this workflow that was not nested can be replayed")
        if source["replay_context"] is not None:
            return dict(source["replay_context"])
        cutoff = source["started_at"] or source["created_at"]
        previous = conn.execute(
            sa.text(
                "SELECT MAX(finished_at) FROM workflow_runs WHERE artifact_id = :a AND parent_run_id IS NULL "
                "AND mode = 'live' AND state = 'succeeded' AND id <> :ex AND finished_at <= :started"
            ),
            {"a": source["artifact_id"], "ex": source["id"], "started": cutoff},
        ).scalar()
        return {
            "trigger_kind": source["trigger_kind"],
            "started_at": cutoff.isoformat(),
            "previous_success": previous.isoformat() if previous else None,
            "reconstructed": source["started_at"] is None,
        }

    def create_child_run(
        self,
        *,
        parent_run_id: str,
        parent_invocation_key: str,
        activation_id: str,
        fence: Fence | None = None,
    ) -> tuple[dict[str, Any], bool]:
        run_id = new_id("wfr")
        try:
            with self._engine.begin() as conn:
                child_artifact = conn.execute(
                    sa.text("SELECT artifact_id FROM workflow_activations WHERE id = :id"), {"id": activation_id}
                ).scalar()
                if child_artifact is None:
                    raise ActivationInactive("no such activation")
                lock_workflow(conn, child_artifact)
                parent_root = root_of_run(conn, parent_run_id)
                if parent_root is None:
                    raise ActivationInactive("no such parent run")
                lock_root(conn, parent_root)
                assert_fence(conn, fence)
                ancestors = chain_problem(chain_gates(conn, run_chain_ids(conn, parent_run_id)))
                if ancestors == "paused":
                    raise WorkflowPaused("the parent workflow or one of its parents is paused")
                if ancestors == "authority":
                    raise ActivationInactive("the parent run's authority epoch is no longer current")
                parent = (
                    conn.execute(
                        sa.text(
                            "SELECT id, root_run_id, depth, owner_user_id, mode, authority_epoch, initiator_user_id, "
                            "cancel_requested_at FROM workflow_runs WHERE id = :id FOR SHARE"
                        ),
                        {"id": parent_run_id},
                    )
                    .mappings()
                    .first()
                )
                if parent is None:
                    raise ActivationInactive("no such parent run")
                if parent["cancel_requested_at"] is not None:
                    raise RunCancelled("the parent run is being cancelled")
                if parent["depth"] + 1 > MAX_NESTING_DEPTH:
                    raise NestingTooDeep(f"workflows nest at most {MAX_NESTING_DEPTH} levels")
                activation = self._runnable_activation(conn, activation_id)
                if activation["owner_user_id"] != parent["owner_user_id"]:
                    raise ActivationInactive("a nested workflow has the same owner as its parent")
                conn.execute(
                    sa.text(
                        "INSERT INTO workflow_runs (id, root_run_id, parent_run_id, parent_invocation_key, depth, "
                        "artifact_id, activation_id, owner_user_id, initiator_user_id, mode, trigger_kind, "
                        "authority_epoch) VALUES (:id, :root, :parent, :key, :depth, :artifact_id, :activation_id, "
                        ":owner, :initiator, :mode, 'nested', :epoch)"
                    ),
                    {
                        "id": run_id,
                        "root": parent["root_run_id"],
                        "parent": parent_run_id,
                        "key": parent_invocation_key,
                        "depth": parent["depth"] + 1,
                        "artifact_id": activation["artifact_id"],
                        "activation_id": activation_id,
                        "owner": activation["owner_user_id"],
                        "initiator": parent["initiator_user_id"],
                        "mode": parent["mode"],
                        "epoch": activation["authority_epoch"],
                    },
                )
        except IntegrityError:
            existing = self.find_child(parent_run_id, parent_invocation_key)
            if existing is None:
                raise
            return existing, False
        created = self.get(run_id)
        assert created is not None
        return created, True

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text("SELECT * FROM workflow_runs WHERE id = :id"), {"id": run_id}).mappings().first()
            )

    def find_by_trigger(self, activation_id: str, trigger_kind: str, trigger_key: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        "SELECT * FROM workflow_runs WHERE activation_id = :a AND trigger_kind = :k "
                        "AND trigger_key = :key AND parent_run_id IS NULL"
                    ),
                    {"a": activation_id, "k": trigger_kind, "key": trigger_key},
                )
                .mappings()
                .first()
            )

    def find_child(self, parent_run_id: str, parent_invocation_key: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text("SELECT * FROM workflow_runs WHERE parent_run_id = :p AND parent_invocation_key = :k"),
                    {"p": parent_run_id, "k": parent_invocation_key},
                )
                .mappings()
                .first()
            )

    def list_for_artifact(self, artifact_id: str, limit: int = 50, before: str | None = None) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM workflow_runs WHERE artifact_id = :id AND parent_run_id IS NULL "
                    "AND (CAST(:before AS VARCHAR) IS NULL OR (created_at, id) < "
                    "(SELECT created_at, id FROM workflow_runs WHERE id = :before AND artifact_id = :id)) "
                    "ORDER BY created_at DESC, id DESC LIMIT :limit"
                ),
                {"id": artifact_id, "limit": limit, "before": before},
            ).mappings()
            return [dict(r) for r in rows]

    def transition(self, run_id: str, from_states: tuple[str, ...], to_state: str, error: str | None = None) -> bool:
        with self._engine.begin() as conn:
            root = root_of_run(conn, run_id)
            if root is None:
                return False
            lock_root(conn, root)
            first_start = (
                to_state == "running"
                and run_id == root
                and conn.execute(
                    sa.text("SELECT started_at IS NULL FROM workflow_runs WHERE id = :id"), {"id": run_id}
                ).scalar()
                is True
            )
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_runs SET state = CAST(:to AS VARCHAR), error = COALESCE(CAST(:error AS TEXT), error), "
                    "started_at = CASE WHEN CAST(:to AS VARCHAR) = 'running' THEN COALESCE(started_at, CURRENT_TIMESTAMP) "
                    "ELSE started_at END, "
                    "finished_at = CASE WHEN CAST(:to AS VARCHAR) = ANY(CAST(:terminal AS VARCHAR[])) THEN CURRENT_TIMESTAMP ELSE finished_at END "
                    "WHERE id = :id AND state = ANY(CAST(:from AS VARCHAR[])) "
                    "AND (CAST(:to AS VARCHAR) <> 'running' OR cancel_requested_at IS NULL)"
                ),
                {
                    "id": run_id,
                    "to": to_state,
                    "error": error,
                    "from": list(from_states),
                    "terminal": list(_TERMINAL),
                },
            )
            if result.rowcount and run_id == root:
                if first_start:
                    enqueue_run_event_in(conn, root, EVENT_STARTED)
                elif to_state in _TERMINAL:
                    enqueue_run_event_in(conn, root, EVENT_FINISHED)
        return bool(result.rowcount)

    def request_cancel(self, run_id: str) -> int:
        with self._engine.begin() as conn:
            root = root_of_run(conn, run_id)
            if root is None:
                return 0
            lock_root(conn, root)
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_runs SET cancel_requested_at = COALESCE(cancel_requested_at, CURRENT_TIMESTAMP) "
                    "WHERE root_run_id = (SELECT root_run_id FROM workflow_runs WHERE id = :id) "
                    "AND state <> ALL(CAST(:terminal AS VARCHAR[]))"
                ),
                {"id": run_id, "terminal": list(_TERMINAL)},
            )
            in_flight = conn.execute(
                sa.text(
                    "UPDATE workflow_attempts a SET state = 'unknown', finished_at = CURRENT_TIMESTAMP, "
                    "error = 'cancelled while in flight' FROM workflow_invocations i WHERE a.invocation_id = i.id "
                    "AND i.root_run_id = (SELECT root_run_id FROM workflow_runs WHERE id = :id) "
                    "AND a.state IN ('claimed', 'sent') RETURNING a.id, a.invocation_id"
                ),
                {"id": run_id},
            ).all()
            for attempt_id, invocation_id in in_flight:
                receipt_id = new_id("wfq")
                conn.execute(
                    sa.text(
                        "INSERT INTO workflow_receipts (id, invocation_id, attempt_id, state) "
                        "VALUES (:id, :inv, :attempt, 'unknown')"
                    ),
                    {"id": receipt_id, "inv": invocation_id, "attempt": attempt_id},
                )
                conn.execute(
                    sa.text(
                        "INSERT INTO workflow_receipt_events (receipt_id, seq, from_state, to_state, note) "
                        "VALUES (:id, 1, NULL, 'unknown', 'cancelled while in flight')"
                    ),
                    {"id": receipt_id},
                )
                conn.execute(
                    sa.text(
                        "UPDATE workflow_invocations SET state = 'outcome_unknown', updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = :id"
                    ),
                    {"id": invocation_id},
                )
        return int(result.rowcount or 0)

    def ensure_step_run(
        self, run_id: str, step_path: str, branch: str = "", iteration: int = 0, max_attempts: int = 1
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            lock_root(conn, require_root_of_run(conn, run_id))
            conn.execute(
                sa.text(
                    "INSERT INTO workflow_step_runs (id, run_id, step_path, invocation_key, branch, iteration, max_attempts) "
                    "VALUES (:id, :run, :path, :key, :branch, :iteration, :max_attempts) "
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

    @staticmethod
    def _lock_step(conn: Connection, step_run_id: str) -> None:
        run_id = conn.execute(
            sa.text("SELECT run_id FROM workflow_step_runs WHERE id = :id"), {"id": step_run_id}
        ).scalar()
        if run_id is not None:
            root = root_of_run(conn, run_id)
            if root is not None:
                lock_root(conn, root)

    def complete_step(
        self,
        step_run_id: str,
        state: str,
        decision: dict[str, Any] | None,
        output: dict[str, Any] | None,
        output_digest: str | None,
    ) -> bool:
        with self._engine.begin() as conn:
            self._lock_step(conn, step_run_id)
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_step_runs SET state = :state, decision = CAST(:decision AS jsonb), "
                    "output = CAST(:output AS jsonb), output_digest = :digest, finished_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id AND finished_at IS NULL"
                ),
                {
                    "id": step_run_id,
                    "state": state,
                    "decision": json.dumps(decision) if decision is not None else None,
                    "output": json.dumps(output) if output is not None else None,
                    "digest": output_digest,
                },
            )
        return bool(result.rowcount)

    def get_step_run(self, step_run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text("SELECT * FROM workflow_step_runs WHERE id = :id"), {"id": step_run_id})
                .mappings()
                .first()
            )

    def begin_step_attempt(self, step_run_id: str) -> int | None:
        with self._engine.begin() as conn:
            self._lock_step(conn, step_run_id)
            row = conn.execute(
                sa.text(
                    "UPDATE workflow_step_runs SET attempts = attempts + 1, state = 'running', "
                    "started_at = COALESCE(started_at, CURRENT_TIMESTAMP) "
                    "WHERE id = :id AND finished_at IS NULL AND attempts < max_attempts RETURNING attempts"
                ),
                {"id": step_run_id},
            ).first()
        return int(row[0]) if row else None

    def seed_output(self, run_id: str, invocation_key: str, *, grant: SeedGrant) -> dict[str, Any] | None:
        return self.seed_outputs(run_id, grant=grant).get(invocation_key)

    def seed_outputs(self, run_id: str, *, grant: SeedGrant) -> dict[str, Any]:
        if not isinstance(grant, SeedGrant):
            raise SeedNotAllowed("reading a seed run needs a grant issued for the authenticated caller")
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT s.invocation_key, s.output FROM workflow_runs r "
                    "JOIN workflow_step_runs s ON s.run_id = r.seeded_from_run_id "
                    "WHERE r.id = :run AND r.artifact_id = :artifact AND r.mode = 'test' "
                    "AND s.state = 'succeeded' AND s.output IS NOT NULL"
                ),
                {"run": run_id, "artifact": grant.artifact_id},
            )
            return {key: output for key, output in rows}
