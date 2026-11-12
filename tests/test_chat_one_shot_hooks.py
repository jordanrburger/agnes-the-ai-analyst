from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.chat.headless import run_one_shot


class _RecordingManager:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.create_kwargs: dict = {}
        self.killed: list[tuple[str, str]] = []
        self.archived: list[str] = []
        self._sink = None

    async def create_session(self, **kwargs):
        self.calls.append("create_session")
        self.create_kwargs = kwargs
        return SimpleNamespace(id="chat-1")

    async def attach(self, chat_id, sink, *, is_primary):
        self.calls.append("attach")
        self._sink = sink

    async def send_user_message(self, chat_id, prompt, *, sender_email, **kwargs):
        self.calls.append("send_user_message")
        await self._sink.send_json({"type": "assistant_message", "content": "an answer"})
        await self._sink.send_json({"type": "done"})

    async def detach_sink(self, chat_id, sink):
        self.calls.append("detach_sink")

    def list_live(self):
        return []

    async def kill(self, chat_id, *, reason, revoke_preview_tokens=True):
        self.calls.append("kill")
        self.killed.append((chat_id, reason))

    def archive_abandoned_session(self, chat_id):
        self.calls.append("archive")
        self.archived.append(chat_id)


@pytest.fixture
def fake_manager() -> _RecordingManager:
    return _RecordingManager()


def _run(manager, **kwargs):
    return asyncio.run(
        run_one_shot(manager, user_email="runner@system.local", agent_id=None, prompt="q", timeout_s=5, **kwargs)
    )


def test_the_hook_runs_after_create_and_before_send(fake_manager):
    def hook(chat_id: str) -> None:
        fake_manager.calls.append(f"hook:{chat_id}")

    result = _run(fake_manager, on_session_created=hook)
    ordered = [c for c in fake_manager.calls if c in ("create_session", "hook:chat-1", "send_user_message")]
    assert ordered == ["create_session", "hook:chat-1", "send_user_message"]
    assert result["answer"] == "an answer"


def test_memory_off_reaches_create_session(fake_manager):
    _run(fake_manager, memory_off=True)
    assert fake_manager.create_kwargs["memory_off"] is True


def test_a_failing_hook_kills_and_archives_the_session(fake_manager):
    def hook(chat_id: str) -> None:
        raise ValueError("refused")

    with pytest.raises(ValueError, match="refused"):
        _run(fake_manager, on_session_created=hook)
    assert fake_manager.killed == [("chat-1", "one_shot_hook_refused")]
    assert fake_manager.archived == ["chat-1"]
    assert "attach" not in fake_manager.calls
    assert "send_user_message" not in fake_manager.calls


def test_callers_that_pass_neither_see_no_change(fake_manager):
    result = _run(fake_manager)
    assert "memory_off" not in fake_manager.create_kwargs
    assert fake_manager.calls == ["create_session", "attach", "send_user_message", "detach_sink"]
    assert fake_manager.killed == [] and fake_manager.archived == []
    assert (result["chat_id"], result["answer"], result["timed_out"]) == ("chat-1", "an answer", False)
