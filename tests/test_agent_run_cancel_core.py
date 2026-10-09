from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path

import pytest

from app.chat import agent_run_cancel, headless, inbound, routing
from app.chat.agent_outcome import (
    AgentRunFailed,
    AgentRunResult,
    cancelled_response_body,
    cancelled_terms,
    parse_cancelled_error,
)
from app.chat.config import ChatConfig
from app.chat.manager import AgentRunCancelled, ChatManager, SessionNotFound, UserMessagePersistedButUndelivered
from app.chat.persistence import ChatRepository
from app.chat.types import SessionState, Surface
from app.chat.workdir import WorkdirManager
from app.coordination.factory import reset_coordination_for_tests
from src.repositories.agent_runs_pg import RunDispatchRefused
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeProvider, FakeWS, _wait_until


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


class VerifyingProvider(FakeProvider):
    done_provenance = True
    done_completion_default = "executor_end"
    verifies_termination = True

    def __init__(self) -> None:
        super().__init__()
        self.verify_results: list[bool | None] = []
        self.verified: list[str] = []
        self.resumed: list[str] = []

    async def verify_terminated(self, *, sandbox_id: str) -> bool | None:
        self.verified.append(sandbox_id)
        return self.verify_results.pop(0) if self.verify_results else None

    async def resume(self, *, sandbox_id, runner_pid, env):
        self.resumed.append(sandbox_id)
        return await super().resume(sandbox_id=sandbox_id, runner_pid=runner_pid, env=env)


class EngineLikeProvider(VerifyingProvider):
    done_completion_default = None
    verifies_termination = False


def _manager(tmp_path: Path, provider: FakeProvider) -> ChatManager:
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
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=5, provider="docker"),
    )


class _Claim:
    def release(self) -> None:
        return None


@pytest.fixture
def evidence(monkeypatch):
    confirmed: list[str] = []
    sessions: list[str] = []
    monkeypatch.setattr(agent_run_cancel, "confirm_cancel", lambda run_id: confirmed.append(run_id) or True)
    monkeypatch.setattr(agent_run_cancel, "confirm_cancels_for_session", lambda chat_id: sessions.append(chat_id) or 1)
    monkeypatch.setattr(agent_run_cancel, "confirm_session_cancels", lambda chat_id: sessions.append(chat_id) or 1)
    monkeypatch.setattr(agent_run_cancel, "cancel_requested", lambda run_id: False)
    monkeypatch.setattr(agent_run_cancel, "hold_unresolved_cancel", lambda run_id, session_id, turn_id: _Claim())
    monkeypatch.setattr(agent_run_cancel, "cancelled_run_for_turn", lambda chat_id, turn_id: None)
    monkeypatch.setattr(agent_run_cancel, "cancelled_run_for_session", lambda chat_id: None)
    return confirmed, sessions


async def _live_session(mgr: ChatManager, surface=Surface.API):
    session = await mgr.create_session(user_email="u@x", surface=surface)
    ws = FakeWS()
    await mgr.attach(session.id, ws)
    await _wait_until(lambda: any(e.sink is ws for e in mgr._live[session.id].sinks))
    return session, ws, mgr._live[session.id]


def _user_msgs(handle):
    frames = [json.loads(b) for b in handle._stdin_buf if b.strip().startswith(b"{")]
    return [f for f in frames if f.get("type") == "user_msg"]


async def _teardown(mgr: ChatManager):
    for chat_id in list(mgr._live):
        await mgr.kill(chat_id, reason="test_done")
    for handle in getattr(mgr._provider, "spawned", []):
        handle.emit_eof()


@pytest.mark.parametrize(
    ("provider_attrs", "frame", "expected"),
    [
        ({}, {"type": "done"}, "unverified"),
        ({"done_provenance": True, "done_completion_default": "executor_end"}, {"type": "done"}, "executor_end"),
        ({"done_provenance": True, "done_completion_default": None}, {"type": "done"}, "unverified"),
        (
            {"done_provenance": True, "done_completion_default": None},
            {"type": "done", "completion": "not_submitted"},
            "not_submitted",
        ),
        (
            {"done_provenance": True, "done_completion_default": "executor_end"},
            {"type": "done", "completion": "unverified"},
            "unverified",
        ),
        ({"done_provenance": True}, {"type": "done", "completion": "bogus"}, "unverified"),
        ({"done_provenance": False}, {"type": "done", "completion": "executor_end"}, "unverified"),
    ],
)
def test_completion_provenance_is_trusted_only_from_a_provider_that_declares_it(
    tmp_path, provider_attrs, frame, expected
):
    provider = FakeProvider()
    for name, value in provider_attrs.items():
        setattr(provider, name, value)
    assert _manager(tmp_path, provider)._done_completion(frame) == expected


def test_a_runner_done_confirms_only_the_matching_turns_run(tmp_path, evidence):
    confirmed, _ = evidence

    async def run():
        mgr = _manager(tmp_path, VerifyingProvider())
        session, _ws, live = await _live_session(mgr)
        mgr.expect_run(session.id, "t1", "run_1")
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        mgr.expect_run(session.id, "t2", "run_2")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: confirmed == ["run_1"] and list(live.turns_undone) == ["t2"])
        first = list(confirmed)
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: len(confirmed) == 2)
        await _teardown(mgr)
        return first, list(confirmed)

    first, after = asyncio.run(run())
    assert first == ["run_1"]
    assert after == ["run_1", "run_2"]


def test_an_unverified_done_an_answer_alone_and_a_teardown_confirm_nothing(tmp_path, evidence):
    confirmed, _ = evidence

    async def run():
        provider = VerifyingProvider()
        mgr = _manager(tmp_path, provider)
        session, ws, live = await _live_session(mgr)
        mgr.expect_run(session.id, "t1", "run_1")
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "an answer"})
        await _wait_until(lambda: any(f.get("type") == "assistant_message" for f in ws.sent))
        live.handle.emit({"type": "done", "completion": "unverified"})
        await _wait_until(lambda: not live.turns_undone)
        mgr.expect_run(session.id, "t2", "run_2")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        await mgr.kill(session.id, reason="session_paused")
        await asyncio.sleep(0.05)
        for handle in provider.spawned:
            handle.emit_eof()
        return [f for f in ws.sent if f.get("type") == "done"]

    done_frames = asyncio.run(run())
    assert confirmed == []
    assert done_frames and all(f.get("completion") == "unverified" for f in done_frames)


