from __future__ import annotations

from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.repositories.workflow_engine_pg import OPEN_RUN_STATES
from src.workflows import jira_events
from src.workflows.errors import ActivationInactive, WorkflowError, WorkflowPaused, new_id
from src.workflows.locks import lock_workflow

PROVIDERS = ("agnes", "github", "linear", "jira")
DELIVERY_RETENTION_DAYS = 30
DEFAULT_RATE_LIMIT_PER_HOUR = 60
DEFAULT_MAX_CONCURRENT_RUNS = 3
MAX_RATE_LIMIT_PER_HOUR = 10_000
MAX_CONCURRENT_RUNS = 50

ACCEPTED = "accepted"
IGNORED = "ignored"
DUPLICATE = "duplicate"
RATE_LIMITED = "rate_limited"
REJECTED = "rejected"
UNKNOWN = "unknown"


class NotTriggerOwner(WorkflowError):
    code = "not_owner"


class TriggerNotDeclared(WorkflowError):
    code = "trigger_not_declared"


def assert_owner_in(conn: Connection, artifact_id: str, expected_owner: str) -> None:
    lock_workflow(conn, artifact_id)
    owner = conn.execute(
        sa.text("SELECT owner_user_id FROM workflows WHERE artifact_id = :a"), {"a": artifact_id}
    ).scalar()
    if owner is None or owner != expected_owner:
        raise NotTriggerOwner("only the workflow's owner manages its webhook trigger")


def drop_for_handover_in(conn: Connection, artifact_id: str) -> int:
    result = conn.execute(sa.text("DELETE FROM workflow_triggers WHERE workflow_artifact_id = :a"), {"a": artifact_id})
    return int(result.rowcount or 0)


def declares_webhook(definition: dict[str, Any] | None) -> bool:
    trigger = (definition or {}).get("trigger")
    return isinstance(trigger, dict) and trigger.get("webhook") is True


def _record(
    conn: Connection, artifact_id: str, outcome: str, dedupe_key: str | None, size_bytes: int, run_id: str | None
) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO workflow_trigger_deliveries (id, workflow_artifact_id, dedupe_key, outcome, run_id, "
            "size_bytes) VALUES (:id, :a, :key, :outcome, :run, :size)"
        ),
        {
            "id": new_id("wtd"),
            "a": artifact_id,
            "key": dedupe_key,
            "outcome": outcome,
            "run": run_id,
            "size": size_bytes,
        },
    )


