"""Formal-model replay: an agent-session POST can end with ANOTHER turn's answer.

Counterexample from ``formal/chat_turn/ChatTurn.tla`` (invariant
``AnswerToOwner``, config ``ChatTurn_DisconnectOnly.cfg``):

1. POST A acquires the turn lease, attaches its sink and sends question A.
2. A's stream ends without a terminal frame from the runner (idle timeout, or
   the client disconnects). The ``finally`` block releases the lease; the turn
   is deliberately NOT cancelled (agent_sessions.py module docstring).
3. POST B acquires the now-free lease, attaches and sends question B. The
   runner is still executing A, so B's ``user_msg`` is buffered behind it
   (runner.py ``pending_frames``), yet ``_deliver_local_user_message`` already
   moved ``LiveSession.turn_id`` to B.
4. The runner finishes A: its ``assistant_message`` + ``done`` are fanned out
   to every seated sink - which is now B's - labelled with B's turn id.
5. B's stream ends with ``RUN_FINISHED`` carrying A's answer; B's own answer
   later arrives with no stream attached.

This test drives the real route coroutine (``post_session_message`` ->
``_event_stream``), the real ``ChatManager`` (attach / spawn / send / pump)
and the in-memory coordination backend. Only the sandbox is faked
(``FakeProvider`` / ``FakeHandle``), and the frames it emits are the ones the
real runner emits at the end of a turn. It FAILED before the fix.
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
from app.coordination.factory import reset_coordination_for_tests
from src.db import _ensure_schema
from tests.chat_fakes import FakeProvider, FakeWS, _wait_until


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
        # Shipped defaults for what happens after a sink leaves: linger, then pause.
        config=ChatConfig(enabled=True, concurrency_per_user=5, provider="docker", detach_linger_seconds=60),
    )
    return mgr, provider


def _events(body: str) -> list[dict]:
    out = []
    for line in body.splitlines():
        if line.startswith("data: "):
            out.append(json.loads(line[len("data: ") :]))
    return out


def test_a_post_never_ends_with_the_previous_turns_answer(tmp_path, monkeypatch):
    from app.api import agent_sessions

    mgr, provider = _manager(tmp_path)
    monkeypatch.setattr(agent_sessions, "get_current_chat_manager", lambda: mgr)
    monkeypatch.setattr(agent_sessions, "_SSE_HEARTBEAT_S", 0.02)
    monkeypatch.setattr(agent_sessions, "_IDLE_TIMEOUT_S", 0.3)
    monkeypatch.setattr(agent_sessions, "log_safe", lambda **kw: None)

    principal = SimpleNamespace(user={"id": "u1", "email": "u@x"}, session=SimpleNamespace(agent_id=None))
    request = SimpleNamespace()

    async def _drain(resp) -> str:
        chunks = []
        async for chunk in resp.body_iterator:
            chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
        return b"".join(chunks).decode()

    async def _run():
        session = await mgr.create_session(user_email="u@x", surface=Surface.API)
        sid = session.id

        # 1-2. POST A: the runner is busy (a slow tool call) and emits nothing,
        # so A's stream ends on the idle timeout and releases the lease.
        resp_a = await agent_sessions.post_session_message(
            sid, agent_sessions.SendSessionMessageBody(input="question A"), request, principal
        )
        body_a = await asyncio.wait_for(_drain(resp_a), timeout=10)
        assert '"code": "idle_timeout"' in body_a
        handle = provider.spawned[0]
        turn_a = mgr.current_turn_id(sid)

        # 3. POST B is admitted (the lease is free) while A is still running.
        resp_b = await agent_sessions.post_session_message(
            sid, agent_sessions.SendSessionMessageBody(input="question B"), request, principal
        )
        turn_b = mgr.current_turn_id(sid)
        assert turn_b != turn_a
        user_msgs = [json.loads(b) for b in handle._stdin_buf if b'"user_msg"' in b]
        assert [m["text"] for m in user_msgs] == ["question A", "question B"]
        drain_b = asyncio.create_task(_drain(resp_b))

        # 4. The runner finishes turn A (B's user_msg is still buffered behind
        # it on the runner side - runner.py pending_frames).
        await _wait_until(lambda: handle._readers_waiting > 0)
        handle.emit({"type": "assistant_message", "content": "ANSWER TO A", "tokens_in": 1, "tokens_out": 1})
        handle.emit({"type": "done"})

        body_b = await asyncio.wait_for(drain_b, timeout=10)
        await mgr.kill(sid, reason="test_done")
        return body_b

    body_b = asyncio.run(_run())
    events = _events(body_b)
    finished = [e for e in events if e.get("type") in ("RUN_FINISHED", "RUN_ERROR")]
    answers = [e.get("content") for e in events if e.get("type") == "TEXT_MESSAGE_END"]

    # The invariant: POST B's response ends with B's own answer, never A's.
    assert "ANSWER TO A" not in answers, (
        f"POST B (question B) ended with turn A's answer: answers={answers}, terminal={finished}"
    )


def test_the_finishing_turns_done_is_labelled_with_that_turn_not_the_one_queued_behind_it(tmp_path):
    """The ``done`` that ends turn A is broadcast BEFORE the manager advances
    to the queued turn B, so it carries A's id: B's stream must not end on it,
    and A's (if still open) must."""
    mgr, provider = _manager(tmp_path)

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.API)
        ws = FakeWS()
        await mgr.attach(s.id, ws)
        await mgr.send_user_message(s.id, "question A", sender_email="u@x")
        turn_a = mgr.current_turn_id(s.id)
        await mgr.send_user_message(s.id, "question B", sender_email="u@x")
        turn_b = mgr.current_turn_id(s.id)
        handle = provider.spawned[0]
        handle.emit({"type": "assistant_message", "content": "ANSWER TO A", "tokens_in": 1, "tokens_out": 1})
        handle.emit({"type": "done"})
        await _wait_until(lambda: handle.pump_parked and any(f.get("type") == "done" for f in ws.sent))
        labels = [(f["type"], f.get("turn_id")) for f in ws.sent if f.get("type") in ("assistant_message", "done")]
        undone = list(mgr._live[s.id].turns_undone)
        await mgr.kill(s.id, reason="test_done")
        return turn_a, turn_b, labels, undone

    turn_a, turn_b, labels, undone = asyncio.run(_run())
    assert labels == [("assistant_message", turn_a), ("done", turn_a)], labels
    assert undone == [turn_b]