def test_a_refused_delivery_leaves_the_running_turn_alone_and_is_not_wrapped(tmp_path, evidence, monkeypatch):
    threads: list[str] = []

    def flagged(run_id):
        threads.append(threading.current_thread().name)
        return run_id == "run_1"

    monkeypatch.setattr(agent_run_cancel, "cancel_requested", flagged)

    async def run():
        mgr = _manager(tmp_path, VerifyingProvider())
        session, _ws, live = await _live_session(mgr)
        await mgr.send_user_message(session.id, "q0", sender_email="u@x", turn_id="t0")
        mgr.expect_run(session.id, "t1", "run_1")
        with pytest.raises(RunDispatchRefused) as refused:
            await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        state = (
            live.turn_id,
            list(live.turns_undone),
            live.turn_in_flight,
            [m["turn_id"] for m in _user_msgs(live.handle)],
        )
        loop_thread = threading.current_thread().name
        await _teardown(mgr)
        return refused.value, state, loop_thread

    exc, state, loop_thread = asyncio.run(run())
    assert not isinstance(exc, UserMessagePersistedButUndelivered)
    assert exc.code == "run_cancelled" and exc.run_id == "run_1"
    assert state == ("t0", ["t0"], True, ["t0"])
    assert threads and all(name != loop_thread for name in threads)


def test_a_failed_cancel_check_still_delivers(tmp_path, evidence, monkeypatch):
    def unavailable(run_id):
        raise RuntimeError("database down")

    monkeypatch.setattr(agent_run_cancel, "cancel_requested", unavailable)

    async def run():
        mgr = _manager(tmp_path, VerifyingProvider())
        session, _ws, live = await _live_session(mgr)
        mgr.expect_run(session.id, "t1", "run_1")
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        sent = [m["turn_id"] for m in _user_msgs(live.handle)]
        await _teardown(mgr)
        return sent

    assert asyncio.run(run()) == ["t1"]


def test_an_api_turn_of_a_cancelled_run_is_refused_without_a_known_run_id(tmp_path, evidence, monkeypatch):
    monkeypatch.setattr(agent_run_cancel, "cancelled_run_for_turn", lambda chat_id, turn_id: "run_9")

    async def run():
        mgr = _manager(tmp_path, VerifyingProvider())
        session, _ws, live = await _live_session(mgr)
        with pytest.raises(RunDispatchRefused) as refused:
            await mgr.send_user_message(session.id, "q", sender_email="u@x", turn_id="t9")
        sent = _user_msgs(live.handle)
        await _teardown(mgr)
        return refused.value, sent

    exc, sent = asyncio.run(run())
    assert exc.run_id == "run_9"
    assert sent == []


def _sandboxed_session(mgr: ChatManager, sandbox_id="sbx-1"):
    session = mgr._repo.create_session(user_email="u@x", surface=Surface.API)
    mgr._repo.set_sandbox_ref(session.id, sandbox_id=sandbox_id, runner_pid=1)
    return mgr._repo.get_session(session.id)


@pytest.mark.parametrize(("verdict", "cleared"), [(True, True), (False, False), (None, False)])
def test_a_cancelled_session_is_torn_down_and_its_refs_kept_unless_verified(
    tmp_path, evidence, monkeypatch, verdict, cleared
):
    _, sessions = evidence
    monkeypatch.setattr(agent_run_cancel, "cancelled_run_for_session", lambda chat_id: "run_1")
    provider = VerifyingProvider()
    provider.verify_results = [verdict]
    mgr = _manager(tmp_path, provider)
    session = _sandboxed_session(mgr)

    async def run():
        return await mgr._refuse_cancelled_respawn(session.id, sandbox_id="sbx-1")

    assert asyncio.run(run()) == "run_1"
    assert provider.destroyed == ["sbx-1"] and provider.verified == ["sbx-1"]
    assert (mgr._repo.get_session(session.id).sandbox_id is None) is cleared
    assert sessions == ([session.id] if cleared else [])


def test_a_swallowed_removal_error_is_not_evidence(tmp_path, evidence, monkeypatch):
    _, sessions = evidence
    monkeypatch.setattr(agent_run_cancel, "cancelled_run_for_session", lambda chat_id: "run_1")

    class SwallowingProvider(VerifyingProvider):
        async def destroy(self, *, sandbox_id) -> None:
            self.destroyed.append(sandbox_id)

    provider = SwallowingProvider()
    provider.verify_results = [False]
    mgr = _manager(tmp_path, provider)
    session = _sandboxed_session(mgr)
    asyncio.run(mgr._refuse_cancelled_respawn(session.id, sandbox_id="sbx-1"))
    assert mgr._repo.get_session(session.id).sandbox_id == "sbx-1"
    assert sessions == []


def test_a_cancelled_session_is_not_resumed_after_a_restart(tmp_path, evidence, monkeypatch):
    monkeypatch.setattr(agent_run_cancel, "cancelled_run_for_session", lambda chat_id: "run_1")
    provider = VerifyingProvider()
    provider.verify_results = [False]
    mgr = _manager(tmp_path, provider)
    session = _sandboxed_session(mgr)

    async def run():
        with pytest.raises(AgentRunCancelled) as refused:
            await mgr._resume_from_row(session)
        return refused.value

    exc = asyncio.run(run())
    assert isinstance(exc, SessionNotFound)
    assert exc.run_id == "run_1"
    assert provider.resumed == [] and provider.spawned == []
    assert session.id not in mgr._live


