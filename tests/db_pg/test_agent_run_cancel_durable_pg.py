from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from app.chat import agent_job_turns, agent_jobs, agent_run_cancel
from app.chat.agent_job_turns import register_agent_job_outcome_processor
from app.chat.config import ChatConfig
from app.chat.manager import ChatManager, set_current_chat_manager
from app.chat.workdir import WorkdirManager
from app.coordination.factory import reset_coordination_for_tests
from app.worker import kinds_agent_run
from app.worker.registry import ClaimContext, HandedOff
from src.duckdb_conn import _open_duckdb
from tests.chat_fakes import FakeProvider, _wait_until

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def env(pg_engine, monkeypatch, tmp_path):
    from alembic.config import Config

    from tests.db_pg._schema_replay import migrate_to_head

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    monkeypatch.setenv("DATABASE_URL", str(pg_engine.url))
    from src import db_pg

    db_pg.dispose()
    reset_coordination_for_tests()
    from app.chat import agent_usage, webhook_delivery
    from app.chat.persistence import ChatRepository
    from app.worker import kinds
    from src.repositories.agent_job_protocol_pg import AgentJobProtocolPgRepository
    from src.repositories.agent_runs_pg import AgentRunsPgRepository
    from src.repositories.jobs_pg import JobsPgRepository

    def _targets(*, agent_id, job_id, status):
        notification = {"event": f"job.{status}", "job_id": job_id, "agent_slug": "a", "status": status, "ts": "t"}
        return [{"id": "wh_a"}], notification

    monkeypatch.setattr(webhook_delivery, "_job_event_targets", _targets)
    monkeypatch.setattr(kinds, "_flush_usage_accumulator", lambda: None)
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
        engine=pg_engine,
        mgr=mgr,
        provider=provider,
        protocol=AgentJobProtocolPgRepository(pg_engine),
        jobs=JobsPgRepository(pg_engine),
        runs=AgentRunsPgRepository(pg_engine),
    )
    register_agent_job_outcome_processor(None)
    set_current_chat_manager(None)
    reset_coordination_for_tests()
    db_pg.dispose()


def _payload():
    return {
        "mode": "fresh",
        "owner_user_id": "u_owner",
        "owner_email": "owner@example.com",
        "agent_id": "ag_1",
        "prompt": "do the job",
        "metadata": {},
        "response_format": None,
        "origin": None,
    }


def _run_spec():
    return {"id": "run_1", "agent_id": "ag_1", "owner_user_id": "u_owner", "trigger_kind": "api", "prompt": "p"}


def _trust_the_runners_done(env):
    env.provider.done_provenance = True
    env.provider.done_completion_default = "executor_end"


async def _dispatched(env):
    set_current_chat_manager(env.mgr)
    created = agent_jobs.create_job(_payload(), run=_run_spec())
    claimed = env.jobs.claim_next(kinds=["agent_run"], worker_id="w1")
    assert claimed["id"] == created["id"]
    result = await asyncio.to_thread(
        kinds_agent_run.start_agent_run, claimed["payload_json"], ClaimContext(claimed["id"], claimed["lease_token"])
    )
    assert isinstance(result, HandedOff)
    binding = env.protocol.get_binding(claimed["id"])
    live = env.mgr._live[binding["chat_id"]]
    assert live.run_for_turn == {binding["turn_id"]: "run_1"}
    return claimed["id"], binding, live


async def _shutdown(env):
    for chat_id in list(env.mgr._live):
        await env.mgr.kill(chat_id, reason="test_done")
    for handle in env.provider.spawned:
        handle.emit_eof()


def _cancel_frames(handle):
    frames = [json.loads(b) for b in handle._stdin_buf if b.strip().startswith(b"{")]
    return [f for f in frames if f.get("type") == "cancel"]


async def _cancel():
    return await asyncio.to_thread(agent_run_cancel.request_cancel, "run_1", "u_owner")


