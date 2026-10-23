from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.chat import headless


class _Repo:
    def __init__(self, turn_id, answers):
        self._turn_id = turn_id
        self._answers = list(answers)
        self.reads = 0

    def get_session(self, session_id):
        return None

    def latest_turn_id(self, session_id, **kwargs):
        return self._turn_id

    def assistant_message_for_turn(self, session_id, turn_id):
        index = min(self.reads, len(self._answers) - 1)
        self.reads += 1
        return self._answers[index].get(turn_id)


class _Manager:
    def __init__(self, repo):
        self._repo = repo
        self.attached = 0

    async def attach(self, chat_id, sink, is_primary=False):
        self.attached += 1

    def list_live(self):
        return []

    async def detach_sink(self, chat_id, sink):
        return None


def _route(monkeypatch, owners):
    sequence = list(owners)
    monkeypatch.setattr(headless.routing, "this_gateway_id", lambda: "gw-here")

    def _owner(chat_id):
        return sequence.pop(0) if len(sequence) > 1 else sequence[0]

    monkeypatch.setattr(headless.routing, "owner_of", _owner)
    monkeypatch.setattr(headless, "_OBSERVE_POLL_S", 0.01)


def _answer(content):
    return SimpleNamespace(role="assistant", content=content)


def test_foreign_owner_is_observed_without_attaching(monkeypatch):
    _route(monkeypatch, ["gw-other"])
    before = {"t1": _answer("a1")}
    after = {"t1": _answer("a1"), "t2": _answer("a2")}
    mgr = _Manager(_Repo("t2", [before, before, after]))
    out = asyncio.run(headless.await_completion(mgr, chat_id="c1", timeout_s=5, agent_id="a", owner_user_id="u"))
    assert mgr.attached == 0
    assert out == {"chat_id": "c1", "answer": "a2", "timed_out": False, "error": None}


def test_an_answer_of_an_earlier_turn_is_not_the_answer(monkeypatch):
    _route(monkeypatch, ["gw-other"])
    mgr = _Manager(_Repo("t2", [{"t1": _answer("a1")}]))
    out = asyncio.run(headless.await_completion(mgr, chat_id="c1", timeout_s=0.05, agent_id="a", owner_user_id="u"))
    assert mgr.attached == 0
    assert out["answer"] is None
    assert out["timed_out"] is True


def test_own_or_absent_owner_keeps_the_attach_path(monkeypatch):
    async def _wait(*a, **k):
        return False

    monkeypatch.setattr(headless, "_wait_for_sink", _wait)
    for owner in ("gw-here", None):
        _route(monkeypatch, [owner])
        mgr = _Manager(_Repo("t2", [{}]))
        asyncio.run(headless.await_completion(mgr, chat_id="c1", timeout_s=1, agent_id="a", owner_user_id="u"))
        assert mgr.attached == 1


def test_owner_vanishing_mid_poll_falls_back_to_attach(monkeypatch):
    waited = {}

    async def _wait(manager, chat_id, sink, timeout_s, **k):
        waited["timeout_s"] = timeout_s
        return False

    monkeypatch.setattr(headless, "_wait_for_sink", _wait)
    _route(monkeypatch, ["gw-other", "gw-other", None])
    mgr = _Manager(_Repo("t2", [{"t1": _answer("a1")}]))
    asyncio.run(headless.await_completion(mgr, chat_id="c1", timeout_s=30, agent_id="a", owner_user_id="u"))
    assert mgr.attached == 1
    assert 0 < waited["timeout_s"] <= 30


def test_an_interrupted_foreign_turn_is_a_failure_not_an_answer(monkeypatch):
    _route(monkeypatch, ["gw-other"])
    notice = SimpleNamespace(
        role="assistant",
        content="The turn was interrupted.",
        tool_calls=[{"interrupted": True, "reason": "human_input_timeout"}],
    )
    mgr = _Manager(_Repo("t2", [{"t2": notice}]))
    out = asyncio.run(headless.await_completion(mgr, chat_id="c1", timeout_s=5, agent_id="a", owner_user_id="u"))
    assert mgr.attached == 0
    assert out["answer"] is None
    assert out["timed_out"] is False
    assert out["error"] == {"kind": "interrupted", "message": "human_input_timeout"}


def test_a_failed_foreign_turn_reports_its_own_error_kind(monkeypatch):
    _route(monkeypatch, ["gw-other"])
    failed = SimpleNamespace(
        role="assistant",
        content="",
        tool_calls=[
            {
                "interrupted": True,
                "reason": "turn_failed",
                "error_kind": "budget_exhausted",
                "error_message": "Daily AI budget reached.",
            }
        ],
    )
    mgr = _Manager(_Repo("t2", [{"t2": failed}]))
    out = asyncio.run(headless.await_completion(mgr, chat_id="c1", timeout_s=5, agent_id="a", owner_user_id="u"))
    assert mgr.attached == 0
    assert out["answer"] is None
    assert out["error"] == {"kind": "budget_exhausted", "message": "Daily AI budget reached."}