def test_a_takeover_of_a_cancelled_session_under_the_held_lock_aborts_without_deadlock(tmp_path, evidence, monkeypatch):
    monkeypatch.setattr(agent_run_cancel, "cancelled_run_for_session", lambda chat_id: "run_1")
    monkeypatch.setattr(routing, "owner_of", lambda chat_id: "gw-elsewhere")
    released: list[tuple[str, str]] = []
    monkeypatch.setattr(routing, "release_session", lambda chat_id, gw: released.append((chat_id, gw)))
    provider = VerifyingProvider()
    provider.verify_results = [True]
    mgr = _manager(tmp_path, provider)
    session = _sandboxed_session(mgr)

    async def run():
        with pytest.raises(AgentRunCancelled):
            await asyncio.wait_for(mgr.attach(session.id, FakeWS()), timeout=10)

    asyncio.run(run())
    assert released[0] == (session.id, "gw-elsewhere")
    assert provider.spawned == []
    assert provider.destroyed == ["sbx-1"]
    assert mgr._repo.get_session(session.id).sandbox_id is None
    assert session.id not in mgr._live


def test_a_crashed_runner_of_a_cancelled_session_is_not_respawned(tmp_path, evidence, monkeypatch):
    provider = VerifyingProvider()
    provider.verify_results = [False]
    mgr = _manager(tmp_path, provider)

    async def run():
        session, _ws, live = await _live_session(mgr)
        monkeypatch.setattr(agent_run_cancel, "cancelled_run_for_session", lambda chat_id: "run_1")
        live.handle.emit_eof()
        live.handle.killed = True
        await _wait_until(lambda: live.state == SessionState.DEAD)
        await asyncio.sleep(0.05)
        out = (len(provider.spawned), session.id in mgr._live, live.state)
        for handle in provider.spawned:
            handle.emit_eof()
        return out

    spawned, still_live, state = asyncio.run(run())
    assert spawned == 1
    assert still_live is False
    assert state == SessionState.DEAD


def test_a_fresh_respawn_of_a_cancelled_session_is_refused(tmp_path, evidence, monkeypatch):
    provider = VerifyingProvider()
    provider.verify_results = [None]
    mgr = _manager(tmp_path, provider)

    async def run():
        session, _ws, live = await _live_session(mgr)
        monkeypatch.setattr(agent_run_cancel, "cancelled_run_for_session", lambda chat_id: "run_1")
        with pytest.raises(AgentRunCancelled):
            await mgr._respawn_fresh(live)
        out = (len(provider.spawned), session.id in mgr._live)
        for handle in provider.spawned:
            handle.emit_eof()
        return out

    assert asyncio.run(run()) == (1, False)


def test_a_failed_teardown_keeps_the_identity_and_a_retry_on_the_same_sandbox_confirms(tmp_path, evidence):
    _, sessions = evidence
    provider = VerifyingProvider()
    provider.verify_results = [False, True]
    mgr = _manager(tmp_path, provider)

    async def run():
        session, _ws, live = await _live_session(mgr)
        sandbox_id = mgr._repo.get_session(session.id).sandbox_id
        mgr._run_dispatch[(session.id, "t1")] = ("run_1", sandbox_id)
        first = await mgr.cancel_teardown(session.id, "op1", turn_id="t1", run_id="run_1")
        after_first = (
            inbound.read_kill_ack(session.id, "op1"),
            mgr._repo.get_session(session.id).sandbox_id,
            mgr._live.get(session.id) is live,
            live.state,
            live.cancel_teardown_pending,
            live.handle.killed,
            list(sessions),
        )
        second = await mgr.cancel_teardown(session.id, "op2", turn_id="t1", run_id="run_1")
        after_second = (
            inbound.read_kill_ack(session.id, "op2"),
            mgr._repo.get_session(session.id).sandbox_id,
            session.id in mgr._live,
        )
        for handle in provider.spawned:
            handle.emit_eof()
        return session.id, sandbox_id, first, after_first, second, after_second

    chat_id, sandbox_id, first, after_first, second, after_second = asyncio.run(run())
    ack1, ref1, same_live, state1, pending1, killed1, confirmed1 = after_first
    assert first is False
    assert ack1["ok"] is False
    assert ref1 == sandbox_id
    assert same_live and state1 == SessionState.DEAD and pending1 is True and killed1 is True
    assert confirmed1 == []
    ack2, ref2, still_live = after_second
    assert second is True
    assert ack2["ok"] is True
    assert ref2 is None and still_live is False
    assert provider.verified == [sandbox_id, sandbox_id]
    assert sessions == [chat_id]


def test_an_exception_inside_the_teardown_still_acknowledges_failure(tmp_path, evidence, monkeypatch):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)

    def broken(chat_id):
        raise RuntimeError("store down")

    async def run():
        session, _ws, live = await _live_session(mgr)
        mgr._run_dispatch[(session.id, "t1")] = ("run_1", live.handle.sandbox_id)
        monkeypatch.setattr(mgr._repo, "get_session", broken)
        result = await mgr.cancel_teardown(session.id, "op1", turn_id="t1", run_id="run_1")
        ack = inbound.read_kill_ack(session.id, "op1")
        for handle in provider.spawned:
            handle.emit_eof()
        return result, ack

    result, ack = asyncio.run(run())
    assert result is False
    assert ack["ok"] is False and "RuntimeError" in ack["reason"]


