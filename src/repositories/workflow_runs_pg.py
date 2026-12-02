from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from src.repositories.workflow_engine_pg import OPEN_RUN_STATES, OpenRunExists
from src.repositories.workflow_event_webhooks_pg import EVENT_FINISHED, EVENT_STARTED, enqueue_run_event_in
from src.workflows import form as form_rules
from src.workflows.dsl import MAX_NESTING_DEPTH
from src.workflows.errors import (
    NEEDS_REACTIVATION,
    ActivationInactive,
    FormChanged,
    FormIdempotencyConflict,
    FormLimited,
    FormNotAvailable,
    NestingTooDeep,
    ReplayRefused,
    RerunRefused,
    RunCancelled,
    SeedNotAllowed,
    WorkflowPaused,
    new_id,
    paused_message,
)
from src.workflows.fence import Fence, assert_fence
from src.workflows.grants import ReplayGrant, SeedGrant
from src.workflows.locks import (
    activation_runs,
    chain_gates,
    chain_problem,
    lock_root,
    lock_workflow,
    require_root_of_run,
    root_of_run,
    run_chain_ids,
)

_TERMINAL = ("rejected", "failed", "cancelled", "succeeded")

_OPEN_SQL = "('queued', 'running', 'waiting_for_approval', 'blocked', 'outcome_unknown')"

STATUS_GROUP_SQL: dict[str, str] = {
    "running": f"(r.state IN ('queued', 'running') OR (r.state IN {_OPEN_SQL} AND r.cancel_requested_at IS NOT NULL))",
    "needs_you": "(r.state IN ('waiting_for_approval', 'blocked', 'outcome_unknown') AND r.cancel_requested_at IS NULL)",
    "failed": "r.state IN ('failed', 'rejected')",
    "stopped": "r.state = 'cancelled'",
    "finished": "r.state = 'succeeded'",
}


def last_live_finish_in(conn: Connection, artifact_id: str) -> datetime | None:
    return conn.execute(
        sa.text("SELECT last_finished_at FROM workflow_run_history WHERE artifact_id = :a"),
        {"a": artifact_id},
    ).scalar()


def refuse_concurrent_live_run(
    conn: Connection, activation: dict[str, Any], *, mode: str, trigger_kind: str, trigger_key: str | None
) -> None:
    if mode != "live" or not activation.get("schedule"):
        return
    if (
        trigger_key is not None
        and conn.execute(
            sa.text(
                "SELECT 1 FROM workflow_runs WHERE activation_id = :act AND trigger_kind = :kind AND trigger_key = :key"
            ),
            {"act": activation["id"], "kind": trigger_kind, "key": trigger_key},
        ).first()
    ):
        return
    if conn.execute(
        sa.text(
            "SELECT 1 FROM workflow_runs WHERE artifact_id = :a AND parent_run_id IS NULL AND mode = 'live' "
            "AND state = ANY(CAST(:states AS VARCHAR[])) LIMIT 1"
        ),
        {"a": activation["artifact_id"], "states": list(OPEN_RUN_STATES)},
    ).first():
        raise OpenRunExists("a run of this workflow is still open; it runs one at a time")


def _row(mapping: Any) -> dict[str, Any] | None:
    return dict(mapping) if mapping is not None else None


def refuse_rerun_of(source: Any) -> None:
    if source["parent_run_id"] is not None:
        raise RerunRefused("nested_run", "this run is nested in another; run that one again instead")
    if source["mode"] != "live":
        raise RerunRefused("test_run", "a test run is not run again; start a test from one of its steps instead")
    if source["state"] != "failed":
        raise RerunRefused("not_failed", "only a run that failed can be run again from its failed step")


