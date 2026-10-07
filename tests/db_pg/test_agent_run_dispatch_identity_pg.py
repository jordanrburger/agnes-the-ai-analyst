from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from src.repositories.agent_runs_pg import RunDispatchRefused
from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def env(pg_engine, monkeypatch):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    monkeypatch.setenv("DATABASE_URL", str(pg_engine.url))
    from src import db_pg

    db_pg.dispose()
    from src.repositories.agent_job_protocol_pg import AgentJobProtocolPgRepository
    from src.repositories.agent_runs_pg import AgentRunsPgRepository
    from src.repositories.jobs_pg import JobsPgRepository

    yield SimpleNamespace(
        engine=pg_engine,
        runs=AgentRunsPgRepository(pg_engine),
        protocol=AgentJobProtocolPgRepository(pg_engine),
        jobs=JobsPgRepository(pg_engine),
    )
    db_pg.dispose()


def _spec(run_id="run_1", **extra):
    return {
        "id": run_id,
        "agent_id": "ag_1",
        "owner_user_id": "u_owner",
        "trigger_kind": "api",
        "prompt": "p",
        **extra,
    }


def _open(env, run_id="run_1", **extra):
    env.runs.open_run(**_spec(run_id, **extra))
    return run_id


def _flag(env, run_id):
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_runs SET cancel_requested_at = now(), cancel_requested_by = 'u1' WHERE id = :i"),
            {"i": run_id},
        )


def _count(env, table):
    with env.engine.connect() as conn:
        return conn.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one()


def test_bind_writes_session_and_turn_once_while_the_run_is_already_running(env):
    run = _open(env, status="running")
    assert env.runs.bind_dispatch(run, "chat_1", "turn_1", job_id="job_9") == "bound"
    row = env.runs.get(run)
    assert (row["session_id"], row["turn_id"], row["job_id"]) == ("chat_1", "turn_1", "job_9")
    assert row["dispatched_at"] is not None
    assert env.runs.bind_dispatch(run, "chat_1", "turn_1") == "same"
    assert env.runs.bind_dispatch(run, "chat_2", "turn_2") == "conflict"
    assert env.runs.bind_dispatch(run, "chat_1", "turn_other") == "conflict"
    assert env.runs.get(run)["session_id"] == "chat_1"


def test_bind_refuses_a_cancelled_a_finished_and_a_missing_run(env):
    cancelled = _open(env, "run_c")
    _flag(env, cancelled)
    assert env.runs.bind_dispatch(cancelled, "chat_1", "turn_1") == "cancelled"
    assert env.runs.get(cancelled)["session_id"] is None
    finished = _open(env, "run_f")
    env.runs.close_run(finished, "failed", error_code="x")
    assert env.runs.bind_dispatch(finished, "chat_1", "turn_1") == "finished"
    assert env.runs.bind_dispatch("run_missing", "chat_1", "turn_1") == "missing"


def test_a_flagged_run_always_closes_cancelled_and_keeps_what_it_produced(env):
    run = _open(env, status="running")
    _flag(env, run)
    assert env.runs.close_run(run, "succeeded", summary="the answer", tokens_input=5) is True
    row = env.runs.get(run)
    assert (row["status"], row["error_code"]) == ("cancelled", "cancelled_by_user")
    assert row["summary"] == "the answer" and row["tokens_input"] == 5


def test_a_durable_job_cannot_be_created_without_its_run(env):
    with pytest.raises(ValueError):
        env.protocol.create("agent_run", {"agent_id": "ag_1"})
    assert _count(env, "jobs") == 0


def test_a_legacy_job_and_its_run_are_written_together(env):
    from app.chat import agent_jobs

    job = agent_jobs.create_legacy_job({"mode": "fresh", "prompt": "p"}, run=_spec(), idempotency_key="k1")
    assert job["run_id"] == "run_1"
    assert job["payload_json"]["run_id"] == "run_1"
    assert job["max_attempts"] == 1
    assert env.runs.get("run_1")["job_id"] == job["id"]
    assert env.protocol.get_binding(job["id"]) is None
    again = agent_jobs.create_legacy_job({"mode": "fresh", "prompt": "p"}, run=_spec("run_2"), idempotency_key="k1")
    assert again["deduped"] is True and again["run_id"] == "run_1"
    assert env.runs.get("run_2") is None


