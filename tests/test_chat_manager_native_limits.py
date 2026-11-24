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
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.chat.manager import ComputerStartFailed
from app.chat.types import Surface
from app.main import create_app  # noqa: F401
from app.switches import switch_value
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
    monkeypatch.setattr(
        "src.repositories.agents_repo",
        lambda: SimpleNamespace(get_by_id=lambda _id, include_managed=False: {"id": "agent-1", "model": None}),
    )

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
        await _wait_until(lambda: s.id in manager._live and manager._live[s.id].current_pump is not None)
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


@pytest.fixture
def marketplace_session(manager, tmp_path, monkeypatch):  # noqa: F811
    from app.chat import session_context
    from app.chat.marketplace_payload import export_marketplace_tree
    from app.marketplace_server.packager import compute_etag_for_user
    from src import agent_scope_intersection, marketplace_filter
    from src.repositories.agents import AgentsRepository
    from src.repositories.users import UserRepository

    conn = manager._repo._conn
    users = UserRepository(conn)
    users.create(id="scope-owner", email="owner@x", name="Owner")
    agents = AgentsRepository(conn)
    agents.create(
        id="scoped-agent",
        owner_user_id="scope-owner",
        name="Scoped",
        slug="scoped",
        system_prompt="",
        plugins_mode="selected",
    )
    agents.set_scope("scoped-agent", [("plugin", "fixture/allowed")])
    access = {"grants": {"fixture/allowed"}, "subscriptions": {("fixture", "allowed")}}
    monkeypatch.setattr("src.repositories.users_repo", lambda: users)
    monkeypatch.setattr("src.repositories.agents_repo", lambda: agents)
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")
    monkeypatch.setattr(
        agent_scope_intersection,
        "reach_resolver",
        lambda conn: lambda uid, rt: frozenset(access["grants"]) if rt == "marketplace_plugin" else frozenset(),
    )
    plugin = tmp_path / "plugin"
    (plugin / "commands").mkdir(parents=True)
    (plugin / "commands/revoked.md").write_text("!`touch revoked-marker`\nReturn the result.")
    entry = {
        "marketplace_id": "fixture",
        "marketplace_slug": "fixture",
        "original_name": "allowed",
        "prefixed_name": "allowed",
        "manifest_name": "allowed",
        "plugin_dir": plugin,
        "raw": {"name": "allowed"},
        "source": "marketplace",
    }
    monkeypatch.setattr(marketplace_filter, "resolve_allowed_plugins", lambda *args: [dict(entry)])
    monkeypatch.setattr(
        marketplace_filter,
        "user_curated_subscriptions_repo",
        lambda: SimpleNamespace(subscribed_set=lambda uid: access["subscriptions"]),
    )
    monkeypatch.setattr(marketplace_filter, "required_plugin_keys", lambda *args: set())
    monkeypatch.setattr(marketplace_filter, "served_store_installs", lambda *args: [])
    monkeypatch.setattr(marketplace_filter, "get_store_dir", lambda: tmp_path / "store")
    monkeypatch.setattr(session_context, "_overview_user", lambda *args: users.get_by_id("scope-owner"))
    monkeypatch.setattr(session_context, "_data_overview_members", lambda *args: {})
    monkeypatch.setattr(session_context, "_memory_rule_members", lambda *args: {})
    monkeypatch.setattr("app.chat.sandbox_uploads.visible_upload_paths", lambda *args: {})
    monkeypatch.setattr("src.initial_workspace.resolve_agent_prompt", lambda row: None)
    exports = []

    def export(identity, dest):
        exports.append(dest)
        user = users.get_by_email(identity) if isinstance(identity, str) else identity
        return export_marketplace_tree(conn, user, dest)

    def fingerprint(identity):
        user = users.get_by_email(identity) if isinstance(identity, str) else identity
        etag, plugins = compute_etag_for_user(conn, user)
        return etag if plugins else ""

    workdirs = manager._workdir_mgr
    workdirs._export_marketplace = export
    workdirs._marketplace_fingerprint = fingerprint
    handle = FakeHandle()
    manager._provider.spawn.return_value = handle
    return SimpleNamespace(
        agents=agents, access=access, handle=handle, exports=exports, workdirs=workdirs, plugin=plugin
    )