_IN_FLIGHT_SQL = """
SELECT
  (SELECT count(*) FROM workflow_invocations
    WHERE root_run_id = :root AND state IN ('claimed', 'sent', 'outcome_unknown')) AS actions,
  (SELECT count(*) FROM workflow_job_links WHERE root_run_id = :root AND settled_at IS NULL) AS jobs,
  (SELECT count(*) FROM voice_outbound_calls
    WHERE root_run_id = :root AND state NOT IN ('done', 'failed', 'cancelled', 'ended', 'result_pending')) AS calls,
  (SELECT count(*) FROM workflow_step_runs s JOIN workflow_runs c ON c.id = s.run_id
    WHERE c.root_run_id = :root AND ((s.finished_at IS NULL AND s.started_at IS NOT NULL)
      OR (s.decision ->> 'stop_unconfirmed') = 'true')) AS steps,
  (SELECT count(*) FROM workflow_runs c WHERE c.root_run_id = :root AND c.state IN {open}) AS runs
"""


def in_flight_in(conn: Connection, root_run_id: str) -> str | None:
    row = conn.execute(sa.text(_IN_FLIGHT_SQL.replace("{open}", _OPEN_SQL)), {"root": root_run_id}).mappings().one()
    words = (
        ("actions", "an action whose outcome is not settled"),
        ("jobs", "a job that is still running"),
        ("calls", "a phone call that has not ended"),
        ("steps", "a step that has not stopped"),
        ("runs", "a nested run that is still open"),
    )
    for key, word in words:
        if row[key]:
            return word
    return None


class WorkflowRunsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def _runnable_activation(self, conn: Connection, activation_id: str, mode: str = "live") -> dict[str, Any]:
        artifact_id = conn.execute(
            sa.text("SELECT artifact_id FROM workflow_activations WHERE id = :id"), {"id": activation_id}
        ).scalar()
        if artifact_id is not None:
            lock_workflow(conn, artifact_id)
        row = (
            conn.execute(
                sa.text(
                    "SELECT a.id, a.artifact_id, a.owner_user_id, a.authority_epoch, a.state AS activation_state, "
                    "a.activated_at, w.authority_epoch AS current_epoch, w.paused_at, w.paused_reason, "
                    "v.definition->'trigger'->>'schedule' AS schedule FROM workflow_activations a "
                    "JOIN workflows w ON w.artifact_id = a.artifact_id "
                    "LEFT JOIN workflow_versions v ON v.artifact_id = a.artifact_id "
                    "AND v.version_number = a.version_number WHERE a.id = :id FOR SHARE OF w"
                ),
                {"id": activation_id},
            )
            .mappings()
            .first()
        )
        if row is not None and row["paused_at"] is not None:
            raise WorkflowPaused(paused_message(row["paused_reason"]))
        if row is not None and row["current_epoch"] != row["authority_epoch"]:
            raise ActivationInactive(NEEDS_REACTIVATION)
        if row is None or not activation_runs(row["activation_state"], mode):
            raise ActivationInactive("the activation is not active at the current authority epoch")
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
        input_value: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        return self._create_root_run(
            activation_id=activation_id,
            initiator_user_id=initiator_user_id,
            trigger_kind=trigger_kind,
            trigger_key=trigger_key,
            mode=mode,
            budget_cap_usd=budget_cap_usd,
            guard=guard,
            input_value=input_value,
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

    def create_version_test_run(
        self,
        *,
        artifact_id: str,
        version_number: int,
        expected_digest: str,
        expected_epoch: int,
        initiator_user_id: str,
        pins: dict[str, Any],
        execution_snapshot: dict[str, Any],
        disclosure: list[Any],
        trigger_key: str | None,
        budget_cap_usd: Decimal | None,
        input_value: dict[str, Any] | None,
    ) -> tuple[dict[str, Any], bool]:
        from src.repositories import workflow_activations_repo

        with self._engine.begin() as conn:
            lock_workflow(conn, artifact_id)
            existing: str | None = (
                conn.execute(
                    sa.text(
                        "SELECT r.id FROM workflow_runs r JOIN workflow_activations a ON a.id = r.activation_id "
                        "WHERE r.artifact_id = :a AND r.parent_run_id IS NULL AND r.trigger_kind = 'manual' "
                        "AND r.trigger_key = :key AND r.initiator_user_id = :by AND a.state = 'test' "
                        "AND a.version_number = :n"
                    ),
                    {"a": artifact_id, "key": trigger_key, "by": initiator_user_id, "n": version_number},
                ).scalar()
                if trigger_key is not None
                else None
            )
            run_id = existing
            if run_id is None:
                snapshot_id = workflow_activations_repo().insert_test_snapshot_in(
                    conn,
                    artifact_id=artifact_id,
                    version_number=version_number,
                    expected_digest=expected_digest,
                    started_by=initiator_user_id,
                    expected_epoch=expected_epoch,
                    pins=pins,
                    execution_snapshot=execution_snapshot,
                    disclosure=disclosure,
                )
                run_id = self.insert_root_run_in(
                    conn,
                    activation_id=snapshot_id,
                    initiator_user_id=initiator_user_id,
                    trigger_kind="manual",
                    trigger_key=trigger_key,
                    mode="test",
                    budget_cap_usd=budget_cap_usd,
                    input_value=input_value,
                )
        found = self.get(run_id)
        assert found is not None
        return found, existing is None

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
        rerun_of_run_id: str | None = None,
    ) -> str:
        run_id = new_id("wfr")
        activation = self._runnable_activation(conn, activation_id, mode)
        if guard is not None:
            guard(conn, activation)
        refuse_concurrent_live_run(conn, activation, mode=mode, trigger_kind=trigger_kind, trigger_key=trigger_key)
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
                "seeded_from_run_id, replayed_from_run_id, replay_context, rerun_of_run_id) VALUES (:id, :id, 0, "
                ":artifact_id, :activation_id, :owner, :initiator, :mode, :kind, :key, :epoch, :cap, :seeded, "
                ":replayed, CAST(:context AS jsonb), :rerun_of)"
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
                "rerun_of": rerun_of_run_id,
            },
        )
        copy_from = replayed_from or seed_run_id or rerun_of_run_id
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
        input_value: dict[str, Any] | None = None,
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
                    input_value=input_value,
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

    def create_rerun(
        self, *, source_run_id: str, actor_user_id: str, instance_admin: bool, budget_cap_usd: Decimal | None
    ) -> dict[str, Any]:
        from src.repositories import workflow_authority_repo

        authority = workflow_authority_repo()
        try:
            with self._engine.begin() as conn:
                artifact_id = conn.execute(
                    sa.text("SELECT artifact_id FROM workflow_runs WHERE id = :id"), {"id": source_run_id}
                ).scalar()
                if artifact_id is None:
                    raise RerunRefused("run_not_found", "no such run", 404)
                lock_workflow(conn, artifact_id)
                lock_root(conn, source_run_id)
                source = (
                    conn.execute(
                        sa.text(
                            "SELECT id, activation_id, parent_run_id, mode, state FROM workflow_runs "
                            "WHERE id = :id FOR UPDATE"
                        ),
                        {"id": source_run_id},
                    )
                    .mappings()
                    .one()
                )
                role = authority.actor_role_in(conn, artifact_id, actor_user_id, instance_admin=instance_admin)
                refuse_rerun_of(source)
                existing = self.rerun_of_in(conn, source_run_id)
                if existing is not None:
                    raise RerunRefused("already_rerun", "this run was already run again", run_id=existing)
                busy = in_flight_in(conn, source_run_id)
                if busy:
                    raise RerunRefused(
                        "source_in_flight",
                        f"this run still has {busy} in flight; wait until it settles, then run it again",
                    )
                run_id = self.insert_root_run_in(
                    conn,
                    activation_id=source["activation_id"],
                    initiator_user_id=actor_user_id,
                    trigger_kind="rerun",
                    trigger_key=None,
                    mode="live",
                    budget_cap_usd=budget_cap_usd,
                    rerun_of_run_id=source_run_id,
                )
                event_id = None
                if role == "deputy":
                    event_id = authority.record_deputy_event_in(
                        conn,
                        artifact_id=artifact_id,
                        deputy_user_id=actor_user_id,
                        action="rerun_failed",
                        run_id=run_id,
                        detail={"source_run_id": source_run_id},
                    )
        except IntegrityError:
            existing = self.rerun_of(source_run_id)
            if existing is None:
                raise
            raise RerunRefused("already_rerun", "this run was already run again", run_id=existing) from None
        created = self.get(run_id)
        assert created is not None
        return {"run": created, "role": role, "event_id": event_id}

    @staticmethod
    def rerun_of_in(conn: Connection, source_run_id: str) -> str | None:
        return conn.execute(
            sa.text("SELECT id FROM workflow_runs WHERE rerun_of_run_id = :id"), {"id": source_run_id}
        ).scalar()

    def rerun_of(self, source_run_id: str) -> str | None:
        with self._engine.connect() as conn:
            return self.rerun_of_in(conn, source_run_id)

    def rerun_in_flight(self, source_run_id: str) -> str | None:
        with self._engine.connect() as conn:
            return in_flight_in(conn, source_run_id)

    def create_form_run(
        self,
        *,
        artifact_id: str,
        activation_id: str,
        user_id: str,
        idempotency_key: str,
        input_value: dict[str, Any],
        schema_digest: str,
        budget_cap_usd: Decimal | None,
    ) -> tuple[str, bool]:
        trigger_key = f"form:{user_id}:{idempotency_key}"
        with self._engine.begin() as conn:
            lock_workflow(conn, artifact_id)
            active = (
                conn.execute(
                    sa.text(
                        "SELECT id, owner_user_id, pins FROM workflow_activations "
                        "WHERE artifact_id = :a AND state = 'active'"
                    ),
                    {"a": artifact_id},
                )
                .mappings()
                .first()
            )
            if active is None or active["id"] != activation_id:
                raise FormChanged("the form changed; reload it and submit again")
            self._runnable_activation(conn, activation_id)
            pinned = (active["pins"] or {}).get("form") or {}
            if pinned.get("schema_digest") != schema_digest:
                raise FormChanged("the form changed; reload it and submit again")
            submitting = (
                conn.execute(sa.text("SELECT active, kind FROM users WHERE id = :id"), {"id": user_id})
                .mappings()
                .first()
            )
            if (
                submitting is None
                or submitting["active"] is not True
                or submitting["kind"] != "human"
                or (user_id != active["owner_user_id"] and user_id not in (pinned.get("submitter_user_ids") or []))
            ):
                raise FormNotAvailable("no such form")
            earlier = (
                conn.execute(
                    sa.text(
                        "SELECT r.id, i.input FROM workflow_runs r "
                        "LEFT JOIN workflow_run_inputs i ON i.run_id = r.id "
                        "WHERE r.activation_id = :act AND r.trigger_kind = 'form' AND r.trigger_key = :key "
                        "AND r.parent_run_id IS NULL"
                    ),
                    {"act": activation_id, "key": trigger_key},
                )
                .mappings()
                .first()
            )
            if earlier is not None:
                if not isinstance(earlier["input"], dict) or form_rules.input_digest(
                    earlier["input"]
                ) != form_rules.input_digest(input_value):
                    raise FormIdempotencyConflict("this idempotency key was already used with a different input")
                return earlier["id"], False
            counts = (
                conn.execute(
                    sa.text(
                        "SELECT "
                        "count(*) FILTER (WHERE state = ANY(CAST(:open AS VARCHAR[])) AND initiator_user_id = :u) "
                        "AS user_open, "
                        "count(*) FILTER (WHERE state = ANY(CAST(:open AS VARCHAR[]))) AS workflow_open, "
                        "count(*) FILTER (WHERE created_at > CURRENT_TIMESTAMP - INTERVAL '1 hour' "
                        "AND initiator_user_id = :u) AS user_hour, "
                        "count(*) FILTER (WHERE created_at > CURRENT_TIMESTAMP - INTERVAL '1 hour') AS workflow_hour "
                        "FROM workflow_runs WHERE artifact_id = :a AND trigger_kind = 'form' "
                        "AND mode = 'live' AND parent_run_id IS NULL"
                    ),
                    {"a": artifact_id, "u": user_id, "open": list(OPEN_RUN_STATES)},
                )
                .mappings()
                .one()
            )
            retry = form_rules.RETRY_AFTER_SECONDS
            if counts["user_open"] >= form_rules.USER_OPEN_RUNS:
                raise FormLimited(
                    "too_many_open_runs",
                    f"you already have {form_rules.USER_OPEN_RUNS} submissions running; wait for one to finish",
                    retry,
                )
            if counts["workflow_open"] >= form_rules.WORKFLOW_OPEN_RUNS:
                raise FormLimited(
                    "too_many_open_runs",
                    f"this form already has {form_rules.WORKFLOW_OPEN_RUNS} submissions running; try again shortly",
                    retry,
                )
            if counts["user_hour"] >= form_rules.USER_RUNS_PER_HOUR:
                raise FormLimited(
                    "form_rate_limited",
                    f"you can submit this form {form_rules.USER_RUNS_PER_HOUR} times an hour",
                    retry,
                )
            if counts["workflow_hour"] >= form_rules.WORKFLOW_RUNS_PER_HOUR:
                raise FormLimited(
                    "form_rate_limited",
                    f"this form accepts {form_rules.WORKFLOW_RUNS_PER_HOUR} submissions an hour",
                    retry,
                )
            run_id = self.insert_root_run_in(
                conn,
                activation_id=activation_id,
                initiator_user_id=user_id,
                trigger_kind="form",
                trigger_key=trigger_key,
                mode="live",
                budget_cap_usd=budget_cap_usd,
                input_value=input_value,
            )
        return run_id, True

    def list_form_runs(self, artifact_id: str, user_id: str | None, limit: int = 50) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id, state, created_at, started_at, finished_at FROM workflow_runs "
                    "WHERE artifact_id = :a AND trigger_kind = 'form' AND mode = 'live' AND parent_run_id IS NULL "
                    "AND (CAST(:u AS VARCHAR) IS NULL OR initiator_user_id = :u) "
                    "ORDER BY created_at DESC, id DESC LIMIT :limit"
                ),
                {"a": artifact_id, "u": user_id, "limit": limit},
            ).mappings()
            return [dict(r) for r in rows]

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
                activation = self._runnable_activation(conn, activation_id, parent["mode"])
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

    def find_latest_by_trigger_family(
        self, activation_id: str, trigger_kind: str, trigger_key: str
    ) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        "SELECT * FROM workflow_runs WHERE activation_id = :a AND trigger_kind = :k "
                        "AND parent_run_id IS NULL AND (trigger_key = :key OR left(trigger_key, :n) = :prefix) "
                        "ORDER BY created_at DESC, id DESC LIMIT 1"
                    ),
                    {
                        "a": activation_id,
                        "k": trigger_kind,
                        "key": trigger_key,
                        "prefix": f"{trigger_key}:",
                        "n": len(trigger_key) + 1,
                    },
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

    def latest_live_runs(self, artifact_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not artifact_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT ON (artifact_id) id, artifact_id, state, cancel_requested_at, started_at, "
                    "finished_at, created_at FROM workflow_runs r "
                    "WHERE artifact_id = ANY(CAST(:ids AS VARCHAR[])) AND parent_run_id IS NULL AND mode = 'live' "
                    "AND activation_id = COALESCE((SELECT a.id FROM workflow_activations a "
                    "WHERE a.artifact_id = r.artifact_id AND a.state = 'active'), r.activation_id) "
                    "ORDER BY artifact_id, created_at DESC, id DESC"
                ),
                {"ids": list(artifact_ids)},
            ).mappings()
            return {str(r["artifact_id"]): dict(r) for r in rows}

    def live_overview(self, artifact_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not artifact_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "WITH live AS (SELECT id, artifact_id, state, started_at, created_at, finished_at "
                    "FROM workflow_runs WHERE artifact_id = ANY(CAST(:ids AS VARCHAR[])) "
                    "AND parent_run_id IS NULL AND mode = 'live'), "
                    "act AS (SELECT artifact_id, MAX(GREATEST(created_at, COALESCE(finished_at, created_at))) "
                    "AS activity_at FROM live GROUP BY artifact_id), "
                    "opn AS (SELECT DISTINCT ON (artifact_id) artifact_id, id, state, started_at, created_at "
                    f"FROM live WHERE state IN {_OPEN_SQL} ORDER BY artifact_id, created_at DESC, id DESC) "
                    "SELECT act.artifact_id, act.activity_at, opn.id AS open_id, opn.state AS open_state, "
                    "opn.started_at AS open_started_at, opn.created_at AS open_created_at "
                    "FROM act LEFT JOIN opn ON opn.artifact_id = act.artifact_id"
                ),
                {"ids": list(artifact_ids)},
            ).mappings()
            return {str(r["artifact_id"]): dict(r) for r in rows}

    def active_schedule_inputs(self, artifact_ids: list[str]) -> list[dict[str, Any]]:
        if not artifact_ids:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT a.id AS activation_id, a.artifact_id, a.activated_at, w.paused_at, "
                    "v.definition->'trigger' AS trigger, "
                    "(SELECT MAX(r.finished_at) FROM workflow_runs r WHERE r.artifact_id = a.artifact_id "
                    "AND r.parent_run_id IS NULL AND r.mode = 'live' AND r.finished_at IS NOT NULL) AS last_finished_at, "
                    "EXISTS (SELECT 1 FROM workflow_runs o WHERE o.artifact_id = a.artifact_id AND o.mode = 'live' "
                    f"AND o.parent_run_id IS NULL AND o.state IN {_OPEN_SQL}) AS has_open_live "
                    "FROM workflow_activations a JOIN workflows w ON w.artifact_id = a.artifact_id "
                    "JOIN workflow_versions v ON v.artifact_id = a.artifact_id AND v.version_number = a.version_number "
                    "WHERE a.state = 'active' AND a.artifact_id = ANY(CAST(:ids AS VARCHAR[]))"
                ),
                {"ids": list(artifact_ids)},
            ).mappings()
            return [dict(r) for r in rows]

    def started_schedule_slots(self, slots: list[tuple[str, str]]) -> set[tuple[str, str]]:
        if not slots:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT activation_id, trigger_key FROM workflow_runs WHERE trigger_kind = 'schedule' "
                    "AND parent_run_id IS NULL "
                    "AND (activation_id, trigger_key) IN (SELECT * FROM unnest(CAST(:acts AS VARCHAR[]), "
                    "CAST(:keys AS VARCHAR[])))"
                ),
                {"acts": [a for a, _ in slots], "keys": [k for _, k in slots]},
            ).all()
            return {(str(a), str(k)) for a, k in rows}

    @staticmethod
    def _root_filter(
        since: datetime | None, until: datetime | None, status_groups: tuple[str, ...] | None, mode: str | None
    ) -> tuple[str, dict[str, Any]]:
        clauses = ["r.artifact_id = :artifact_id", "r.parent_run_id IS NULL"]
        params: dict[str, Any] = {}
        if since is not None:
            clauses.append("r.created_at >= :since")
            params["since"] = since
        if until is not None:
            clauses.append("r.created_at < :until")
            params["until"] = until
        if mode is not None:
            clauses.append("r.mode = :mode")
            params["mode"] = mode
        if status_groups is not None:
            predicates = [STATUS_GROUP_SQL[g] for g in status_groups]
            clauses.append("(" + " OR ".join(predicates) + ")" if predicates else "FALSE")
        return " AND ".join(clauses), params

    def list_for_artifact(
        self,
        artifact_id: str,
        limit: int = 50,
        before: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        status_groups: tuple[str, ...] | None = None,
        mode: str | None = None,
        definition_version: int | None = None,
    ) -> list[dict[str, Any]]:
        where, params = self._root_filter(since, until, status_groups, mode)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT r.*, a.version_number AS definition_version FROM workflow_runs r "
                    "LEFT JOIN workflow_activations a ON a.id = r.activation_id "
                    f"WHERE {where} "
                    "AND (CAST(:definition_version AS INTEGER) IS NULL OR a.version_number = :definition_version) "
                    "AND (CAST(:before AS VARCHAR) IS NULL OR (r.created_at, r.id) < "
                    "(SELECT created_at, id FROM workflow_runs WHERE id = :before AND artifact_id = :artifact_id)) "
                    "ORDER BY r.created_at DESC, r.id DESC LIMIT :limit"
                ),
                {
                    **params,
                    "artifact_id": artifact_id,
                    "limit": limit,
                    "before": before,
                    "definition_version": definition_version,
                },
            ).mappings()
            return [dict(r) for r in rows]

    def summary_for_artifact(
        self,
        artifact_id: str,
        *,
        since: datetime,
        until: datetime,
        status_groups: tuple[str, ...] | None = None,
        mode: str | None = None,
        timeout_ms: int = 5000,
    ) -> dict[str, Any]:
        where, params = self._root_filter(since, until, status_groups, mode)
        statement = sa.text(
            f"WITH roots AS (SELECT r.id FROM workflow_runs r WHERE {where}), "
            "steps AS (SELECT COUNT(*) AS n FROM workflow_step_runs s JOIN workflow_runs t ON t.id = s.run_id "
            "WHERE t.root_run_id IN (SELECT id FROM roots) "
            "AND s.state IN ('running', 'waiting_for_approval', 'blocked', 'failed', 'succeeded') "
            "AND COALESCE(s.decision ->> 'seeded', 'false') <> 'true' "
            "AND COALESCE(s.decision ->> 'taken_over', 'false') <> 'true' "
            "AND s.step_path <> '__input' AND s.step_path NOT LIKE :iter_suffix), "
            "cost AS (SELECT "
            "COALESCE(SUM(CASE WHEN b.state = 'settled' THEN COALESCE(b.actual_usd, b.reserved_usd) ELSE 0 END), 0) "
            "AS settled, "
            "COALESCE(SUM(CASE WHEN b.state IN ('reserved', 'unknown') THEN b.reserved_usd ELSE 0 END), 0) AS reserved "
            "FROM workflow_budget_reservations b WHERE b.root_run_id IN (SELECT id FROM roots)) "
            "SELECT (SELECT COUNT(*) FROM roots) AS runs, steps.n AS steps_executed, cost.settled, cost.reserved, "
            "EXISTS (SELECT 1 FROM workflow_runs x WHERE x.artifact_id = :artifact_id AND x.parent_run_id IS NULL) "
            "AS has_runs FROM steps, cost"
        )
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))
            row = (
                conn.execute(statement, {**params, "artifact_id": artifact_id, "iter_suffix": "%:iter"})
                .mappings()
                .one()
            )
        return {
            "runs": int(row["runs"]),
            "steps_executed": int(row["steps_executed"]),
            "settled_usd": Decimal(row["settled"] or 0),
            "reserved_usd": Decimal(row["reserved"] or 0),
            "has_runs": bool(row["has_runs"]),
        }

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
