from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from app.chat import agent_job_turns, agent_jobs, routing
from app.chat.agent_job_turns import register_agent_job_outcome_processor
from app.chat.config import ChatConfig
from app.chat.manager import ChatManager, set_current_chat_manager
from app.chat.workdir import WorkdirManager
from app.coordination.factory import reset_coordination_for_tests
from app.worker import kinds_agent_run, runtime
from app.worker.registry import ClaimContext, Deferred, HandedOff
from src.duckdb_conn import _open_duckdb
from tests.chat_fakes import FakeProvider, _wait_until

REPO_ROOT = Path(__file__).resolve().parents[2]
WEBHOOKS = [{"id": "wh_a"}, {"id": "wh_b"}]


@pytest.fixture
def env(pg_engine_at_head, monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    reset_coordination_for_tests()
    from app.chat import webhook_delivery
    from app.chat.persistence import ChatRepository
    from app.worker import kinds
    from src.repositories.agent_job_protocol_pg import AgentJobProtocolPgRepository
    from src.repositories.agent_runs_pg import AgentRunsPgRepository
    from src.repositories.jobs_pg import JobsPgRepository

    def _targets(*, agent_id, job_id, status):
        notification = {"event": f"job.{status}", "job_id": job_id, "agent_slug": "a", "status": status, "ts": "t"}
        return list(WEBHOOKS), notification

    monkeypatch.setattr(webhook_delivery, "_job_event_targets", _targets)
    monkeypatch.setattr(kinds, "_flush_usage_accumulator", lambda: None)
    from app.chat import agent_usage

    monkeypatch.setattr(agent_usage, "usage_for_session", lambda a, c: {"input": 3, "output": 4})
    monkeypatch.setattr(agent_job_turns, "admission", agent_job_turns.Admission(8))

    repo = ChatRepository(_open_duckdb(":memory:"))
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "CLAUDE.md").write_text("d")
    workdir_mgr = WorkdirManager(
        data_dir=tmp_path / "data",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
    )
    provider = FakeProvider()
    mgr = ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=5, provider="docker"),
    )
    register_agent_job_outcome_processor(agent_jobs.process_envelope)
    yield SimpleNamespace(
        engine=pg_engine_at_head,
        mgr=mgr,
        provider=provider,
        protocol=AgentJobProtocolPgRepository(pg_engine_at_head),
        jobs=JobsPgRepository(pg_engine_at_head),
        runs=AgentRunsPgRepository(pg_engine_at_head),
    )
    register_agent_job_outcome_processor(None)
    set_current_chat_manager(None)
    reset_coordination_for_tests()
    db_pg.dispose()


def _payload(**extra):
    return {
        "mode": "fresh",
        "owner_user_id": "u_owner",
        "owner_email": "owner@example.com",
        "agent_id": "ag_1",
        "prompt": "do the job",
        "metadata": {},
        "response_format": None,
        "origin": None,
        **extra,
    }


def _run(run_id="run_1"):
    return {
        "id": run_id,
        "agent_id": "ag_1",
        "owner_user_id": "u_owner",
        "trigger_kind": "api",
        "prompt": "do the job",
    }


def _create_and_claim(env, run_id="run_1", **payload_extra):
    created = agent_jobs.create_job(_payload(**payload_extra), run=_run(run_id))
    claimed = env.jobs.claim_next(kinds=["agent_run"], worker_id="w1")
    assert claimed["id"] == created["id"]
    return claimed


def _deliveries(env, job_id):
    with env.engine.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                sa.text(
                    "SELECT destination_type, destination_id, payload_json FROM agent_job_deliveries WHERE job_id = :j"
                ),
                {"j": job_id},
            ).mappings()
        ]


def _user_msgs(handle):
    frames = [json.loads(b) for b in handle._stdin_buf if b.strip().startswith(b"{")]
    return [f for f in frames if f.get("type") == "user_msg"]


def _expire_job_lease(env, job_id):
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE jobs SET lease_expires_at = :t WHERE id = :j"),
            {"t": datetime.now(UTC) - timedelta(seconds=5), "j": job_id},
        )


async def _bind_loop(env):
    set_current_chat_manager(env.mgr)


async def _shutdown(env):
    for chat_id in list(env.mgr._live):
        await env.mgr.kill(chat_id, reason="test_done")
    for handle in env.provider.spawned:
        handle.emit_eof()