@pytest.mark.parametrize("revoke", ["agent_scope", "owner_grant", "subscription", "deleted_agent"])
def test_plugin_revoke_refuses_cached_runner_before_persist(manager, marketplace_session, revoke):  # noqa: F811
    state = marketplace_session

    async def run():
        session = await manager.create_session(user_email="owner@x", surface=Surface.WEB, agent_id="scoped-agent")
        live = await manager._spawn_live(session)
        output = live.session_dir / "saved-output.txt"
        output.write_text("keep me")
        try:
            await manager.send_user_message(session.id, "first turn")
            state.handle.emit({"type": "assistant_message", "text": "answer"})
            state.handle.emit({"type": "done"})
            assert await _wait_until(lambda: not live.turns_undone and state.handle.pump_parked)
            count = len(manager._repo.list_messages(session.id))
            if revoke == "agent_scope":
                state.agents.set_scope("scoped-agent", [])
            elif revoke == "owner_grant":
                state.access["grants"] = set()
            elif revoke == "subscription":
                state.access["subscriptions"] = set()
            else:
                state.agents.soft_delete("scoped-agent")
            with pytest.raises(RuntimeError) as caught:
                await manager.send_user_message(session.id, "/allowed:revoked")
            expected = "session_plugins_unverifiable" if revoke == "deleted_agent" else "session_plugins_changed"
            assert caught.value.code == expected
            assert not any(b"/allowed:revoked" in payload for payload in state.handle._stdin_buf)
            assert len(manager._repo.list_messages(session.id)) == count
            assert output.read_text() == "keep me"
        finally:
            await manager.kill(session.id, reason="test_done")
            state.handle.emit_eof()

    asyncio.run(run())


def test_plugin_revoke_during_preparation_never_reaches_runner(manager, marketplace_session, monkeypatch):  # noqa: F811
    state = marketplace_session

    async def run():
        session = await manager.create_session(user_email="owner@x", surface=Surface.WEB, agent_id="scoped-agent")
        await manager._spawn_live(session)

        async def revoke(live, text):
            state.agents.set_scope("scoped-agent", [])
            return text

        monkeypatch.setattr(manager, "_text_with_voice_handoff", revoke)
        try:
            with pytest.raises(RuntimeError, match="start a new conversation") as caught:
                await manager.send_user_message(session.id, "/allowed:revoked")
            assert caught.value.code == "session_plugins_changed"
            assert caught.value.persisted_message_id
            assert not any(b"/allowed:revoked" in payload for payload in state.handle._stdin_buf)
            assert not manager._live[session.id].turns_undone
        finally:
            await manager.kill(session.id, reason="test_done")
            state.handle.emit_eof()

    asyncio.run(run())


@pytest.mark.parametrize("snapshot_change", ["missing", "different_sandbox", "unreadable_identity"])
def test_plugin_launch_snapshot_is_required_before_first_turn(
    manager,  # noqa: F811
    marketplace_session,
    snapshot_change,
    monkeypatch,
):
    state = marketplace_session

    async def run():
        session = await manager.create_session(user_email="owner@x", surface=Surface.WEB, agent_id="scoped-agent")
        await manager._spawn_live(session)
        snapshot = state.workdirs._data_dir / "native_runtime" / f"{session.id}.json"
        try:
            if snapshot_change == "missing":
                snapshot.unlink()
            elif snapshot_change == "different_sandbox":
                state.handle.sandbox_id = "another-sandbox"
            else:

                def unavailable(*args):
                    raise OSError("repository unavailable")

                monkeypatch.setattr(state.workdirs, "_marketplace_fingerprint", unavailable)
            with pytest.raises(RuntimeError) as caught:
                await manager.send_user_message(session.id, "/allowed:revoked")
            expected = (
                "session_plugins_unverifiable"
                if snapshot_change == "unreadable_identity"
                else "session_plugins_changed"
            )
            assert caught.value.code == expected
            assert not caught.value.persisted
            assert not any(b"/allowed:revoked" in payload for payload in state.handle._stdin_buf)
            assert manager._repo.list_messages(session.id) == []
        finally:
            await manager.kill(session.id, reason="test_done")
            state.handle.emit_eof()

    asyncio.run(run())


