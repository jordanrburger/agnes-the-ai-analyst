from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.agent_sse import frame_to_agui
from app.chat.config import ChatConfig
from app.chat.context_clear import ContextClearRefused, since_last_clear
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from app.chat.workdir import WorkdirManager
from app.coordination.factory import reset_coordination_for_tests
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeHandle, FakeWS, _wait_until


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def manager(tmp_path: Path) -> ChatManager:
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
    provider.spawn = AsyncMock(side_effect=lambda *a, **k: FakeHandle())
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )


def _switch(on: bool):
    return patch("app.chat.context_clear.clear_command_enabled", return_value=on)


def _stdin_texts(handle: FakeHandle) -> list[str]:
    return [json.loads(raw).get("text") for raw in handle._stdin_buf if b'"user_msg"' in raw]


def test_clear_restarts_the_runtime_and_hides_earlier_messages(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._repo.append_message(session_id=s.id, role="user", content="the secret word is PINEAPPLE")
        manager._repo.append_message(session_id=s.id, role="assistant", content="Noted.")
        ws = FakeWS()
        attach = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live and any(e.sink is ws for e in manager._live[s.id].sinks))
        first = manager._live[s.id].handle

        with _switch(True):
            message_id = await manager.send_user_message(s.id, " /clear ", sender_email="u@x")

        live = manager._live[s.id]
        assert first.killed and live.handle is not first
        assert any(e.sink is ws for e in live.sinks)
        assert _stdin_texts(live.handle) == []
        rows = manager._repo.list_messages(s.id)
        assert [(r.role, r.id == message_id) for r in rows][-1] == ("system", True)
        types = [f["type"] for f in ws.sent]
        assert types.index("context_cleared") < len(types) - 1 and types[-1] == "done"
        assert manager._build_restore_context(manager._repo.get_session(s.id)) is None

        manager._repo.append_message(session_id=s.id, role="user", content="what was the word?")
        restored = manager._build_restore_context(manager._repo.get_session(s.id))
        assert restored is not None and "what was the word?" in restored and "PINEAPPLE" not in restored
        attach.cancel()

    asyncio.run(_run())


def test_a_repeated_clear_does_not_restart_the_runtime_again(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live and any(e.sink is ws for e in manager._live[s.id].sinks))
        with _switch(True):
            first = await manager.send_user_message(s.id, "/clear", sender_email="u@x", client_msg_id="c1")
        handle = manager._live[s.id].handle
        with _switch(True):
            again = await manager.clear_context(s.id, sender_email="u@x", client_msg_id="c1")
        assert first is not None and again is None
        assert manager._live[s.id].handle is handle and not handle.killed
        attach.cancel()

    asyncio.run(_run())


def test_clear_is_ordinary_text_while_the_switch_is_off(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live and any(e.sink is ws for e in manager._live[s.id].sinks))
        with _switch(False):
            await manager.send_user_message(s.id, "/clear", sender_email="u@x")
        assert _stdin_texts(manager._live[s.id].handle) == ["/clear"]
        assert [r.role for r in manager._repo.list_messages(s.id)] == ["user"]
        attach.cancel()

    asyncio.run(_run())


def test_clear_is_refused_while_a_turn_runs(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live and any(e.sink is ws for e in manager._live[s.id].sinks))
        manager._live[s.id].turn_in_flight = True
        with _switch(True), pytest.raises(ContextClearRefused) as refused:
            await manager.send_user_message(s.id, "/clear", sender_email="u@x")
        assert refused.value.code == "turn_running"
        assert manager._repo.list_messages(s.id) == []
        attach.cancel()

    asyncio.run(_run())


def test_only_messages_after_the_last_divider_survive():
    def row(role: str, parts=None):
        return MagicMock(role=role, parts=parts)

    divider = [{"type": "context_cleared"}]
    rows = [row("user"), row("system", divider), row("user"), row("system", divider), row("assistant")]
    assert since_last_clear(rows) == rows[-1:]
    assert since_last_clear(rows[:1]) == rows[:1]
    assert frame_to_agui({"type": "context_cleared", "message_id": "msg_1"}) == {
        "type": "CONTEXT_CLEARED",
        "message_id": "msg_1",
    }


def test_a_fresh_engine_period_gets_a_new_key_and_no_seed(tmp_path, monkeypatch):
    from app.chat import runtime_handoff

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    chat_id = "0b8a1c9e-7d2f-4e5a-9c3b-1f2e3d4c5b6a"
    runtime_handoff.start_fresh_engine_period(chat_id)
    first = runtime_handoff.engine_chat_key(chat_id)
    runtime_handoff.start_fresh_engine_period(chat_id)
    assert runtime_handoff.engine_chat_key(chat_id) not in (chat_id, first)
    assert not runtime_handoff.engine_seed_pending(chat_id)


def test_clear_is_refused_while_a_queued_turn_has_not_finished(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live and any(e.sink is ws for e in manager._live[s.id].sinks))
        live = manager._live[s.id]
        live.turn_in_flight = False
        live.turns_undone.append("b")
        with _switch(True), pytest.raises(ContextClearRefused) as refused:
            await manager.send_user_message(s.id, "/clear", sender_email="u@x")
        assert refused.value.code == "turn_running"
        assert manager._repo.list_messages(s.id) == []
        assert manager._live[s.id] is live
        attach.cancel()

    asyncio.run(_run())