def test_a_run_that_cannot_be_written_leaves_no_job(env):
    from app.chat import agent_jobs

    _open(env, "run_taken")
    with pytest.raises(sa.exc.IntegrityError):
        agent_jobs.create_legacy_job({"mode": "fresh", "prompt": "p"}, run=_spec("run_taken"))
    with pytest.raises(RuntimeError):
        agent_jobs.create_legacy_job({"mode": "fresh", "prompt": "p"}, run_id="run_absent")
    assert _count(env, "jobs") == 0


def _claimed_durable(env, run_id="run_d"):
    created = env.protocol.create("agent_run", {"agent_id": "ag_1"}, run=_spec(run_id))
    claimed = env.jobs.claim_next(kinds=["agent_run"], worker_id="w1")
    assert claimed["id"] == created["id"]
    return claimed


def test_durable_dispatch_binds_the_run_in_the_same_transaction(env):
    claimed = _claimed_durable(env)
    assert env.protocol.begin_dispatch(claimed["id"], claimed["lease_token"], "chat_1", "turn_1", "gw") == 1
    row = env.runs.get("run_d")
    assert (row["session_id"], row["turn_id"]) == ("chat_1", "turn_1")


def test_durable_dispatch_of_a_cancelled_run_finalizes_it_cancelled_and_sends_nothing(env):
    claimed = _claimed_durable(env)
    _flag(env, "run_d")
    delivered: list[str] = []

    def deliveries(status):
        delivered.append(status)
        return [{"destination_type": "webhook", "destination_id": "wh_1", "payload": {}}]

    with pytest.raises(RunDispatchRefused) as refused:
        env.protocol.begin_dispatch(
            claimed["id"], claimed["lease_token"], "chat_1", "turn_1", "gw", deliveries_for=deliveries
        )
    assert refused.value.code == "run_cancelled"
    binding = env.protocol.get_binding(claimed["id"])
    assert (binding["state"], binding["turn_id"]) == ("terminal", None)
    assert env.jobs.get(claimed["id"])["status"] == "failed"
    row = env.runs.get("run_d")
    assert (row["status"], row["error_code"], row["session_id"]) == ("cancelled", "cancelled_by_user", None)
    assert delivered == ["failed"]
    assert _count(env, "agent_job_deliveries") == 1


def test_durable_dispatch_without_a_run_is_refused(env):
    claimed = _claimed_durable(env)
    with env.engine.begin() as conn:
        conn.execute(sa.text("UPDATE agent_job_bindings SET run_id = NULL WHERE job_id = :j"), {"j": claimed["id"]})
    with pytest.raises(RunDispatchRefused) as refused:
        env.protocol.begin_dispatch(claimed["id"], claimed["lease_token"], "chat_1", "turn_1", "gw")
    assert refused.value.code == "run_record_missing"
    assert env.jobs.get(claimed["id"])["status"] == "failed"


class _Manager:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.killed: list[str] = []

    async def create_session(self, **kwargs):
        return SimpleNamespace(id="chat_1")

    async def attach(self, chat_id, sink, is_primary=True):
        self.sink = sink

    async def send_user_message(self, chat_id, prompt, sender_email=None, turn_id=None):
        self.sent.append({"chat_id": chat_id, "turn_id": turn_id})
        await self.sink.send_json({"type": "assistant_message", "content": "ok"})
        await self.sink.send_json({"type": "done"})

    async def detach_sink(self, chat_id, sink):
        return None

    async def kill(self, chat_id, *, reason, revoke_preview_tokens=True):
        self.killed.append(chat_id)

    def list_live(self):
        return []


def _one_shot(manager, bind_run):
    from app.chat.headless import run_one_shot

    return asyncio.run(
        run_one_shot(manager, user_email="u@x", agent_id="ag_1", prompt="p", timeout_s=5, bind_run=bind_run)
    )


@pytest.mark.parametrize("outcome", ["conflict", "cancelled", "finished", "missing", "raises"])
def test_one_shot_sends_nothing_when_the_bind_refuses(outcome):
    manager = _Manager()

    def bind(chat_id, turn_id):
        if outcome == "raises":
            raise RuntimeError("database gone")
        return outcome

    with pytest.raises(RunDispatchRefused):
        _one_shot(manager, bind)
    assert manager.sent == []
    assert manager.killed == ["chat_1"]


def test_one_shot_sends_the_turn_it_bound(env):
    manager = _Manager()
    run = _open(env, status="running")
    result = _one_shot(manager, lambda chat_id, turn_id: env.runs.bind_dispatch(run, chat_id, turn_id))
    assert manager.sent == [{"chat_id": "chat_1", "turn_id": env.runs.get(run)["turn_id"]}]
    assert result["turn_ended"] is True and result["answer"] == "ok"