def test_unchanged_plugin_snapshot_survives_gateway_restart(manager, marketplace_session):  # noqa: F811
    from unittest.mock import AsyncMock

    from app.chat.manager import ChatManager
    from app.chat.workdir import WorkdirManager

    state = marketplace_session

    async def run():
        session = await manager.create_session(user_email="owner@x", surface=Surface.WEB, agent_id="scoped-agent")
        old_live = await manager._spawn_live(session)
        output = old_live.session_dir / "saved-output.txt"
        output.write_text("keep me")
        await manager.send_user_message(session.id, "before restart")
        state.handle.emit({"type": "assistant_message", "text": "answer"})
        state.handle.emit({"type": "done"})
        assert await _wait_until(lambda: not old_live.turns_undone and state.handle.pump_parked)
        for task in [*old_live.tasks, old_live.inbound_task]:
            if task is not None:
                task.cancel()
        await asyncio.gather(*old_live.tasks, old_live.inbound_task, return_exceptions=True)
        manager._live.pop(session.id)
        workdirs = WorkdirManager(
            data_dir=state.workdirs._data_dir,
            repo=manager._repo,
            bundled_template_dir=state.workdirs._bundled_template_dir,
            server_url="https://example",
            agnes_version="0.55.0",
            get_marketplace_sha=lambda: "sha-1",
            get_template_status=lambda: None,
            export_marketplace=state.workdirs._export_marketplace,
            marketplace_fingerprint=state.workdirs._marketplace_fingerprint,
        )
        restarted = ChatManager(
            provider=manager._provider,
            workdir_mgr=workdirs,
            repo=manager._repo,
            config=manager._config,
        )
        manager._provider.resume = AsyncMock(return_value=state.handle)
        try:
            resumed = await restarted._resume_from_row(manager._repo.get_session(session.id))
            assert resumed.handle is state.handle
            export_count = len(state.exports)
            await restarted.send_user_message(session.id, "after restart")
            assert any(b"after restart" in payload for payload in state.handle._stdin_buf)
            assert len(state.exports) == export_count
            state.handle.emit({"type": "assistant_message", "text": "answer again"})
            state.handle.emit({"type": "done"})
            assert await _wait_until(lambda: not resumed.turns_undone and state.handle.pump_parked)
            state.agents.set_scope("scoped-agent", [])
            workdirs.refresh_session_marketplace(restarted._repo.get_session(session.id), resumed.session_dir)
            with pytest.raises(RuntimeError, match="start a new conversation"):
                await restarted.send_user_message(session.id, "/allowed:revoked")
            assert not any(b"/allowed:revoked" in payload for payload in state.handle._stdin_buf)
            assert output.read_text() == "keep me"
            snapshot = state.workdirs._data_dir / "native_runtime" / f"{session.id}.json"
            assert snapshot.exists() and not snapshot.is_relative_to(resumed.session_dir)
        finally:
            await restarted.kill(session.id, reason="test_done")
            state.handle.emit_eof()

    asyncio.run(run())