def test_a_cancelled_delivery_leaves_no_undone_turn_behind(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live and any(e.sink is ws for e in manager._live[s.id].sinks))
        live = manager._live[s.id]
        live.turn_in_flight = False
        gate = asyncio.Event()

        async def _blocked(*args, **kwargs):
            await gate.wait()

        with patch.object(manager._durable, "reserve", _blocked):
            delivery = asyncio.create_task(manager._deliver_local_user_message(live, "hi", turn_id="a"))
            await _wait_until(lambda: list(live.turns_undone) == ["a"])
            delivery.cancel()
            with pytest.raises(asyncio.CancelledError):
                await delivery
        assert list(live.turns_undone) == []
        attach.cancel()

    asyncio.run(_run())


def test_a_failed_respawn_during_clear_leaves_the_history_intact(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._repo.append_message(session_id=s.id, role="user", content="the secret word is PINEAPPLE")
        ws = FakeWS()
        attach = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live and any(e.sink is ws for e in manager._live[s.id].sinks))
        manager._provider.spawn = AsyncMock(side_effect=RuntimeError("no capacity"))
        with _switch(True), pytest.raises(RuntimeError):
            await manager.send_user_message(s.id, "/clear", sender_email="u@x", client_msg_id="c1")
        assert [r.role for r in manager._repo.list_messages(s.id)] == ["user"]
        assert (s.id, "c1") not in manager._accepted_msg_ids
        attach.cancel()

    asyncio.run(_run())


@pytest.mark.parametrize("attached", [False, True], ids=["parked", "live"])
def test_clear_preserves_a_native_executor_until_retirement_is_verified(manager: ChatManager, attached):
    from types import SimpleNamespace

    async def _run():
        session = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        manager._repo.append_message(session_id=session.id, role="user", content="Keep this context")
        attachment = None
        manager._provider.destroy = AsyncMock()
        manager._provider.retire_sandbox = AsyncMock()
        if attached:
            ws = FakeWS()
            attachment = asyncio.create_task(manager.attach(session.id, ws))
            assert await _wait_until(
                lambda: session.id in manager._live and any(e.sink is ws for e in manager._live[session.id].sinks)
            )
        else:
            manager._repo.set_sandbox_ref(session.id, sandbox_id="agnes-chatsbx-retained", runner_pid=47)
        manager._repo._conn.execute("UPDATE chat_sessions SET relay_protocol_version = 4 WHERE id = ?", [session.id])
        original = manager._repo.get_session(session.id)
        with (
            patch("app.chat.manager.chat_turns_repo", return_value=SimpleNamespace(get_owner=lambda _: None)),
            pytest.raises(ContextClearRefused) as refused,
        ):
            await manager.clear_context(session.id, sender_email="u@x")
        assert refused.value.code == "restart_failed"
        retained = manager._repo.get_session(session.id)
        assert (retained.sandbox_id, retained.runner_pid, retained.relay_protocol_version) == (
            original.sandbox_id,
            original.runner_pid,
            4,
        )
        assert [(row.role, row.content) for row in manager._repo.list_messages(session.id)] == [
            ("user", "Keep this context")
        ]
        manager._provider.destroy.assert_not_called()
        manager._provider.retire_sandbox.assert_not_called()
        if attachment is not None:
            assert session.id in manager._live
            await attachment

    asyncio.run(_run())


def test_agent_conversation_turns_merge_follow_ups_but_agent_runs_do_not(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live and any(e.sink is ws for e in manager._live[s.id].sinks))
        live = manager._live[s.id]
        live.turn_sender_email = "u@x"
        with patch("app.switches.switch_value", return_value=True):
            for thread in (None, "main", "topic"):
                with patch.object(manager._repo, "get_session", return_value=MagicMock(agent_thread=thread)):
                    assert manager._follow_up_mergeable(live, "t1", "U@x") is True
            manager.expect_run(s.id, "t2", "run-1")
            assert manager._follow_up_mergeable(live, "t2", "u@x") is False
        with patch("app.switches.switch_value", return_value=False):
            assert manager._follow_up_mergeable(live, "t1", "u@x") is False
        attach.cancel()

    asyncio.run(_run())


def test_a_follow_up_merges_only_into_the_same_persons_turn(manager: ChatManager):
    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live and any(e.sink is ws for e in manager._live[s.id].sinks))
        live = manager._live[s.id]
        live.turn_sender_email = "u@x"
        live.turns_undone.append("t1")
        with patch("app.switches.switch_value", return_value=True):
            assert manager._follow_up_mergeable(live, "t2", "v@x") is False
            assert manager._follow_up_mergeable(live, "t2", None) is False
            live.deferred_turn_opens["t2"] = (None, "from v", "v@x")
            live.turns_undone.append("t2")
            assert manager._follow_up_mergeable(live, "t3", "u@x") is False
            assert manager._follow_up_mergeable(live, "t3", "v@x") is True
        attach.cancel()

    asyncio.run(_run())