def test_starter_dispatches_hands_off_and_the_turn_end_finalizes_job_run_and_deliveries(env):
    async def run():
        await _bind_loop(env)
        claimed = _create_and_claim(env, metadata={"trigger": "artifact_watch", "channel_id": "ch_1"})
        result = await asyncio.to_thread(
            kinds_agent_run.start_agent_run,
            claimed["payload_json"],
            ClaimContext(claimed["id"], claimed["lease_token"]),
        )
        binding = env.protocol.get_binding(claimed["id"])
        job_after_handoff = env.jobs.get(claimed["id"])
        held = agent_job_turns.admission.held()
        handle = env.mgr._live[binding["chat_id"]].handle
        sent = _user_msgs(handle)
        handle.emit({"type": "assistant_message", "content": "the answer"})
        handle.emit({"type": "done"})
        await _wait_until(lambda: env.jobs.get(claimed["id"])["status"] == "done", timeout=10)
        await _wait_until(lambda: claimed["id"] not in agent_job_turns.admission.held())
        await _shutdown(env)
        return claimed, result, binding, job_after_handoff, held, sent

    claimed, result, binding, job_after_handoff, held, sent = asyncio.run(run())
    assert isinstance(result, HandedOff)
    assert binding["state"] == "running"
    assert job_after_handoff["status"] == "running"
    assert job_after_handoff["lease_expires_at"] is None
    assert job_after_handoff["leased_by"] == f"gateway:{routing.this_gateway_id()}"
    assert claimed["id"] in held
    assert [(m["text"], m["turn_id"]) for m in sent] == [("do the job", binding["turn_id"])]
    job = env.jobs.get(claimed["id"])
    assert job["payload_json"]["result"]["answer"] == "the answer"
    assert job["payload_json"]["result"]["usage"] == {"input": 3, "output": 4}
    run_row = env.runs.get("run_1")
    assert run_row["status"] == "succeeded"
    assert run_row["session_id"] == binding["chat_id"]
    rows = _deliveries(env, claimed["id"])
    assert sorted((r["destination_type"], r["destination_id"]) for r in rows) == [
        ("watch_relay", "ch_1"),
        ("webhook", "wh_a"),
        ("webhook", "wh_b"),
    ]
    assert {json.loads(r["payload_json"])["event_id"] for r in rows} == {f"evt_{claimed['id']}_terminal"}


def test_a_reclaim_after_a_crash_before_dispatch_dispatches_exactly_once(env):
    async def run():
        await _bind_loop(env)
        first = _create_and_claim(env)
        _expire_job_lease(env, first["id"])
        second = env.jobs.claim_next(kinds=["agent_run"], worker_id="w2")
        assert second["id"] == first["id"]
        stale = await asyncio.to_thread(
            kinds_agent_run.start_agent_run, first["payload_json"], ClaimContext(first["id"], first["lease_token"])
        )
        live = await asyncio.to_thread(
            kinds_agent_run.start_agent_run, second["payload_json"], ClaimContext(second["id"], second["lease_token"])
        )
        late = await asyncio.to_thread(
            kinds_agent_run.start_agent_run, first["payload_json"], ClaimContext(first["id"], first["lease_token"])
        )
        sent = [m for h in env.provider.spawned for m in _user_msgs(h)]
        binding = env.protocol.get_binding(first["id"])
        await _shutdown(env)
        return stale, live, late, sent, binding

    stale, live, late, sent, binding = asyncio.run(run())
    assert all(isinstance(r, HandedOff) for r in (stale, live, late))
    assert len(sent) == 1
    assert binding["state"] == "running"


def test_a_reclaim_after_dispatch_resolves_without_resending(env):
    async def run():
        await _bind_loop(env)
        first = _create_and_claim(env)
        generation = env.protocol.begin_dispatch(
            first["id"], first["lease_token"], "chat_gone", "turn_gone", routing.this_gateway_id()
        )
        assert generation is not None
        _expire_job_lease(env, first["id"])
        second = env.jobs.claim_next(kinds=["agent_run"], worker_id="w2")
        result = await asyncio.to_thread(
            kinds_agent_run.start_agent_run, second["payload_json"], ClaimContext(second["id"], second["lease_token"])
        )
        return first["id"], result

    job_id, result = asyncio.run(run())
    assert isinstance(result, HandedOff)
    assert env.provider.spawned == []
    job = env.jobs.get(job_id)
    assert job["status"] == "failed"
    from src.repositories.agent_job_protocol_pg import SERVER_RESTART_ERROR

    assert job["error"] == SERVER_RESTART_ERROR
    assert env.runs.get("run_1")["error_code"] == "outcome_unknown"
    assert len(_deliveries(env, job_id)) == 2


def test_a_queued_run_past_its_start_deadline_is_never_started(env, monkeypatch):
    from app.chat import agent_start_deadline
    from app.worker.kinds import _payload_for_handler

    monkeypatch.setattr(agent_start_deadline, "run_start_deadline_seconds", lambda: 60)

    async def run():
        await _bind_loop(env)
        claimed = _create_and_claim(env)
        claimed["created_at"] = datetime.now(UTC) - timedelta(minutes=10)
        result = await asyncio.to_thread(
            kinds_agent_run.start_agent_run,
            _payload_for_handler(claimed),
            ClaimContext(claimed["id"], claimed["lease_token"]),
        )
        return claimed["id"], result

    job_id, result = asyncio.run(run())
    assert isinstance(result, HandedOff)
    assert env.provider.spawned == []
    job = env.jobs.get(job_id)
    assert job["status"] == "failed"
    assert "start_deadline_passed" in job["error"]
    assert env.runs.get("run_1")["error_code"] == "start_deadline_passed"
    assert job_id not in agent_job_turns.admission.held()