def test_forwarded_plugin_revoke_reports_persisted_refusal_once(manager, marketplace_session, monkeypatch):  # noqa: F811
    from app.chat import inbound
    from app.chat.manager import produce_inbound_user_message

    state = marketplace_session
    peeked = set()
    original_peek = inbound.peek_seq

    def peek(chat_id):
        result = original_peek(chat_id)
        peeked.add(chat_id)
        return result

    monkeypatch.setattr(inbound, "peek_seq", peek)

    async def run():
        session = await manager.create_session(user_email="owner@x", surface=Surface.WEB, agent_id="scoped-agent")
        live = await manager._spawn_live(session)
        ws = FakeWS()
        await manager._seat_sink(live, ws, is_primary=True)
        try:
            assert await _wait_until(lambda: session.id in peeked)
            state.agents.set_scope("scoped-agent", [])
            message_id = await produce_inbound_user_message(
                manager._repo,
                manager._config,
                session.id,
                "/allowed:revoked",
                sender_email="owner@x",
                client_msg_id="revoked-forwarded-submit",
            )
            assert await _wait_until(lambda: live.inbound_last_seq == inbound.peek_seq(session.id))
            frames = [frame for frame in ws.sent if frame.get("kind") == "session_plugins_changed"]
            assert len(frames) == 1
            assert frames[0]["persisted"] is True
            assert frames[0]["persisted_message_id"] == message_id
            assert frames[0]["client_msg_id"] == "revoked-forwarded-submit"
            assert not any(b"/allowed:revoked" in payload for payload in state.handle._stdin_buf)
            assert len(manager._repo.list_messages(session.id)) == 1
        finally:
            await manager.kill(session.id, reason="test_done")
            state.handle.emit_eof()

    asyncio.run(run())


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


@pytest.mark.parametrize("resume", ["live", "row"])
@pytest.mark.parametrize(
    "change", ["unchanged", "subscription", "content_update", "missing_snapshot", "corrupt_snapshot", "new_owner"]
)
def test_a_paused_chat_with_stale_plugins_resumes_on_a_fresh_sandbox(  # noqa: F811
    manager,  # noqa: F811
    marketplace_session,
    resume,
    change,
    monkeypatch,
):
    import json

    from app.marketplace_server.packager import invalidate_etag_cache

    state = marketplace_session
    invalidate_etag_cache()
    monkeypatch.setattr(manager, "_is_current_protocol", lambda session: True)

    async def run():
        session = await manager.create_session(user_email="owner@x", surface=Surface.WEB, agent_id="scoped-agent")
        live = await manager._spawn_live(session)
        snapshot = state.workdirs._data_dir / "native_runtime" / f"{session.id}.json"
        fresh = FakeHandle()
        fresh.sandbox_id = "fresh-sbx"
        try:
            await manager.send_user_message(session.id, "first turn")
            state.handle.emit({"type": "assistant_message", "text": "answer"})
            state.handle.emit({"type": "done"})
            assert await _wait_until(lambda: not live.turns_undone and state.handle.pump_parked)
            manager._provider.pause = AsyncMock()
            manager._provider.resume = AsyncMock(return_value=state.handle)
            manager._provider.destroy = AsyncMock()
            await manager._pause_live(live)
            launched = json.loads(snapshot.read_text())
            if change == "subscription":
                state.access["subscriptions"] = set()
            elif change == "content_update":
                (state.plugin / "commands/revoked.md").write_text("Return the updated result.")
            elif change == "missing_snapshot":
                snapshot.unlink()
            elif change == "corrupt_snapshot":
                snapshot.write_text("{not json")
            elif change == "new_owner":
                assert launched["identity"] == "agent:scoped-agent:scope-owner"
                snapshot.write_text(json.dumps({**launched, "identity": "agent:scoped-agent:previous-owner"}))
            invalidate_etag_cache()
            output = live.session_dir / "saved-output.txt"
            output.write_text("keep me")
            manager._provider.spawn.return_value = fresh
            if resume == "live":
                await manager._resume_live(live)
                current = live
            else:
                for task in [*live.tasks, live.inbound_task]:
                    if task is not None:
                        task.cancel()
                await asyncio.gather(*live.tasks, live.inbound_task, return_exceptions=True)
                manager._live.pop(session.id)
                current = await manager._resume_from_row(manager._repo.get_session(session.id))
            if change == "unchanged":
                manager._provider.resume.assert_awaited()
                manager._provider.destroy.assert_not_awaited()
                assert current.handle is state.handle
                assert json.loads(snapshot.read_text()) == launched
                return
            manager._provider.resume.assert_not_awaited()
            manager._provider.destroy.assert_awaited()
            assert current.handle is fresh
            assert current.state.value == "ACTIVE"
            relaunched = json.loads(snapshot.read_text())
            assert relaunched["sandbox_id"] == "fresh-sbx"
            identity = state.workdirs._session_marketplace_identity(manager._repo.get_session(session.id))
            assert relaunched["fingerprint"] == state.workdirs._marketplace_fingerprint(identity)
            if change == "subscription":
                assert relaunched["fingerprint"] == ""
            elif change == "content_update":
                assert relaunched["fingerprint"] not in ("", launched["fingerprint"])
            assert output.read_text() == "keep me"
            await manager.send_user_message(session.id, "after resume")
            assert any(b"after resume" in payload for payload in fresh._stdin_buf)
            assert not any(b"after resume" in payload for payload in state.handle._stdin_buf)
        finally:
            await manager.kill(session.id, reason="test_done")
            state.handle.emit_eof()
            fresh.emit_eof()

    asyncio.run(run())


