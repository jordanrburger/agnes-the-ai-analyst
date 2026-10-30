from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.chat.types import ChatMessage
from src.tool_call_capture import extract_tool_calls, extract_tool_results


class _FakeManager:
    def __init__(self) -> None:
        self.killed: list[str] = []
        self.kill_reasons: list[str] = []
        self.archived: list[str] = []
        self.fail_kill = False
        self.messages: list = []
        self._repo = SimpleNamespace(list_messages=self._list_messages)

    def _list_messages(self, chat_id):
        return list(self.messages)

    async def kill(self, chat_id, *, reason, revoke_preview_tokens=True):
        self.killed.append(chat_id)
        self.kill_reasons.append(reason)
        if self.fail_kill:
            raise RuntimeError("sandbox delete failed")

    def archive_abandoned_session(self, chat_id):
        self.archived.append(chat_id)


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()


@pytest.fixture
def fake_manager() -> _FakeManager:
    return _FakeManager()


@pytest.fixture
def executor(fake_manager, loop, monkeypatch):
    from app.chat.check_executor import ChatTurnExecutor

    monkeypatch.setattr("app.chat.check_executor._session_cost", lambda chat_id: 0.25)
    return ChatTurnExecutor(fake_manager, loop)


def _message(role, content, *, parts=None, tool_calls=None):
    return ChatMessage(
        id=f"m-{role}",
        session_id="s-1",
        role=role,
        content=content,
        tool_calls=tool_calls,
        tokens_in=None,
        tokens_out=None,
        model=None,
        created_at=datetime.now(UTC),
        parts=parts,
    )


def _one_shot(answer="the answer", *, timed_out=False, error=None, session_id="s-1", seen=None):
    async def fake(manager, *, on_session_created, **kwargs):
        if seen is not None:
            seen.update(kwargs)
        on_session_created(session_id)
        return {"chat_id": session_id, "answer": answer, "timed_out": timed_out, "error": error}

    return fake


def test_a_finished_turn_returns_answer_messages_and_cost(executor, fake_manager, monkeypatch):
    tool = {"type": "tool", "tool": "mcp__agnes__query", "state": "output-available", "result": "rows", "args": {}}
    fake_manager.messages = [_message("user", "q"), _message("assistant", "the answer", parts=[tool])]
    seen: dict = {}
    monkeypatch.setattr("app.chat.check_executor.run_one_shot", _one_shot(seen=seen))
    hooked: list[str] = []
    outcome = executor.run(question="q", on_session_created=hooked.append, timeout_s=5)
    assert outcome.session_id == "s-1" and hooked == ["s-1"]
    assert (outcome.answer, outcome.error, outcome.timed_out, outcome.cost_usd) == ("the answer", None, False, 0.25)
    assert [m["role"] for m in outcome.messages] == ["user", "assistant"]
    assert all("parts" in m and "tool_calls" in m for m in outcome.messages)
    assert [c.name for c in extract_tool_calls(outcome.messages)] == ["mcp__agnes__query"]
    assert extract_tool_results(outcome.messages)[0]["result"] == "rows"
    assert seen["memory_off"] is True
    assert seen["user_email"] == "memory-check-runner@system.local"
    assert seen["agent_id"] is None and seen["prompt"] == "q" and seen["timeout_s"] == 5
    assert fake_manager.killed == ["s-1"] and fake_manager.kill_reasons == ["memory_check_done"]
    assert fake_manager.archived == ["s-1"]


def test_the_session_is_killed_and_archived_even_when_the_turn_fails(executor, fake_manager, monkeypatch):
    async def fails(manager, *, on_session_created, **_):
        on_session_created("s-2")
        raise RuntimeError("runner crashed")

    monkeypatch.setattr("app.chat.check_executor.run_one_shot", fails)
    outcome = executor.run(question="q", on_session_created=lambda _sid: None, timeout_s=5)
    assert (outcome.session_id, outcome.error, outcome.answer) == ("s-2", "turn_failed", "")
    assert fake_manager.killed == ["s-2"] and fake_manager.archived == ["s-2"]


def test_a_timeout_is_reported_and_the_session_still_closed(executor, fake_manager, monkeypatch):
    monkeypatch.setattr("app.chat.check_executor.run_one_shot", _one_shot(answer="", timed_out=True))
    outcome = executor.run(question="q", on_session_created=lambda _sid: None, timeout_s=5)
    assert (outcome.timed_out, outcome.error) == (True, "timeout")
    assert fake_manager.killed == ["s-1"] and fake_manager.archived == ["s-1"]


def test_a_chat_spend_cap_reads_as_a_chat_limit(executor, fake_manager, monkeypatch):
    async def capped(*_, **__):
        raise RuntimeError("daily_budget_exhausted")

    monkeypatch.setattr("app.chat.check_executor.run_one_shot", capped)
    outcome = executor.run(question="q", on_session_created=lambda _sid: None, timeout_s=5)
    assert outcome.error == "chat_limit:daily_budget_exhausted"