def test_a_deadline_passing_during_session_setup_still_sends_no_prompt(env, monkeypatch):
    from app.chat import agent_start_deadline

    calls: list[str | None] = []

    def refusal_on_second_check(accepted_at, *, now=None, session_id=None):
        calls.append(session_id)
        if len(calls) == 1:
            return None
        return {"code": "start_deadline_passed", "message": "too late", "session_id": session_id}

    monkeypatch.setattr(agent_start_deadline, "start_deadline_refusal", refusal_on_second_check)
    from app.chat import headless

    bound: list[str] = []

    async def record_bind(manager, chat_id, *args, **kwargs):
        bound.append(chat_id)

    monkeypatch.setattr(headless, "_bind_mandate", record_bind)

    async def run():
        await _bind_loop(env)
        claimed = _create_and_claim(env, mandate={"amount_usd": "1.00", "task": "buy a report"})
        result = await asyncio.to_thread(
            kinds_agent_run.start_agent_run,
            claimed["payload_json"],
            ClaimContext(claimed["id"], claimed["lease_token"]),
        )
        sent = [m for h in env.provider.spawned for m in _user_msgs(h)]
        live = list(env.mgr._live)
        await _shutdown(env)
        return claimed["id"], result, sent, live

    job_id, result, sent, live = asyncio.run(run())
    assert isinstance(result, HandedOff)
    assert sent == []
    assert live == []
    assert len(calls) == 2 and calls[1] is not None
    assert bound == []
    job = env.jobs.get(job_id)
    assert job["status"] == "failed"
    assert "start_deadline_passed" in job["error"]
    assert job_id not in agent_job_turns.admission.held()


def test_a_job_without_a_binding_fails_closed(env):
    queued = env.jobs.enqueue("agent_run", _payload())
    claimed = env.jobs.claim_next(kinds=["agent_run"], worker_id="w1")
    assert claimed["id"] == queued["id"]
    with pytest.raises(kinds_agent_run.AgentRunBindingMissing):
        kinds_agent_run.start_agent_run(claimed["payload_json"], ClaimContext(claimed["id"], claimed["lease_token"]))
    assert agent_jobs.fail_agent_run(claimed["id"], "w1", claimed["lease_token"], "binding missing")
    assert env.jobs.get(claimed["id"])["status"] == "failed"


def test_admission_at_capacity_defers_and_the_runtime_refunds_the_attempt(env, monkeypatch):
    monkeypatch.setattr(agent_job_turns, "admission", agent_job_turns.Admission(1))
    agent_job_turns.admission.try_acquire("someone_else")
    monkeypatch.setattr(runtime, "_jobs_repo", lambda: env.jobs)

    async def run():
        await _bind_loop(env)
        claimed = _create_and_claim(env)
        result = await asyncio.to_thread(
            kinds_agent_run.start_agent_run,
            claimed["payload_json"],
            ClaimContext(claimed["id"], claimed["lease_token"]),
        )
        handled = await runtime._settle_typed_result(claimed["id"], "agent_run", claimed["lease_token"], result)
        return claimed, result, handled

    claimed, result, handled = asyncio.run(run())
    assert isinstance(result, Deferred)
    assert handled is True
    job = env.jobs.get(claimed["id"])
    assert (job["status"], job["attempts"]) == ("queued", 0)
    assert env.provider.spawned == []
    assert agent_job_turns.admission.held() == frozenset({"someone_else"})


class _RefusingManager:
    def __init__(self, exc):
        self.exc = exc

    async def create_session(self, **_kwargs):
        raise self.exc


@pytest.mark.parametrize("which", ["mandate", "cap"])
def test_a_refusal_before_dispatch_finalizes_through_the_protocol(env, which):
    from app.chat.manager import ConcurrencyCapHit
    from src.wallet.mandates import MandateRefused

    exc = MandateRefused("allowance_frozen", 403, "frozen") if which == "mandate" else ConcurrencyCapHit("3 of 3")

    async def run():
        set_current_chat_manager(_RefusingManager(exc))
        claimed = _create_and_claim(env)
        result = await asyncio.to_thread(
            kinds_agent_run.start_agent_run,
            claimed["payload_json"],
            ClaimContext(claimed["id"], claimed["lease_token"]),
        )
        return claimed, result

    claimed, result = asyncio.run(run())
    assert isinstance(result, HandedOff)
    job = env.jobs.get(claimed["id"])
    run_row = env.runs.get("run_1")
    assert job["status"] == "failed"
    assert agent_job_turns.admission.held() == frozenset()
    if which == "mandate":
        assert job["error"].startswith("mandate_refused: ")
        assert json.loads(job["error"].split(": ", 1)[1])["status"] == 403
        assert (run_row["status"], run_row["error_code"]) == ("cancelled", "mandate_refused")
    else:
        assert job["error"].startswith("concurrency_cap: ")
        assert run_row["status"] == "failed"