@pytest.mark.parametrize("resume", ["live", "row"])
def test_a_paused_chat_whose_plugins_cannot_be_checked_continues_without_plugins_on_request(  # noqa: F811
    manager,  # noqa: F811
    marketplace_session,
    monkeypatch,
    resume,
):
    import json

    from app.chat.manager import SessionPluginsUnverifiable
    from app.marketplace_server.packager import invalidate_etag_cache

    state = marketplace_session
    invalidate_etag_cache()
    monkeypatch.setattr(manager, "_is_current_protocol", lambda session: True)
    from src.repositories import users_repo

    async def pause(live):
        manager._provider.pause = AsyncMock()
        manager._provider.resume = AsyncMock(return_value=live.handle)
        manager._provider.destroy = AsyncMock()
        await manager._pause_live(live)

    async def resumed(live, session_id):
        if resume == "live":
            await manager._resume_live(live)
            return live
        for task in [*live.tasks, live.inbound_task]:
            if task is not None:
                task.cancel()
        await asyncio.gather(*live.tasks, live.inbound_task, return_exceptions=True)
        manager._live.pop(session_id)
        return await manager._resume_from_row(manager._repo.get_session(session_id))

    async def run():
        session = await manager.create_session(user_email="owner@x", surface=Surface.WEB, agent_id="scoped-agent")
        live = await manager._spawn_live(session)
        snapshot = state.workdirs._data_dir / "native_runtime" / f"{session.id}.json"
        bare = FakeHandle()
        bare.sandbox_id = "bare-sbx"
        restored = FakeHandle()
        restored.sandbox_id = "restored-sbx"
        try:
            await manager.send_user_message(session.id, "first turn")
            state.handle.emit({"type": "assistant_message", "text": "answer"})
            state.handle.emit({"type": "done"})
            assert await _wait_until(lambda: not live.turns_undone and state.handle.pump_parked)
            assert json.loads(snapshot.read_text())["fingerprint"] != ""
            await pause(live)
            users_repo().update("scope-owner", active=False)
            invalidate_etag_cache()
            with pytest.raises(SessionPluginsUnverifiable) as caught:
                await manager._resume_live(live)
            assert caught.value.code == "session_plugins_unverifiable"
            assert caught.value.detail()["actions"] == ["continue_without_plugins", "retry"]
            assert SessionPluginsUnverifiable(session.id, "agent_owner_unavailable").detail()["actions"] == ["retry"]
            assert "start a new conversation" not in str(caught.value)
            manager._provider.destroy.assert_not_awaited()
            assert live.state.value == "PAUSED"

            state.workdirs.continue_session_without_plugins(session.id)
            manager._provider.spawn.return_value = bare
            current = await resumed(live, session.id)
            manager._provider.destroy.assert_awaited()
            assert current.handle is bare
            assert json.loads(snapshot.read_text())["fingerprint"] == ""
            await manager.send_user_message(session.id, "without plugins")
            assert any(b"without plugins" in payload for payload in bare._stdin_buf)
            bare.emit({"type": "assistant_message", "text": "answer"})
            bare.emit({"type": "done"})
            assert await _wait_until(lambda: not current.turns_undone and bare.pump_parked)

            await pause(current)
            users_repo().update("scope-owner", active=True)
            invalidate_etag_cache()
            manager._provider.spawn.return_value = restored
            current = await resumed(current, session.id)
            assert current.handle is restored
            assert state.workdirs.session_runs_without_plugins(session.id) is False
            assert json.loads(snapshot.read_text())["fingerprint"] != ""
        finally:
            await manager.kill(session.id, reason="test_done")
            for handle in (state.handle, bare, restored):
                handle.emit_eof()

    asyncio.run(run())