def _load_trigger(
    conn: Connection, artifact_id: str, generation: int, size_bytes: int, provider: str
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    trigger = (
        conn.execute(
            sa.text(
                "SELECT t.enabled, t.generation, t.armed_by, t.provider, t.rate_limit_per_hour, "
                "t.max_concurrent_runs, w.owner_user_id, w.paused_at, "
                "(u.id IS NOT NULL AND u.active IS NOT FALSE) AS owner_active FROM workflow_triggers t "
                "JOIN workflows w ON w.artifact_id = t.workflow_artifact_id "
                "LEFT JOIN users u ON u.id = w.owner_user_id "
                "WHERE t.workflow_artifact_id = :a"
            ),
            {"a": artifact_id},
        )
        .mappings()
        .first()
    )
    if trigger is None or not trigger["enabled"] or trigger["armed_by"] != trigger["owner_user_id"]:
        return {}, {"outcome": UNKNOWN, "run_id": None}
    if trigger["generation"] != generation or trigger["provider"] != provider:
        _record(conn, artifact_id, REJECTED, None, size_bytes, None)
        return {}, {"outcome": UNKNOWN, "run_id": None}
    conn.execute(
        sa.text(
            "DELETE FROM workflow_trigger_deliveries WHERE workflow_artifact_id = :a "
            "AND received_at < CURRENT_TIMESTAMP - make_interval(days => :days)"
        ),
        {"a": artifact_id, "days": DELIVERY_RETENTION_DAYS},
    )
    return dict(trigger), None


def _over_limits(conn: Connection, artifact_id: str, trigger: dict[str, Any], size_bytes: int) -> dict[str, Any] | None:
    accepted = conn.execute(
        sa.text(
            "SELECT count(*) FROM workflow_trigger_deliveries WHERE workflow_artifact_id = :a "
            "AND outcome = 'accepted' AND received_at > CURRENT_TIMESTAMP - INTERVAL '1 hour'"
        ),
        {"a": artifact_id},
    ).scalar_one()
    if accepted >= trigger["rate_limit_per_hour"]:
        _record(conn, artifact_id, RATE_LIMITED, None, size_bytes, None)
        return {"outcome": RATE_LIMITED, "run_id": None, "limit": trigger["rate_limit_per_hour"]}
    open_runs = conn.execute(
        sa.text(
            "SELECT count(*) FROM workflow_runs WHERE artifact_id = :a AND mode = 'live' "
            "AND parent_run_id IS NULL AND state = ANY(CAST(:states AS VARCHAR[]))"
        ),
        {"a": artifact_id, "states": list(OPEN_RUN_STATES)},
    ).scalar_one()
    if open_runs >= trigger["max_concurrent_runs"]:
        _record(conn, artifact_id, REJECTED, None, size_bytes, None)
        return {"outcome": REJECTED, "run_id": None, "limit": trigger["max_concurrent_runs"]}
    return None


def _active_definition(conn: Connection, artifact_id: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.text(
                "SELECT a.id, v.definition FROM workflow_activations a "
                "JOIN workflow_versions v ON v.artifact_id = a.artifact_id "
                "AND v.version_number = a.version_number WHERE a.artifact_id = :a AND a.state = 'active'"
            ),
            {"a": artifact_id},
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


class WorkflowTriggersPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get(self, artifact_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM workflow_triggers WHERE workflow_artifact_id = :a"), {"a": artifact_id}
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def health(self, artifact_id: str) -> dict[str, Any]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT outcome, count(*) AS n FROM workflow_trigger_deliveries "
                    "WHERE workflow_artifact_id = :a AND received_at > CURRENT_TIMESTAMP - INTERVAL '24 hours' "
                    "GROUP BY outcome"
                ),
                {"a": artifact_id},
            ).all()
        counts = {r[0]: int(r[1]) for r in rows}
        with self._engine.connect() as conn:
            last = conn.execute(
                sa.text("SELECT max(received_at) FROM workflow_trigger_deliveries WHERE workflow_artifact_id = :a"),
                {"a": artifact_id},
            ).scalar()
        return {
            "accepted_24h": counts.get(ACCEPTED, 0),
            "ignored_24h": counts.get(IGNORED, 0),
            "rate_limited_24h": counts.get(RATE_LIMITED, 0),
            "rejected_24h": counts.get(REJECTED, 0),
            "last_delivery_at": last,
        }

    def arm(
        self,
        artifact_id: str,
        secret_enc: bytes,
        provider: str,
        rate_limit_per_hour: int,
        max_concurrent_runs: int,
        expected_owner: str,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            assert_owner_in(conn, artifact_id, expected_owner)
            definition = conn.execute(
                sa.text(
                    "SELECT v.definition FROM workflow_versions v WHERE v.artifact_id = :a "
                    "ORDER BY v.version_number DESC LIMIT 1"
                ),
                {"a": artifact_id},
            ).scalar()
            if provider == "jira":
                if jira_events.declared_event(definition) is None:
                    raise TriggerNotDeclared(
                        "the latest version does not declare `trigger: {event: {jira: issue_created, ...}}`"
                    )
            elif not declares_webhook(definition):
                raise TriggerNotDeclared("the latest version does not declare `trigger: {webhook: true}`")
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO workflow_triggers (workflow_artifact_id, secret_enc, generation, provider, armed_by, "
                        "rate_limit_per_hour, max_concurrent_runs) VALUES (:a, :secret, "
                        "nextval('workflow_trigger_generation_seq'), :provider, :by, :rate, :cap) "
                        "ON CONFLICT (workflow_artifact_id) DO UPDATE SET secret_enc = EXCLUDED.secret_enc, "
                        "generation = EXCLUDED.generation, "
                        "provider = EXCLUDED.provider, enabled = true, armed_by = EXCLUDED.armed_by, "
                        "armed_at = CURRENT_TIMESTAMP, rate_limit_per_hour = EXCLUDED.rate_limit_per_hour, "
                        "max_concurrent_runs = EXCLUDED.max_concurrent_runs, updated_at = CURRENT_TIMESTAMP "
                        "RETURNING *"
                    ),
                    {
                        "a": artifact_id,
                        "secret": secret_enc,
                        "provider": provider,
                        "by": expected_owner,
                        "rate": rate_limit_per_hour,
                        "cap": max_concurrent_runs,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def rotate_secret(self, artifact_id: str, secret_enc: bytes, expected_owner: str) -> bool:
        with self._engine.begin() as conn:
            assert_owner_in(conn, artifact_id, expected_owner)
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_triggers SET secret_enc = :secret, "
                    "generation = nextval('workflow_trigger_generation_seq'), updated_at = CURRENT_TIMESTAMP "
                    "WHERE workflow_artifact_id = :a"
                ),
                {"a": artifact_id, "secret": secret_enc},
            )
        return bool(result.rowcount)

    def disarm(self, artifact_id: str, expected_owner: str) -> bool:
        with self._engine.begin() as conn:
            assert_owner_in(conn, artifact_id, expected_owner)
            result = conn.execute(
                sa.text("DELETE FROM workflow_triggers WHERE workflow_artifact_id = :a"), {"a": artifact_id}
            )
        return bool(result.rowcount)

    def admit(
        self,
        artifact_id: str,
        *,
        dedupe_key: str,
        size_bytes: int,
        payload: dict[str, Any],
        generation: int,
        provider: str,
    ) -> dict[str, Any]:
        from src.repositories import workflow_runs_repo

        runs = workflow_runs_repo()
        with self._engine.begin() as conn:
            lock_workflow(conn, artifact_id)
            trigger, early = _load_trigger(conn, artifact_id, generation, size_bytes, provider)
            if early is not None:
                return early
            seen = conn.execute(
                sa.text(
                    "SELECT run_id FROM workflow_trigger_deliveries WHERE workflow_artifact_id = :a AND dedupe_key = :k"
                ),
                {"a": artifact_id, "k": dedupe_key},
            ).first()
            if seen is not None:
                return {"outcome": DUPLICATE, "run_id": seen[0]}
            active = _active_definition(conn, artifact_id)
            if (
                active is None
                or trigger["paused_at"] is not None
                or not trigger["owner_active"]
                or not declares_webhook(active["definition"])
            ):
                _record(conn, artifact_id, IGNORED, dedupe_key, size_bytes, None)
                return {"outcome": IGNORED, "run_id": None}
            over = _over_limits(conn, artifact_id, trigger, size_bytes)
            if over is not None:
                return over
            earlier = conn.execute(
                sa.text(
                    "SELECT id FROM workflow_runs WHERE activation_id = :act AND trigger_kind = 'webhook' "
                    "AND trigger_key = :k"
                ),
                {"act": active["id"], "k": dedupe_key},
            ).first()
            if earlier is not None:
                return {"outcome": DUPLICATE, "run_id": earlier[0]}
            usd = (active["definition"] or {}).get("budget", {}).get("usd")
            try:
                run_id = runs.insert_root_run_in(
                    conn,
                    activation_id=active["id"],
                    initiator_user_id=None,
                    trigger_kind="webhook",
                    trigger_key=dedupe_key,
                    mode="live",
                    budget_cap_usd=Decimal(str(usd)) if usd is not None else None,
                    input_value=payload,
                )
            except (WorkflowPaused, ActivationInactive):
                _record(conn, artifact_id, IGNORED, dedupe_key, size_bytes, None)
                return {"outcome": IGNORED, "run_id": None}
            _record(conn, artifact_id, ACCEPTED, dedupe_key, size_bytes, run_id)
        return {"outcome": ACCEPTED, "run_id": run_id}

    def admit_jira(
        self,
        artifact_id: str,
        *,
        facts: jira_events.IssueFacts,
        event_input: dict[str, Any],
        size_bytes: int,
        generation: int,
    ) -> dict[str, Any]:
        provider = "jira"
        from src.repositories import workflow_runs_repo

        runs = workflow_runs_repo()
        with self._engine.begin() as conn:
            lock_workflow(conn, artifact_id)
            trigger, early = _load_trigger(conn, artifact_id, generation, size_bytes, provider)
            if early is not None:
                return early
            active = _active_definition(conn, artifact_id)
            declared = jira_events.declared_event(active["definition"]) if active is not None else None
            if active is None or declared is None or trigger["paused_at"] is not None or not trigger["owner_active"]:
                _record(conn, artifact_id, IGNORED, None, size_bytes, None)
                return {"outcome": IGNORED, "run_id": None}
            if not jira_events.matches(declared, facts):
                _record(conn, artifact_id, IGNORED, None, size_bytes, None)
                return {"outcome": IGNORED, "run_id": None}
            key = jira_events.identity(declared, facts)
            seen = conn.execute(
                sa.text(
                    "SELECT run_id FROM workflow_trigger_deliveries "
                    "WHERE workflow_artifact_id = :a AND dedupe_key = :k AND outcome = 'accepted'"
                ),
                {"a": artifact_id, "k": key},
            ).first()
            if seen is None:
                seen = conn.execute(
                    sa.text(
                        "SELECT id FROM workflow_runs WHERE artifact_id = :a AND trigger_kind = 'webhook' "
                        "AND parent_run_id IS NULL AND trigger_key = :k ORDER BY created_at LIMIT 1"
                    ),
                    {"a": artifact_id, "k": key},
                ).first()
            if seen is not None:
                return {"outcome": DUPLICATE, "run_id": seen[0]}
            over = _over_limits(conn, artifact_id, trigger, size_bytes)
            if over is not None:
                return over
            usd = (active["definition"] or {}).get("budget", {}).get("usd")
            try:
                run_id = runs.insert_root_run_in(
                    conn,
                    activation_id=active["id"],
                    initiator_user_id=None,
                    trigger_kind="webhook",
                    trigger_key=key,
                    mode="live",
                    budget_cap_usd=Decimal(str(usd)) if usd is not None else None,
                    input_value=event_input,
                )
            except (WorkflowPaused, ActivationInactive):
                _record(conn, artifact_id, IGNORED, None, size_bytes, None)
                return {"outcome": IGNORED, "run_id": None}
            _record(conn, artifact_id, ACCEPTED, key, size_bytes, run_id)
        return {"outcome": ACCEPTED, "run_id": run_id}