def _handed_off_with_answer(env, *, content="the answer", error_kind=None, **payload_extra):
    claimed = _create_and_claim(env, **payload_extra)
    generation = env.protocol.begin_dispatch(claimed["id"], claimed["lease_token"], "chat_x", "turn_x", "gw")
    assert env.protocol.hand_off(claimed["id"], claimed["lease_token"], generation, "gw", 120)
    assert env.protocol.record_final_answer(
        "chat_x", "turn_x", claimed["id"], generation, content=content, error_kind=error_kind, error_message="it broke"
    )
    return claimed["id"], generation


@pytest.fixture
def chat_x(env):
    from app.chat.types import Surface
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository

    ChatSessionPgRepository(env.engine).create_session(
        user_email="owner@example.com", surface=Surface.API, session_id="chat_x"
    )
    return "chat_x"


def test_the_processor_keeps_a_paid_answer_that_fails_its_schema(env, chat_x, monkeypatch):
    from app.chat import structured_output

    monkeypatch.setattr(structured_output, "validate", lambda answer, fmt: (False, None, "missing field x"))
    job_id, generation = _handed_off_with_answer(env, response_format={"type": "object"})
    assert agent_jobs.settle_from_outcome(job_id, generation)
    job = env.jobs.get(job_id)
    assert job["status"] == "failed"
    body = json.loads(job["error"].split(": ", 1)[1])
    assert (body["code"], body["raw_answer"], body["message"]) == (
        "schema_validation_failed",
        "the answer",
        "missing field x",
    )
    run_row = env.runs.get("run_1")
    assert (run_row["status"], run_row["error_code"]) == ("failed", "schema_validation_failed")
    assert len(_deliveries(env, job_id)) == 2
    assert not agent_jobs.settle_from_outcome(job_id, generation)
    assert len(_deliveries(env, job_id)) == 2


def test_the_processor_treats_a_stored_error_as_a_failed_turn_even_with_text(env, chat_x):
    job_id, generation = _handed_off_with_answer(env, content="partial text", error_kind="model_overloaded")
    assert agent_jobs.settle_from_outcome(job_id, generation)
    job = env.jobs.get(job_id)
    assert job["status"] == "failed"
    assert job["error"].startswith("turn_failed: ")
    run_row = env.runs.get("run_1")
    assert (run_row["status"], run_row["error_code"]) == ("failed", "model_overloaded")


def test_the_processor_completes_a_validated_answer_with_its_outcome(env, chat_x, monkeypatch):
    from app.chat import structured_output

    monkeypatch.setattr(structured_output, "validate", lambda answer, fmt: (True, {"x": 1}, None))
    job_id, generation = _handed_off_with_answer(env, response_format={"type": "object"})
    assert agent_jobs.settle_from_outcome(job_id, generation)
    job = env.jobs.get(job_id)
    assert job["status"] == "done"
    assert job["payload_json"]["result"]["parsed"] == {"x": 1}
    assert env.runs.get("run_1")["status"] == "succeeded"


def test_the_sweeper_resolves_expired_settles_stuck_and_reconciles_terminal(env, chat_x, monkeypatch):
    expired = _create_and_claim(env, run_id="run_expired")
    generation = env.protocol.begin_dispatch(expired["id"], expired["lease_token"], "chat_e", "turn_e", "gw")
    env.protocol.hand_off(expired["id"], expired["lease_token"], generation, "gw", 120)
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_job_bindings SET owner_lease_expires_at = :t WHERE job_id = :j"),
            {"t": datetime.now(UTC) - timedelta(seconds=5), "j": expired["id"]},
        )
    stuck_id, _ = _handed_off_with_answer(env)
    monkeypatch.setattr(agent_jobs, "STUCK_OUTCOME_GRACE", timedelta(seconds=-1))
    orphan = agent_jobs.create_job(_payload(), run=_run("run_orphan"))
    env.jobs.cancel(orphan["id"])

    counts = agent_jobs.sweep({})

    assert (counts["resolved"], counts["settled"], counts["reconciled"]) == (1, 1, 1)
    assert env.jobs.get(expired["id"])["status"] == "failed"
    assert env.jobs.get(stuck_id)["status"] == "done"
    assert env.protocol.get_binding(orphan["id"])["state"] == "terminal"
    assert env.runs.get("run_orphan")["status"] == "failed"


