from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    from src.repositories.agent_job_protocol_pg import AgentJobProtocolPgRepository

    return AgentJobProtocolPgRepository(pg_engine)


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


def test_backoff_grows_and_is_capped():
    from app.worker.kinds_agent_job_deliveries import MAX_BACKOFF_S, backoff_seconds

    assert backoff_seconds(1) < backoff_seconds(2) < backoff_seconds(3)
    assert backoff_seconds(50) == MAX_BACKOFF_S


def test_webhook_adapter_sends_the_stored_notification(monkeypatch):
    from app.worker import kinds_agent_job_deliveries as k

    sent = []
    hooks = {"wh_1": {"id": "wh_1", "url": "https://hooks.example.com", "secret": "s", "active": True}}

    class Repo:
        def get(self, webhook_id):
            return hooks.get(webhook_id)

    monkeypatch.setattr("src.repositories.agent_webhooks_repo", lambda: Repo())
    monkeypatch.setattr("app.chat.webhook_delivery.deliver", lambda hook, payload: sent.append(payload) or True)
    delivery = {"destination_id": "wh_1", "payload_json": {"event": "job.completed", "event_id": "evt_1", "ts": "t"}}
    assert k.deliver_webhook(delivery) == "delivered"
    assert sent == [{"event": "job.completed", "event_id": "evt_1", "ts": "t"}]
    monkeypatch.setattr("app.chat.webhook_delivery.deliver", lambda hook, payload: False)
    assert k.deliver_webhook(delivery) == "retry"
    hooks["wh_1"]["active"] = False
    assert k.deliver_webhook(delivery) == "permanent"
    assert k.deliver_webhook({**delivery, "destination_id": "gone"}) == "permanent"


def test_watch_relay_adapter_returns_the_relay_outcome(monkeypatch):
    from app.worker import kinds_agent_job_deliveries as k

    channels = {"ch_1": {"id": "ch_1", "active": True}}
    relayed = []

    class Repo:
        def get_channel(self, channel_id):
            return channels.get(channel_id)

    monkeypatch.setattr("src.repositories.artifact_watches_repo", lambda: Repo())
    monkeypatch.setattr(
        "app.artifacts.watch_delivery.relay_agent_result_outcome", lambda payload: relayed.append(payload) or "retry"
    )
    delivery = {"destination_id": "ch_1", "payload_json": {"job_id": "job_1", "status": "completed"}}
    assert k.deliver_watch_relay(delivery) == "retry"
    assert relayed == [{"job_id": "job_1", "status": "completed", "channel_id": "ch_1"}]
    channels["ch_1"]["active"] = False
    assert k.deliver_watch_relay(delivery) == "permanent"


def test_relay_outcome_reports_a_failed_send_without_changing_the_legacy_relay(monkeypatch):
    from app.artifacts import watch_delivery as wd

    channel = {"id": "ch_1", "name": "n", "user_id": "u", "deliver_to": "telegram", "active": True}
    failures = []

    class Repo:
        def get_channel(self, channel_id):
            return channel if channel_id == "ch_1" else None

    class Jobs:
        def get(self, job_id):
            return {"payload_json": {"result": {"answer": "A"}}}

    monkeypatch.setattr(wd, "_repo", lambda: Repo())
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: Jobs())
    monkeypatch.setattr(wd, "_fail", lambda channel_id, error: failures.append(channel_id))
    monkeypatch.setattr(wd, "send_telegram", lambda user_id, text: False)
    payload = {"channel_id": "ch_1", "job_id": "job_1", "status": "completed"}
    assert wd.relay_agent_result_outcome(payload) == "retry"
    assert wd.relay_agent_result(payload) is None
    assert failures == ["ch_1", "ch_1"]
    monkeypatch.setattr(wd, "send_telegram", lambda user_id, text: True)
    assert wd.relay_agent_result_outcome(payload) == "delivered"
    assert wd.relay_agent_result_outcome({**payload, "channel_id": "gone"}) == "permanent"


def test_handler_skips_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from app.worker.kinds_agent_job_deliveries import run_agent_job_deliveries

    assert run_agent_job_deliveries({}) == {"status": "skipped", "reason": "requires_postgres_backend"}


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