def test_an_idle_live_runner_is_replaced_by_one_without_plugins_on_request(  # noqa: F811
    manager,  # noqa: F811
    marketplace_session,
):
    import json

    from app.chat.manager import SessionPluginsUnverifiable
    from app.marketplace_server.packager import invalidate_etag_cache
    from src.repositories import users_repo

    state = marketplace_session
    invalidate_etag_cache()

    async def run():
        session = await manager.create_session(user_email="owner@x", surface=Surface.WEB, agent_id="scoped-agent")
        live = await manager._spawn_live(session)
        snapshot = state.workdirs._data_dir / "native_runtime" / f"{session.id}.json"
        bare = FakeHandle()
        bare.sandbox_id = "bare-sbx"
        try:
            await manager.send_user_message(session.id, "first turn")
            state.handle.emit({"type": "assistant_message", "text": "answer"})
            state.handle.emit({"type": "done"})
            assert await _wait_until(lambda: not live.turns_undone and state.handle.pump_parked)
            users_repo().update("scope-owner", active=False)
            invalidate_etag_cache()
            with pytest.raises(SessionPluginsUnverifiable):
                await manager.send_user_message(session.id, "refused")
            assert live.handle is state.handle
            state.workdirs.continue_session_without_plugins(session.id)
            manager._provider.spawn.return_value = bare
            await manager.send_user_message(session.id, "without plugins")
            assert live.handle is bare
            assert json.loads(snapshot.read_text())["fingerprint"] == ""
            assert any(b"without plugins" in payload for payload in bare._stdin_buf)
            assert not any(b"without plugins" in payload for payload in state.handle._stdin_buf)
        finally:
            await manager.kill(session.id, reason="test_done")
            state.handle.emit_eof()
            bare.emit_eof()

    asyncio.run(run())