def test_handed_off_and_deferred_results_are_settled_in_the_shutdown_drain_too(env, monkeypatch):
    monkeypatch.setattr(runtime, "_jobs_repo", lambda: env.jobs)

    async def run():
        handed = _create_and_claim(env)
        loop = asyncio.get_running_loop()
        handed_future = loop.create_future()
        handed_future.set_result(HandedOff())
        deferred_job = env.jobs.enqueue("agent_run_other", {})
        deferred = env.jobs.claim_next(kinds=["agent_run_other"], worker_id="w1")
        deferred_future = loop.create_future()
        deferred_future.set_result(Deferred(run_after=datetime.now(UTC) + timedelta(seconds=30)))
        hb = asyncio.create_task(asyncio.Event().wait())
        hb2 = asyncio.create_task(asyncio.Event().wait())
        in_flight = {
            handed["id"]: runtime._InFlightJob(
                job_id=handed["id"],
                kind_name="agent_run",
                worker_id="w1",
                lease_token=handed["lease_token"],
                retry_in_seconds=None,
                handler_future=handed_future,
                hb_task=hb,
                lane="agent",
                started_at=0.0,
            ),
            deferred["id"]: runtime._InFlightJob(
                job_id=deferred["id"],
                kind_name="agent_run_other",
                worker_id="w1",
                lease_token=deferred["lease_token"],
                retry_in_seconds=None,
                handler_future=deferred_future,
                hb_task=hb2,
                lane="agent",
                started_at=0.0,
            ),
        }
        await runtime._drain_in_flight(in_flight, "w1", budget_s=5)
        return handed["id"], deferred_job["id"]

    handed_id, deferred_id = asyncio.run(run())
    assert env.jobs.get(handed_id)["status"] == "running"
    assert env.jobs.get(deferred_id)["status"] == "queued"


def test_a_starter_exception_is_routed_through_the_protocol_not_jobs_fail(env, monkeypatch):
    from app.worker.registry import JOB_KINDS, JobKind

    monkeypatch.setattr(runtime, "_jobs_repo", lambda: env.jobs)

    def _boom(payload, claim):
        raise RuntimeError("the starter broke")

    monkeypatch.setitem(
        JOB_KINDS, "agent_run", JobKind(name="agent_run", handler=_boom, lane="agent", takes_claim=True)
    )
    claimed = _create_and_claim(env)

    asyncio.run(runtime._run_one(claimed, JOB_KINDS["agent_run"], "w1", {}))

    job = env.jobs.get(claimed["id"])
    assert (job["status"], job["error"]) == ("failed", "the starter broke")
    assert env.protocol.get_binding(claimed["id"])["state"] == "terminal"
    assert env.runs.get("run_1")["status"] == "failed"
    assert len(_deliveries(env, claimed["id"])) == 2


def test_a_handed_off_result_neither_completes_nor_fails_the_job(env, monkeypatch):
    from app.worker.registry import JOB_KINDS, JobKind

    monkeypatch.setattr(runtime, "_jobs_repo", lambda: env.jobs)
    monkeypatch.setitem(
        JOB_KINDS,
        "agent_run",
        JobKind(name="agent_run", handler=lambda payload, claim: HandedOff(), lane="agent", takes_claim=True),
    )
    claimed = _create_and_claim(env)

    asyncio.run(runtime._run_one(claimed, JOB_KINDS["agent_run"], "w1", {}))

    job = env.jobs.get(claimed["id"])
    assert job["status"] == "running"
    assert job.get("payload_json", {}).get("result") is None


def test_a_reaped_agent_run_is_reconciled_through_the_protocol(env, monkeypatch):
    claimed = _create_and_claim(env)
    env.jobs.cancel(claimed["id"])

    asyncio.run(runtime._reconcile_reaped_agent_run(claimed["id"]))

    assert env.protocol.get_binding(claimed["id"])["state"] == "terminal"
    assert env.runs.get("run_1")["status"] == "failed"


def _kill_on_detach(env):
    from dataclasses import replace

    env.mgr._config = replace(env.mgr._config, on_detach="kill")


def test_a_durable_turn_survives_detaching_the_starter_sink_when_on_detach_is_kill(env):
    _kill_on_detach(env)

    async def run():
        await _bind_loop(env)
        claimed = _create_and_claim(env)
        await asyncio.to_thread(
            kinds_agent_run.start_agent_run,
            claimed["payload_json"],
            ClaimContext(claimed["id"], claimed["lease_token"]),
        )
        chat_id = env.protocol.get_binding(claimed["id"])["chat_id"]
        handle = env.mgr._live[chat_id].handle
        kill_deferred = await _wait_until(
            lambda: (live := env.mgr._live.get(chat_id)) is not None and live.linger_task is not None, timeout=10
        )
        alive_mid_turn = kill_deferred and chat_id in env.mgr._live
        handle.emit({"type": "assistant_message", "content": "the answer"})
        handle.emit({"type": "done"})
        await _wait_until(lambda: env.jobs.get(claimed["id"])["status"] != "running", timeout=10)
        killed_after = await _wait_until(lambda: chat_id not in env.mgr._live, timeout=10)
        await _shutdown(env)
        return claimed["id"], alive_mid_turn, killed_after

    job_id, alive_mid_turn, killed_after = asyncio.run(run())
    assert alive_mid_turn
    job = env.jobs.get(job_id)
    assert job["status"] == "done"
    assert job["payload_json"]["result"]["answer"] == "the answer"
    assert killed_after


