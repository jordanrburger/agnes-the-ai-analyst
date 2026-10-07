"""Native-runner turn-boundary profile freshness (Devin review on #2787,
"native session limits remain stale"): a native (docker/E2B) runner reads
``AGNES_MAX_TURNS``/``AGNES_PER_TOOL_CALL_SECONDS`` — and passes ``max_turns``
into ``ClaudeAgentOptions`` — exactly once, at spawn, and never again. Without
a turn-boundary refresh, an owner tightening an agent's execution profile
mid-session would not reach an open sandbox until it crashed or was
restarted.

``ChatManager._refresh_native_exec_profile`` mirrors the kai engine's own
per-turn ``_profile_fingerprint`` check (``kai_engine_provider.py::_bearer``):
recompute the effective profile at every turn boundary, and — since a
sandbox process cannot be handed a fresh env mid-life the way a JWT claim can
be re-minted — respawn the runner before delivering the turn when it has
drifted. A read failure is tolerant, exactly like the kai engine's own check:
the running sandbox keeps its current limits and the turn still proceeds.
"""

from __future__ import annotations

import asyncio

import pytest

from app.chat.types import Surface
from tests.chat_fakes import FakeHandle, FakeWS, _wait_until
from tests.test_chat_manager import manager  # noqa: F401 — fixture


@pytest.fixture
def native_session(manager, monkeypatch):  # noqa: F811
    """Spawns a live, attached session for ``agent-1`` whose runner-env
    overrides come from ``profile_holder["profile"]`` — mutate it between
    ``send`` calls to simulate an owner tightening (or leaving unchanged) the
    profile mid-session. Each spawn hands out the next ``FakeHandle`` from
    ``handles`` (pre-seeded with two, since a respawn test needs a second
    one to swap onto).
    """
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")

    import app.agent_execution_policy as policy

    profile_holder: dict = {
        "profile": {
            "sandbox_template": None,
            "egress_allow": [],
            "max_turns": 50,
            "tool_timeout_s": None,
            "run_budget_usd": None,
        }
    }
    load_calls: list = []

    def _load(agent_id, *, strict=False):
        load_calls.append((agent_id, strict))
        return profile_holder["profile"]

    monkeypatch.setattr(policy, "load_effective_profile", _load)

    handles = [FakeHandle(), FakeHandle(), FakeHandle()]
    spawned: list = []

    async def fake_spawn(**kw):
        h = handles[len(spawned)]
        spawned.append(h)
        return h

    manager._provider.spawn = fake_spawn

    async def _setup():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="agent-1")
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live)
        return s, attach_task

    s, attach_task = asyncio.run(_setup())

    yield {
        "session_id": s.id,
        "attach_task": attach_task,
        "handles": handles,
        "profile_holder": profile_holder,
        "load_calls": load_calls,
    }

    async def _teardown():
        try:
            await manager.kill(s.id, reason="test_done")
        except (asyncio.CancelledError, Exception):
            pass
        for h in handles:
            h.emit_eof()
        try:
            await attach_task
        except (asyncio.CancelledError, Exception):
            pass

    asyncio.run(_teardown())


def test_profile_tightened_between_turns_respawns_before_the_next_turn(native_session, manager):  # noqa: F811
    chat_id = native_session["session_id"]
    handles = native_session["handles"]
    profile_holder = native_session["profile_holder"]

    async def _run():
        await manager.send_user_message(chat_id, "first turn")
        live = manager._live[chat_id]
        assert live.handle is handles[0]
        assert any(b'"first turn"' in b for b in handles[0]._stdin_buf)

        # Owner tightens max_turns between turns.
        profile_holder["profile"] = {**profile_holder["profile"], "max_turns": 5}

        await manager.send_user_message(chat_id, "second turn")
        assert live.handle is handles[1]
        assert handles[0].killed is True
        # The message that triggered the respawn is delivered to the NEW
        # runner, not lost and not sent to the old one.
        assert any(b'"second turn"' in b for b in handles[1]._stdin_buf)
        assert not any(b'"second turn"' in b for b in handles[0]._stdin_buf)

    asyncio.run(_run())