def test_an_engine_session_is_never_torn_down_only_signalled(tmp_path, evidence):
    provider = EngineLikeProvider()
    mgr = _manager(tmp_path, provider)

    async def run():
        session, _ws, live = await _live_session(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        result = await mgr.cancel_teardown(session.id, "op1", turn_id="t1", run_id="run_1")
        ack = inbound.read_kill_ack(session.id, "op1")
        stdin = [json.loads(b) for b in live.handle._stdin_buf if b.strip().startswith(b"{")]
        out = (result, ack, live.handle.killed, provider.destroyed, provider.verified, stdin)
        await _teardown(mgr)
        return out

    result, ack, killed, destroyed, verified, stdin = asyncio.run(run())
    assert result is False
    assert ack["ok"] is False and ack["reason"] == "provider_cannot_verify"
    assert killed is False and destroyed == [] and verified == []
    assert {"type": "cancel", "turn_id": "t1"} in stdin


def test_an_unowned_session_is_terminated_from_its_persisted_identity(tmp_path, evidence):
    _, sessions = evidence
    provider = VerifyingProvider()
    provider.verify_results = [True]
    mgr = _manager(tmp_path, provider)
    session = _sandboxed_session(mgr, "sbx-orphan")
    mgr._run_dispatch[(session.id, "t1")] = ("run_1", "sbx-orphan")
    assert asyncio.run(mgr.terminate_unowned_for_cancel(session.id, turn_id="t1", run_id="run_1")) is True
    assert provider.destroyed == ["sbx-orphan"]
    assert mgr._repo.get_session(session.id).sandbox_id is None
    assert sessions == [session.id]


def test_an_unowned_engine_session_is_left_alone(tmp_path, evidence):
    provider = EngineLikeProvider()
    mgr = _manager(tmp_path, provider)
    session = _sandboxed_session(mgr, "sbx-engine")
    mgr._run_dispatch[(session.id, "t1")] = ("run_1", "sbx-engine")
    assert asyncio.run(mgr.terminate_unowned_for_cancel(session.id, turn_id="t1", run_id="run_1")) is False
    assert provider.destroyed == []


def test_a_delayed_escalation_after_the_sandbox_was_replaced_spares_the_new_sandbox(tmp_path, evidence):
    _, sessions = evidence
    provider = VerifyingProvider()
    provider.verify_results = [True]
    mgr = _manager(tmp_path, provider)

    async def run():
        session, _ws, _live = await _live_session(mgr)
        mgr.expect_run(session.id, "t1", "run_1")
        mgr._run_dispatch[(session.id, "t1")] = ("run_1", "sbx-old")
        result = await mgr.cancel_teardown(session.id, "op1", turn_id="t1", run_id="run_1")
        out = (result, inbound.read_kill_ack(session.id, "op1"), mgr._repo.get_session(session.id).sandbox_id)
        await _teardown(mgr)
        return out

    result, ack, current = asyncio.run(run())
    assert result is False
    assert ack["ok"] is False and ack["reason"] == "sandbox_replaced"
    assert current is not None
    assert provider.destroyed == [] and provider.verified == []
    assert sessions == []


def test_a_delayed_escalation_after_the_cancel_was_confirmed_is_a_no_op(tmp_path, evidence, monkeypatch):
    _, sessions = evidence
    monkeypatch.setattr(agent_run_cancel, "hold_unresolved_cancel", lambda run_id, session_id, turn_id: None)
    provider = VerifyingProvider()
    provider.verify_results = [True]
    mgr = _manager(tmp_path, provider)

    async def run():
        session, _ws, live = await _live_session(mgr)
        mgr._run_dispatch[(session.id, "t1")] = ("run_1", live.handle.sandbox_id)
        result = await mgr.cancel_teardown(session.id, "op1", turn_id="t1", run_id="run_1")
        out = (result, inbound.read_kill_ack(session.id, "op1"), live.state, live.handle.killed)
        await _teardown(mgr)
        return out

    result, ack, state, killed = asyncio.run(run())
    assert result is False
    assert ack["ok"] is False and ack["reason"] == "cancel_resolved"
    assert state != SessionState.DEAD and killed is False
    assert provider.destroyed == [] and sessions == []


@pytest.mark.parametrize("dispatch", [None, ("run_1", None), ("run_other", "sbx-orphan")])
def test_an_unowned_escalation_without_a_provable_identity_refuses(tmp_path, evidence, dispatch):
    _, sessions = evidence
    provider = VerifyingProvider()
    provider.verify_results = [True]
    mgr = _manager(tmp_path, provider)
    session = _sandboxed_session(mgr, "sbx-orphan")
    if dispatch is not None:
        mgr._run_dispatch[(session.id, "t1")] = dispatch
    assert asyncio.run(mgr.terminate_unowned_for_cancel(session.id, turn_id="t1", run_id="run_1")) is False
    assert provider.destroyed == [] and sessions == []
    assert mgr._repo.get_session(session.id).sandbox_id == "sbx-orphan"


def test_an_unowned_escalation_whose_sandbox_was_replaced_refuses(tmp_path, evidence):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    session = _sandboxed_session(mgr, "sbx-new")
    mgr._run_dispatch[(session.id, "t1")] = ("run_1", "sbx-old")
    assert asyncio.run(mgr.terminate_unowned_for_cancel(session.id, turn_id="t1", run_id="run_1")) is False
    assert provider.destroyed == []


def test_a_forwarded_cancel_names_the_turn_and_the_run(tmp_path, monkeypatch):
    published: list[tuple] = []

    async def publish(chat_id, command, **kwargs):
        published.append((chat_id, command, kwargs))
        return 1

    monkeypatch.setattr(inbound, "publish_control", publish)
    monkeypatch.setattr(routing, "owner_of", lambda chat_id: "gw-elsewhere")
    mgr = _manager(tmp_path, FakeProvider())
    assert asyncio.run(mgr.cancel("chat_x", expected_turn_id="t1", run_id="run_1")) == "published"
    assert asyncio.run(mgr.cancel("chat_y")) == "published"
    assert published == [
        ("chat_x", "cancel", {"extra": {"turn_id": "t1", "run_id": "run_1"}}),
        ("chat_y", "cancel", {}),
    ]


def test_the_headless_sink_reads_only_its_own_turn():
    sink = headless.HeadlessSink(expected_turn_id="t1")

    async def run():
        await sink.send_json({"type": "assistant_message", "content": "other", "turn_id": "t0"})
        await sink.send_json({"type": "done", "turn_id": "t0", "completion": "executor_end"})
        early = (sink.answer, sink.done_event.is_set())
        await sink.send_json({"type": "assistant_message", "content": "mine", "turn_id": "t1"})
        await sink.send_json({"type": "done", "turn_id": "t1", "completion": "executor_end"})
        return early

    assert asyncio.run(run()) == ("", False)
    assert sink.answer == "mine"
    assert sink.verified_completion() == "executor_end"
    unbound = headless.HeadlessSink()
    asyncio.run(unbound.send_json({"type": "done", "completion": "executor_end"}))
    assert unbound.verified_completion() == "unverified"
    unlabelled = headless.HeadlessSink(expected_turn_id="t1")
    asyncio.run(unlabelled.send_json({"type": "done", "completion": "executor_end"}))
    assert unlabelled.turn_done is True
    assert unlabelled.verified_completion() == "unverified"


class _OneShotManager:
    def __init__(self, completion="executor_end", refuse=False, send_error=None, attach_error=None):
        self.completion = completion
        self.refuse = refuse
        self.send_error = send_error
        self.attach_error = attach_error
        self.killed: list[tuple] = []
        self.archived: list[str] = []
        self.kill_error = None
        self.sink = None
        self.expected: list[tuple] = []
        self.detached = 0

    async def create_session(self, **kwargs):
        return type("S", (), {"id": "chat_1"})()

    async def attach(self, chat_id, sink, *, is_primary=True):
        if self.attach_error is not None:
            raise self.attach_error
        self.sink = sink

    def expect_run(self, chat_id, turn_id, run_id):
        self.expected.append((chat_id, turn_id, run_id))

    async def send_user_message(self, chat_id, text, *, sender_email=None, turn_id=None):
        if self.refuse:
            raise RunDispatchRefused("cancelled", "run_1")
        if self.send_error is not None:
            raise self.send_error
        await self.sink.send_json({"type": "assistant_message", "content": "partial", "turn_id": "old"})
        await self.sink.send_json({"type": "assistant_message", "content": "the answer", "turn_id": turn_id})
        await self.sink.send_json({"type": "done", "turn_id": turn_id, "completion": self.completion})

    async def detach_sink(self, chat_id, sink):
        self.detached += 1

    async def kill(self, chat_id, *, reason, revoke_preview_tokens=True):
        self.killed.append((chat_id, reason))
        self.revoked_previews = revoke_preview_tokens
        if self.kill_error is not None:
            raise self.kill_error

    def archive_abandoned_session(self, chat_id):
        self.archived.append(chat_id)

    def list_live(self):
        return []


def test_a_one_shot_reports_the_matching_turns_completion_and_registers_its_run():
    mgr = _OneShotManager()
    result = asyncio.run(
        headless.run_one_shot(
            mgr, user_email="u@x", agent_id=None, prompt="p", timeout_s=5, bind_run=lambda c, t: "bound", run_id="run_1"
        )
    )
    assert result["answer"] == "the answer"
    assert result["completion"] == "executor_end"
    assert result["turn_ended"] is True
    assert mgr.expected == [("chat_1", result["turn_id"], "run_1")]


def test_a_one_shot_refused_at_delivery_detaches_and_reraises():
    mgr = _OneShotManager(refuse=True)
    with pytest.raises(RunDispatchRefused):
        asyncio.run(
            headless.run_one_shot(
                mgr,
                user_email="u@x",
                agent_id=None,
                prompt="p",
                timeout_s=5,
                bind_run=lambda c, t: "bound",
                run_id="run_1",
            )
        )
    assert mgr.detached == 1


def _run_one_shot(mgr, **kwargs):
    return asyncio.run(headless.run_one_shot(mgr, user_email="u@x", agent_id=None, prompt="p", timeout_s=5, **kwargs))


def test_a_one_shot_whose_delivery_fails_detaches_and_kills_the_session():
    mgr = _OneShotManager(send_error=SessionNotFound("chat_1"))
    with pytest.raises(SessionNotFound):
        _run_one_shot(mgr)
    assert mgr.detached == 1
    assert mgr.killed == [("chat_1", "one_shot_delivery_failed")]
    assert mgr.revoked_previews is False
    assert mgr.archived == []


def test_a_cancelled_one_shot_detaches_and_kills_the_session():
    mgr = _OneShotManager(send_error=asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        _run_one_shot(mgr)
    assert mgr.detached == 1
    assert mgr.killed == [("chat_1", "one_shot_delivery_failed")]


def test_a_one_shot_whose_attach_fails_kills_the_session():
    mgr = _OneShotManager(attach_error=RuntimeError("spawn failed"))
    with pytest.raises(RuntimeError):
        _run_one_shot(mgr)
    assert mgr.killed == [("chat_1", "one_shot_attach_failed")]
    assert mgr.archived == ["chat_1"]


def test_a_failed_kill_leaves_the_session_unarchived_for_the_orphan_reaper():
    mgr = _OneShotManager(attach_error=RuntimeError("spawn failed"))
    mgr.kill_error = RuntimeError("teardown failed")
    with pytest.raises(RuntimeError, match="spawn failed"):
        _run_one_shot(mgr)
    assert mgr.killed == [("chat_1", "one_shot_attach_failed")]
    assert mgr.archived == []


def test_a_one_shot_refused_by_the_start_guard_after_create_kills_the_session():
    mgr = _OneShotManager()

    def guard(chat_id):
        if chat_id is not None:
            raise RuntimeError("refused")

    with pytest.raises(RuntimeError):
        _run_one_shot(mgr, start_guard=guard)
    assert mgr.killed == [("chat_1", "one_shot_start_refused")]
    assert mgr.archived == ["chat_1"]
    assert mgr.sink is None


def test_a_one_shot_refused_before_create_has_nothing_to_kill():
    mgr = _OneShotManager()

    def guard(chat_id):
        raise RuntimeError("refused")

    with pytest.raises(RuntimeError):
        _run_one_shot(mgr, start_guard=guard)
    assert mgr.killed == []


def test_the_docker_provider_verifies_termination_from_the_container_state():
    from app.chat.docker_provider import DockerSandboxProvider

    class Client:
        def __init__(self, answers):
            self.answers = answers

        async def status(self, name):
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return {"container": answer, "exit_code": None}

    provider = DockerSandboxProvider(image="img")
    provider._client = Client(["absent", "stopped", "running", "paused", RuntimeError("sidecar down"), "weird"])
    verdicts = [asyncio.run(provider.verify_terminated(sandbox_id="s")) for _ in range(6)]
    assert verdicts == [True, True, False, False, None, None]
    assert provider.verifies_termination is True and provider.done_provenance is True


def test_the_engine_provider_cannot_verify_termination():
    from app.chat.kai_engine_provider import KaiEngineProvider

    assert KaiEngineProvider.verifies_termination is False
    assert KaiEngineProvider.done_provenance is True
    provider = KaiEngineProvider.__new__(KaiEngineProvider)
    assert asyncio.run(provider.verify_terminated(sandbox_id="s")) is None


def test_cancelled_terms_keep_the_previous_error_and_result():
    error, result = cancelled_terms(
        session_id="chat_1",
        usage={"input": 1},
        answer="half",
        previous_error='turn_failed: {"code": "x"}',
        previous_result={"answer": "half", "parsed": None},
        code="session_purged",
    )
    assert error.startswith("session_purged: ")
    body = json.loads(error[len("session_purged: ") :])
    assert body == {
        "code": "session_purged",
        "message": "the run's conversation was deleted before the run finished",
        "session_id": "chat_1",
        "usage": {"input": 1},
        "partial_answer": "half",
        "previous_error": 'turn_failed: {"code": "x"}',
    }
    assert result == {"answer": "half", "parsed": None, "partial_answer": "half", "partial": True}
    assert parse_cancelled_error(error) == body
    assert cancelled_response_body(body) == {
        "code": "session_purged",
        "message": body["message"],
        "session_id": "chat_1",
        "usage": {"input": 1},
        "partial_answer": "half",
    }
    assert parse_cancelled_error("turn_failed: {}") is None
    _, scalar = cancelled_terms(session_id=None, usage=None, answer=None, previous_result="raw")
    assert scalar == {"value": "raw", "partial_answer": None, "partial": True}


def test_the_durable_sync_leg_answers_a_cancelled_job_with_a_409():
    from starlette.responses import Response

    from app.api.agent_runtime import _durable_sync_response, _serialize_error

    error, _ = cancelled_terms(session_id="chat_1", usage={"input": 2}, answer="so far")
    status, body = _durable_sync_response(
        {"status": "failed", "error": error}, {"id": "ag_1"}, "req_1", None, Response()
    )
    assert status == 409
    assert body == {
        "code": "run_cancelled",
        "message": "the run was cancelled before it finished",
        "session_id": "chat_1",
        "usage": {"input": 2},
        "partial_answer": "so far",
    }
    assert _serialize_error(error)["code"] == "run_cancelled"


def test_the_worker_carries_completion_and_partial_answers_through_the_handler(monkeypatch):
    from app.chat import agent_usage
    from app.chat import manager as chat_manager
    from app.worker import kinds

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        outcomes = iter(
            [
                {"chat_id": "c1", "answer": "hi", "timed_out": False, "completion": "executor_end"},
                {
                    "chat_id": "c2",
                    "answer": "",
                    "timed_out": False,
                    "error": {"kind": "engine_error", "message": "boom"},
                    "completion": "unverified",
                },
            ]
        )

        async def fake_one_shot(manager, **kw):
            return next(outcomes)

        monkeypatch.setattr(chat_manager, "get_current_chat_manager", lambda: object())
        monkeypatch.setattr(chat_manager, "get_current_chat_loop", lambda: loop)
        monkeypatch.setattr(headless, "run_one_shot", fake_one_shot)
        monkeypatch.setattr(agent_usage, "usage_for_session", lambda a, c: {})
        monkeypatch.setattr(kinds, "_flush_usage_accumulator", lambda: None)
        payload = {"mode": "fresh", "owner_email": "o@x", "agent_id": "a1", "prompt": "p"}
        result = kinds._run_agent_response(payload)
        assert isinstance(result, AgentRunResult)
        assert result.completion == "executor_end"
        assert result["answer"] == "hi"
        with pytest.raises(AgentRunFailed) as failed:
            kinds._run_agent_response(payload)
        assert failed.value.completion == "unverified"
        assert str(failed.value).startswith(kinds.TURN_FAILED_ERROR_PREFIX)
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5)


def test_the_legacy_core_never_runs_on_the_frozen_backend(monkeypatch):
    from app.worker import runtime
    from src import repositories

    monkeypatch.setattr(repositories, "use_pg", lambda: False)
    assert runtime._legacy_agent_core({"kind": "agent_response"}) is False
    assert runtime._reap_hook_enabled() is False
    assert agent_run_cancel.retry_unconfirmed() == {"status": "skipped", "reason": "requires_postgres_backend"}
    monkeypatch.setattr(repositories, "use_pg", lambda: True)
    assert runtime._legacy_agent_core({"kind": "agent_response"}) is True
    assert runtime._legacy_agent_core({"kind": "data-refresh"}) is False


class _SweepRuns:
    def __init__(self, rows):
        self.rows = rows

    def claim_unconfirmed_cancels(self, limit):
        return self.rows


class _SweepManager:
    def __init__(self):
        self.calls: list[tuple] = []

    async def cancel(self, chat_id, *, expected_turn_id=None, run_id=None):
        self.calls.append(("cancel", chat_id, expected_turn_id, run_id))
        return "delivered"

    async def cancel_teardown(self, chat_id, op_id="", *, turn_id=None, run_id=None):
        self.calls.append(("teardown", chat_id, turn_id, run_id))
        return False

    async def terminate_unowned_for_cancel(self, chat_id, *, turn_id=None, run_id=None):
        self.calls.append(("unowned", chat_id, turn_id, run_id))
        return False


def _sweep(monkeypatch, rows, owners, *, manager=True):
    published: list[tuple] = []
    mgr = _SweepManager()
    monkeypatch.setattr(agent_run_cancel, "_use_pg", lambda: True)
    monkeypatch.setattr(agent_run_cancel, "_runs", lambda: _SweepRuns(rows))
    monkeypatch.setattr(routing, "owner_state", lambda chat_id: owners[chat_id])
    monkeypatch.setattr(routing, "owner_of", lambda chat_id: owners[chat_id].owner)
    monkeypatch.setattr(routing, "this_gateway_id", lambda: "gw-here")
    monkeypatch.setattr(agent_run_cancel, "_manager_and_loop", lambda: (mgr, object()) if manager else (None, None))
    monkeypatch.setattr(agent_run_cancel, "_on_loop", lambda loop, coro: asyncio.run(coro))
    monkeypatch.setattr(
        agent_run_cancel, "_publish", lambda session_id, command, extra: published.append((session_id, command, extra))
    )
    return mgr, published, agent_run_cancel.retry_unconfirmed()


def _row(run_id, chat_id, attempts):
    return {"run_id": run_id, "session_id": chat_id, "turn_id": f"turn_{run_id}", "attempts": attempts}


def test_the_sweep_signals_first_then_escalates_and_skips_what_it_cannot_resolve(monkeypatch):
    owners = {
        "c_signal": routing.OwnerState(owner="gw-here", resolved=True),
        "c_here": routing.OwnerState(owner="gw-here", resolved=True),
        "c_away": routing.OwnerState(owner="gw-away", resolved=True),
        "c_none": routing.OwnerState(owner=None, resolved=True),
        "c_unknown": routing.OwnerState(owner=None, resolved=False),
    }
    rows = [
        _row("r1", "c_signal", 2),
        _row("r2", "c_here", 3),
        _row("r3", "c_away", 5),
        _row("r4", "c_none", 3),
        _row("r5", "c_unknown", 0),
    ]
    mgr, published, counts = _sweep(monkeypatch, rows, owners)
    assert counts == {"status": "ok", "signalled": 1, "escalated": 3, "skipped": 1, "errors": 0}
    assert mgr.calls == [
        ("cancel", "c_signal", "turn_r1", "r1"),
        ("teardown", "c_here", "turn_r2", "r2"),
        ("unowned", "c_none", "turn_r4", "r4"),
    ]
    assert len(published) == 1
    session_id, command, extra = published[0]
    assert (session_id, command, extra["turn_id"], extra["run_id"]) == ("c_away", "cancel_teardown", "turn_r3", "r3")
    assert extra["op_id"]


def test_a_sweep_without_a_chat_manager_forwards_the_targeted_cancel(monkeypatch):
    owners = {"c1": routing.OwnerState(owner="gw-away", resolved=True)}
    _, published, counts = _sweep(monkeypatch, [_row("r1", "c1", 0)], owners, manager=False)
    assert counts["signalled"] == 1
    assert published == [("c1", "cancel", {"turn_id": "turn_r1", "run_id": "r1"})]


def test_a_legacy_finalize_notifies_only_when_cancellation_did_not_win(monkeypatch):
    from app.chat import agent_run_close
    from app.worker import runtime

    outcomes = iter(
        [
            {"outcome": "finalized", "run_status": "succeeded"},
            {"outcome": "finalized_cancelled", "run_status": "cancelled"},
        ]
    )
    notified: list[str] = []
    closed: list[str | None] = []
    monkeypatch.setattr(agent_run_cancel, "finalize_legacy", lambda job, lease, status, **kw: next(outcomes))
    monkeypatch.setattr(runtime, "_notify_agent_response_webhooks", lambda job, status: notified.append(status))
    monkeypatch.setattr(agent_run_close, "notify_after_run_close", lambda job_id, status: closed.append(status))
    job = {"id": "j1", "kind": "agent_response"}
    assert runtime._finalize_legacy_agent_response(job, "lease", "done", result={}) == "finalized"
    assert runtime._finalize_legacy_agent_response(job, "lease", "failed", error="x") == "finalized_cancelled"
    assert notified == ["completed"]
    assert closed == ["succeeded"]


def test_a_reaped_run_whose_cancellation_won_is_not_notified_again(monkeypatch):
    from app.chat import agent_run_close
    from app.worker import runtime

    notified: list[str] = []
    closed: list[str | None] = []
    monkeypatch.setattr(runtime, "_notify_agent_response_webhooks", lambda job, status: notified.append(job["id"]))
    monkeypatch.setattr(agent_run_close, "notify_after_run_close", lambda job_id, status: closed.append(status))
    runtime._after_reaped_agent_response({"id": "won", "cancel_won": True, "run_status": "cancelled"})
    runtime._after_reaped_agent_response({"id": "lost", "run_status": "failed"})
    assert notified == ["lost"]
    assert closed == ["failed"]


def test_the_shutdown_drain_finalizes_a_legacy_run_through_the_cancel_core(monkeypatch):
    import time

    from app.worker import runtime

    calls: list[tuple] = []

    class Repo:
        def get(self, job_id):
            return {"id": job_id, "kind": "agent_response", "payload_json": {}}

    def finalize(job, lease_token, status, **kwargs):
        calls.append((job["id"], lease_token, status, kwargs))
        return "finalized_cancelled"

    monkeypatch.setattr(runtime, "_legacy_agent_core", lambda job: True)
    monkeypatch.setattr(runtime, "_jobs_repo", lambda: Repo())
    monkeypatch.setattr(runtime, "_finalize_legacy_agent_response", finalize)

    async def run():
        loop = asyncio.get_running_loop()
        succeeded = loop.create_future()
        succeeded.set_result(AgentRunResult({"answer": "a"}, completion="executor_end"))
        failed = loop.create_future()
        failed.set_exception(AgentRunFailed("turn_failed: {}", answer="half", completion="unverified"))
        entries = {}
        for job_id, lease, future in (("j1", "l1", succeeded), ("j2", "l2", failed)):
            entries[job_id] = runtime._InFlightJob(
                job_id=job_id,
                kind_name="agent_response",
                worker_id="w",
                lease_token=lease,
                retry_in_seconds=None,
                handler_future=future,
                hb_task=asyncio.create_task(asyncio.sleep(3600)),
                lane="light",
                started_at=time.monotonic(),
            )
        await runtime._drain_in_flight(entries, "w", budget_s=5)

    asyncio.run(run())
    assert calls == [
        ("j1", "l1", "done", {"result": {"answer": "a"}, "completion": "executor_end"}),
        (
            "j2",
            "l2",
            "failed",
            {"error": "turn_failed: {}", "answer": "half", "completion": "unverified", "retry_in_seconds": None},
        ),
    ]


def test_a_killed_session_leaves_no_dispatch_entry_behind(tmp_path, evidence):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)

    async def run():
        session, _ws, live = await _live_session(mgr)
        mgr._run_dispatch[(session.id, "t1")] = ("run_1", live.handle.sandbox_id)
        before = dict(mgr._run_dispatch)
        await mgr.kill(session.id, reason="test_done")
        for handle in provider.spawned:
            handle.emit_eof()
        return before, dict(mgr._run_dispatch)

    before, after = asyncio.run(run())
    assert len(before) == 1
    assert after == {}