def test_an_unbound_session_is_still_killed_when_its_last_sink_detaches(env):
    from app.chat.headless import HeadlessSink
    from app.chat.types import Surface

    _kill_on_detach(env)

    async def run():
        session = await env.mgr.create_session(user_email="owner@example.com", surface=Surface.API)
        sink = HeadlessSink()
        await env.mgr.attach(session.id, sink, is_primary=True)
        await env.mgr.detach_sink(session.id, sink)
        killed = await _wait_until(lambda: session.id not in env.mgr._live, timeout=10)
        await _shutdown(env)
        return killed

    assert asyncio.run(run())


def _assert_failed_schema_validation(env, job_id):
    job = env.jobs.get(job_id)
    assert job["status"] == "failed"
    body = json.loads(job["error"].split(": ", 1)[1])
    assert (body["code"], body["raw_answer"]) == ("schema_validation_failed", "the answer")
    assert len(_deliveries(env, job_id)) == 2


def test_the_sweeper_processes_a_recorded_final_answer_of_a_dead_gateway(env, chat_x, monkeypatch):
    from app.chat import structured_output

    monkeypatch.setattr(structured_output, "validate", lambda answer, fmt: (False, None, "missing field x"))
    job_id, _ = _handed_off_with_answer(env, response_format={"type": "object"})
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_job_bindings SET owner_lease_expires_at = :t WHERE job_id = :j"),
            {"t": datetime.now(UTC) - timedelta(seconds=5), "j": job_id},
        )

    counts = agent_jobs.sweep({})

    assert counts["settled"] == 1
    _assert_failed_schema_validation(env, job_id)


def test_a_reclaimed_starter_processes_a_recorded_final_answer(env, chat_x, monkeypatch):
    from app.chat import structured_output

    monkeypatch.setattr(structured_output, "validate", lambda answer, fmt: (False, None, "missing field x"))
    first = _create_and_claim(env, response_format={"type": "object"})
    generation = env.protocol.begin_dispatch(first["id"], first["lease_token"], "chat_x", "turn_x", "gw")
    assert env.protocol.record_final_answer("chat_x", "turn_x", first["id"], generation, content="the answer")
    _expire_job_lease(env, first["id"])
    second = env.jobs.claim_next(kinds=["agent_run"], worker_id="w2")

    result = kinds_agent_run.start_agent_run(second["payload_json"], ClaimContext(second["id"], second["lease_token"]))

    assert isinstance(result, HandedOff)
    _assert_failed_schema_validation(env, first["id"])


def test_reconciling_a_reaped_run_inserts_its_terminal_deliveries_once(env):
    watched = _create_and_claim(env, run_id="run_watch", metadata={"trigger": "artifact_watch", "channel_id": "ch_1"})
    env.jobs.cancel(watched["id"])
    hooked = _create_and_claim(env, run_id="run_hook")
    env.jobs.cancel(hooked["id"])

    asyncio.run(runtime._reconcile_reaped_agent_run(watched["id"]))
    asyncio.run(runtime._reconcile_reaped_agent_run(watched["id"]))
    agent_jobs.sweep({})
    agent_jobs.sweep({})

    def _destinations(job_id):
        return sorted((r["destination_type"], r["destination_id"]) for r in _deliveries(env, job_id))

    assert _destinations(watched["id"]) == [("watch_relay", "ch_1"), ("webhook", "wh_a"), ("webhook", "wh_b")]
    assert _destinations(hooked["id"]) == [("webhook", "wh_a"), ("webhook", "wh_b")]
    payloads = [json.loads(r["payload_json"]) for r in _deliveries(env, hooked["id"])]
    assert {p["event_id"] for p in payloads} == {f"evt_{hooked['id']}_terminal"}


def test_raw_resolution_refuses_to_decide_a_turn_that_has_an_outcome(env, chat_x):
    job_id, generation = _handed_off_with_answer(env)

    decision = env.protocol.resolve(job_id, generation=generation, only_without_outcome=True)

    assert decision == {"job_id": job_id, "has_outcome": True}
    assert env.jobs.get(job_id)["status"] == "running"
    assert env.protocol.get_binding(job_id)["state"] == "running"
    assert _deliveries(env, job_id) == []


def test_an_outcome_written_after_the_settle_read_still_goes_through_the_pipeline(env, chat_x, monkeypatch):
    from app.chat import structured_output
    from src.repositories.agent_job_protocol_pg import AgentJobProtocolPgRepository

    monkeypatch.setattr(structured_output, "validate", lambda answer, fmt: (False, None, "missing field x"))
    job_id, generation = _handed_off_with_answer(env, response_format={"type": "object"})
    real_read = AgentJobProtocolPgRepository.get_turn_outcome
    reads = []

    def _read_before_the_write(self, chat_id, turn_id):
        reads.append(chat_id)
        return None if len(reads) == 1 else real_read(self, chat_id, turn_id)

    monkeypatch.setattr(AgentJobProtocolPgRepository, "get_turn_outcome", _read_before_the_write)

    assert agent_jobs.settle_from_outcome(job_id, generation)

    _assert_failed_schema_validation(env, job_id)