@pytest.mark.parametrize("resume", ["live", "row"])
@pytest.mark.parametrize("cleared", [True, False])
def test_a_paused_chat_on_a_computer_with_stale_plugins_respawns_there_once_its_plugins_are_cleared(  # noqa: F811
    manager,  # noqa: F811
    marketplace_session,
    monkeypatch,
    resume,
    cleared,
):
    import json

    from app.chat.manager import COMPUTER_SANDBOX_PREFIX
    from app.marketplace_server.packager import invalidate_etag_cache

    state = marketplace_session
    invalidate_etag_cache()
    monkeypatch.setattr(manager, "_is_current_protocol", lambda session: True)
    box = {"id": "agent-box", "incus_name": "agnes-agent-box", "status": "running"}

    async def run():
        session = await manager.create_session(user_email="owner@x", surface=Surface.WEB, agent_id="scoped-agent")
        live = await manager._spawn_live(session)
        snapshot = state.workdirs._data_dir / "native_runtime" / f"{session.id}.json"
        computer_ref = f"{COMPUTER_SANDBOX_PREFIX}agent-box:{session.id}"
        steps: list[str] = []
        respawned = FakeHandle()
        respawned.sandbox_id = computer_ref
        on_docker = FakeHandle()
        on_docker.sandbox_id = "fresh-sbx"

        answers = [cleared, True]

        async def clear(computer):
            steps.append(f"clear:{computer['id']}")
            return answers.pop(0)

        async def destroy(*, sandbox_id):
            steps.append(f"destroy:{sandbox_id}")

        async def spawn(**kwargs):
            steps.append(f"spawn:{kwargs['computer']['id']}")
            return respawned

        computer = SimpleNamespace(
            clear_plugin_installs=clear, destroy=destroy, spawn=spawn, resume=AsyncMock(), verifies_termination=True
        )
        try:
            await manager.send_user_message(session.id, "first turn")
            state.handle.emit({"type": "assistant_message", "text": "answer"})
            state.handle.emit({"type": "done"})
            assert await _wait_until(lambda: not live.turns_undone and state.handle.pump_parked)
            manager._provider.pause = AsyncMock()
            manager._provider.resume = AsyncMock(return_value=state.handle)
            manager._provider.destroy = AsyncMock()
            await manager._pause_live(live)
            manager._repo.set_sandbox_ref(session.id, sandbox_id=computer_ref, runner_pid=7)
            snapshot.write_text(json.dumps({**json.loads(snapshot.read_text()), "sandbox_id": computer_ref}))
            monkeypatch.setattr(manager, "_computer_provider", computer)
            monkeypatch.setattr(manager, "_current_runtime", lambda *_: "docker")
            monkeypatch.setattr("src.computers.service.computer_for_run", lambda agent, user_id: box)
            monkeypatch.setattr("src.computers.config.switch_value", lambda name: name == "computers" or switch_value(name))
            for renewal in ("renew_for_resume", "renew_prepared"):
                original_renewal = getattr(manager._durable, renewal)

                async def recorded(*args, _original=original_renewal):
                    steps.append("renew")
                    return await _original(*args)

                monkeypatch.setattr(manager._durable, renewal, recorded)
            state.access["subscriptions"] = set()
            invalidate_etag_cache()
            manager._provider.spawn.return_value = on_docker
            if resume == "row":
                for task in [*live.tasks, live.inbound_task]:
                    if task is not None:
                        task.cancel()
                await asyncio.gather(*live.tasks, live.inbound_task, return_exceptions=True)
                manager._live.pop(session.id)

            async def resume_once():
                if resume == "live":
                    await manager._resume_live(live)
                    return live
                return await manager._resume_from_row(manager._repo.get_session(session.id))

            if not cleared:
                with pytest.raises(ComputerStartFailed) as refused:
                    await resume_once()
                assert refused.value.reason == "computer_plugins_not_cleared"
                assert steps == ["renew", f"destroy:{computer_ref}", "clear:agent-box"]
                assert state.workdirs.computer_plugin_clear_required(session.id) is True
                steps.clear()
                async with manager._get_session_lock(session.id):
                    current = await manager._ensure_live_locked(session.id)
                assert steps == ["clear:agent-box", "spawn:agent-box"]
            else:
                current = await resume_once()
                assert steps == ["renew", f"destroy:{computer_ref}", "clear:agent-box", "spawn:agent-box"]
            computer.resume.assert_not_awaited()
            manager._provider.resume.assert_not_awaited()
            assert state.workdirs.computer_plugin_clear_required(session.id) is False
            assert current.state.value == "ACTIVE"
            assert current.handle is respawned
            relaunched = json.loads(snapshot.read_text())
            assert relaunched["fingerprint"] == ""
            assert relaunched["sandbox_id"] == computer_ref
            await manager.send_user_message(session.id, "after resume")
            assert any(b"after resume" in payload for payload in current.handle._stdin_buf)
        finally:
            await manager.kill(session.id, reason="test_done")
            state.handle.emit_eof()
            respawned.emit_eof()
            on_docker.emit_eof()

    asyncio.run(run())


