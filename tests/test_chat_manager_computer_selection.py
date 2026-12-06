from __future__ import annotations

import asyncio
import importlib
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.chat import routing
from app.chat.manager import ComputerStartFailed, SessionComputersDisabled, agnes_server_url
from app.chat.types import Surface
from app.chat.workspace_prompt import computer_rail
from src.agent_action_policy import CONFINED_PROFILES
from src.computers import service as computers_service
from src.computers.errors import ComputerError
from src.computers.runner_client import ComputersRunnerUnavailable
from tests.chat_fakes import FakeHandle, FakeWS, _wait_until
from tests.test_chat_manager import _stdin_user_texts, manager  # noqa: F401 — fixture

COMPUTER = {"id": "c1", "incus_name": "agnes-c-1", "status": "running", "owner_user_id": "u1"}


@pytest.fixture
def wired(manager, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")
    monkeypatch.setattr(computers_service, "computer_for_run", lambda agent, user_id: COMPUTER)
    monkeypatch.setattr(computers_service, "host_ready", lambda: True)
    monkeypatch.setattr("src.computers.config.switch_value", lambda name: True)

    class Users:
        def get_by_email(self, email):
            return {"id": "u1", "email": email}

    importlib.import_module("app.main")
    monkeypatch.setattr("src.repositories.users_repo", lambda: Users())
    audits = []
    monkeypatch.setattr("app.chat.manager.write_audit", lambda **kw: audits.append(kw))
    monkeypatch.setattr("app.chat.manager.log_safe", lambda **kw: audits.append(kw))
    docker = FakeHandle()
    docker.sandbox_id = "docker-sbx"
    computer = FakeHandle()
    computer.sandbox_id = "computer:c1:sess"
    manager._provider.spawn = AsyncMock(return_value=docker)
    manager._computer_provider = MagicMock()
    manager._computer_provider.spawn = AsyncMock(return_value=computer)
    manager._computer_provider.pause = AsyncMock()
    manager._computer_provider.destroy = AsyncMock()
    return manager, docker, computer, audits


async def _start(mgr, **kw):
    s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
    ws = FakeWS()
    task = asyncio.create_task(mgr.attach(s.id, ws))
    await _wait_until(lambda: s.id in mgr._live)
    return s, task


async def _stop(mgr, s, task, *handles):
    await mgr.kill(s.id, reason="test_done")
    for h in handles:
        h.emit_eof()
    await task


def test_owner_session_uses_computer_when_assigned(wired):
    mgr, _, computer, audits = wired
    starting = []

    async def spawn(**kw):
        starting.append(mgr.starting_on_computer(kw["env"]["AGNES_SESSION_ID"]))
        return computer

    mgr._computer_provider.spawn = AsyncMock(side_effect=spawn)

    async def run():
        s, task = await _start(mgr)
        assert not mgr.starting_on_computer(s.id)
        live = mgr._live[s.id]
        assert live.provider_kind == "computer"
        assert mgr._provider_for_reference(live.handle.sandbox_id) is mgr._computer_provider
        await mgr.send_user_message(s.id, "hello")
        await _stop(mgr, s, task, computer)
        return s

    asyncio.run(run())
    mgr._computer_provider.spawn.assert_awaited_once()
    kw = mgr._computer_provider.spawn.await_args.kwargs
    assert kw["computer"] == COMPUTER
    assert kw["env"]["AGNES_SERVER"] == agnes_server_url()
    assert kw["argv"][:2] == ["python3", "/work/runner.py"]
    mgr._provider.spawn.assert_not_awaited()
    assert starting == [True]
    texts = _stdin_user_texts(computer)
    assert texts[0].endswith("hello")
    assert texts[0].startswith(computer_rail(agnes_server_url()))
    assert not [a for a in audits if a["action"] == "computer.start_failed"]


def test_channel_seat_session_uses_docker(wired):
    mgr = wired[0]

    async def run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        sess = mgr._repo.get_session(s.id)
        sess.channel_thread_id = "thread-1"
        return await mgr._spawn_in_computer(sess, __import__("pathlib").Path("/tmp"), {}, [], None)

    assert asyncio.run(run()) is None
    mgr._computer_provider.spawn.assert_not_awaited()


@pytest.mark.parametrize("profile", CONFINED_PROFILES)
def test_confined_session_uses_docker(wired, profile):
    mgr = wired[0]

    async def run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        sess = mgr._repo.get_session(s.id)
        sess.profile = profile
        return await mgr._spawn_in_computer(sess, __import__("pathlib").Path("/tmp"), {}, [], None)

    assert asyncio.run(run()) is None
    mgr._computer_provider.spawn.assert_not_awaited()


def test_a_person_without_a_computer_uses_docker(wired, monkeypatch):
    mgr, docker, _, _ = wired
    monkeypatch.setattr(computers_service, "computer_for_run", lambda agent, user_id: None)

    async def run():
        s, task = await _start(mgr)
        assert mgr._live[s.id].provider_kind == "docker"
        await _stop(mgr, s, task, docker)

    asyncio.run(run())
    mgr._computer_provider.spawn.assert_not_awaited()
    mgr._provider.spawn.assert_awaited_once()


def test_conversations_use_docker_until_the_computers_host_is_ready(wired, monkeypatch):
    mgr, docker, _, _ = wired
    monkeypatch.setattr(computers_service, "host_ready", lambda: False)

    async def run():
        s, task = await _start(mgr)
        assert mgr._live[s.id].provider_kind == "docker"
        await _stop(mgr, s, task, docker)

    asyncio.run(run())
    mgr._computer_provider.spawn.assert_not_awaited()
    mgr._provider.spawn.assert_awaited_once()


def _spawn_on_computer(mgr):
    async def run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        sess = mgr._repo.get_session(s.id)
        return await mgr._spawn_in_computer(sess, __import__("pathlib").Path("/tmp"), {}, [], None)

    return asyncio.run(run())


@pytest.mark.parametrize(
    "failure,reason,attempts",
    [
        (ComputerError(503, "computer_not_ready", "not ready"), "computer_not_ready", 1),
        (ComputerError(409, "computer_capacity", "full"), "computer_capacity", 1),
        (ComputersRunnerUnavailable("down"), "computers_runner_unavailable", 4),
    ],
)
def test_a_computer_that_cannot_start_fails_the_turn_instead_of_using_docker(
    wired, monkeypatch, failure, reason, attempts
):
    mgr, _, _, audits = wired
    monkeypatch.setattr("app.chat.manager._COMPUTER_RUNNER_RETRY_DELAYS", (0, 0, 0))
    mgr._computer_provider.spawn = AsyncMock(side_effect=failure)

    with pytest.raises(ComputerStartFailed) as raised:
        _spawn_on_computer(mgr)

    assert raised.value.reason == reason
    assert str(raised.value) == computers_service.start_failure_message(reason)
    assert mgr._computer_provider.spawn.await_count == attempts
    mgr._provider.spawn.assert_not_awaited()
    failed = [a for a in audits if a["action"] == "computer.start_failed"]
    assert [(a["params"]["computer_id"], a["params"]["reason"]) for a in failed] == [("c1", reason)]


def test_an_unreachable_runner_that_comes_back_starts_the_computer(wired, monkeypatch):
    mgr, _, computer, audits = wired
    monkeypatch.setattr("app.chat.manager._COMPUTER_RUNNER_RETRY_DELAYS", (0, 0, 0))
    lookups = iter([ComputerError(503, "computers_runner_unavailable", "down"), COMPUTER])

    def lookup(agent, user_id):
        found = next(lookups)
        if isinstance(found, Exception):
            raise found
        return found

    monkeypatch.setattr(computers_service, "computer_for_run", lookup)
    mgr._computer_provider.spawn = AsyncMock(side_effect=[ComputersRunnerUnavailable("down"), computer])

    assert _spawn_on_computer(mgr) is computer
    assert mgr._computer_provider.spawn.await_count == 2
    assert audits == []


def test_other_spawn_failures_do_not_fall_back(wired):
    mgr, _, _, audits = wired
    mgr._computer_provider.spawn = AsyncMock(side_effect=RuntimeError("boom"))

    async def run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        sess = mgr._repo.get_session(s.id)
        await mgr._spawn_in_computer(sess, __import__("pathlib").Path("/tmp"), {}, [], None)

    with pytest.raises(RuntimeError):
        asyncio.run(run())
    assert audits == []


def test_provider_is_picked_by_the_persisted_sandbox_id_prefix(wired):
    mgr, *_ = wired
    assert mgr._provider_for_reference("computer:c1:s1") is mgr._computer_provider
    assert mgr._provider_for_reference("agnes-chatsbx-x") is mgr._provider
    assert mgr._provider_for_reference(None) is mgr._provider


def test_without_a_computer_provider_everything_is_docker(manager):  # noqa: F811
    assert manager._provider_for_reference("computer:c1:s1") is manager._provider


@pytest.mark.parametrize(
    "failure,reason",
    [
        (ComputerError(404, "computer_not_found", "gone"), "computer_not_found"),
        (RuntimeError("database down"), "computer_lookup_failed"),
    ],
)
def test_a_resolver_error_fails_the_turn(wired, monkeypatch, failure, reason):
    mgr, _, _, audits = wired

    def refuse(agent, user_id):
        raise failure

    monkeypatch.setattr(computers_service, "computer_for_run", refuse)

    with pytest.raises(ComputerStartFailed) as raised:
        _spawn_on_computer(mgr)

    assert raised.value.reason == reason
    mgr._computer_provider.spawn.assert_not_awaited()
    mgr._provider.spawn.assert_not_awaited()
    failed = [a for a in audits if a["action"] == "computer.start_failed"]
    assert [(a["params"]["computer_id"], a["params"]["reason"]) for a in failed] == [(None, reason)]


def _paused(sandbox_id, minutes):
    return SimpleNamespace(
        id=f"chat_{minutes}", sandbox_id=sandbox_id, sandbox_paused_at=datetime(2026, 1, 1, 0, minutes, tzinfo=UTC)
    )


def test_capacity_reclaim_skips_computer_rows(wired):
    mgr, *_ = wired
    mgr._repo.list_paused_sessions = lambda paused_before: [_paused("computer:c1:a", 1), _paused("docker-sbx-b", 2)]
    mgr._repo.clear_sandbox_ref = MagicMock()
    mgr._provider.destroy = AsyncMock()

    assert asyncio.run(mgr._reclaim_oldest_paused_sandbox()) is True
    mgr._provider.destroy.assert_awaited_once_with(sandbox_id="docker-sbx-b")
    mgr._computer_provider.destroy.assert_not_awaited()


def test_capacity_reclaim_skips_refs_of_another_runtime(wired):
    mgr, *_ = wired
    refs = ["kai-engine:0b7e", "copilot-gateway:g1", "agnes-chatsbx-chat_b"]
    sessions = []
    for minute, ref in enumerate(refs, start=1):
        s = mgr._repo.create_session(user_email="u@x", surface=Surface.WEB)
        mgr._repo.set_sandbox_ref(s.id, sandbox_id=ref, runner_pid=1)
        mgr._repo.set_sandbox_paused_at(s.id, datetime(2026, 1, 1, 0, minute, tzinfo=UTC))
        sessions.append(s.id)
    mgr._provider.destroy = AsyncMock()

    assert asyncio.run(mgr._reclaim_oldest_paused_sandbox()) is True
    mgr._provider.destroy.assert_awaited_once_with(sandbox_id="agnes-chatsbx-chat_b")
    assert [mgr._repo.get_session(i).sandbox_id for i in sessions] == [*refs[:2], None]


def test_a_computer_keeps_only_its_newest_paused_runners(wired):
    from app.chat.manager import LiveSession, SessionState

    mgr, *_ = wired
    refs = [*(f"computer:c1:chat_{i}" for i in range(7)), "computer:c2:chat_x", "agnes-chatsbx-chat_d"]
    sessions = []
    for minute, ref in enumerate(refs, start=1):
        s = mgr._repo.create_session(user_email="u@x", surface=Surface.WEB)
        mgr._repo.set_sandbox_ref(s.id, sandbox_id=ref, runner_pid=1)
        mgr._repo.set_sandbox_paused_at(s.id, datetime(2026, 1, 1, 0, minute, tzinfo=UTC))
        sessions.append(s.id)
    mgr._provider.destroy = AsyncMock()
    mgr._computer_provider.verify_terminated = AsyncMock(side_effect=lambda sandbox_id: sandbox_id != refs[0])
    for i in (1, 2):
        mgr._live[sessions[i]] = LiveSession(
            chat_id=sessions[i],
            user_email="u@x",
            state=SessionState.PAUSED,
            handle=None,
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
        )
        assert routing.claim_session(sessions[i], routing.this_gateway_id())
    mgr._live[sessions[1]].sinks.append(
        SimpleNamespace(participant_email="u@x", sink=MagicMock(supports_approvals=False))
    )
    mgr._live[sessions[2]].sinks.append(
        SimpleNamespace(participant_email="u@x", sink=MagicMock(supports_approvals=True))
    )
    assert routing.claim_session(sessions[3], "another-gateway")

    assert asyncio.run(mgr.cap_paused_computer_runners()) == [sessions[1]]
    assert [c.kwargs["sandbox_id"] for c in mgr._computer_provider.destroy.await_args_list] == refs[:2]
    mgr._provider.destroy.assert_not_awaited()
    assert [mgr._repo.get_session(i).sandbox_id for i in sessions] == [refs[0], None, *refs[2:]]
    assert sessions[1] not in mgr._live
    assert sessions[2] in mgr._live
    assert routing.owner_of(sessions[1]) is None
    assert routing.owner_of(sessions[3]) == "another-gateway"
    assert asyncio.run(mgr.cap_paused_computer_runners()) == []


def test_evicting_a_paused_computer_session_destroys_it_in_the_computer(wired):
    mgr, *_ = wired
    mgr._repo.clear_sandbox_ref = MagicMock()
    mgr._provider.destroy = AsyncMock()

    asyncio.run(mgr._evict_paused_sandbox(_paused("computer:c1:a", 1)))
    mgr._computer_provider.destroy.assert_awaited_once_with(sandbox_id="computer:c1:a")
    mgr._provider.destroy.assert_not_awaited()


def test_the_prewarm_starts_a_hibernated_computer(wired, monkeypatch):
    mgr, *_ = wired
    mgr._computer_provider.can_prepare = True
    mgr._computer_provider.prepare = AsyncMock(return_value=True)
    monkeypatch.setattr(
        computers_service, "computer_for_run", lambda agent, user_id: {**COMPUTER, "status": "hibernated"}
    )

    async def run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        started = await mgr.prepare_session(s.id, "u@x")
        await asyncio.gather(*list(mgr._prewarm_tasks))
        return started

    assert asyncio.run(run()) is True
    kw = mgr._computer_provider.prepare.await_args.kwargs
    assert kw["computer"]["status"] == "hibernated"


def test_the_prewarm_does_nothing_for_a_running_computer(wired):
    mgr, *_ = wired
    mgr._computer_provider.can_prepare = True
    mgr._computer_provider.prepare = AsyncMock(return_value=True)

    async def run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        return await mgr.prepare_session(s.id, "u@x")

    assert asyncio.run(run()) is False
    mgr._computer_provider.prepare.assert_not_awaited()


def test_the_restored_context_names_the_history_file_in_the_boot_dir(wired):
    mgr, *_ = wired
    staged = {}

    async def stage(handle, path, data):
        staged[path] = data

    mgr._computer_provider.stage_file = stage

    async def run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        mgr._repo.append_message(session_id=s.id, role="user", content="question")
        mgr._repo.append_message(session_id=s.id, role="assistant", content="answer", parts=[{"type": "text"}])
        handle = SimpleNamespace(sandbox_id="computer:c1:sess", boot_dir="/work/sess/tmp")
        await mgr._stage_boot_files(handle, mgr._repo.get_session(s.id))

    asyncio.run(run())
    assert "/tmp/agnes-context.md" in staged
    assert "/work/sess/tmp/agnes-history.md" in staged["/tmp/agnes-context.md"]


def test_a_starting_computer_keeps_the_socket_told_until_the_attach_ends(monkeypatch):
    from app.api import chat as chat_api

    sent = []

    async def send(ws, chat_id, frame):
        sent.append(frame)

    monkeypatch.setattr(chat_api, "_send_answer_frame", send)
    monkeypatch.setattr(chat_api, "_COMPUTER_START_HEARTBEAT_S", 0.05)
    state = {"starting": False, "polls": 0}

    def starting_on_computer(chat_id):
        state["polls"] += 1
        return state["starting"]

    mgr = SimpleNamespace(starting_on_computer=starting_on_computer)

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(chat_api._computer_start_heartbeat(object(), mgr, "chat_1", stop))
        await _wait_until(lambda: state["polls"] >= 1)
        assert sent == []
        state["starting"] = True
        await _wait_until(lambda: len(sent) >= 2)
        stop.set()
        await asyncio.wait_for(task, 1)

    asyncio.run(run())
    assert set(map(str, sent)) == {str({"type": "ready", "heartbeat": True, "computer_starting": True})}


def test_a_computer_put_to_sleep_parks_its_conversation_so_the_next_message_starts_it_again(wired):
    mgr, _, computer, _ = wired

    async def run():
        s, task = await _start(mgr)
        live = mgr._live[s.id]
        await mgr.send_user_message(s.id, "hello")
        assert await _wait_until(lambda: bool(_stdin_user_texts(computer)))
        computer.emit({"type": "done"})
        assert await _wait_until(lambda: not live.turn_in_flight)
        await mgr.release_idle_on_computer("c1")
        assert mgr._live[s.id] is live
        assert live.state.name == "PAUSED"
        mgr._computer_provider.pause.assert_awaited_once()
        await _stop(mgr, s, task, computer)

    asyncio.run(run())


@pytest.mark.parametrize("in_flight", [False, True])
def test_a_live_computer_session_refuses_messages_once_computers_are_off(wired, monkeypatch, in_flight):
    mgr, docker, computer, _ = wired

    async def run():
        s, task = await _start(mgr)
        mgr._live[s.id].turn_in_flight = in_flight
        monkeypatch.setattr("src.computers.config.switch_value", lambda name: False)
        with pytest.raises(SessionComputersDisabled) as exc:
            await mgr.send_user_message(s.id, "after the switch")
        assert exc.value.code == "computers_disabled"
        mgr._computer_provider.pause.assert_not_awaited()
        mgr._computer_provider.kill.assert_not_called()
        mgr._computer_provider.destroy.assert_not_awaited()
        mgr._computer_provider.spawn.assert_awaited_once()
        mgr._provider.spawn.assert_not_awaited()
        assert not any(t.endswith("after the switch") for t in _stdin_user_texts(computer))
        await _stop(mgr, s, task, computer, docker)

    asyncio.run(run())


def test_a_row_only_computer_session_refuses_messages_once_computers_are_off(wired, monkeypatch):
    mgr, _, _, _ = wired
    monkeypatch.setattr("src.computers.config.switch_value", lambda name: False)
    mgr._computer_provider.resume = AsyncMock()

    async def run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        mgr._repo.set_sandbox_ref(s.id, sandbox_id="computer:c1:sess", runner_pid=42)
        with pytest.raises(SessionComputersDisabled):
            await mgr.send_user_message(s.id, "after the switch")
        assert await mgr._resume_from_row(mgr._repo.get_session(s.id)) is None
        return s.id

    chat_id = asyncio.run(run())
    mgr._computer_provider.resume.assert_not_awaited()
    mgr._computer_provider.destroy.assert_not_awaited()
    mgr._provider.spawn.assert_not_awaited()
    assert mgr._repo.get_session(chat_id).sandbox_id == "computer:c1:sess"


def test_a_forwarded_message_to_a_computer_conversation_is_refused_before_it_is_persisted(wired, monkeypatch):
    from app.chat.manager import produce_inbound_user_message

    mgr, _, _, _ = wired
    monkeypatch.setattr("src.computers.config.switch_value", lambda name: False)

    async def run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        mgr._repo.set_sandbox_ref(s.id, sandbox_id="computer:c1:sess", runner_pid=42)
        before = len(mgr._repo.list_messages(s.id))
        with pytest.raises(SessionComputersDisabled):
            await produce_inbound_user_message(mgr._repo, mgr._config, s.id, "forwarded")
        assert len(mgr._repo.list_messages(s.id)) == before

    asyncio.run(run())


def test_a_foreign_reconnect_to_a_computer_conversation_is_refused_without_a_takeover(wired, monkeypatch):
    mgr, _, _, _ = wired
    monkeypatch.setattr("src.computers.config.switch_value", lambda name: False)
    takeover = AsyncMock()
    monkeypatch.setattr(mgr, "_takeover_foreign_session", takeover)
    monkeypatch.setattr("app.chat.routing.owner_of", lambda chat_id: "other-gateway")

    async def run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        mgr._repo.set_sandbox_ref(s.id, sandbox_id="computer:c1:sess", runner_pid=42)
        with pytest.raises(SessionComputersDisabled):
            await mgr._ensure_live_locked(s.id)

    asyncio.run(run())
    takeover.assert_not_awaited()


def test_a_runner_no_gateway_holds_is_ended_so_the_computer_is_not_busy(wired):
    mgr, _docker, computer, _ = wired

    async def go():
        s, task = await _start(mgr)
        mgr._computer_provider.held_session_ids = AsyncMock(return_value=[s.id, "chat_left_behind"])
        mgr._computer_provider.end_session = AsyncMock()
        first = await mgr.end_unowned_on_computer(COMPUTER, sightings=2)
        second = await mgr.end_unowned_on_computer(COMPUTER, sightings=2)
        stopped = [call.args for call in mgr._computer_provider.end_session.await_args_list]
        lease = routing.owner_state("chat_left_behind")
        await _stop(mgr, s, task, computer)
        return first, second, stopped, lease

    first, second, stopped, lease = asyncio.run(go())
    assert first == []
    assert second == ["chat_left_behind"]
    assert stopped == [("agnes-c-1", "chat_left_behind")]
    assert lease.resolved and lease.owner is None


def test_deleting_an_agent_ends_its_runners_live_left_behind_and_on_another_gateway(wired):
    from app.chat.manager import end_agent_runners

    mgr, _docker, computer, _ = wired
    forwarded = []

    async def forward_kill(chat_id):
        forwarded.append(chat_id)
        return False

    async def go():
        live = await mgr.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag1")
        task = asyncio.create_task(mgr.attach(live.id, FakeWS()))
        await _wait_until(lambda: live.id in mgr._live and mgr._live[live.id].handle is not None)
        left = mgr._repo.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag1")
        mgr._repo.set_sandbox_ref(left.id, sandbox_id="computer:c1:left", runner_pid=7)
        remote = mgr._repo.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag1")
        mgr._repo.set_sandbox_ref(remote.id, sandbox_id="computer:c1:remote", runner_pid=9)
        routing.claim_session(remote.id, "other-gateway", ttl_s=60)
        other = mgr._repo.create_session(user_email="u@x", surface=Surface.WEB, agent_id="ag2")
        mgr._repo.set_sandbox_ref(other.id, sandbox_id="computer:c1:other", runner_pid=8)
        unconfirmed = await end_agent_runners("ag1", repo=mgr._repo, forward_kill=forward_kill, manager=mgr)
        computer.emit_eof()
        await task
        return live, left, remote, other, unconfirmed

    live, left, remote, other, unconfirmed = asyncio.run(go())
    destroyed = [call.kwargs["sandbox_id"] for call in mgr._computer_provider.destroy.await_args_list]
    assert live.id not in mgr._live
    assert "computer:c1:left" in destroyed and mgr._repo.get_session(left.id).sandbox_id is None
    assert forwarded == [remote.id] and "computer:c1:remote" not in destroyed
    assert unconfirmed == [remote.id], "a teardown the owning gateway did not confirm stops the delete"
    assert "computer:c1:other" not in destroyed


def test_a_forwarded_kill_for_a_deleted_agent_skips_the_output_harvest(wired, monkeypatch):
    from app.chat.manager import AGENT_DELETED_KILL_REASON

    mgr, _docker, _computer, _ = wired
    harvest = AsyncMock()
    monkeypatch.setattr(mgr, "harvest_session_now", harvest)
    monkeypatch.setattr(mgr, "kill", AsyncMock())

    asyncio.run(mgr._remote_kill("chat_x", reason=AGENT_DELETED_KILL_REASON))
    assert harvest.await_count == 0
    asyncio.run(mgr._remote_kill("chat_x", reason="remote_kill"))
    assert harvest.await_count == 1