def test_a_delivered_turn_records_the_sandbox_it_was_written_to(tmp_path, evidence):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)

    async def run():
        session, _ws, live = await _live_session(mgr)
        mgr.expect_run(session.id, "t1", "run_1")
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        out = (mgr._run_dispatch.get((session.id, "t1")), live.handle.sandbox_id)
        await _teardown(mgr)
        return out

    recorded, sandbox_id = asyncio.run(run())
    assert recorded == ("run_1", sandbox_id)


def test_an_unverified_completion_keeps_the_dispatch_identity(tmp_path, evidence):
    mgr = _manager(tmp_path, VerifyingProvider())

    async def run():
        session, _ws, live = await _live_session(mgr)
        mgr.expect_run(session.id, "t1", "run_1")
        mgr._run_dispatch[(session.id, "t1")] = ("run_1", "sbx")
        mgr._record_turn_completion(live, "t1", "unverified", True)
        kept = dict(mgr._run_dispatch)
        await _teardown(mgr)
        return session.id, kept

    chat_id, kept = asyncio.run(run())
    assert kept == {(chat_id, "t1"): ("run_1", "sbx")}


def test_a_destroy_hanging_past_the_deadline_releases_the_claim_and_leaves_the_run_requested(
    tmp_path, evidence, monkeypatch
):
    _, sessions = evidence
    released: list[bool] = []

    class _Held:
        def release(self) -> None:
            released.append(True)

    monkeypatch.setattr(agent_run_cancel, "hold_unresolved_cancel", lambda run_id, session_id, turn_id: _Held())
    monkeypatch.setattr(agent_run_cancel, "teardown_deadline_seconds", lambda: 0.05)

    class HangingProvider(VerifyingProvider):
        async def destroy(self, *, sandbox_id) -> None:
            await asyncio.sleep(30)

    provider = HangingProvider()
    mgr = _manager(tmp_path, provider)
    session = _sandboxed_session(mgr, "sbx-hang")
    mgr._run_dispatch[(session.id, "t1")] = ("run_1", "sbx-hang")

    result = asyncio.run(mgr.terminate_unowned_for_cancel(session.id, turn_id="t1", run_id="run_1"))
    assert result is False
    assert released == [True]
    assert sessions == []
    assert mgr._repo.get_session(session.id).sandbox_id == "sbx-hang"