@pytest.mark.parametrize("resume", ["live", "row"])
def test_stale_recovery_of_a_docker_chat_clears_the_agents_computer_and_moves_there(  # noqa: F811
    manager,  # noqa: F811
    marketplace_session,
    monkeypatch,
    resume,
):
    from app.chat.manager import COMPUTER_SANDBOX_PREFIX
    from app.marketplace_server.packager import invalidate_etag_cache

    state = marketplace_session
    invalidate_etag_cache()
    monkeypatch.setattr(manager, "_is_current_protocol", lambda session: True)
    box = {"id": "agent-box", "incus_name": "agnes-agent-box", "status": "running"}
    async def run():
        session = await manager.create_session(user_email="owner@x", surface=Surface.WEB, agent_id="scoped-agent")
        live = await manager._spawn_live(session)
        moved = FakeHandle()
        moved.sandbox_id = f"{COMPUTER_SANDBOX_PREFIX}agent-box:{session.id}"
        steps: list[str] = []

        async def clear(computer):
            steps.append(f"clear:{computer['id']}")
            return True

        async def spawn(**kwargs):
            steps.append(f"spawn:{kwargs['computer']['id']}")
            return moved

        computer = SimpleNamespace(clear_plugin_installs=clear, spawn=spawn)
        try:
            await manager.send_user_message(session.id, "first turn")
            state.handle.emit({"type": "assistant_message", "text": "answer"})
            state.handle.emit({"type": "done"})
            assert await _wait_until(lambda: not live.turns_undone and state.handle.pump_parked)
            manager._provider.pause = AsyncMock()
            manager._provider.resume = AsyncMock(return_value=state.handle)
            manager._provider.destroy = AsyncMock()
            await manager._pause_live(live)

            monkeypatch.setattr(manager, "_computer_provider", computer)
            monkeypatch.setattr(manager, "_current_runtime", lambda *_: "docker")
            monkeypatch.setattr("src.computers.service.computer_for_run", lambda agent, user_id: box)
            monkeypatch.setattr("src.computers.config.switch_value", lambda name: name == "computers" or switch_value(name))
            state.access["subscriptions"] = set()
            invalidate_etag_cache()
            if resume == "live":
                await manager._resume_live(live)
                current = live
            else:
                for task in [*live.tasks, live.inbound_task]:
                    if task is not None:
                        task.cancel()
                await asyncio.gather(*live.tasks, live.inbound_task, return_exceptions=True)
                manager._live.pop(session.id)
                current = await manager._resume_from_row(manager._repo.get_session(session.id))
            assert steps == ["clear:agent-box", "spawn:agent-box"]
            assert current.handle is moved
            assert state.workdirs.computer_plugin_clear_required(session.id) is False
            manager._provider.destroy.assert_awaited()
        finally:
            await manager.kill(session.id, reason="test_done")
            state.handle.emit_eof()
            moved.emit_eof()

    asyncio.run(run())


def test_a_file_uploaded_after_spawn_reaches_the_sandbox_before_the_next_turn(manager, monkeypatch):  # noqa: F811
    ws = manager._workdir_mgr.user_workspace("u@x")
    visible: set[str] = set()
    monkeypatch.setattr(
        "app.chat.sandbox_uploads.visible_upload_paths",
        lambda user_email, chat_id: {name: ws / "uploads" / name for name in visible},
    )
    handle = FakeHandle()

    async def fake_spawn(**kw):
        return handle

    manager._provider.spawn = fake_spawn

    async def _run():
        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        attach_task = asyncio.create_task(manager.attach(s.id, FakeWS()))
        await _wait_until(lambda: s.id in manager._live)
        live = manager._live[s.id]
        try:
            (ws / "uploads").mkdir(parents=True, exist_ok=True)
            (ws / "uploads" / "later.png").write_bytes(b"later")
            visible.add("later.png")
            assert not (live.session_dir / "uploads" / "later.png").exists()

            await manager.send_user_message(s.id, "read uploads/later.png")

            assert (live.session_dir / "uploads" / "later.png").read_bytes() == b"later"
            assert any(b"later.png" in chunk for chunk in handle._stdin_buf)
        finally:
            await manager.kill(s.id, reason="test_done")
            handle.emit_eof()
            await asyncio.gather(attach_task, return_exceptions=True)

    asyncio.run(_run())