def test_a_spend_cap_error_frame_reads_as_a_chat_limit(executor, fake_manager, monkeypatch):
    error = {"kind": "daily_budget", "message": "Daily spend cap of $1.00 reached. Try again tomorrow."}
    monkeypatch.setattr("app.chat.check_executor.run_one_shot", _one_shot(answer="", error=error))
    outcome = executor.run(question="q", on_session_created=lambda _sid: None, timeout_s=5)
    assert outcome.error == "chat_limit:daily_budget"
    assert fake_manager.killed == ["s-1"]


def test_an_engine_error_frame_reads_as_turn_failed(executor, fake_manager, monkeypatch):
    error = {"kind": "engine_error", "message": "boom"}
    monkeypatch.setattr("app.chat.check_executor.run_one_shot", _one_shot(answer="", error=error))
    outcome = executor.run(question="q", on_session_created=lambda _sid: None, timeout_s=5)
    assert outcome.error == "turn_failed:engine_error"


def test_a_concurrency_cap_is_its_own_error(executor, fake_manager, monkeypatch):
    from app.chat.manager import ConcurrencyCapHit

    async def capped(*_, **__):
        raise ConcurrencyCapHit("cap reached", active=5, cap=5)

    monkeypatch.setattr("app.chat.check_executor.run_one_shot", capped)
    outcome = executor.run(question="q", on_session_created=lambda _sid: None, timeout_s=5)
    assert (outcome.session_id, outcome.error, outcome.cost_usd) == (None, "concurrency_cap", 0.0)
    assert fake_manager.killed == [] and fake_manager.archived == []


def test_a_kill_failure_is_logged_not_raised(executor, fake_manager, monkeypatch, caplog):
    fake_manager.fail_kill = True
    monkeypatch.setattr("app.chat.check_executor.run_one_shot", _one_shot())
    with caplog.at_level("ERROR", logger="app.chat.check_executor"):
        outcome = executor.run(question="q", on_session_created=lambda _sid: None, timeout_s=5)
    assert (outcome.answer, outcome.error) == ("the answer", None)
    assert fake_manager.killed == ["s-1"] and fake_manager.archived == ["s-1"]
    assert any("closing session s-1 failed" in r.getMessage() for r in caplog.records)


def test_a_cancelled_wait_still_closes_the_sandbox(executor, fake_manager, monkeypatch):
    async def stalls(manager, *, on_session_created, **_):
        on_session_created("s-stuck")
        await asyncio.Event().wait()

    monkeypatch.setattr("app.chat.check_executor.run_one_shot", stalls)
    monkeypatch.setattr("app.chat.check_executor.WAIT_MARGIN_S", 0)
    outcome = executor.run(question="q", on_session_created=lambda _sid: None, timeout_s=1)
    assert (outcome.session_id, outcome.error) == ("s-stuck", "timeout")
    assert fake_manager.killed == ["s-stuck"] or fake_manager.killed == ["s-stuck", "s-stuck"]
    assert "s-stuck" in fake_manager.archived


def test_a_check_turn_keeps_its_database_calls_off_the_event_loop(fake_manager, loop, monkeypatch):
    from app.chat.check_executor import ChatTurnExecutor

    async def turn_of_the_loop() -> None:
        return None

    def needs_the_loop() -> None:
        asyncio.run_coroutine_threadsafe(turn_of_the_loop(), loop).result(timeout=5)

    calls: list[str] = []

    def reads(name, value):
        def call(*_args, **_kwargs):
            needs_the_loop()
            calls.append(name)
            return value

        return call

    async def create_session(**_kwargs):
        return SimpleNamespace(id="s-1")

    def archive(chat_id):
        needs_the_loop()
        fake_manager.archived.append(chat_id)

    def register(session_id):
        needs_the_loop()
        calls.append("add_attempt")
        raise RuntimeError("the attempt row was taken")

    fake_manager.create_session = create_session
    fake_manager.archive_abandoned_session = archive
    fake_manager._repo = SimpleNamespace(list_messages=reads("list_messages", [_message("user", "q")]))
    monkeypatch.setattr("app.chat.check_executor._session_cost", reads("session_cost", 0.25))
    outcome = ChatTurnExecutor(fake_manager, loop).run(question="q", on_session_created=register, timeout_s=10)
    assert set(calls) == {"add_attempt", "list_messages", "session_cost"}
    assert (outcome.session_id, outcome.error, outcome.cost_usd) == ("s-1", "turn_failed", 0.25)
    assert [m["role"] for m in outcome.messages] == ["user"]
    assert set(fake_manager.archived) == {"s-1"}


def test_the_error_codes_are_the_closed_vocabulary():
    from app.chat.check_executor import EXECUTOR_ERRORS

    assert EXECUTOR_ERRORS == ("chat_limit", "concurrency_cap", "turn_failed", "timeout", "sandbox_full")
