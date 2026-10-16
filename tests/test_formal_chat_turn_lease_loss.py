"""Formal-model replays: the lease-loss cancel keys on the wrong notion of "turn".

``LiveSession.turn_id`` is the LAST DELIVERED turn (``_deliver_local_user_
message`` installs it at stdin-write time), while the runner executes user
messages FIFO and buffers one that arrives mid-turn (runner.py
``pending_frames``; kai_engine_provider.py does the same). ``ChatManager.
cancel(expected_turn_id=...)`` compares against the former but the runner's
``cancel`` interrupts the latter. ``formal/chat_turn/ChatTurn.tla`` finds both
directions of that mismatch:

* ``LostLeaseStops`` - A provably loses its lease after competitor B already
  delivered its message: ``live.turn_id`` is B's, so A's cancel returns
  ``CANCEL_TURN_CHANGED`` and nothing is cancelled, although the runner is
  still executing A (B's message sits buffered behind it).
* ``CancelHitsIntended`` - a previous turn T0 is still executing (its stream
  ended on idle timeout) when A delivers; A then loses its lease and its
  cancel is DELIVERED because ``live.turn_id`` is A's - but the runner applies
  it to T0, and A's buffered turn runs to completion anyway.

Real code driven: the route coroutine ``post_session_message`` and its
``_event_stream`` / ``_renew_until_lost``, the real ``ChatManager`` (spawn,
attach, send, cancel), the in-memory coordination backend with a short lease
TTL standing in for an expired lease, and - for the runner side - the real
``runner._real_agent_loop`` fed the exact stdin frames the manager wrote,
against the fake SDK ``tests/test_chat_runner.py`` already uses.

The fix: the manager tracks the turns its runner still owes a ``done``
(``LiveSession.turns_undone``), and a turn-targeted cancel names its turn on
the wire, so the runner interrupts it if it is running and drops it unstarted
if it is queued - never the turn ahead of it.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest

from app.chat.config import ChatConfig
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from app.chat.workdir import WorkdirManager
from app.coordination.factory import coordination, reset_coordination_for_tests
from src.db import _ensure_schema
from tests.chat_fakes import FakeProvider


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def _manager(tmp_path: Path) -> tuple[ChatManager, FakeProvider]:
    conn = duckdb.connect(":memory:")
    _ensure_schema(conn)
    repo = ChatRepository(conn)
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
        config=ChatConfig(enabled=True, concurrency_per_user=5, provider="docker", detach_linger_seconds=60),
    )
    return mgr, provider


async def _until(predicate, timeout: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        assert loop.time() < deadline, "condition not met within timeout"
        await asyncio.sleep(0.005)


PRINCIPAL = SimpleNamespace(user={"id": "u1", "email": "u@x"}, session=SimpleNamespace(agent_id=None))


async def _post(agent_sessions, sid: str, text: str):
    return await agent_sessions.post_session_message(
        sid, agent_sessions.SendSessionMessageBody(input=text), SimpleNamespace(), PRINCIPAL
    )


async def _drain(resp) -> str:
    chunks = []
    async for chunk in resp.body_iterator:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    return b"".join(chunks).decode()


def _stdin_frames(handle) -> list[dict]:
    frames = [json.loads(b) for b in handle._stdin_buf]
    return [f for f in frames if f.get("type") in ("user_msg", "cancel")]


def _route_knobs(monkeypatch, agent_sessions, mgr, *, idle_s: float) -> None:
    monkeypatch.setattr(agent_sessions, "get_current_chat_manager", lambda: mgr)
    monkeypatch.setattr(agent_sessions, "log_safe", lambda **kw: None)
    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", idle_s)
    # The renewer's first tick comes AFTER a short lease has lapsed - the
    # "renewals could not reach the backend for a whole TTL" case the grace
    # logic exists for, compressed to test time.
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 1.0)


def test_a_provably_lost_lease_stops_the_turn_it_started(tmp_path, monkeypatch):
    from app.api import agent_sessions

    mgr, provider = _manager(tmp_path)
    _route_knobs(monkeypatch, agent_sessions, mgr, idle_s=30.0)

    async def _run():
        session = await mgr.create_session(user_email="u@x", surface=Surface.API)
        sid = session.id

        # Warm-up turn that completes normally, so the sandbox spawn (slow on
        # a cold process) is not inside A's timing window below.
        resp_w = await _post(agent_sessions, sid, "warm up")
        drain_w = asyncio.create_task(_drain(resp_w))
        await _until(
            lambda: provider.spawned and [f["text"] for f in _stdin_frames(provider.spawned[0])] == ["warm up"]
        )
        provider.spawned[0].emit({"type": "done"})
        await asyncio.wait_for(drain_w, timeout=10)

        # POST A: lease with a short TTL; the runner is busy on A (silent).
        monkeypatch.setattr(agent_sessions, "_TURN_LOCK_TTL_S", 0.3)
        resp_a = await _post(agent_sessions, sid, "question A")
        turn_a = mgr.current_turn_id(sid)
        drain_a = asyncio.create_task(_drain(resp_a))

        # A's lease lapses before its renewer's first tick; B is admitted.
        lock_key = f"{agent_sessions._TURN_LOCK_PREFIX}{sid}"
        assert coordination().lease_owner(lock_key) is not None
        await _until(lambda: coordination().lease_owner(lock_key) is None)
        monkeypatch.setattr(agent_sessions, "_TURN_LOCK_TTL_S", 600)
        resp_b = await _post(agent_sessions, sid, "question B")
        drain_b = asyncio.create_task(_drain(resp_b))

        # A's renewer now gets `lease_renew -> False`: a PROVEN loss.
        body_a = await asyncio.wait_for(drain_a, timeout=10)
        handle = provider.spawned[0]
        frames = _stdin_frames(handle)

        drain_b.cancel()
        await mgr.kill(sid, reason="test_done")
        return body_a, turn_a, frames

    body_a, turn_a, frames = asyncio.run(_run())

    assert '"code": "lease_lost"' in body_a, body_a
    # The runner never answered A (no `done` was emitted), so A is still the
    # turn it is executing; B's user_msg is buffered behind it.
    assert [f["text"] for f in frames if f["type"] == "user_msg"] == ["warm up", "question A", "question B"]
    # Invariant LostLeaseStops: the loser of the lease stops the turn it started.
    assert any(f["type"] == "cancel" for f in frames), (
        f"A provably lost its lease but its turn ({turn_a}) was left running: "
        f"cancel was skipped as CANCEL_TURN_CHANGED because live.turn_id already named B. "
        f"stdin={frames}"
    )


def test_a_lease_loss_cancel_stops_its_own_turn_not_the_one_the_runner_is_on(tmp_path, monkeypatch):
    from app.api import agent_sessions
    from app.chat import runner
    from tests.test_chat_runner import _make_fake_sdk

    mgr, provider = _manager(tmp_path)
    _route_knobs(monkeypatch, agent_sessions, mgr, idle_s=0.3)

    async def _drive_route():
        session = await mgr.create_session(user_email="u@x", surface=Surface.API)
        sid = session.id

        # POST T0: the runner is busy on it; the stream idle-times out and
        # releases the lease (the turn is not cancelled - documented).
        body_0 = await asyncio.wait_for(_drain(await _post(agent_sessions, sid, "question 0")), timeout=10)
        assert '"code": "idle_timeout"' in body_0

        # POST A with a short lease, which lapses; the renewer proves the loss.
        monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 30.0)
        monkeypatch.setattr(agent_sessions, "_TURN_LOCK_TTL_S", 0.3)
        resp_a = await _post(agent_sessions, sid, "question A")
        body_a = await asyncio.wait_for(_drain(resp_a), timeout=10)
        frames = _stdin_frames(provider.spawned[0])
        await mgr.kill(sid, reason="test_done")
        return body_a, frames

    body_a, frames = asyncio.run(_drive_route())
    assert '"code": "lease_lost"' in body_a, body_a
    # The manager DID deliver A's cancel (live.turn_id was A's).
    assert [f["type"] for f in frames] == ["user_msg", "user_msg", "cancel"], frames

    # Replay those exact stdin frames into the real runner loop. Turn 0 is
    # still running when the cancel arrives; left alone it finishes on its own
    # a moment later, and an interrupt would end it at once.
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)
    interrupted_queries: list[str] = []
    orig_init = mod.ClaudeSDKClient.__init__

    def _init(self, options):
        orig_init(self, options)
        self._interrupt_evt = asyncio.Event()
        self._last_query = None

        async def _query(text):
            self.calls.append(("query", text))
            self._last_query = text

        async def _interrupt():
            self.calls.append(("interrupt", None))
            interrupted_queries.append(self._last_query)
            self._interrupt_evt.set()

        def _receive():
            text = self._last_query

            async def _gen():
                if text == "question 0":
                    try:  # a long turn: ends early only if interrupted
                        await asyncio.wait_for(self._interrupt_evt.wait(), timeout=0.5)
                        return
                    except TimeoutError:
                        pass
                yield mod.AssistantMessage(content=[mod.TextBlock(text=f"answer to {text}")])
                yield mod.ResultMessage()

            return _gen()

        self.query = _query
        self.interrupt = _interrupt
        self.receive_response = _receive

    monkeypatch.setattr(mod.ClaudeSDKClient, "__init__", _init)

    async def _run_runner():
        queue: asyncio.Queue = asyncio.Queue()
        for f in frames:
            queue.put_nowait(f)
        queue.put_nowait({"type": "_eof"})
        await asyncio.wait_for(runner._real_agent_loop(queue, Path("/tmp")), timeout=5)

    asyncio.run(_run_runner())
    answers = [f["content"] for f in emitted if f["type"] == "assistant_message"]

    # Invariant CancelHitsIntended: the cancel issued for turn A stops turn A -
    # which was still queued, so it is dropped unstarted - and never turn 0.
    assert interrupted_queries == [] and answers == ["answer to question 0"], (
        f"the cancel meant for turn A interrupted {interrupted_queries}, answers={answers}"
    )
    # The dropped turn still answers with its own `done`, so the manager's
    # in-order count of outstanding turns stays exact.
    assert [f["type"] for f in emitted].count("done") == 2, emitted


def test_a_lease_proven_lost_during_attach_sends_nothing(tmp_path, monkeypatch):
    """The renewer can prove the lease lost while ``attach()`` is still
    spawning the sandbox. That request must not then put its message on a
    runner a competitor may already hold."""
    from fastapi import HTTPException

    from app.api import agent_sessions

    mgr, provider = _manager(tmp_path)
    _route_knobs(monkeypatch, agent_sessions, mgr, idle_s=30.0)
    monkeypatch.setattr(agent_sessions, "_TURN_LOCK_RENEW_S", 0.3)
    real_attach = mgr.attach
    real_renew = agent_sessions._renew_turn_lease
    proven_lost = asyncio.Event()

    async def _recording_renew(lock_key, lock_holder):
        outcome = await real_renew(lock_key, lock_holder)
        if outcome == agent_sessions._RENEW_LOST:
            proven_lost.set()
        return outcome

    monkeypatch.setattr(agent_sessions, "_renew_turn_lease", _recording_renew)

    async def _slow_attach(session_id, sink):
        await real_attach(session_id, sink)
        # The sandbox spawn outlasts the lease: it lapses and the renewer
        # proves the loss before attach() returns.
        await asyncio.wait_for(proven_lost.wait(), timeout=10)
        await asyncio.sleep(0)  # let the renewer set lease_lost

    async def _run():
        session = await mgr.create_session(user_email="u@x", surface=Surface.API)
        monkeypatch.setattr(agent_sessions, "_TURN_LOCK_TTL_S", 0.2)
        monkeypatch.setattr(mgr, "attach", _slow_attach)
        with pytest.raises(HTTPException) as exc:
            await _post(agent_sessions, session.id, "question A")
        frames = _stdin_frames(provider.spawned[0])
        await mgr.kill(session.id, reason="test_done")
        return exc.value, frames

    exc, frames = asyncio.run(_run())
    assert exc.status_code == 409 and exc.detail == {"code": "turn_in_flight"}
    assert [f for f in frames if f["type"] == "user_msg"] == [], frames


def test_a_late_cancel_for_a_turn_that_already_finished_interrupts_nothing(monkeypatch):
    """Between turns, a turn-targeted cancel naming the turn that just sent
    its ``done`` (a delayed lease-loss cancel) is ignored - never an
    interrupt of an idle client."""
    from app.chat import runner
    from tests.test_chat_runner import _make_fake_sdk

    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)

    async def _run():
        queue: asyncio.Queue = asyncio.Queue()
        loop_task = asyncio.create_task(runner._real_agent_loop(queue, Path("/tmp")))
        await queue.put({"type": "user_msg", "text": "question 1", "turn_id": "t1"})
        await _until(lambda: any(f.get("type") == "done" for f in emitted), timeout=5)
        await queue.put({"type": "cancel", "turn_id": "t1"})
        await queue.put({"type": "_eof"})
        await asyncio.wait_for(loop_task, timeout=5)
        return mod.ClaudeSDKClient.instances[-1].calls

    calls = asyncio.run(_run())
    assert [f["type"] for f in emitted].count("done") == 1, emitted
    assert ("interrupt", None) not in calls, calls