def test_unchanged_profile_never_respawns(native_session, manager):  # noqa: F811
    chat_id = native_session["session_id"]
    handles = native_session["handles"]

    async def _run():
        await manager.send_user_message(chat_id, "first turn")
        live = manager._live[chat_id]
        assert live.handle is handles[0]

        await manager.send_user_message(chat_id, "second turn")
        assert live.handle is handles[0]
        assert handles[0].killed is False
        assert any(b'"second turn"' in b for b in handles[0]._stdin_buf)

    asyncio.run(_run())


def test_profile_lookup_failure_keeps_running_and_delivers_the_turn(native_session, manager, monkeypatch):  # noqa: F811
    chat_id = native_session["session_id"]
    handles = native_session["handles"]

    async def _run():
        await manager.send_user_message(chat_id, "first turn")
        live = manager._live[chat_id]
        assert live.handle is handles[0]

        import app.agent_execution_policy as policy

        def _boom(agent_id, *, strict=False):
            raise RuntimeError("repo unavailable")

        monkeypatch.setattr(policy, "load_effective_profile", _boom)

        # Must not raise, must not respawn, and the turn must still reach
        # the running sandbox.
        await manager.send_user_message(chat_id, "second turn")
        assert live.handle is handles[0]
        assert handles[0].killed is False
        assert any(b'"second turn"' in b for b in handles[0]._stdin_buf)

    asyncio.run(_run())


def test_agentless_session_never_reads_a_profile_at_turn_boundary(manager, monkeypatch):  # noqa: F811
    """Point 3: an agent-less session must never even consult the profile
    loader at a turn boundary."""
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")
    handle = FakeHandle()
    manager._provider.spawn = None

    async def fake_spawn(**kw):
        return handle

    manager._provider.spawn = fake_spawn

    import app.agent_execution_policy as policy

    def _boom(*a, **k):
        raise AssertionError("no agent, no profile read at a turn boundary")

    monkeypatch.setattr(policy, "load_effective_profile", _boom)

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live)
        await manager.send_user_message(s.id, "hello")
        assert any(b'"hello"' in b for b in handle._stdin_buf)
        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task

    asyncio.run(_run())


def test_kai_engine_session_never_respawns_for_a_profile_change(manager, monkeypatch):  # noqa: F811
    """Point 3: the kai-engine provider freshens itself over its own JWT
    claim (``kai_engine_provider._bearer``) — this mechanism must be a
    complete no-op for it, never a second, competing respawn path."""
    manager._provider.provides_own_credentials = True
    handle = FakeHandle()

    async def fake_spawn(**kw):
        return handle

    manager._provider.spawn = fake_spawn
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")

    import app.agent_execution_policy as policy

    # `_spawn_runner` itself reads the profile once, at spawn, regardless of
    # provider (it feeds the env dict, which a kai-engine handle simply
    # ignores) — that pre-existing read is not this feature's concern. What
    # this asserts is that the NEW turn-boundary check adds zero further
    # reads for a kai-engine session, since that provider freshens itself
    # over its own JWT claim instead.
    calls: list = []

    def _count(agent_id, *, strict=False):
        calls.append((agent_id, strict))

    monkeypatch.setattr(policy, "load_effective_profile", _count)

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id="agent-1")
        ws = FakeWS()
        attach_task = asyncio.create_task(manager.attach(s.id, ws))
        await _wait_until(lambda: s.id in manager._live)
        calls_after_spawn = len(calls)
        await manager.send_user_message(s.id, "hello")
        live = manager._live[s.id]
        assert live.handle is handle
        assert handle.killed is False
        assert len(calls) == calls_after_spawn
        await manager.kill(s.id, reason="test_done")
        handle.emit_eof()
        await attach_task

    asyncio.run(_run())
