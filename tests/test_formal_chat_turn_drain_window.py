"""Formal-model replays: the turn is queued before its stdin write, not after.

``ChatManager._deliver_local_user_message`` writes the ``user_msg`` and awaits
``stdin.drain()``, which yields under write back-pressure (a large message to
a docker/native runner). The runner can start - even finish - the turn inside
that window. ``formal/chat_turn/ChatTurn.tla`` found two traces when the turn
was only recorded in ``LiveSession.turns_undone`` after the drain:

* ``StreamsEnd``: the runner finishes turn 1 before the late append, so its
  ``done`` pops nothing; turn 1 stays as a stale head, turn 2's ``done`` is
  labelled turn 1, and turn 2's agent-session stream skips it and hangs.
* ``OneDelegationPerTurn``: turn 1 delegates inside the window, then the late
  append sees an empty queue and resets the per-turn budget, so turn 1 can
  delegate again.

Real ``ChatManager`` code; only the sandbox is faked, with a stdin whose
``drain()`` blocks on an event the test controls.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import duckdb
import pytest

from app.chat.config import ChatConfig
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from app.chat.workdir import WorkdirManager
from app.coordination.factory import reset_coordination_for_tests
from src.db import _ensure_schema
from tests import chat_fakes
from tests.chat_fakes import FakeHandle, FakeProvider, FakeWS, _wait_until


class _SlowDrainHandle(FakeHandle):
    """A runner whose stdin ``drain()`` blocks while ``drain_gate`` is unset."""

    def __init__(self) -> None:
        super().__init__()
        self.drain_gate: asyncio.Event | None = None

    @property
    def stdin(self):
        outer = self

        class S:
            def write(self, b: bytes) -> None:
                outer._stdin_buf.append(b)

            async def drain(self) -> None:
                if outer.drain_gate is not None:
                    await outer.drain_gate.wait()

        return S()


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def _manager(tmp_path: Path, monkeypatch) -> tuple[ChatManager, FakeProvider]:
    monkeypatch.setattr(chat_fakes, "FakeHandle", _SlowDrainHandle)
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
        config=ChatConfig(enabled=True, concurrency_per_user=5, provider="docker"),
    )
    return mgr, provider


def _written_texts(handle) -> list[str]:
    return [json.loads(b)["text"] for b in handle._stdin_buf if b'"user_msg"' in b]


async def _send_with_blocked_drain(mgr, sid, handle, text) -> asyncio.Task:
    """Start a send whose write lands but whose drain() is still pending."""
    handle.drain_gate = asyncio.Event()
    task = asyncio.create_task(mgr.send_user_message(sid, text, sender_email="u@x"))
    await _wait_until(lambda: text in _written_texts(handle))
    return task


async def _delegation_reason(mgr: ChatManager, chat_id: str) -> str:
    try:
        result = await mgr.handle_delegation(
            chat_id, target_slug="other-agent", message="help", caller_user_id="u1", caller_email="u@x"
        )
    except Exception as exc:  # noqa: BLE001 - past the guards, whatever it is
        return f"passed_guards ({type(exc).__name__})"
    return (
        result["reason"]
        if result["reason"] in ("depth_exceeded", "already_delegated_this_turn")
        else f"passed_guards ({result['reason']})"
    )


def test_a_turn_the_runner_finishes_during_the_drain_does_not_stay_the_executing_turn(tmp_path, monkeypatch):
    mgr, provider = _manager(tmp_path, monkeypatch)

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.API)
        ws = FakeWS()
        await mgr.attach(s.id, ws)
        handle = provider.spawned[0]

        # Turn 1: the runner starts AND finishes it while drain() still waits.
        send_1 = await _send_with_blocked_drain(mgr, s.id, handle, "question 1")
        handle.emit({"type": "done"})
        await _wait_until(lambda: handle.pump_parked)
        handle.drain_gate.set()
        await send_1
        undone_after_1 = list(mgr._live[s.id].turns_undone)

        # Turn 2 is delivered normally and finished by the runner.
        await mgr.send_user_message(s.id, "question 2", sender_email="u@x")
        turn_2 = mgr.current_turn_id(s.id)
        handle.emit({"type": "done"})
        await _wait_until(lambda: handle.pump_parked)
        done_labels = [f.get("turn_id") for f in ws.sent if f.get("type") == "done"]
        await mgr.kill(s.id, reason="test_done")
        return undone_after_1, turn_2, done_labels

    undone_after_1, turn_2, done_labels = asyncio.run(_run())
    assert undone_after_1 == [], f"turn 1 finished but is still queued as executing: {undone_after_1}"
    assert done_labels[-1] == turn_2, f"turn 2's done was labelled {done_labels[-1]}, not {turn_2}"


def test_a_turn_that_delegates_during_the_drain_does_not_get_a_second_delegation(tmp_path, monkeypatch, e2e_env):
    from src.repositories import agents_repo

    agents_repo().create(
        id="ag_other",
        owner_user_id="u1",
        name="other-agent",
        slug="other-agent",
        tables_mode="all",
        plugins_mode="all",
        connections_mode="all",
        memory_mode="all",
        token_budget_monthly=0,
    )
    mgr, provider = _manager(tmp_path, monkeypatch)

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.API)
        await mgr.attach(s.id, FakeWS())
        handle = provider.spawned[0]

        # The runner starts turn 1 and it delegates while drain() still waits.
        send_1 = await _send_with_blocked_drain(mgr, s.id, handle, "question 1")
        first = await _delegation_reason(mgr, s.id)
        handle.drain_gate.set()
        await send_1
        # Still turn 1 (no done yet): its second request must be refused.
        second = await _delegation_reason(mgr, s.id)
        await mgr.kill(s.id, reason="test_done")
        return first, second

    first, second = asyncio.run(_run())
    assert first.startswith("passed_guards"), first
    assert second == "already_delegated_this_turn", (
        f"turn 1 got a second delegation ({second}): the late queue append reset its budget"
    )