@pytest.mark.parametrize("settled_by", ["expired_binding", "stuck_outcome"])
def test_an_answer_only_settlement_accepts_the_cancel_and_confirms_only_on_the_runners_own_end(
    env, monkeypatch, settled_by
):
    async def run():
        job_id, binding, live = await _dispatched(env)
        live.handle.emit({"type": "assistant_message", "content": "the answer"})
        await _wait_until(
            lambda: (env.protocol.get_turn_outcome(binding["chat_id"], binding["turn_id"]) or {}).get("kind") == "final"
        )
        if settled_by == "expired_binding":
            with env.engine.begin() as conn:
                conn.execute(
                    sa.text("UPDATE agent_job_bindings SET owner_lease_expires_at = :t WHERE job_id = :j"),
                    {"t": datetime.now(UTC) - timedelta(seconds=5), "j": job_id},
                )
        else:
            monkeypatch.setattr(agent_jobs, "STUCK_OUTCOME_GRACE", timedelta(seconds=-1))
        await asyncio.to_thread(agent_jobs.sweep, {})
        settled = (env.jobs.get(job_id)["status"], dict(env.runs.get("run_1")))
        first = await _cancel()
        retry = await _cancel()
        after_cancel = (env.jobs.get(job_id)["status"], dict(env.runs.get("run_1")))
        swept = await asyncio.to_thread(agent_jobs.sweep, {})
        unconfirmed = env.runs.get("run_1")["cancel_confirmed_at"]
        signals = _cancel_frames(live.handle)
        _trust_the_runners_done(env)
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: env.runs.get("run_1")["cancel_confirmed_at"] is not None)
        last = await _cancel()
        await _shutdown(env)
        return binding, settled, first, retry, after_cancel, swept, unconfirmed, signals, last

    binding, settled, first, retry, after_cancel, swept, unconfirmed, signals, last = asyncio.run(run())
    job_status, run_row = settled
    assert job_status == "done"
    assert (run_row["status"], run_row["completion_verified_at"]) == ("succeeded", None)
    assert first["state"] == "requested"
    assert first["completion_verified"] is False
    assert retry["state"] == "requested"
    job_status, run_row = after_cancel
    assert job_status == "done"
    assert run_row["status"] == "succeeded"
    assert run_row["cancel_requested_at"] is not None
    assert swept["cancels"]["signalled"] == 1
    assert unconfirmed is None
    assert signals and all(f["turn_id"] == binding["turn_id"] for f in signals)
    assert last["state"] == "already_cancelled"


@pytest.mark.parametrize(
    ("done_frame", "expected"),
    [
        ({"type": "done"}, "finished"),
        ({"type": "done", "completion": "not_submitted"}, "finished"),
        ({"type": "done", "completion": "unverified"}, "requested"),
    ],
)
def test_a_settlement_on_the_runners_own_end_refuses_the_cancel_and_an_unverified_end_does_not(
    env, done_frame, expected
):
    async def run():
        job_id, _binding, live = await _dispatched(env)
        _trust_the_runners_done(env)
        if done_frame.get("completion") != "not_submitted":
            live.handle.emit({"type": "assistant_message", "content": "the answer"})
        live.handle.emit(done_frame)
        await _wait_until(lambda: env.jobs.get(job_id)["status"] in ("done", "failed"), timeout=10)
        run_row = dict(env.runs.get("run_1"))
        decision = await _cancel()
        await _shutdown(env)
        return run_row, decision

    run_row, decision = asyncio.run(run())
    assert (run_row["completion_verified_at"] is not None) is (expected == "finished")
    assert decision["state"] == expected


def test_a_cancel_before_the_answer_settles_the_run_cancelled_with_its_partial_answer(env):
    async def run():
        job_id, _binding, live = await _dispatched(env)
        first = await _cancel()
        live.handle.emit({"type": "assistant_message", "content": "half an answer"})
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: env.jobs.get(job_id)["status"] == "failed", timeout=10)
        job = env.jobs.get(job_id)
        run_row = dict(env.runs.get("run_1"))
        await _shutdown(env)
        return first, job, run_row

    first, job, run_row = asyncio.run(run())
    assert first["state"] == "requested"
    code, body = job["error"].split(": ", 1)
    assert code == "run_cancelled"
    assert json.loads(body)["partial_answer"] == "half an answer"
    assert job["payload_json"]["result"]["partial"] is True
    assert run_row["status"] == "cancelled"
    assert run_row["cancel_confirmed_at"] is None
