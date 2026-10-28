from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.workflows.errors import WorkflowError, new_id
from src.workflows.locks import lock_workflow

EVENT_STARTED = "workflow_run.started"
EVENT_WAITING = "workflow_run.waiting"
EVENT_FINISHED = "workflow_run.finished"
EVENT_TYPES = (EVENT_STARTED, EVENT_WAITING, EVENT_FINISHED)
STALE_AFTER_DAYS = 7

_RUN_FACTS = (
    "SELECT r.artifact_id, r.id, r.state, r.trigger_kind, r.mode, r.started_at, r.finished_at, "
    "a.version_number, CURRENT_TIMESTAMP AS occurred_at, "
    "(SELECT count(*) FROM workflow_step_runs s JOIN workflow_runs c ON c.id = s.run_id "
    "WHERE c.root_run_id = r.id AND s.finished_at IS NOT NULL) AS steps_finished, "
    "(SELECT count(*) FROM workflow_approvals p WHERE p.root_run_id = r.id AND p.state = 'pending') "
    "+ (SELECT count(*) FROM workflow_human_tasks t WHERE t.root_run_id = r.id AND t.state = 'open') AS waiting "
    "FROM workflow_runs r JOIN workflow_activations a ON a.id = r.activation_id "
    "WHERE r.id = :root AND r.root_run_id = r.id"
)


class NotWorkflowOwner(WorkflowError):
    code = "not_owner"


def assert_owner_in(conn: Connection, artifact_id: str, expected_owner: str) -> None:
    lock_workflow(conn, artifact_id)
    owner = conn.execute(
        sa.text("SELECT owner_user_id FROM workflows WHERE artifact_id = :a"), {"a": artifact_id}
    ).scalar()
    if owner is None or owner != expected_owner:
        raise NotWorkflowOwner("only the workflow's owner manages its event address")


def drop_for_handover_in(conn: Connection, artifact_id: str) -> int:
    conn.execute(
        sa.text(
            "UPDATE workflow_event_outbox SET state = 'dropped', claim_token = NULL "
            "WHERE workflow_artifact_id = :a AND state = 'queued'"
        ),
        {"a": artifact_id},
    )
    result = conn.execute(
        sa.text("DELETE FROM workflow_event_webhooks WHERE workflow_artifact_id = :a"), {"a": artifact_id}
    )
    return int(result.rowcount or 0)


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def run_event_payload(facts: dict[str, Any], event_id: str, sequence: int, event_type: str) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "sequence": sequence,
        "type": event_type,
        "occurred_at": _iso(facts["occurred_at"]),
        "workflow_artifact_id": facts["artifact_id"],
        "version": facts["version_number"],
        "run_id": facts["id"],
        "state": facts["state"],
        "trigger_kind": facts["trigger_kind"],
        "mode": facts["mode"],
        "started_at": _iso(facts["started_at"]),
        "finished_at": _iso(facts["finished_at"]),
        "counts": {"steps_finished": int(facts["steps_finished"]), "waiting": int(facts["waiting"])},
    }


def enqueue_run_event_in(conn: Connection, root_run_id: str, event_type: str) -> str | None:
    hooked = conn.execute(
        sa.text(
            "SELECT 1 FROM workflow_event_webhooks w JOIN workflow_runs r ON r.artifact_id = w.workflow_artifact_id "
            "WHERE r.id = :root AND r.root_run_id = r.id AND r.mode = 'live' AND w.enabled"
        ),
        {"root": root_run_id},
    ).first()
    if hooked is None:
        return None
    from app.switches import switch_value

    if not switch_value("agent_workflows"):
        return None
    facts = conn.execute(sa.text(_RUN_FACTS), {"root": root_run_id}).mappings().first()
    if facts is None:
        return None
    sequence = conn.execute(
        sa.text(
            "INSERT INTO workflow_run_event_sequences (root_run_id, last_sequence) VALUES (:root, 1) "
            "ON CONFLICT (root_run_id) DO UPDATE SET last_sequence = workflow_run_event_sequences.last_sequence + 1 "
            "RETURNING last_sequence"
        ),
        {"root": root_run_id},
    ).scalar_one()
    event_id = new_id("evt")
    payload = run_event_payload(dict(facts), event_id, int(sequence), event_type)
    conn.execute(
        sa.text(
            "INSERT INTO workflow_event_outbox (id, event_id, workflow_artifact_id, root_run_id, sequence, type, "
            "payload, generation) SELECT :id, :event_id, workflow_artifact_id, :root, :sequence, :type, "
            "CAST(:payload AS jsonb), generation FROM workflow_event_webhooks WHERE workflow_artifact_id = :artifact"
        ),
        {
            "id": new_id("wfo"),
            "event_id": event_id,
            "artifact": facts["artifact_id"],
            "root": root_run_id,
            "sequence": sequence,
            "type": event_type,
            "payload": json.dumps(payload),
        },
    )
    return event_id


class WorkflowEventWebhooksPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get(self, artifact_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM workflow_event_webhooks WHERE workflow_artifact_id = :a"),
                    {"a": artifact_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def set_url(self, artifact_id: str, url: str, secret_enc: bytes, expected_owner: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            assert_owner_in(conn, artifact_id, expected_owner)
            conn.execute(
                sa.text(
                    "UPDATE workflow_event_outbox SET state = 'dropped', claim_token = NULL "
                    "WHERE workflow_artifact_id = :a AND state = 'queued'"
                ),
                {"a": artifact_id},
            )
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO workflow_event_webhooks (workflow_artifact_id, url, secret_enc, generation) "
                        "VALUES (:a, :url, :secret, nextval('workflow_event_webhook_generation_seq')) ON CONFLICT (workflow_artifact_id) DO UPDATE SET "
                        "url = EXCLUDED.url, secret_enc = EXCLUDED.secret_enc, enabled = true, "
                        "generation = nextval('workflow_event_webhook_generation_seq'), consecutive_failures = 0, "
                        "disabled_at = NULL, last_attempt_at = NULL, last_success_at = NULL, last_status = NULL, "
                        "last_error = NULL, updated_at = CURRENT_TIMESTAMP RETURNING *"
                    ),
                    {"a": artifact_id, "url": url, "secret": secret_enc},
                )
                .mappings()
                .one()
            )
        return dict(row)

    def _restamp_in(self, conn: Connection, artifact_id: str, generation: int) -> None:
        conn.execute(
            sa.text(
                "UPDATE workflow_event_outbox SET generation = :g, claim_token = NULL "
                "WHERE workflow_artifact_id = :a AND state = 'queued' "
                "AND (claim_token IS NULL OR next_attempt_at <= CURRENT_TIMESTAMP)"
            ),
            {"a": artifact_id, "g": generation},
        )

    def rotate_secret(self, artifact_id: str, secret_enc: bytes, expected_owner: str) -> bool:
        with self._engine.begin() as conn:
            assert_owner_in(conn, artifact_id, expected_owner)
            row = conn.execute(
                sa.text(
                    "UPDATE workflow_event_webhooks SET secret_enc = :secret, "
                    "generation = nextval('workflow_event_webhook_generation_seq'), "
                    "updated_at = CURRENT_TIMESTAMP WHERE workflow_artifact_id = :a RETURNING generation"
                ),
                {"a": artifact_id, "secret": secret_enc},
            ).first()
            if row is not None:
                self._restamp_in(conn, artifact_id, int(row[0]))
        return row is not None

    def remove(self, artifact_id: str, expected_owner: str) -> bool:
        with self._engine.begin() as conn:
            assert_owner_in(conn, artifact_id, expected_owner)
            conn.execute(
                sa.text(
                    "UPDATE workflow_event_outbox SET state = 'dropped', claim_token = NULL "
                    "WHERE workflow_artifact_id = :a AND state = 'queued'"
                ),
                {"a": artifact_id},
            )
            result = conn.execute(
                sa.text("DELETE FROM workflow_event_webhooks WHERE workflow_artifact_id = :a"), {"a": artifact_id}
            )
        return bool(result.rowcount)

    def reenable(self, artifact_id: str, expected_owner: str) -> bool:
        with self._engine.begin() as conn:
            assert_owner_in(conn, artifact_id, expected_owner)
            row = conn.execute(
                sa.text(
                    "UPDATE workflow_event_webhooks SET enabled = true, disabled_at = NULL, "
                    "consecutive_failures = 0, generation = nextval('workflow_event_webhook_generation_seq'), "
                    "last_error = NULL, updated_at = CURRENT_TIMESTAMP "
                    "WHERE workflow_artifact_id = :a RETURNING generation"
                ),
                {"a": artifact_id},
            ).first()
            if row is not None:
                self._restamp_in(conn, artifact_id, int(row[0]))
        return row is not None

    def health(self, artifact_id: str) -> dict[str, int]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT state, count(*) FROM workflow_event_outbox WHERE workflow_artifact_id = :a GROUP BY state"
                ),
                {"a": artifact_id},
            ).all()
        counts = {state: int(count) for state, count in rows}
        return {state: counts.get(state, 0) for state in ("queued", "delivered", "dead", "dropped")}

    def discard_stale(self) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_event_outbox SET state = 'dropped', claim_token = NULL WHERE state = 'queued' "
                    "AND created_at < CURRENT_TIMESTAMP - make_interval(days => :days)"
                ),
                {"days": STALE_AFTER_DAYS},
            )
        return int(result.rowcount or 0)

    def claim_next(self, lease_seconds: int, token: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE workflow_event_outbox o SET claim_token = :token, "
                        "next_attempt_at = CURRENT_TIMESTAMP + make_interval(secs => :lease) "
                        "WHERE o.id = (SELECT q.id FROM workflow_event_outbox q "
                        "JOIN workflow_event_webhooks w ON w.workflow_artifact_id = q.workflow_artifact_id "
                        "AND w.enabled WHERE q.state = 'queued' AND q.next_attempt_at <= CURRENT_TIMESTAMP "
                        "ORDER BY q.created_at, q.sequence LIMIT 1 FOR UPDATE OF q SKIP LOCKED) RETURNING o.*"
                    ),
                    {"lease": lease_seconds, "token": token},
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def begin_attempt(self, outbox_id: str, token: str) -> int | None:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE workflow_event_outbox o SET attempts = o.attempts + 1 FROM workflow_event_webhooks w "
                    "WHERE o.id = :id AND o.claim_token = :token AND o.state = 'queued' "
                    "AND w.workflow_artifact_id = o.workflow_artifact_id AND w.enabled "
                    "AND w.generation = o.generation RETURNING o.attempts"
                ),
                {"id": outbox_id, "token": token},
            ).first()
            if row is None:
                conn.execute(
                    sa.text(
                        "UPDATE workflow_event_outbox SET claim_token = NULL, "
                        "generation = COALESCE((SELECT w.generation FROM workflow_event_webhooks w "
                        "WHERE w.workflow_artifact_id = workflow_event_outbox.workflow_artifact_id), generation), "
                        "next_attempt_at = CURRENT_TIMESTAMP + interval '5 seconds' "
                        "WHERE id = :id AND claim_token = :token AND state = 'queued'"
                    ),
                    {"id": outbox_id, "token": token},
                )
        return int(row[0]) if row is not None else None

    def release(self, outbox_id: str, token: str, delay_seconds: int = 5) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE workflow_event_outbox SET claim_token = NULL, "
                    "generation = COALESCE((SELECT w.generation FROM workflow_event_webhooks w "
                    "WHERE w.workflow_artifact_id = workflow_event_outbox.workflow_artifact_id), generation), "
                    "next_attempt_at = CURRENT_TIMESTAMP + make_interval(secs => :delay) "
                    "WHERE id = :id AND claim_token = :token AND state = 'queued'"
                ),
                {"id": outbox_id, "token": token, "delay": delay_seconds},
            )

    def _mark_in(
        self,
        conn: Connection,
        sql: str,
        params: dict[str, Any],
        artifact_id: str | None,
        generation: int | None,
        *,
        ok: bool,
        status: int | None,
        error: str | None,
        max_failures: int,
    ) -> bool:
        settled = bool(conn.execute(sa.text(sql), params).rowcount)
        if not settled or artifact_id is None or generation is None:
            return settled
        if ok:
            conn.execute(
                sa.text(
                    "UPDATE workflow_event_webhooks SET consecutive_failures = 0, "
                    "last_attempt_at = CURRENT_TIMESTAMP, last_success_at = CURRENT_TIMESTAMP, "
                    "last_status = :status, last_error = NULL WHERE workflow_artifact_id = :a AND generation = :g"
                ),
                {"a": artifact_id, "g": generation, "status": status},
            )
        else:
            conn.execute(
                sa.text(
                    "UPDATE workflow_event_webhooks SET consecutive_failures = consecutive_failures + 1, "
                    "last_attempt_at = CURRENT_TIMESTAMP, last_status = :status, last_error = :error, "
                    "enabled = CASE WHEN consecutive_failures + 1 >= :max THEN false ELSE enabled END, "
                    "disabled_at = CASE WHEN consecutive_failures + 1 >= :max AND enabled "
                    "THEN CURRENT_TIMESTAMP ELSE disabled_at END "
                    "WHERE workflow_artifact_id = :a AND generation = :g"
                ),
                {"a": artifact_id, "g": generation, "status": status, "error": error, "max": max_failures},
            )
        return True

    def mark_delivered(
        self,
        outbox_id: str,
        token: str,
        status: int | None,
        artifact_id: str | None = None,
        generation: int | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            return self._mark_in(
                conn,
                "UPDATE workflow_event_outbox SET state = 'delivered', delivered_at = CURRENT_TIMESTAMP, "
                "last_status = :status, last_error = NULL, claim_token = NULL "
                "WHERE id = :id AND claim_token = :token AND state = 'queued'",
                {"id": outbox_id, "token": token, "status": status},
                artifact_id,
                generation,
                ok=True,
                status=status,
                error=None,
                max_failures=0,
            )

    def mark_retry(
        self,
        outbox_id: str,
        token: str,
        next_attempt_at: datetime,
        status: int | None,
        error: str,
        artifact_id: str | None = None,
        generation: int | None = None,
        max_failures: int = 1,
    ) -> bool:
        with self._engine.begin() as conn:
            return self._mark_in(
                conn,
                "UPDATE workflow_event_outbox SET next_attempt_at = :next, last_status = :status, "
                "last_error = :error, claim_token = NULL, "
                "generation = COALESCE((SELECT w.generation FROM workflow_event_webhooks w "
                "WHERE w.workflow_artifact_id = workflow_event_outbox.workflow_artifact_id), generation) "
                "WHERE id = :id AND claim_token = :token AND state = 'queued'",
                {"id": outbox_id, "token": token, "next": next_attempt_at, "status": status, "error": error},
                artifact_id,
                generation,
                ok=False,
                status=status,
                error=error,
                max_failures=max_failures,
            )

    def mark_dead(
        self,
        outbox_id: str,
        token: str,
        status: int | None,
        error: str,
        artifact_id: str | None = None,
        generation: int | None = None,
        max_failures: int = 1,
    ) -> bool:
        with self._engine.begin() as conn:
            return self._mark_in(
                conn,
                "UPDATE workflow_event_outbox SET state = 'dead', last_status = :status, last_error = :error, "
                "claim_token = NULL WHERE id = :id AND claim_token = :token AND state = 'queued'",
                {"id": outbox_id, "token": token, "status": status, "error": error},
                artifact_id,
                generation,
                ok=False,
                status=status,
                error=error,
                max_failures=max_failures,
            )

    def note_problem(self, artifact_id: str, generation: int, error: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE workflow_event_webhooks SET last_error = :error, last_attempt_at = CURRENT_TIMESTAMP "
                    "WHERE workflow_artifact_id = :a AND generation = :g"
                ),
                {"a": artifact_id, "g": generation, "error": error},
            )
