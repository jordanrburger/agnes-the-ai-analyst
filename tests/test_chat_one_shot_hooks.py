from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.auth.scoring_identity import ScoringAuthorityLost, ScoringBinding, session_columns
from app.auth.system_users import BRAIN_SCORE_RUNNER_USER_EMAIL as RUNNER
from app.chat import tool_runtime
from app.chat.headless import run_one_shot

BINDING = ScoringBinding(run_id="run1", attempt_id="att1", initiator_user_id="admin1", acting_user_id="persona1")


class _RecordingManager:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.create_kwargs: dict = {}
        self.created: list[dict] = []
        self.killed: list[tuple[str, str]] = []
        self.archived: list[str] = []
        self.purged: list[str] = []
        self.in_process_calls: list[str | None] = []
        self._sink = None
        self.hold_send = False
        self.cleanup_started = asyncio.Event()
        self._workdir_mgr = SimpleNamespace(purge_scoring_session_dir=self.purged.append)

    async def create_session(self, **kwargs):
        self.calls.append("create_session")
        self.create_kwargs = kwargs
        self.created.append({"id": "chat-1", **kwargs})
        return SimpleNamespace(id="chat-1")

    def created_session(self, index: int) -> SimpleNamespace:
        created = self.created[index]
        return SimpleNamespace(
            id=created["id"],
            user_email=created["user_email"],
            origin=created.get("origin"),
            **session_columns(created.get("scoring")),
        )

    async def attach(self, chat_id, sink, *, is_primary):
        self.calls.append("attach")
        self._sink = sink

    async def send_user_message(self, chat_id, prompt, *, sender_email, **kwargs):
        self.calls.append("send_user_message")
        if self.hold_send:
            await asyncio.sleep(3600)
        await self._sink.send_json({"type": "assistant_message", "content": "an answer"})
        await self._sink.send_json({"type": "done"})

    async def detach_sink(self, chat_id, sink):
        self.calls.append("detach_sink")

    def list_live(self):
        return []

    async def kill(self, chat_id, *, reason, revoke_preview_tokens=True):
        self.calls.append("kill")
        self.killed.append((chat_id, reason))
        if reason == "brain_score_attempt_done" and self.hold_send:
            self.cleanup_started.set()
            await asyncio.sleep(0.05)

    def archive_abandoned_session(self, chat_id):
        self.calls.append("archive")
        self.archived.append(chat_id)


@pytest.fixture
def fake_manager() -> _RecordingManager:
    return _RecordingManager()


def _run(manager, **kwargs):
    kwargs.setdefault("user_email", "runner@system.local")
    kwargs.setdefault("agent_id", None)
    return asyncio.run(run_one_shot(manager, prompt="q", timeout_s=5, **kwargs))


@pytest.fixture
def dropped_tokens(monkeypatch) -> list[str]:
    dropped: list[str] = []
    monkeypatch.setattr("app.api.sandbox_foundation.drop_mcp_token", dropped.append)
    return dropped


@pytest.fixture
def tools_runtime_agent(fake_manager, monkeypatch) -> str:
    def in_process(agent_id):
        fake_manager.in_process_calls.append(agent_id)
        return {"id": agent_id}

    monkeypatch.setattr(tool_runtime, "in_process_agent", in_process)
    return "tools-agent"


def _revalidate_failing_on(manager, failing_call: int):
    seen = []

    def revalidate(binding):
        seen.append(binding.attempt_id)
        manager.calls.append("revalidate")
        if len(seen) == failing_call:
            raise ScoringAuthorityLost("initiator_not_admin")

    return revalidate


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


def test_scoring_binds_the_session_and_cleans_up(fake_manager, monkeypatch, dropped_tokens):
    monkeypatch.setattr("app.auth.scoring_identity.revalidate", _revalidate_failing_on(fake_manager, 0))
    result = _run(fake_manager, user_email=RUNNER, scoring=BINDING)
    created = fake_manager.created[0]
    assert created["scoring"] == BINDING and created["memory_off"] is True and created["origin"] == "brain_score"
    assert fake_manager.calls[:5] == ["revalidate", "create_session", "attach", "revalidate", "send_user_message"]
    assert fake_manager.killed == [("chat-1", "brain_score_attempt_done")]
    assert fake_manager.archived == ["chat-1"]
    assert dropped_tokens == ["chat-1"] and fake_manager.purged == ["chat-1"]
    assert result["answer"] == "an answer"


async def _cancelled_twice(manager) -> None:
    task = asyncio.create_task(
        run_one_shot(manager, user_email=RUNNER, agent_id=None, prompt="q", timeout_s=5, scoring=BINDING)
    )
    while "send_user_message" not in manager.calls:
        await asyncio.sleep(0)
    task.cancel()
    await manager.cleanup_started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.parametrize("stop", ["before_create", "before_send", "cancelled_twice"])
def test_scoring_stops_when_authority_is_lost(fake_manager, monkeypatch, dropped_tokens, stop):
    failing_call = {"before_create": 1, "before_send": 2, "cancelled_twice": 0}[stop]
    monkeypatch.setattr("app.auth.scoring_identity.revalidate", _revalidate_failing_on(fake_manager, failing_call))
    if stop == "cancelled_twice":
        fake_manager.hold_send = True
        asyncio.run(_cancelled_twice(fake_manager))
    else:
        with pytest.raises(ScoringAuthorityLost):
            _run(fake_manager, user_email=RUNNER, scoring=BINDING)
        assert "send_user_message" not in fake_manager.calls
    if stop == "before_create":
        assert fake_manager.created == [] and fake_manager.killed == []
    else:
        assert fake_manager.archived == ["chat-1"] and fake_manager.purged == ["chat-1"]
        assert dropped_tokens == ["chat-1"]


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"user_email": "analyst@test.com"}, "scoring_requires_runner"),
        ({"user_email": RUNNER, "profile": "some-profile"}, "scoring_refuses_profile"),
        ({"user_email": RUNNER, "mandate": object()}, "scoring_refuses_mandate"),
        ({"user_email": RUNNER, "owner_user_id": "owner-1"}, "scoring_refuses_owner"),
    ],
)
def test_scoring_requires_the_runner(fake_manager, kwargs, code):
    with pytest.raises(ValueError, match=code):
        _run(fake_manager, scoring=BINDING, **kwargs)
    assert fake_manager.created == []


def test_scoring_never_takes_the_in_process_runtime(fake_manager, monkeypatch, dropped_tokens, tools_runtime_agent):
    monkeypatch.setattr("app.auth.scoring_identity.revalidate", _revalidate_failing_on(fake_manager, 0))
    _run(fake_manager, user_email=RUNNER, agent_id=tools_runtime_agent, scoring=BINDING)
    assert fake_manager.created and fake_manager.in_process_calls == []
    with pytest.raises(ValueError, match="scoring_requires_sandbox"):
        asyncio.run(
            tool_runtime.run_one_shot(
                user_email="analyst@test.com",
                agent={"id": tools_runtime_agent},
                prompt="x",
                timeout_s=1,
                session=fake_manager.created_session(0),
            )
        )
