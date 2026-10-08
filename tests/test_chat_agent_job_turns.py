from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.chat import agent_job_turns
from app.chat.agent_job_turns import (
    BoundTurn,
    BoundTurns,
    TurnEnvelope,
    agent_job_outcome_processor,
    leave_for_sweeper,
    register_agent_job_outcome_processor,
)
from app.chat.config import ChatConfig
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from app.chat.workdir import WorkdirManager
from app.coordination.factory import reset_coordination_for_tests
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeProvider, FakeWS, _wait_until


@pytest.fixture
def duck(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    reset_coordination_for_tests()
    repo = ChatRepository(migrated_system_db())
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
    processed: list = []

    async def processor(envelope) -> None:
        processed.append(envelope)

    register_agent_job_outcome_processor(processor)
    yield mgr, provider, processed
    register_agent_job_outcome_processor(None)
    reset_coordination_for_tests()


def test_the_protocol_is_absent_on_the_duckdb_backend(duck):
    assert agent_job_turns.protocol_repo() is None
    assert asyncio.run(agent_job_turns.open_binding_for_chat("chat_x")) is None
    assert asyncio.run(agent_job_turns.binding_for_turn("chat_x", "t")) is None
    assert agent_job_turns.record_envelope(TurnEnvelope("chat_x", "t", "job", 1, "final", answer="a")) is False


def test_a_supplied_turn_id_is_used_and_the_turn_ends_as_before_on_duckdb(duck):
    mgr, provider, processed = duck

    async def run():
        session = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        task = asyncio.create_task(mgr.attach(session.id, ws))
        await _wait_until(lambda: any(e.sink is ws for e in getattr(mgr._live.get(session.id), "sinks", [])))
        await mgr.send_user_message(session.id, "hello", turn_id="turn-supplied")
        handle = mgr._live[session.id].handle
        handle.emit({"type": "assistant_message", "content": "hi"})
        handle.emit({"type": "done"})
        await _wait_until(lambda: handle.pump_parked)
        await mgr._pause_live(mgr._live[session.id])
        sent = [json.loads(b) for b in handle._stdin_buf if b.strip().startswith(b"{")]
        messages = mgr._repo.list_messages(session.id)
        await mgr.kill(session.id, reason="test_done")
        for spawned in provider.spawned:
            spawned.emit_eof()
        await asyncio.wait({task}, timeout=5)
        return sent, messages

    sent, messages = asyncio.run(run())
    assert [f["turn_id"] for f in sent if f.get("type") == "user_msg"] == ["turn-supplied"]
    assert [(m.role, m.content) for m in messages] == [("user", "hello"), ("assistant", "hi")]
    assert processed == []
    assert mgr._agent_job_turns.tasks == {}


def test_the_default_outcome_processor_leaves_the_job_for_the_sweeper():
    register_agent_job_outcome_processor(None)
    assert agent_job_outcome_processor() is leave_for_sweeper
    assert asyncio.run(leave_for_sweeper(TurnEnvelope("c", "t", "j", 1, "final"))) is None


def test_captured_outcomes_follow_the_protocol_precedence():
    turns = BoundTurns()
    turns.remember(BoundTurn("c", "t", "j", 1, "gw"))
    assert turns.capture(TurnEnvelope("c", "t", "j", 1, "interrupted")) is not None
    assert turns.capture(TurnEnvelope("c", "t", "j", 1, "final", answer="a")) is not None
    assert turns.capture(TurnEnvelope("c", "t", "j", 1, "interrupted")) is None
    assert turns.capture(TurnEnvelope("c", "t", "j", 1, "error", error_kind="x")) is None
    assert turns.running_here("gw") == []
    taken = turns.take("c", "t")
    assert (taken.kind, taken.answer) == ("final", "a")
    assert turns.get("c", "t") is None
