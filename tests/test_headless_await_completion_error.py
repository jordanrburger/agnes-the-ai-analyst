"""A continuation that attaches after an error-only turn already ended must
return that error at once — its ``done`` frame went out before the sink
attached, so waiting would only run out the timeout (``wait_exhausted``)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.chat import headless


class _Manager:
    def __init__(self, live):
        self._live = live
        self.detached = 0

    async def attach(self, chat_id, sink, is_primary=False):
        return None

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