def test_a_changed_deadline_and_lock_timeout_take_effect_without_a_restart(monkeypatch):
    from app import instance_config
    from src.repositories import agent_runs_pg

    values = {"agent_run_cancel_teardown_deadline_seconds": 7, "agent_run_cancel_lock_timeout_ms": 1234}
    monkeypatch.setattr(instance_config, "get_value", lambda *keys, default=None: values.get(keys[-1], default))
    assert agent_run_cancel.teardown_deadline_seconds() == 7
    assert agent_runs_pg.cancel_lock_timeout_ms() == 1234
    values["agent_run_cancel_teardown_deadline_seconds"] = 9
    values["agent_run_cancel_lock_timeout_ms"] = 99
    assert agent_run_cancel.teardown_deadline_seconds() == 9
    assert agent_runs_pg.cancel_lock_timeout_ms() == 99
    values.clear()
    assert agent_run_cancel.teardown_deadline_seconds() == 20
    assert agent_runs_pg.cancel_lock_timeout_ms() == 5000


def test_a_failed_confirmation_keeps_the_sandbox_reference_for_a_retry(tmp_path, evidence, monkeypatch):
    def failing(chat_id):
        raise RuntimeError("lock timeout")

    monkeypatch.setattr(agent_run_cancel, "confirm_session_cancels", failing)
    provider = VerifyingProvider()
    provider.verify_results = [True]
    mgr = _manager(tmp_path, provider)
    session = _sandboxed_session(mgr, "sbx-1")
    mgr._run_dispatch[(session.id, "t1")] = ("run_1", "sbx-1")
    result = asyncio.run(mgr.terminate_unowned_for_cancel(session.id, turn_id="t1", run_id="run_1"))
    assert result is False
    assert mgr._repo.get_session(session.id).sandbox_id == "sbx-1"
    assert (session.id, "t1") in mgr._run_dispatch


def test_a_claim_acquired_after_the_caller_was_cancelled_is_released(tmp_path, evidence, monkeypatch):
    released: list[bool] = []
    gate = threading.Event()

    class _Late:
        def release(self) -> None:
            released.append(True)

    def slow(run_id, session_id, turn_id):
        gate.wait(5)
        return _Late()

    monkeypatch.setattr(agent_run_cancel, "hold_unresolved_cancel", slow)
    mgr = _manager(tmp_path, VerifyingProvider())
    session = _sandboxed_session(mgr, "sbx-1")
    mgr._run_dispatch[(session.id, "t1")] = ("run_1", "sbx-1")

    async def run():
        task = asyncio.ensure_future(mgr.terminate_unowned_for_cancel(session.id, turn_id="t1", run_id="run_1"))
        await asyncio.sleep(0.2)
        task.cancel()
        gate.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.3)

    asyncio.run(run())
    assert released == [True]