def test_a_settle_that_never_sees_the_outcome_leaves_the_job_for_the_sweeper(env, chat_x, monkeypatch):
    from src.repositories.agent_job_protocol_pg import AgentJobProtocolPgRepository

    job_id, generation = _handed_off_with_answer(env)
    monkeypatch.setattr(AgentJobProtocolPgRepository, "get_turn_outcome", lambda self, chat_id, turn_id: None)

    assert not agent_jobs.settle_from_outcome(job_id, generation)

    assert env.jobs.get(job_id)["status"] == "running"
    assert env.protocol.get_binding(job_id)["state"] == "running"


def test_a_message_posted_before_dispatch_fails_the_job_without_sending_the_prompt(env, monkeypatch):
    from src.repositories.agent_job_protocol_pg import AgentJobProtocolPgRepository

    original = AgentJobProtocolPgRepository.begin_dispatch
    loop_holder = {}

    def steer_then_dispatch(self, job_id, lease_token, chat_id, turn_id, owner_gateway, **kwargs):
        asyncio.run_coroutine_threadsafe(
            env.mgr.send_user_message(chat_id, "steer it", sender_email="owner@example.com"), loop_holder["loop"]
        ).result(timeout=10)
        return original(self, job_id, lease_token, chat_id, turn_id, owner_gateway, **kwargs)

    monkeypatch.setattr(AgentJobProtocolPgRepository, "begin_dispatch", steer_then_dispatch)

    async def run():
        await _bind_loop(env)
        loop_holder["loop"] = asyncio.get_running_loop()
        claimed = _create_and_claim(env)
        result = await asyncio.to_thread(
            kinds_agent_run.start_agent_run,
            claimed["payload_json"],
            ClaimContext(claimed["id"], claimed["lease_token"]),
        )
        sent = [m["text"] for h in env.provider.spawned for m in _user_msgs(h)]
        binding = env.protocol.get_binding(claimed["id"])
        await _shutdown(env)
        return claimed, result, sent, binding

    claimed, result, sent, binding = asyncio.run(run())
    assert isinstance(result, HandedOff)
    assert sent == ["steer it"]
    assert binding["state"] == "terminal"
    job = env.jobs.get(claimed["id"])
    assert job["status"] == "failed"
    assert "job_session_tampered" in job["error"]
    outcome = env.protocol.get_turn_outcome(binding["chat_id"], binding["turn_id"])
    assert outcome["error_kind"] == "job_session_tampered"
    assert agent_job_turns.admission.held() == frozenset()


def test_a_sender_limit_refuses_the_run_as_not_sent_and_answers_429(env):
    import dataclasses

    from app.api.agent_runtime import _serialize_error
    from app.chat import agent_outcome

    env.mgr._config = dataclasses.replace(env.mgr._config, rate_messages_per_hour=0)

    async def run():
        await _bind_loop(env)
        claimed = _create_and_claim(env)
        result = await asyncio.to_thread(
            kinds_agent_run.start_agent_run,
            claimed["payload_json"],
            ClaimContext(claimed["id"], claimed["lease_token"]),
        )
        binding = env.protocol.get_binding(claimed["id"])
        sent = [m["text"] for h in env.provider.spawned for m in _user_msgs(h)]
        await _shutdown(env)
        return claimed, result, binding, sent

    claimed, result, binding, sent = asyncio.run(run())
    assert isinstance(result, HandedOff)
    assert sent == []
    outcome = env.protocol.get_turn_outcome(binding["chat_id"], binding["turn_id"])
    assert outcome["kind"] == "error"
    assert outcome["error_kind"] == "rate_limit_exceeded"
    job = env.jobs.get(claimed["id"])
    assert job["status"] == "failed"
    body = _serialize_error(job["error"])
    assert body["code"] == "rate_limit_exceeded"
    assert "prompt was not sent" in body["message"]
    assert agent_outcome.turn_failed_status(body["code"]) == 429
    for reason in ("daily_budget_exhausted", "max_session_tokens_exhausted", "rate_limit_exceeded"):
        assert reason in kinds_agent_run._UNSENT_PROMPT_MESSAGES
        assert agent_outcome.turn_failed_status(reason) == 429


def _real_agent_run_kind(monkeypatch):
    from app.worker import kinds
    from app.worker.registry import JOB_KINDS, JobKind

    kind = JobKind(name="agent_run", handler=kinds._run_agent_run, lane="agent", takes_claim=True)
    monkeypatch.setitem(JOB_KINDS, "agent_run", kind)
    return kind