def test_the_worker_injects_its_job_id_into_a_legacy_payload():
    from app.worker.kinds import JOB_ID_PAYLOAD_KEY, _payload_for_handler

    job = {"id": "job_7", "kind": "agent_response", "payload_json": {"mode": "fresh"}}
    assert _payload_for_handler(job)[JOB_ID_PAYLOAD_KEY] == "job_7"
    assert JOB_ID_PAYLOAD_KEY not in job["payload_json"]


def _drive_worker(monkeypatch, payload, called):
    from app.chat import headless
    from app.chat.manager import set_current_chat_manager
    from app.worker import kinds

    async def fake_run_one_shot(manager, **kwargs):
        called.append(kwargs)
        return {"chat_id": "c1", "answer": "a", "timed_out": False}

    monkeypatch.setattr(headless, "run_one_shot", fake_run_one_shot)
    loop = asyncio.new_event_loop()
    import threading

    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    monkeypatch.setattr("app.chat.manager.get_current_chat_loop", lambda: loop)
    set_current_chat_manager(object())
    try:
        return kinds._run_agent_response(payload)
    finally:
        set_current_chat_manager(None)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(5)


def _legacy_payload(**extra):
    return {"mode": "fresh", "owner_user_id": "u", "owner_email": "u@x", "agent_id": "ag_1", "prompt": "p", **extra}


def test_a_legacy_job_with_no_run_record_sends_nothing(env, monkeypatch):
    from app.worker.kinds import JOB_ID_PAYLOAD_KEY, TURN_FAILED_ERROR_PREFIX

    called: list[dict] = []
    with pytest.raises(RuntimeError) as failed:
        _drive_worker(monkeypatch, _legacy_payload(**{JOB_ID_PAYLOAD_KEY: "job_without_run"}), called)
    text = str(failed.value)
    assert json.loads(text[len(TURN_FAILED_ERROR_PREFIX) :])["code"] == "run_record_missing"
    assert called == []


def test_an_old_legacy_payload_finds_its_run_by_job_id(env, monkeypatch):
    from app.worker.kinds import JOB_ID_PAYLOAD_KEY

    _open(env, "run_old", job_id="job_old", status="running")
    called: list[dict] = []
    _drive_worker(monkeypatch, _legacy_payload(**{JOB_ID_PAYLOAD_KEY: "job_old"}), called)
    assert called[0]["bind_run"]("chat_9", "turn_9") == "bound"
    assert env.runs.get("run_old")["session_id"] == "chat_9"


@pytest.mark.parametrize("durable", [False, True])
def test_a_schedule_tick_records_its_run_with_its_job_in_both_switch_states(env, monkeypatch, durable):
    from app.api.agent_schedules import _enqueue_schedule_job
    from app.chat import agent_jobs

    monkeypatch.setattr(agent_jobs, "durable_runs_enabled", lambda: durable)
    row = {"id": "sch_1", "name": "daily", "prompt": "p", "response_format": None}
    agent = {"id": "ag_1", "owner_user_id": "u_owner"}
    job = _enqueue_schedule_job(row, agent, {"email": "owner@example.com"}, idempotency_key="k1")
    run = env.runs.get(job["run_id"])
    assert run["job_id"] == job["id"] and run["trigger_kind"] == "schedule"
    binding = env.protocol.get_binding(job["id"])
    if durable:
        assert binding["run_id"] == run["id"]
    else:
        assert binding is None and job["payload_json"]["run_id"] == run["id"]


class _TimedOutAfterAnAnswer(_Manager):
    async def send_user_message(self, chat_id, prompt, sender_email=None, turn_id=None):
        self.sent.append({"chat_id": chat_id, "turn_id": turn_id})
        await self.sink.send_json({"type": "assistant_message", "content": "Draft"})

    def list_live(self):
        return [SimpleNamespace(chat_id="chat_1", turn_in_flight=False, handle=None, turn_id=None)]


def test_a_wait_that_ends_between_the_answer_and_done_is_not_a_finished_turn():
    from app.chat.headless import run_one_shot

    result = asyncio.run(
        run_one_shot(_TimedOutAfterAnAnswer(), user_email="u@x", agent_id="ag_1", prompt="p", timeout_s=1)
    )
    assert result["timed_out"] is True and result["answer"] == "Draft"
    assert result["turn_ended"] is False
