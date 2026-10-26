"""A continuation that attaches after an error-only turn already ended must
return that error at once — its ``done`` frame went out before the sink
attached, so waiting would only run out the timeout (``wait_exhausted``)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.chat import headless


class _Manager:
    def __init__(self, live, replay=()):
        self._live = live
        self._replay = list(replay)
        self.detached = 0

    async def attach(self, chat_id, sink, is_primary=False):
        for frame in self._replay:
            await sink.send_json(frame)
        await sink.send_json({"type": "ready", "turn_in_flight": self._live.turn_in_flight})

    def list_live(self):
        return [self._live]

    async def detach_sink(self, chat_id, sink):
        self.detached += 1


def test_error_only_turn_already_ended_returns_its_error(monkeypatch):
    live = SimpleNamespace(
        chat_id="c1", turn_in_flight=False, turn_error_kind="engine_error", turn_error_message="sandbox died"
    )
    mgr = _Manager(live)
    monkeypatch.setattr(headless, "_last_assistant_message", lambda m, c: None)

    async def _never(*a, **k):
        raise AssertionError("must not wait for a done frame that already went out")

    monkeypatch.setattr(headless, "_wait_for_sink", _never)
    out = asyncio.run(headless.await_completion(mgr, chat_id="c1", timeout_s=30, agent_id="a", owner_user_id="u"))
    assert out["answer"] is None
    assert out["timed_out"] is False
    assert out["error"] == {"kind": "engine_error", "message": "sandbox died"}
    assert mgr.detached == 1


def test_ended_turn_without_error_or_answer_still_waits(monkeypatch):
    live = SimpleNamespace(chat_id="c1", turn_in_flight=False, turn_error_kind=None, turn_error_message=None)
    mgr = _Manager(live)
    monkeypatch.setattr(headless, "_last_assistant_message", lambda m, c: None)
    called = {}

    async def _wait(*a, **k):
        called["yes"] = True
        return True

    monkeypatch.setattr(headless, "_wait_for_sink", _wait)
    asyncio.run(headless.await_completion(mgr, chat_id="c1", timeout_s=1, agent_id="a", owner_user_id="u"))
    assert called == {"yes": True}


def test_an_empty_assistant_message_after_an_error_is_the_error_not_a_success(monkeypatch):
    live = SimpleNamespace(
        chat_id="c1", turn_in_flight=False, turn_error_kind="engine_error", turn_error_message="boom"
    )
    mgr = _Manager(live)
    monkeypatch.setattr(headless, "_last_assistant_message", lambda m, c: "")

    async def _harvest(*a, **k):
        raise AssertionError("an errored turn is not harvested as a completed one")

    monkeypatch.setattr(headless, "_harvest_after_turn", _harvest)
    out = asyncio.run(headless.await_completion(mgr, chat_id="c1", timeout_s=30, agent_id="a", owner_user_id="u"))
    assert out["error"] == {"kind": "engine_error", "message": "boom"}
    assert out["answer"] is None


def test_a_real_answer_despite_an_error_frame_still_answers(monkeypatch):
    live = SimpleNamespace(chat_id="c1", turn_in_flight=False, turn_error_kind="tool_error", turn_error_message="x")
    mgr = _Manager(live)
    monkeypatch.setattr(headless, "_last_assistant_message", lambda m, c: "done it")

    async def _harvest(*a, **k):
        return None

    monkeypatch.setattr(headless, "_harvest_after_turn", _harvest)
    out = asyncio.run(headless.await_completion(mgr, chat_id="c1", timeout_s=30, agent_id="a", owner_user_id="u"))
    assert out["answer"] == "done it"
    assert "error" not in out or not out.get("error")


def test_a_turn_that_ended_before_the_sink_attached_returns_the_persisted_answer(monkeypatch):
    live = SimpleNamespace(chat_id="c1", turn_in_flight=False, turn_error_kind=None, turn_error_message=None)
    mgr = _Manager(
        live,
        replay=[{"type": "approval_request", "id": "ap1"}, {"type": "activity", "label": "thinking"}],
    )
    monkeypatch.setattr(headless, "_last_assistant_message", lambda m, c: "the answer")
    harvested = []

    async def _harvest(*a, **k):
        harvested.append(a[1])

    async def _never(*a, **k):
        raise AssertionError("must not wait for a done frame that already went out")

    monkeypatch.setattr(headless, "_harvest_after_turn", _harvest)
    monkeypatch.setattr(headless, "_wait_for_sink", _never)
    out = asyncio.run(headless.await_completion(mgr, chat_id="c1", timeout_s=1800, agent_id="a", owner_user_id="u"))
    assert out == {"chat_id": "c1", "answer": "the answer", "timed_out": False}
    assert harvested == ["c1"]
    assert mgr.detached == 1


def test_a_turn_in_flight_waits_and_returns_the_answer_from_its_done_frame(monkeypatch):
    live = SimpleNamespace(chat_id="c1", turn_in_flight=True, turn_error_kind=None, turn_error_message=None)
    mgr = _Manager(live)

    def _persisted(m, c):
        raise AssertionError("a turn in flight is answered by its frames, not by persisted storage")

    async def _harvest(*a, **k):
        return None

    monkeypatch.setattr(headless, "_last_assistant_message", _persisted)
    monkeypatch.setattr(headless, "_harvest_after_turn", _harvest)

    async def _run():
        mgr.attached = asyncio.Event()
        task = asyncio.create_task(
            headless.await_completion(mgr, chat_id="c1", timeout_s=5, agent_id="a", owner_user_id="u")
        )
        await asyncio.wait_for(mgr.attached.wait(), timeout=2)
        await asyncio.sleep(0)
        assert not task.done()
        sink = mgr.seated
        await sink.send_json({"type": "assistant_message", "content": "late answer"})
        await sink.send_json({"type": "done"})
        return await asyncio.wait_for(task, timeout=2)

    original_attach = mgr.attach

    async def _attach(chat_id, sink, is_primary=False):
        mgr.seated = sink
        await original_attach(chat_id, sink, is_primary=is_primary)
        mgr.attached.set()

    mgr.attach = _attach
    out = asyncio.run(_run())
    assert out["answer"] == "late answer"
    assert out["timed_out"] is False
    assert mgr.detached == 1


def test_a_timed_out_wait_that_falls_back_to_storage_keeps_the_turn_error(monkeypatch):
    live = SimpleNamespace(chat_id="c1", turn_in_flight=True, turn_error_kind=None, turn_error_message=None)
    mgr = _Manager(live)
    monkeypatch.setattr(headless, "_last_assistant_message", lambda m, c: "partial")

    async def _wait(manager, chat_id, sink, timeout_s, **k):
        await sink.send_json({"type": "error", "kind": "budget_exhausted", "message": "cap"})
        return True

    monkeypatch.setattr(headless, "_wait_for_sink", _wait)
    out = asyncio.run(headless.await_completion(mgr, chat_id="c1", timeout_s=1, agent_id="a", owner_user_id="u"))
    assert out["answer"] == "partial"
    assert out["timed_out"] is False
    assert out["error"] == {"kind": "budget_exhausted", "message": "cap"}
