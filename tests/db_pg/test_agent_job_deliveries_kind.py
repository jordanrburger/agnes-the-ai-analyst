from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine_at_head):
    from src.repositories.agent_job_protocol_pg import AgentJobProtocolPgRepository

    return AgentJobProtocolPgRepository(pg_engine_at_head)


def _seed(repo, destination_type="webhook", destination_id="wh_1", payload=None, attempts=0):
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agent_job_deliveries (id, job_id, event_id, destination_type, destination_id, "
                "payload_json, attempts, next_attempt_at) VALUES (:id, 'job_1', 'evt_1', :t, :d, :p, :a, :n)"
            ),
            {
                "id": f"d_{destination_id}",
                "t": destination_type,
                "d": destination_id,
                "p": json.dumps(payload or {"event": "job.completed", "event_id": "evt_1"}),
                "a": attempts,
                "n": datetime.now(UTC) - timedelta(seconds=1),
            },
        )
    return f"d_{destination_id}"


def _row(repo, delivery_id):
    with repo._engine.connect() as conn:
        return dict(
            conn.execute(sa.text("SELECT * FROM agent_job_deliveries WHERE id = :i"), {"i": delivery_id})
            .mappings()
            .one()
        )


def _run(repo, outcome):
    from app.worker.kinds_agent_job_deliveries import run_agent_job_deliveries

    seen = []

    def adapter(delivery):
        seen.append(delivery)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    result = run_agent_job_deliveries({}, repo=repo, adapters={"webhook": adapter, "watch_relay": adapter})
    return result, seen


def test_a_delivered_row_is_settled(repo):
    delivery_id = _seed(repo)
    result, seen = _run(repo, "delivered")
    assert result["delivered"] == 1
    assert seen[0]["payload_json"]["event_id"] == "evt_1"
    row = _row(repo, delivery_id)
    assert (row["status"], row["attempts"], row["claim_token"]) == ("delivered", 1, None)


def test_paused_delivery_preserves_attempt_budget_and_resumes_once(repo):
    delivery_id = _seed(repo, attempts=7)
    for _ in range(10):
        result, seen = _run(repo, "deferred")
        assert result["deferred"] == 1 and result["dead"] == 0
        row = _row(repo, delivery_id)
        assert (row["status"], row["attempts"], row["claim_token"]) == ("pending", 7, None)
        assert not repo.mark_delivered(delivery_id, seen[0]["claim_token"])
        with repo._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_job_deliveries SET next_attempt_at=now() WHERE id=:id"), {"id": delivery_id}
            )
    assert _run(repo, "delivered")[0]["delivered"] == 1
    assert _run(repo, "delivered")[0]["delivered"] == 0
    assert _row(repo, delivery_id)["status"] == "delivered"


def test_a_retry_backs_off(repo):
    from app.worker.kinds_agent_job_deliveries import backoff_seconds

    delivery_id = _seed(repo)
    result, _ = _run(repo, "retry")
    assert result["retry"] == 1
    row = _row(repo, delivery_id)
    assert row["status"] == "pending"
    assert row["next_attempt_at"] > datetime.now(UTC) + timedelta(seconds=backoff_seconds(1) - 5)
    assert row["last_error"] == "retry"
    assert _run(repo, "delivered")[1] == []


def test_an_adapter_exception_is_a_retry(repo):
    delivery_id = _seed(repo)
    result, _ = _run(repo, RuntimeError("boom"))
    assert result["retry"] == 1
    assert _row(repo, delivery_id)["last_error"] == "RuntimeError"


def test_a_permanent_failure_is_dead_at_once(repo):
    delivery_id = _seed(repo)
    result, _ = _run(repo, "permanent")
    assert result["dead"] == 1
    assert _row(repo, delivery_id)["status"] == "dead"


def test_the_last_attempt_is_dead(repo):
    from app.worker.kinds_agent_job_deliveries import MAX_ATTEMPTS

    delivery_id = _seed(repo, attempts=MAX_ATTEMPTS - 1)
    result, _ = _run(repo, "retry")
    assert result["dead"] == 1
    assert _row(repo, delivery_id)["status"] == "dead"


def test_a_crashed_delivery_lease_is_recovered(repo):
    delivery_id = _seed(repo)
    stale = repo.lease_due_deliveries(10, 60)[0]
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_job_deliveries SET lease_expires_at = :t"),
            {"t": datetime.now(UTC) - timedelta(seconds=1)},
        )
    result, _ = _run(repo, "delivered")
    assert result["delivered"] == 1
    assert repo.mark_dead(delivery_id, stale["claim_token"], "late") is False
    assert _row(repo, delivery_id)["status"] == "delivered"


def test_a_delivery_whose_worker_died_on_its_last_attempt_is_dead_not_sent_again(repo):
    from app.worker.kinds_agent_job_deliveries import MAX_ATTEMPTS

    delivery_id = _seed(repo, attempts=MAX_ATTEMPTS)
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_job_deliveries SET lease_expires_at = :t, claim_token = 'stale'"),
            {"t": datetime.now(UTC) - timedelta(seconds=1)},
        )
    result, seen = _run(repo, "delivered")
    assert seen == []
    assert result["delivered"] == 0
    row = _row(repo, delivery_id)
    assert row["status"] == "dead"
    assert row["attempts"] == MAX_ATTEMPTS


def test_kind_is_registered_on_the_light_lane_without_retry():
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import JOB_KINDS, LIGHT_LANE

    register_all_kinds()
    assert JOB_KINDS["agent-job-deliveries"].lane == LIGHT_LANE
    assert JOB_KINDS["agent-job-deliveries"].retry_in_seconds is None


def test_scheduler_row_runs_every_minute_on_postgres_only(monkeypatch):
    from services.scheduler.__main__ import _ENQUEUE_BODIES, build_jobs

    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    row = next(j for j in build_jobs() if j[0] == "agent-job-deliveries")
    assert row[1] == "every 1m"
    assert row[2] == "/api/jobs" and row[3] == "POST"
    assert row[5] == _ENQUEUE_BODIES["agent-job-deliveries"]
    assert _ENQUEUE_BODIES["agent-job-deliveries"] == {
        "kind": "agent-job-deliveries",
        "idempotency_key": "agent-job-deliveries",
    }
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    assert "agent-job-deliveries" not in {j[0] for j in build_jobs()}
