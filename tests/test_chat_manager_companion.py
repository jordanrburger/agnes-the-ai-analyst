"""``ChatManager`` and an artifact-bound session — the per-turn gate at its
three boundaries (B5), the fail-closed lifecycle (B6), pin freshness (B7),
no memories / no unattended approvals / no delegation (B1, B2, B4).

Every test runs twice (the autouse ``kind`` fixture): once for an
``artifact-companion`` session and once for an artifact-bound
``artifact-discuss`` conversation (#2983), which must hold every one of the
companion's gates. The only companion-specific refusal — a bound VERSION
that is no longer published — is skipped for the bound Discuss
conversation, which follows the artifact's head.

Same harness as ``tests/test_chat_manager.py`` (DuckDB app-state, ``FakeHandle``
runner). The DuckDB backend has no ``profile_context`` column (A3), so the
companion marker is overlaid on the rows the repository hands back — the
manager itself, its gates and its spawn/resume/respawn paths run for real;
only the artifact, agent and user lookups are doubled, the way
``tests/test_artifacts_companion_context.py`` doubles them.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.chat.config import ChatConfig
from app.chat.manager import ChatManager, LiveSession, SinkEntry
from app.chat.persistence import ChatRepository
from app.chat.types import RELAY_PROTOCOL_VERSION, SessionState, Surface
from app.coordination.factory import reset_coordination_for_tests
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeHandle, FakeWS, _wait_until
from tests.test_artifacts_companion_context import (
    PIN_FP,
    PIN_ID,
    PIN_PROMPT,
    _agent,
    _AgentsRepo,
    _ArtifactsRepo,
    _pub,
)
from tests.test_chat_manager import _make_workdir_mgr, _ws_seated

COMPANION = "artifact-companion"
DISCUSS = "artifact-discuss"
OWNER = {"id": "u1", "email": "u@x", "is_admin": False}
BINDING = {"artifact_id": "shr_cur", "version": 3, "agent_id": PIN_ID, "pin_fingerprint": PIN_FP}
UNPINNED_BINDING = {"artifact_id": "shr_cur", "version": 3, "agent_id": None, "pin_fingerprint": None}
#: The persona heading the materialized CLAUDE.md carries for the kind under
#: test (patched by the ``kind`` fixture).
FIXED_HEADING = "## Fixed companion rules (these override everything above)"
SKILL_NAME = "agnes-artifact-companion"

_KINDS = {
    "companion": {
        "COMPANION": COMPANION,
        "BINDING": BINDING,
        "UNPINNED_BINDING": UNPINNED_BINDING,
        "FIXED_HEADING": FIXED_HEADING,
        "SKILL_NAME": SKILL_NAME,
    },
    "bound_discuss": {
        "COMPANION": DISCUSS,
        "BINDING": {"kind": "artifact_chat", "artifact_id": "shr_cur", "agent_id": PIN_ID, "pin_fingerprint": PIN_FP},
        "UNPINNED_BINDING": {
            "kind": "artifact_chat",
            "artifact_id": "shr_cur",
            "agent_id": None,
            "pin_fingerprint": None,
        },
        "FIXED_HEADING": "## Fixed rules for this artifact conversation (these override everything above)",
        "SKILL_NAME": "agnes-artifact-discuss",
    },
}
_DEFAULT: Any = object()
DEFAULT_AGENT = {
    "id": "reader-default",
    "owner_user_id": "u1",
    "name": "My default",
    "slug": "default",
    "system_prompt": "You are the reader's DEFAULT AGENT PERSONA with secrets.",
    "deleted_at": None,
    "is_default": True,
    "memory_write_mode": "auto",
}


@pytest.fixture(autouse=True, params=sorted(_KINDS))
def kind(request, monkeypatch):
    """Run every test for a companion AND for an artifact-bound Discuss
    conversation: the module-level constants the tests read are swapped for
    the kind under test."""
    module = sys.modules[__name__]
    for name, value in _KINDS[request.param].items():
        monkeypatch.setattr(module, name, value)
    return request.param


_COMPANION_ONLY_FLIPS = {"version_gone", "binding_missing"}


def _kind_flip(flips: list[str]) -> list[tuple[str, str]]:
    return [
        (kind, flip)
        for kind in sorted(_KINDS)
        for flip in flips
        if kind == "companion" or flip not in _COMPANION_ONLY_FLIPS
    ]


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def manager(tmp_path: Path) -> ChatManager:
    conn = migrated_system_db()
    repo = ChatRepository(conn)
    provider = MagicMock()
    provider.spawn = AsyncMock(return_value=FakeHandle())
    provider.resume = AsyncMock()
    provider.destroy = AsyncMock()
    return ChatManager(
        provider=provider,
        workdir_mgr=_make_workdir_mgr(tmp_path, repo),
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=5, provider="docker"),
    )


@pytest.fixture
def world(monkeypatch):
    """Readable artifact, switch on, chat on, live pin, a POPULATED default
    agent for the reader (B1). Tests flip one thing at a time."""
    importlib.import_module("app.main")
    state = {
        "artifacts": _ArtifactsRepo(_pub()),
        "agents": _AgentsRepo([_agent(), DEFAULT_AGENT]),
        "switch": True,
        "level": "read",
        "audits": [],
        "memories": [],
    }
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: state["artifacts"])
    monkeypatch.setattr("src.repositories.agents_repo", lambda: state["agents"])
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: state["level"])
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: state["switch"])
    monkeypatch.setattr("src.initial_workspace.resolve_agent_prompt", lambda row: None)
    monkeypatch.setattr(
        "src.repositories.users_repo",
        lambda: type("U", (), {"get_by_email": lambda self, e: dict(OWNER) if e == OWNER["email"] else None})(),
    )
    import app.chat.manager as manager_mod
    from app.chat import agent_profile

    monkeypatch.setattr(manager_mod, "log_safe", lambda **kw: state["audits"].append(kw))
    monkeypatch.setattr(
        "app.chat.session_memory.write_agent_notes",
        lambda session, sdir, owner=None: state["memories"].append(session.agent_id),
    )
    monkeypatch.setattr(agent_profile, "record_snapshot", lambda *a, **k: None)
    return state


def _mark_companion(manager: ChatManager, chat_id: str, binding: Any = _DEFAULT) -> None:
    """Overlay the PG-only columns on every row the repository returns for
    ``chat_id`` (the DuckDB harness drops them on write)."""
    real = manager._repo.get_session
    if binding is _DEFAULT:
        binding = BINDING

    def _patched(cid):
        s = real(cid)
        if s is not None and cid == chat_id:
            s.profile = COMPANION
            s.profile_subject_id = "shr_cur"
            s.profile_context = binding
        return s

    manager._repo.get_session = _patched


async def _companion_session(manager: ChatManager, binding: Any = _DEFAULT):
    s = await manager.create_session(
        user_email=OWNER["email"], surface=Surface.WEB, agent_id=DEFAULT_AGENT["id"], profile=COMPANION
    )
    _mark_companion(manager, s.id, binding)
    return manager._repo.get_session(s.id)


def _denials(world) -> list[dict]:
    return [a for a in world["audits"] if a["action"] == "chat.companion_denied"]


def _user_msgs(handle: FakeHandle) -> list[str]:
    out = []
    for line in b"".join(handle._stdin_buf).decode().splitlines():
        try:
            frame = json.loads(line)
        except ValueError:
            continue
        if frame.get("type") == "user_msg":
            out.append(frame["text"])
    return out


def _fake_live(manager: ChatManager, chat_id: str, sink, *, profile=_DEFAULT, handle=None) -> LiveSession:
    from datetime import UTC, datetime

    if profile is _DEFAULT:
        profile = COMPANION

    handle = handle or FakeHandle()
    live = LiveSession(
        chat_id=chat_id,
        user_email=OWNER["email"],
        state=SessionState.ACTIVE,
        handle=handle,
        started_at=datetime.now(UTC),
        last_activity=datetime.now(UTC),
        surface=Surface.WEB.value,
        sinks=[SinkEntry(participant_email=OWNER["email"], sink=sink)],
        agent_id=DEFAULT_AGENT["id"],
        profile=profile,
        artifact_bound=profile == COMPANION,
    )
    manager._live[chat_id] = live
    return live


# ---------------------------------------------------------------------------
# Spawn (B1, B6)
# ---------------------------------------------------------------------------


def test_spawn_materializes_the_companion_persona_and_none_of_the_pin_owners_or_readers_memories(manager, world):
    async def _run():
        s = await _companion_session(manager)
        captured = {}
        real_prepare = manager._workdir_mgr.prepare_session_dir

        def _spy(*args, **kwargs):
            captured.update(kwargs)
            return real_prepare(*args, **kwargs)

        manager._workdir_mgr.prepare_session_dir = _spy
        live = await manager._spawn_live(s)
        try:
            prof = captured["profile"]
            assert prof is not None and prof.slug == COMPANION
            assert PIN_PROMPT in prof.claude_md
            assert "DEFAULT AGENT PERSONA" not in prof.claude_md, "the reader's default agent persona never wins"
            assert "agnes-agent-context" not in prof.claude_md
            assert world["memories"] == [], "no notebook — neither the pin owner's nor the reader's default agent's"
            assert live.profile == COMPANION
            assert live.companion_fingerprint
            assert live.agent_id == DEFAULT_AGENT["id"], "session.agent_id stays the reader's default agent"
            # The persona actually landed on disk for the runner.
            assert PIN_PROMPT in (Path(live.session_dir) / "CLAUDE.md").read_text(encoding="utf-8")
        finally:
            await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())


def test_a_plain_session_with_the_same_default_agent_still_gets_its_memories(manager, world):
    """The B1 exclusion is companion-specific, not a regression for ordinary
    chats."""

    async def _run():
        s = await manager.create_session(user_email=OWNER["email"], surface=Surface.WEB, agent_id=DEFAULT_AGENT["id"])
        await manager._spawn_live(manager._repo.get_session(s.id))
        try:
            assert world["memories"] == [DEFAULT_AGENT["id"]]
        finally:
            await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("kind", "flip"),
    _kind_flip(["level", "switch", "chat_enabled", "pin_changed", "agent_deleted", "version_gone", "binding_missing"]),
    indirect=["kind"],
)
def test_spawn_refuses_instead_of_falling_back_to_plain_chat(manager, world, flip, kind):
    from app.chat.artifact_companion import CompanionRefused

    async def _run():
        binding = BINDING
        if flip == "level":
            world["level"] = None
        elif flip == "switch":
            world["switch"] = False
        elif flip == "chat_enabled":
            world["artifacts"] = _ArtifactsRepo(_pub(chat_enabled=False))
        elif flip == "pin_changed":
            world["artifacts"] = _ArtifactsRepo(_pub(chat_agent_id="someone-else"))
        elif flip == "agent_deleted":
            world["agents"] = _AgentsRepo([_agent(deleted_at="2026-09-28"), DEFAULT_AGENT])
        elif flip == "version_gone":
            world["artifacts"] = _ArtifactsRepo(_pub(), versions=(1, 2))
        elif flip == "binding_missing":
            binding = None
        s = await _companion_session(manager, binding)
        prepare = MagicMock(wraps=manager._workdir_mgr.prepare_session_dir)
        manager._workdir_mgr.prepare_session_dir = prepare
        with pytest.raises(CompanionRefused):
            await manager._spawn_live(s)
        assert manager._provider.spawn.await_count == 0
        assert not prepare.called, "the session directory is never prepared as a plain chat"
        assert s.id not in manager._live

    asyncio.run(_run())


def test_attach_refuses_a_companion_whose_context_cannot_render(manager, world):
    """The WS attach path: no LiveSession, no spawn, the error propagates."""
    from app.chat.artifact_companion import CompanionRefused

    async def _run():
        s = await _companion_session(manager)
        world["switch"] = False
        ws = FakeWS()
        with pytest.raises(CompanionRefused):
            await manager.attach(s.id, ws)
        assert s.id not in manager._live and manager._provider.spawn.await_count == 0

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Boundary (a): before persist — send_user_message / produce_inbound_user_message
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "flip"),
    _kind_flip(["level", "switch", "chat_enabled", "pin_changed", "pin_cleared", "agent_deleted", "version_gone"]),
    indirect=["kind"],
)
def test_a_turn_is_refused_before_persist_when_the_binding_no_longer_holds(manager, world, flip, kind):
    async def _run():
        s = await _companion_session(manager)
        ws = FakeWS()
        live = _fake_live(manager, s.id, ws)
        if flip == "level":
            world["level"] = None
        elif flip == "switch":
            world["switch"] = False
        elif flip == "chat_enabled":
            world["artifacts"] = _ArtifactsRepo(_pub(chat_enabled=False))
        elif flip == "pin_changed":
            world["artifacts"] = _ArtifactsRepo(_pub(chat_agent_id="someone-else"))
        elif flip == "pin_cleared":
            world["artifacts"] = _ArtifactsRepo(_pub(chat_agent_id=None))
        elif flip == "agent_deleted":
            world["agents"] = _AgentsRepo([_agent(deleted_at="2026-09-28"), DEFAULT_AGENT])
        elif flip == "version_gone":
            world["artifacts"] = _ArtifactsRepo(_pub(), versions=(1, 2))
        with pytest.raises(RuntimeError, match="companion_access_revoked"):
            await manager.send_user_message(s.id, "hello", sender_email=OWNER["email"])
        assert manager._repo.list_messages(s.id) == []
        assert _user_msgs(live.handle) == []
        frames = [f for f in ws.sent if f.get("type") == "error" and f.get("kind") == "companion_access"]
        assert len(frames) == 1 and frames[0]["message"]
        denied = _denials(world)
        assert frames[0]["reason"] == denied[0]["params"]["reason"]
        assert len(denied) == 1
        assert denied[0]["resource"] == f"session:{s.id}"
        assert denied[0]["params"]["reason"] and denied[0]["params"]["stage"] == "turn"
        assert "hello" not in json.dumps(denied[0]["params"])

    asyncio.run(_run())


def test_a_sender_other_than_the_owner_is_refused(manager, world):
    async def _run():
        s = await _companion_session(manager)
        ws = FakeWS()
        live = _fake_live(manager, s.id, ws)
        with pytest.raises(RuntimeError, match="companion_access_revoked"):
            await manager.send_user_message(s.id, "hello", sender_email="someone.else@x")
        assert manager._repo.list_messages(s.id) == [] and _user_msgs(live.handle) == []
        assert _denials(world)[0]["params"]["reason"] == "companion_sender_mismatch"

    asyncio.run(_run())


def test_a_healthy_companion_turn_goes_through(manager, world):
    async def _run():
        s = await _companion_session(manager)
        ws = FakeWS()
        live = _fake_live(manager, s.id, ws)
        live.companion_fingerprint = None  # first turn adopts the fingerprint
        await manager.send_user_message(s.id, "hello", sender_email=OWNER["email"])
        assert _user_msgs(live.handle) == ["hello"]
        assert [m.content for m in manager._repo.list_messages(s.id)] == ["hello"]
        assert _denials(world) == []
        assert live.companion_fingerprint

    asyncio.run(_run())


def test_the_role_split_producer_runs_the_same_gate(manager, world):
    from app.chat.manager import produce_inbound_user_message

    async def _run():
        s = await _companion_session(manager)
        world["level"] = None
        with pytest.raises(RuntimeError, match="companion_access_revoked"):
            await produce_inbound_user_message(manager._repo, manager._config, s.id, "hello", sender_email="u@x")
        assert manager._repo.list_messages(s.id) == []
        assert _denials(world)[0]["params"]["stage"] == "turn"

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Boundary (b): the delivery boundary — after persist, before user_msg
# ---------------------------------------------------------------------------


def test_revocation_between_the_ingress_gate_and_delivery_drops_the_delivery(manager, world):
    """The row exists (the ingress gate passed), then access goes away before
    the stdin write: no ``user_msg`` reaches the runner, the client is told
    the message was persisted but not delivered, and the sinks get the
    companion refusal."""
    from app.chat.manager import UserMessagePersistedButUndelivered

    async def _run():
        s = await _companion_session(manager)
        ws = FakeWS()
        live = _fake_live(manager, s.id, ws)
        live.companion_fingerprint = None
        levels = ["read", None]  # ingress passes, delivery boundary fails
        world["level"] = "read"
        from app.artifacts import access

        access.effective_level = lambda user, pub: levels.pop(0) if levels else None
        with pytest.raises(UserMessagePersistedButUndelivered):
            await manager.send_user_message(s.id, "hello", sender_email=OWNER["email"])
        assert [m.content for m in manager._repo.list_messages(s.id)] == ["hello"]
        assert _user_msgs(live.handle) == []
        assert live.turn_in_flight is False
        assert any(f.get("kind") == "companion_access" for f in ws.sent)
        assert _denials(world)[-1]["params"]["stage"] == "delivery"

    asyncio.run(_run())


def test_crash_redelivery_of_a_pending_turn_is_gated_and_never_loops(manager, world):
    async def _run():
        s = await _companion_session(manager)
        ws = FakeWS()
        live = _fake_live(manager, s.id, ws)
        manager._repo.append_message(session_id=s.id, role="user", content="pending question")
        world["switch"] = False
        await manager._redeliver_pending_question(live)  # must not raise
        assert _user_msgs(live.handle) == []
        assert any(f.get("kind") == "companion_access" for f in ws.sent)
        assert live.turn_in_flight is False

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Boundary (c): affirmative continuations
# ---------------------------------------------------------------------------


def _approvals_written(handle) -> list[dict]:
    out = []
    for line in b"".join(handle._stdin_buf).decode().splitlines():
        try:
            frame = json.loads(line)
        except ValueError:
            continue
        if frame.get("type") in ("approval_decision", "question_answer"):
            out.append(frame)
    return out


def test_an_allow_after_revocation_is_refused_but_a_deny_still_lands(manager, world):
    from app.chat.manager import DeliveryOutcome

    async def _run():
        s = await _companion_session(manager)
        ws = FakeWS()
        live = _fake_live(manager, s.id, ws)
        live.pending_approvals["appr-1"] = {"type": "approval_request", "request_id": "appr-1"}
        live.pending_approvals["appr-2"] = {"type": "approval_request", "request_id": "appr-2"}
        world["level"] = None
        allowed = await manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email=OWNER["email"])
        assert allowed.outcome == DeliveryOutcome.FAILED and allowed.reason == "companion_access_revoked"
        assert _approvals_written(live.handle) == []
        denied = await manager.deliver_approval_decision(s.id, "appr-2", "deny", sender_email=OWNER["email"])
        assert denied.outcome == DeliveryOutcome.ACCEPTED_LOCAL
        assert _approvals_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-2", "decision": "deny"}
        ]

    asyncio.run(_run())


def test_an_answered_question_after_revocation_is_refused_but_a_dismissal_lands(manager, world):
    from app.chat.manager import DeliveryOutcome

    async def _run():
        s = await _companion_session(manager)
        ws = FakeWS()
        live = _fake_live(manager, s.id, ws)
        live.pending_questions["q-1"] = {"type": "question_request", "request_id": "q-1"}
        live.pending_questions["q-2"] = {"type": "question_request", "request_id": "q-2"}
        world["level"] = None
        answered = await manager.deliver_question_answer(s.id, "q-1", answers={"k": "v"}, sender_email=OWNER["email"])
        assert answered.outcome == DeliveryOutcome.FAILED and answered.reason == "companion_access_revoked"
        dismissed = await manager.deliver_question_answer(s.id, "q-2", dismissed=True, sender_email=OWNER["email"])
        assert dismissed.outcome == DeliveryOutcome.ACCEPTED_LOCAL
        assert _approvals_written(live.handle) == [{"type": "question_answer", "request_id": "q-2", "dismissed": True}]

    asyncio.run(_run())


def test_a_continuation_from_a_non_owner_is_refused(manager, world):
    from app.chat.manager import DeliveryOutcome

    async def _run():
        s = await _companion_session(manager)
        live = _fake_live(manager, s.id, FakeWS())
        live.pending_approvals["appr-1"] = {"type": "approval_request", "request_id": "appr-1"}
        res = await manager.deliver_approval_decision(s.id, "appr-1", "allow", sender_email="stranger@x")
        assert res.outcome == DeliveryOutcome.FAILED and res.reason == "companion_access_revoked"

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# B4: no unattended auto-approvals; B2: no delegation
# ---------------------------------------------------------------------------


def test_standing_approvals_never_auto_allow_in_a_companion(manager, world, monkeypatch):
    from app.chat import tool_approvals

    monkeypatch.setattr(tool_approvals, "approved_grant_key_for_frame", lambda *a, **k: "tool:t_gh_pr")

    async def _run():
        s = await _companion_session(manager)
        live = _fake_live(manager, s.id, FakeWS())
        frame = {"type": "approval_request", "request_id": "appr-1", "tool": "mcp__agnes__github.create_pr"}
        assert await manager._auto_allow_if_approved(live, frame, "appr-1") is False
        assert _approvals_written(live.handle) == []
        # ...and the same call auto-allows for an ordinary session.
        plain = _fake_live(manager, "chat_plain", FakeWS(), profile=None)
        assert await manager._auto_allow_if_approved(plain, frame, "appr-1") is True

    asyncio.run(_run())


def test_delegation_from_a_companion_is_refused_server_side(manager, world, monkeypatch):
    import app.chat.manager as manager_mod

    audits = []
    monkeypatch.setattr(manager_mod, "write_audit", lambda **kw: audits.append(kw))
    create = AsyncMock(side_effect=AssertionError("no child session may be created"))

    async def _run():
        s = await _companion_session(manager)
        _fake_live(manager, s.id, FakeWS())
        manager.create_session = create
        result = await manager.handle_delegation(
            s.id, target_slug="finance-explainer", message="do it", caller_user_id="u1", caller_email="u@x"
        )
        assert result["status"] == "denied" and result["reason"] == "companion_session"
        assert create.await_count == 0
        denied = [a for a in audits if a["action"] == "chat.delegation_denied"]
        assert denied and denied[0]["details"]["reason"] == "companion_session"

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# B6: resume / respawn / crash recovery fail closed
# ---------------------------------------------------------------------------


def test_resume_from_row_refuses_before_reconnecting(manager, world):
    from app.chat.artifact_companion import CompanionRefused

    async def _run():
        s = await _companion_session(manager)
        manager._repo.set_sandbox_ref(s.id, sandbox_id="sbx-1", runner_pid=42)
        assert manager._repo.confirm_runner_protocol(
            s.id, sandbox_id="sbx-1", runner_pid=42, version=RELAY_PROTOCOL_VERSION
        )
        world["level"] = None
        with pytest.raises(CompanionRefused):
            await manager._resume_from_row(manager._repo.get_session(s.id))
        assert manager._provider.resume.await_count == 0
        assert s.id not in manager._live

    asyncio.run(_run())


def test_resume_live_refuses_a_paused_companion(manager, world):
    from app.chat.artifact_companion import CompanionRefused

    async def _run():
        s = await _companion_session(manager)
        live = _fake_live(manager, s.id, FakeWS())
        live.state = SessionState.PAUSED
        manager._repo.set_sandbox_ref(s.id, sandbox_id="sbx-1", runner_pid=42)
        assert manager._repo.confirm_runner_protocol(
            s.id, sandbox_id="sbx-1", runner_pid=42, version=RELAY_PROTOCOL_VERSION
        )
        world["artifacts"] = _ArtifactsRepo(_pub(chat_enabled=False))
        with pytest.raises(CompanionRefused):
            await manager._resume_live(live)
        assert manager._provider.resume.await_count == 0
        assert manager._provider.spawn.await_count == 0
        assert live.state == SessionState.PAUSED

    asyncio.run(_run())


def test_respawn_fresh_refuses_and_spawns_nothing(manager, world):
    from app.chat.artifact_companion import CompanionRefused

    async def _run():
        s = await _companion_session(manager)
        live = await manager._spawn_live(s)
        try:
            manager._provider.spawn.reset_mock()
            world["level"] = None
            with pytest.raises(CompanionRefused):
                await manager._respawn_fresh(live)
            assert manager._provider.spawn.await_count == 0
        finally:
            await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())


def test_reconnect_attach_on_a_live_companion_is_gated(manager, world):
    from app.chat.artifact_companion import CompanionRefused

    async def _run():
        s = await _companion_session(manager)
        live = _fake_live(manager, s.id, FakeWS())
        world["switch"] = False
        ws2 = FakeWS()
        with pytest.raises(CompanionRefused):
            await manager.attach(s.id, ws2)
        assert all(e.sink is not ws2 for e in live.sinks)

    asyncio.run(_run())


def test_crash_recovery_terminates_on_refusal_instead_of_respawning_plain(manager, world):
    async def _run():
        handles = [FakeHandle(), FakeHandle()]
        manager._provider.spawn = AsyncMock(side_effect=handles)
        s = await _companion_session(manager)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(manager, s.id, ws))
        live = manager._live[s.id]
        world["artifacts"] = _ArtifactsRepo(_pub(chat_agent_id=None))  # pin cleared
        handles[0].emit_eof()
        handles[0].killed = True
        await _wait_until(lambda: live.state == SessionState.DEAD)
        assert manager._provider.spawn.await_count == 1, "no second runner for a refused companion"
        assert any(f.get("kind") == "companion_access" and f.get("reason") == "companion_pin_changed" for f in ws.sent)
        assert _denials(world)[-1]["params"]["stage"] == "respawn"
        await attach_task

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# B7: pin edits between turns respawn fresh with the new persona
# ---------------------------------------------------------------------------


def test_a_pin_prompt_edit_between_turns_respawns_with_the_new_persona(manager, world):
    async def _run():
        handles = [FakeHandle(), FakeHandle()]
        manager._provider.spawn = AsyncMock(side_effect=handles)
        s = await _companion_session(manager)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(manager, s.id, ws))
        live = manager._live[s.id]
        first_fp = live.companion_fingerprint
        try:
            await manager.send_user_message(s.id, "first", sender_email=OWNER["email"])
            assert _user_msgs(handles[0]) == ["first"]
            # The Editor edits the pinned agent's instructions.
            world["agents"] = _AgentsRepo([_agent(system_prompt="NEW INSTRUCTIONS v2"), DEFAULT_AGENT])
            await manager.send_user_message(s.id, "second", sender_email=OWNER["email"])
            assert manager._provider.spawn.await_count == 2
            assert handles[0].killed is True
            assert _user_msgs(handles[1]) == ["second"], "the turn reaches the FRESH runner"
            assert live.handle is handles[1]
            assert live.companion_fingerprint != first_fp
            claude_md = (Path(live.session_dir) / "CLAUDE.md").read_text(encoding="utf-8")
            assert "NEW INSTRUCTIONS v2" in claude_md and PIN_PROMPT not in claude_md
            # Same artifact, same version, same pin id — only the instructions moved.
            assert manager._repo.get_session(s.id).profile_context == BINDING
        finally:
            await manager.kill(s.id, reason="test_done")
            for h in handles:
                h.emit_eof()
            await attach_task

    asyncio.run(_run())


def test_an_unchanged_pin_never_respawns(manager, world):
    async def _run():
        handles = [FakeHandle(), FakeHandle()]
        manager._provider.spawn = AsyncMock(side_effect=handles)
        s = await _companion_session(manager)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: _ws_seated(manager, s.id, ws))
        try:
            await manager.send_user_message(s.id, "first", sender_email=OWNER["email"])
            await manager.send_user_message(s.id, "second", sender_email=OWNER["email"])
            assert manager._provider.spawn.await_count == 1
            assert _user_msgs(handles[0]) == ["first", "second"]
        finally:
            await manager.kill(s.id, reason="test_done")
            handles[0].emit_eof()
            await attach_task

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# Review round: forwarded continuations (1), kai pin refresh (3), resume (4)
# ---------------------------------------------------------------------------


async def _run_consumer_until(manager, live, publish, done):
    """Start the real inbound consumer for ``live``, publish one control entry
    the way a non-owning gateway does, and wait for ``done()``."""
    task = asyncio.create_task(manager._inbound_consumer_loop(live))
    try:
        await _wait_until(lambda: live.inbound_last_seq >= 0 and task.done() is False, timeout=2)
        await asyncio.sleep(0.05)  # let the loop seed its cursor before the publish
        await publish()
        assert await _wait_until(done, timeout=5), "the consumer never processed the forwarded control entry"
        await asyncio.sleep(0.05)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


@pytest.mark.parametrize(
    ("decision", "sender", "lands"),
    [("allow", OWNER["email"], False), ("deny", OWNER["email"], True), ("allow", "stranger@x", False)],
)
def test_a_forwarded_approval_is_gated_at_the_owning_consumer(manager, world, decision, sender, lands):
    """A decision forwarded over ``chat-in:{id}`` from a non-owning gateway
    reaches the runner through the consumer, which holds ``live`` — so the
    gate runs THERE: an affirmative decision after revocation (or from a
    non-owner) is dropped and audited; a deny lands."""
    from app.chat import inbound

    async def _run():
        s = await _companion_session(manager)
        live = _fake_live(manager, s.id, FakeWS())
        live.pending_approvals["appr-1"] = {"type": "approval_request", "request_id": "appr-1"}
        if sender == OWNER["email"]:
            world["level"] = None

        async def _publish():
            await inbound.publish_control(
                s.id, "approval", extra={"request_id": "appr-1", "decision": decision, "sender": sender}
            )

        await _run_consumer_until(
            manager, live, _publish, lambda: bool(_approvals_written(live.handle)) or bool(_denials(world))
        )
        written = _approvals_written(live.handle)
        if lands:
            assert written == [{"type": "approval_decision", "request_id": "appr-1", "decision": "deny"}]
            assert _denials(world) == []
        else:
            assert written == []
            assert _denials(world)[-1]["params"]["stage"] == "continuation"

    asyncio.run(_run())


def test_the_owning_consumer_writes_only_the_first_of_two_forwarded_answers_and_replays_a_resend(manager, world):
    from app.chat import inbound

    async def _run():
        s = await _companion_session(manager)
        live = _fake_live(manager, s.id, FakeWS())
        live.pending_approvals["appr-1"] = {"type": "approval_request", "request_id": "appr-1"}

        published: list[int] = []

        async def _publish():
            for key in ("web", "phone", "web"):
                await inbound.publish_control(
                    s.id,
                    "approval",
                    extra={
                        "request_id": "appr-1",
                        "decision": "deny",
                        "sender": OWNER["email"],
                        "idempotency_key": key,
                    },
                )
            await inbound.publish_control(
                s.id,
                "question",
                extra={"request_id": "q-settle", "answers": None, "dismissed": True, "sender": OWNER["email"]},
            )
            published.append(await asyncio.to_thread(inbound.peek_seq, s.id))

        await _run_consumer_until(
            manager, live, _publish, lambda: bool(published) and live.inbound_last_seq >= published[0]
        )
        assert _approvals_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "deny"}
        ]
        assert manager._card_answers._get((s.id, "approval", "appr-1")).key == "web"

    asyncio.run(_run())


@pytest.mark.parametrize(("dismissed", "lands"), [(False, False), (True, True)])
def test_a_forwarded_question_answer_is_gated_at_the_owning_consumer(manager, world, dismissed, lands):
    from app.chat import inbound

    async def _run():
        s = await _companion_session(manager)
        live = _fake_live(manager, s.id, FakeWS())
        live.pending_questions["q-1"] = {"type": "question_request", "request_id": "q-1"}
        world["switch"] = False

        async def _publish():
            await inbound.publish_control(
                s.id,
                "question",
                extra={
                    "request_id": "q-1",
                    "answers": None if dismissed else {"k": "v"},
                    "dismissed": dismissed,
                    "sender": OWNER["email"],
                },
            )

        await _run_consumer_until(
            manager, live, _publish, lambda: bool(_approvals_written(live.handle)) or bool(_denials(world))
        )
        written = _approvals_written(live.handle)
        if lands:
            assert written == [{"type": "question_answer", "request_id": "q-1", "dismissed": True}]
        else:
            assert written == [] and _denials(world)[-1]["params"]["stage"] == "continuation"

    asyncio.run(_run())


def test_on_the_kai_provider_a_pin_edit_refuses_the_turn_instead_of_pretending_to_refresh(manager, world):
    """The kai-agent engine keeps its own SDK process; killing the local
    handle restarts nothing upstream and the workspace tarball is only read
    by a fresh process. So on that provider a pin whose instructions moved
    since the session was created (the binding's stored fingerprint) is a
    typed refusal — before persist — never a "refreshed" runner that still
    carries the old instructions."""
    manager._provider.provides_own_credentials = True

    async def _run():
        s = await _companion_session(manager)
        ws = FakeWS()
        live = _fake_live(manager, s.id, ws)
        world["agents"] = _AgentsRepo([_agent(system_prompt="edited after creation"), DEFAULT_AGENT])
        with pytest.raises(RuntimeError, match="companion_access_revoked"):
            await manager.send_user_message(s.id, "hello", sender_email=OWNER["email"])
        assert manager._repo.list_messages(s.id) == []
        assert _user_msgs(live.handle) == []
        assert manager._provider.spawn.await_count == 0
        frames = [f for f in ws.sent if f.get("kind") == "companion_access"]
        assert frames and "start a new conversation" in frames[0]["message"]
        assert frames[0]["reason"] == "companion_persona_changed"
        assert _denials(world)[-1]["params"]["reason"] == "companion_persona_changed"
        # The stored binding is never rewritten to the new text: the refusal repeats.
        assert manager._repo.get_session(s.id).profile_context == BINDING

    asyncio.run(_run())


def test_on_the_kai_provider_an_unchanged_pin_still_goes_through(manager, world):
    manager._provider.provides_own_credentials = True

    async def _run():
        s = await _companion_session(manager)
        live = _fake_live(manager, s.id, FakeWS())
        live.companion_fingerprint = None
        await manager.send_user_message(s.id, "first", sender_email=OWNER["email"])
        await manager.send_user_message(s.id, "second", sender_email=OWNER["email"])
        assert _user_msgs(live.handle) == ["first", "second"]

    asyncio.run(_run())


@pytest.mark.parametrize("pinned", [True, False])
def test_resume_from_row_materializes_the_companion_persona(manager, world, pinned):
    """Post-restart resume used to prepare the directory WITHOUT a profile,
    dropping the companion CLAUDE.md/skill — so a later exec-profile respawn
    booted a plain runner from it. The overlay is materialized on resume,
    pinned or not."""

    async def _run():
        binding = BINDING if pinned else UNPINNED_BINDING
        if not pinned:
            world["artifacts"] = _ArtifactsRepo(_pub(chat_agent_id=None))
        s = await _companion_session(manager, binding)
        manager._repo.set_sandbox_ref(s.id, sandbox_id="sbx-1", runner_pid=42)
        assert manager._repo.confirm_runner_protocol(
            s.id, sandbox_id="sbx-1", runner_pid=42, version=RELAY_PROTOCOL_VERSION
        )
        manager._provider.resume = AsyncMock(return_value=FakeHandle())
        live = await manager._resume_from_row(manager._repo.get_session(s.id))
        try:
            assert live is not None and live.profile == COMPANION
            claude_md = (Path(live.session_dir) / "CLAUDE.md").read_text(encoding="utf-8")
            assert FIXED_HEADING in claude_md
            assert (Path(live.session_dir) / ".claude" / "skills" / SKILL_NAME / "SKILL.md").exists()
            if pinned:
                assert PIN_PROMPT in claude_md
                assert live.companion_fingerprint == "", "a pinned session still respawns on its first turn"
            else:
                assert live.companion_fingerprint == ""
        finally:
            await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# kai: the STORED pin fingerprint decides, so a gateway restart is not an edit
# ---------------------------------------------------------------------------


async def _restart_resume(manager, s):
    manager._repo.set_sandbox_ref(s.id, sandbox_id="sbx-1", runner_pid=42)
    assert manager._repo.confirm_runner_protocol(
        s.id, sandbox_id="sbx-1", runner_pid=42, version=RELAY_PROTOCOL_VERSION
    )
    manager._provider.resume = AsyncMock(return_value=FakeHandle())
    return await manager._resume_from_row(manager._repo.get_session(s.id))


def test_on_the_kai_provider_an_unchanged_pin_survives_a_gateway_restart(manager, world):
    """`_resume_from_row` knows nothing of the persona the engine's process
    runs on (the live fingerprint is ``""``); comparing THAT would refuse
    every pinned companion forever after a restart. The binding stores the
    fingerprint of the pin as of creation, and that is what kai compares."""
    manager._provider.provides_own_credentials = True

    async def _run():
        s = await _companion_session(manager)
        live = await _restart_resume(manager, s)
        try:
            assert live is not None and live.companion_fingerprint == ""
            live.sinks.append(SinkEntry(participant_email=OWNER["email"], sink=FakeWS()))
            await manager.send_user_message(s.id, "after restart", sender_email=OWNER["email"])
            assert _user_msgs(live.handle) == ["after restart"]
            assert _denials(world) == []
        finally:
            await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())


def test_on_the_kai_provider_a_pin_edited_before_the_restart_is_refused(manager, world):
    manager._provider.provides_own_credentials = True

    async def _run():
        s = await _companion_session(manager)
        world["agents"] = _AgentsRepo([_agent(system_prompt="edited while the gateway was down"), DEFAULT_AGENT])
        live = await _restart_resume(manager, s)
        try:
            assert live is not None
            ws = FakeWS()
            live.sinks.append(SinkEntry(participant_email=OWNER["email"], sink=ws))
            with pytest.raises(RuntimeError, match="companion_access_revoked"):
                await manager.send_user_message(s.id, "after restart", sender_email=OWNER["email"])
            assert _user_msgs(live.handle) == []
            assert _denials(world)[-1]["params"]["reason"] == "companion_persona_changed"
            assert any(f.get("kind") == "companion_access" for f in ws.sent)
        finally:
            await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())


def test_on_the_native_provider_the_live_fingerprint_still_drives_the_respawn(manager, world):
    """Unchanged: native compares the runner's own fingerprint, so a pin
    edited while the gateway was down respawns on the first turn (the
    stored fingerprint plays no part there)."""

    async def _run():
        handles = [FakeHandle()]
        manager._provider.spawn = AsyncMock(side_effect=handles)
        s = await _companion_session(manager)
        world["agents"] = _AgentsRepo([_agent(system_prompt="edited while down"), DEFAULT_AGENT])
        live = await _restart_resume(manager, s)
        try:
            live.sinks.append(SinkEntry(participant_email=OWNER["email"], sink=FakeWS()))
            await manager.send_user_message(s.id, "after restart", sender_email=OWNER["email"])
            assert manager._provider.spawn.await_count == 1
            assert _user_msgs(handles[0]) == ["after restart"]
            assert _denials(world) == []
        finally:
            await manager.kill(s.id, reason="test_done")

    asyncio.run(_run())


def test_a_rejected_action_workspace_is_never_reattached(manager, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from app.chat.types import SessionState

    session = SimpleNamespace(
        id="chat_act1",
        user_email="u@x",
        agent_id="a1",
        profile="agent-action",
        profile_context={"agent_id": "a1"},
        is_co_session=False,
        sandbox_id="sbx-1",
        runner_pid=42,
        relay_protocol_version=None,
    )

    async def _run():
        manager._provider.enforces_action_mode = True
        manager._workdir_mgr._data_dir = tmp_path
        workspace = manager._workdir_mgr.prepare_action_session_dir(session.id, "# Action\n")
        (workspace / "work" / "escape").symlink_to(tmp_path)
        manager._durable.prepare = AsyncMock(return_value=None)
        manager._refuse_cancelled_respawn = AsyncMock(return_value=None)
        manager._repo.clear_sandbox_ref = Mock()
        manager._destroy_old_sandbox = AsyncMock()
        manager._spawn_live = AsyncMock(return_value="fresh")
        assert await manager._resume_from_row(session) == "fresh"
        assert manager._provider.resume.await_count == 0
        manager._destroy_old_sandbox.assert_awaited_once()

        manager._destroy_old_sandbox.reset_mock()
        manager._known_protocol_sessions.add(session.id)
        manager._repo.get_session = Mock(return_value=session)
        manager._revoke_native_tickets = Mock()
        manager._respawn_fresh = AsyncMock()
        paused = SimpleNamespace(
            chat_id=session.id, state=SessionState.PAUSED, _resume_lock=asyncio.Lock(), owner_generation=None
        )
        await manager._resume_live(paused)
        assert manager._provider.resume.await_count == 0
        manager._destroy_old_sandbox.assert_awaited_once()
        manager._respawn_fresh.assert_awaited_once()

    asyncio.run(_run())