def test_a_turn_that_already_answered_cannot_be_cancelled_after_the_fact(tmp_path):
    """A late ``cancel(expected_turn_id=X)`` (e.g. a delayed lease-loss check)
    arriving after X's ``done`` must not write a cancel frame or announce a
    cancellation for an answer that was already delivered."""
    from app.chat.manager import CANCEL_TURN_CHANGED

    mgr, provider = _manager(tmp_path)

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.API)
        ws = FakeWS()
        await mgr.attach(s.id, ws)
        await mgr.send_user_message(s.id, "question X", sender_email="u@x")
        turn_x = mgr.current_turn_id(s.id)
        handle = provider.spawned[0]
        handle.emit({"type": "assistant_message", "content": "ANSWER TO X", "tokens_in": 1, "tokens_out": 1})
        handle.emit({"type": "done"})
        await _wait_until(lambda: handle.pump_parked and any(f.get("type") == "done" for f in ws.sent))
        outcome = await mgr.cancel(s.id, expected_turn_id=turn_x)
        cancels = [b for b in handle._stdin_buf if b'"cancel"' in b]
        announced = [f for f in ws.sent if f.get("type") == "cancelled"]
        await mgr.kill(s.id, reason="test_done")
        return outcome, cancels, announced

    outcome, cancels, announced = asyncio.run(_run())
    assert outcome == CANCEL_TURN_CHANGED
    assert cancels == [] and announced == []
