from __future__ import annotations

import asyncio

import pytest

from tests._system_db import migrated_system_db
from tests.test_chat_session_status import _attach_live, _run_pump


@pytest.fixture(autouse=True)
def _reset_coordination():
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def manager(tmp_path):
    from unittest.mock import AsyncMock, MagicMock

    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from app.chat.workdir import WorkdirManager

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
    provider = MagicMock()
    provider.spawn = AsyncMock()
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )


@pytest.fixture
def recorded(monkeypatch):
    calls: list[tuple[str, str | None, dict]] = []

    def _record(session_id, run_id, frame):
        calls.append((session_id, run_id, frame))
        return "written"

    monkeypatch.setattr("app.chat.manager.record_turn_end_frame", _record)
    return calls


def _progress(turn_id, seq, compactions):
    return {"type": "run_progress", "engine": "claude-code", "turn_id": turn_id, "seq": seq, "compactions": compactions}


def _end(turn_id, seq, compactions):
    return {
        "type": "run_end",
        "engine": "claude-code",
        "turn_id": turn_id,
        "seq": seq,
        "final": True,
        "compactions": compactions,
        "facts": {"terminal_observed": True},
    }


def test_run_frames_reach_the_recorder_and_never_a_sink_or_the_transcript(manager, recorded, monkeypatch):
    from app import switches
    from app.chat.types import COPILOT_TOOL_DENIAL_FRAMES_PER_TURN
    from tests.chat_fakes import FakeWS

    switch_value = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name, *a, **k: name == "copilot_conversations" or switch_value(name, *a, **k)
    )
    audits: list[dict] = []
    monkeypatch.setattr(manager, "_write_audit_off_loop", lambda **kwargs: audits.append(kwargs))
    denied = {"type": "tool_denied", "turn_id": "turn-a", "tool": "agnes-catalog", "reason": "unpaired"}
    forged = {"type": "tool_denied", "turn_id": "turn-a", "tool": "rm -rf /; echo", "reason": "free text"}

    async def _run():
        sink = FakeWS()
        live = _attach_live(manager, "chat-a", "u@x", sink)
        live.run_bindings["turn-a"] = "run-a"
        await _run_pump(
            manager,
            live,
            [
                _progress("turn-a", 1, 1),
                denied,
                *[forged] * COPILOT_TOOL_DENIAL_FRAMES_PER_TURN,
                _end("turn-a", 2, 1),
                {"type": "done"},
            ],
            until=lambda: any(f.get("type") == "done" for f in sink.sent),
        )
        assert [f["type"] for f in sink.sent if f["type"].startswith("run_") or f["type"] == "tool_denied"] == []
        denials = [(a["action"], a["result"], a["details"]) for a in audits if a["action"] == "chat.tool_denied"]
        assert len(denials) == COPILOT_TOOL_DENIAL_FRAMES_PER_TURN
        assert denials[:2] == [
            (
                "chat.tool_denied",
                "denied",
                {
                    "session_id": "chat-a",
                    "run_id": "run-a",
                    "turn_id": "turn-a",
                    "tool": "agnes-catalog",
                    "reason": "unpaired",
                },
            ),
            (
                "chat.tool_denied",
                "denied",
                {"session_id": "chat-a", "run_id": "run-a", "turn_id": "turn-a", "tool": "other", "reason": "other"},
            ),
        ]
        assert [(c[0], c[1], c[2]["type"]) for c in recorded] == [
            ("chat-a", "run-a", "run_progress"),
            ("chat-a", "run-a", "run_end"),
        ]
        assert "turn-a" not in live.run_bindings
        assert live.turn_buffer == []

    asyncio.run(_run())


def test_a_frame_writes_to_the_run_of_the_turn_it_names_not_the_newest_turn(manager, recorded):
    from tests.chat_fakes import FakeWS

    async def _run():
        sink = FakeWS()
        live = _attach_live(manager, "chat-b", "u@x", sink)
        live.run_bindings.update({"turn-a": "run-a", "turn-b": "run-b"})
        await _run_pump(
            manager,
            live,
            [_end("turn-a", 1, 2), _end("turn-b", 1, 0), {"type": "done"}],
            until=lambda: any(f.get("type") == "done" for f in sink.sent),
        )
        assert [(c[1], c[2]["turn_id"]) for c in recorded] == [("run-a", "turn-a"), ("run-b", "turn-b")]
        assert live.run_bindings == {}

    asyncio.run(_run())