def test_a_deferred_run_stays_queued_until_its_turn_is_handed_off(env, monkeypatch):
    kind = _real_agent_run_kind(monkeypatch)
    monkeypatch.setattr(runtime, "_jobs_repo", lambda: env.jobs)
    monkeypatch.setattr(agent_job_turns, "admission", agent_job_turns.Admission(1))
    agent_job_turns.admission.try_acquire("someone_else")

    async def run():
        await _bind_loop(env)
        claimed = _create_and_claim(env)
        await runtime._run_one(claimed, kind, "w1", {})
        return claimed

    claimed = asyncio.run(run())
    assert env.jobs.get(claimed["id"])["status"] == "queued"
    assert env.runs.get("run_1")["status"] == "queued"


def test_a_handed_off_run_is_marked_running(env):
    async def run():
        await _bind_loop(env)
        claimed = _create_and_claim(env)
        result = await asyncio.to_thread(
            kinds_agent_run.start_agent_run,
            claimed["payload_json"],
            ClaimContext(claimed["id"], claimed["lease_token"]),
        )
        status = env.runs.get("run_1")["status"]
        await _shutdown(env)
        return result, status

    result, status = asyncio.run(run())
    assert isinstance(result, HandedOff)
    assert status == "running"


class _SlowStepManager:
    def __init__(self, inner, slow_step):
        self._inner = inner
        self._slow_step = slow_step
        self.cancelled = False
        self.created = []
        self.killed = []

    def __getattr__(self, name):
        return getattr(self._inner, name)

    async def _slowly(self, step, coro_fn):
        if self._slow_step == step:
            try:
                await asyncio.sleep(0.5)
            except asyncio.CancelledError:
                self.cancelled = True
                raise
        return await coro_fn()

    async def create_session(self, **kwargs):
        session = await self._slowly("create", lambda: self._inner.create_session(**kwargs))
        self.created.append(session.id)
        return session

    async def attach(self, *args, **kwargs):
        return await self._slowly("attach", lambda: self._inner.attach(*args, **kwargs))

    async def kill(self, chat_id, **kwargs):
        self.killed.append(chat_id)
        return await self._inner.kill(chat_id, **kwargs)


@pytest.mark.parametrize("slow_step", ["create", "attach"])
def test_a_timed_out_dispatch_step_is_cancelled_and_leaves_no_live_session(env, monkeypatch, slow_step):
    kind = _real_agent_run_kind(monkeypatch)
    monkeypatch.setattr(runtime, "_jobs_repo", lambda: env.jobs)
    monkeypatch.setattr(kinds_agent_run, "DISPATCH_STEP_TIMEOUT_S", 0.1)
    slow = _SlowStepManager(env.mgr, slow_step)

    async def run():
        set_current_chat_manager(slow)
        claimed = _create_and_claim(env)
        await runtime._run_one(claimed, kind, "w1", {})
        await _wait_until(lambda: slow.cancelled and not env.mgr._live, timeout=10)
        live = list(env.mgr._live)
        await _shutdown(env)
        return claimed, live

    claimed, live = asyncio.run(run())
    assert slow.cancelled is True
    assert live == []
    assert env.provider.spawned == []
    job = env.jobs.get(claimed["id"])
    assert job["status"] == "failed"
    assert env.protocol.get_binding(claimed["id"])["state"] == "terminal"
    assert env.runs.get("run_1")["status"] == "failed"
    assert agent_job_turns.admission.held() == frozenset()
    if slow_step == "attach":
        assert len(slow.created) == 1
        assert slow.created[0] in slow.killed


def test_a_request_cancelled_while_its_job_is_created_keeps_the_job_and_replays_it(env, monkeypatch):
    import threading

    from app.api import agent_runtime
    from src.repositories import idempotency_repo

    real_create = agent_jobs.create_job
    started = threading.Event()

    def slow_create(payload, **kwargs):
        started.set()
        threading.Event().wait(0.3)
        return real_create(payload, **kwargs)

    monkeypatch.setattr(agent_jobs, "create_job", slow_create)
    env.runs.open_run(**_run("run_c"), started_at=datetime.now(UTC))
    user = {"id": "u_owner", "email": "owner@example.com"}
    agent = {"id": "ag_1"}
    assert idempotency_repo().reserve("key-1", user["id"], agent["id"], "hash-1")
    body = agent_runtime.AgentResponseRequest(input="do the job", background=False)

    async def run():
        task = asyncio.create_task(
            agent_runtime._durable_agent_response(
                body,
                user,
                agent,
                "run_c",
                "do the job",
                None,
                30,
                "req-1",
                agent_runtime.Response(),
                lambda accepted: agent_runtime._fulfil_idempotency("key-1", user, agent, "hash-1", accepted, 202),
            )
        )
        await asyncio.to_thread(started.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    with env.engine.connect() as conn:
        jobs = conn.execute(sa.text("SELECT id FROM jobs WHERE kind = 'agent_run'")).scalars().all()
    assert len(jobs) == 1
    run_row = env.runs.get("run_c")
    assert (run_row["status"], run_row["job_id"]) == ("queued", jobs[0])
    stored = idempotency_repo().get("key-1", user["id"], agent["id"])
    assert stored["status_code"] == 202
    assert json.loads(stored["response_body"]) == {"job_id": jobs[0], "run_id": "run_c"}