def test_a_turn_with_no_binding_is_resolved_by_session_and_turn(manager, recorded):
    from tests.chat_fakes import FakeWS

    async def _run():
        sink = FakeWS()
        live = _attach_live(manager, "chat-c", "u@x", sink)
        await _run_pump(
            manager,
            live,
            [_end("turn-x", 1, 0), {"type": "done"}],
            until=lambda: any(f.get("type") == "done" for f in sink.sent),
        )
        assert [(c[0], c[1]) for c in recorded] == [("chat-c", None)]

    asyncio.run(_run())


def test_a_failing_recorder_never_stops_the_turn(manager, monkeypatch):
    from tests.chat_fakes import FakeWS

    def _boom(session_id, run_id, frame):
        raise RuntimeError("database down")

    monkeypatch.setattr("app.chat.manager.record_turn_end_frame", _boom)

    async def _run():
        sink = FakeWS()
        live = _attach_live(manager, "chat-d", "u@x", sink)
        await _run_pump(
            manager,
            live,
            [_end("turn-a", 1, 0), {"type": "done"}],
            until=lambda: any(f.get("type") == "done" for f in sink.sent),
        )
        assert any(f.get("type") == "done" for f in sink.sent)

    asyncio.run(_run())


def test_the_recorder_ignores_frames_it_cannot_order(monkeypatch):
    from app.chat import agent_run_chat

    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    assert agent_run_chat.record_turn_end_frame("s", None, {"type": "run_end", "seq": 1}) is None
    assert agent_run_chat.record_turn_end_frame("s", None, {"type": "run_end", "turn_id": "t"}) is None
    assert agent_run_chat.record_turn_end_frame("s", None, {"type": "run_end", "turn_id": "t", "seq": 0}) is None


@pytest.mark.parametrize("engine", ["claude-code", "copilot"])
def test_the_recorder_passes_the_final_count_and_a_validated_detail(monkeypatch, engine):
    from app.chat import agent_run_chat

    seen: dict = {}

    class _Repo:
        def record_end_facts(self, **kwargs):
            seen.update(kwargs)
            return "written"

    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("src.repositories.agent_runs_repo", lambda: _Repo())
    frame = {
        "type": "run_end",
        "engine": engine,
        "turn_id": "t1",
        "seq": 3,
        "compactions": 1,
        "facts": {
            "stop_reason": "end_turn",
            "errors": ["private text"],
            "terminal_observed": True,
            "compactions_complete": True,
            "background_tasks_pending": 0,
            "copilot_diagnostics": {"maintenance_failures": 1, "maintenance_attempt_id": "private-id"},
        },
    }
    assert agent_run_chat.record_turn_end_frame("sess", "run-1", frame) == "written"
    assert seen["compactions"] == 1
    assert seen["session_id"] == "sess" and seen["run_id"] == "run-1" and seen["turn_id"] == "t1"
    assert seen["end_detail"]["final"] is True
    assert seen["end_detail"]["seq"] == 3
    assert seen["end_detail"]["compactions_complete"] is True
    assert seen["end_detail"]["background_tasks_pending"] == 0
    if engine == "copilot":
        assert seen["end_detail"]["copilot_diagnostics"] == {"maintenance_failures": 1}
    assert "private" not in str(seen["end_detail"])


def test_a_progress_frame_is_never_final_and_a_kai_end_carries_no_count(monkeypatch):
    from app.chat import agent_run_chat

    seen: list[dict] = []

    class _Repo:
        def record_end_facts(self, **kwargs):
            seen.append(kwargs)
            return "written"

    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("src.repositories.agent_runs_repo", lambda: _Repo())
    agent_run_chat.record_turn_end_frame(
        "s", "r", {"type": "run_progress", "engine": "claude-code", "turn_id": "t", "seq": 1, "compactions": 2}
    )
    agent_run_chat.record_turn_end_frame(
        "s",
        "r",
        {"type": "run_end", "engine": "kai-agent", "turn_id": "t", "seq": 1, "final": True, "compactions": None},
    )
    assert seen[0]["end_detail"]["final"] is False and seen[0]["compactions"] == 2
    assert seen[1]["end_detail"]["final"] is True and seen[1]["compactions"] is None


def test_opening_a_chat_run_binds_it_to_the_turn(manager, monkeypatch):
    from app.chat.agent_run_chat import ChatRun
    from tests.chat_fakes import FakeWS

    monkeypatch.setattr(
        "app.chat.manager.open_chat_run",
        lambda **kwargs: ChatRun(run_id="run-9", owner_is_chatting=True, owner_user_id="u1"),
    )
    live = _attach_live(manager, "chat-e", "u@x", FakeWS())
    live.turn_id = "turn-9"
    manager._open_agent_run(live, agent_id="ag", user_id="u1", prompt="p")
    assert live.run_bindings == {"turn-9": "run-9"}
