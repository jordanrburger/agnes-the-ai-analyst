from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any, ClassVar

import pytest

from app.chat import durable_turns
from app.chat.config import ChatConfig
from app.chat.durable_turns import ChatOwnedElsewhere, ChatTurnQuiescing, TurnAlreadySettled, derive_turn_states
from app.chat.manager import ChatManager, UserMessagePersistedButUndelivered
from app.chat.persistence import ChatRepository
from app.chat.types import SessionState, Surface
from app.chat.workdir import WorkdirManager
from app.coordination.factory import reset_coordination_for_tests
from tests._fake_chat_turns import FakeTurnsRepo
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeHandle, FakeProvider, FakeWS, _wait_until


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


class VerifyingProvider(FakeProvider):
    done_provenance = True
    done_completion_default: str | None = "executor_end"
    verifies_termination = True

    def __init__(self) -> None:
        super().__init__()
        self.verify_results: list[bool | None] = []
        self.verified: list[str] = []

    async def verify_terminated(self, *, sandbox_id: str) -> bool | None:
        self.verified.append(sandbox_id)
        return self.verify_results.pop(0) if self.verify_results else True


class EngineLikeProvider(VerifyingProvider):
    done_completion_default = None
    verifies_termination = False
    isolates_turns_on_new_handle = True

    async def verify_terminated(self, *, sandbox_id: str) -> bool | None:
        self.verified.append(sandbox_id)
        return None


class NonIsolatingEngineProvider(EngineLikeProvider):
    isolates_turns_on_new_handle = False


class BrokenStdinHandle(FakeHandle):
    @property
    def stdin(self):
        raise RuntimeError("stdin is gone")


class FailingWriteHandle(FakeHandle):
    @property
    def stdin(self):
        class Stdin:
            def write(self, data: bytes) -> None:
                raise OSError("broken pipe")

            async def drain(self) -> None:
                return None

        return Stdin()


def _manager(tmp_path: Path, provider: Any, repo: ChatRepository | None = None) -> ChatManager:
    repo = repo or ChatRepository(migrated_system_db())
    bundled = tmp_path / "bundled"
    bundled.mkdir(parents=True, exist_ok=True)
    (bundled / "CLAUDE.md").write_text("d")
    workdir_mgr = WorkdirManager(
        data_dir=tmp_path / "data",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
    )
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=5, provider="docker"),
    )


@pytest.fixture
def server(monkeypatch):
    who = {"id": "gw-a"}
    monkeypatch.setattr(durable_turns, "_gateway", lambda: who["id"])
    return who


@pytest.fixture
def durable(monkeypatch, server):
    holder: dict[str, FakeTurnsRepo] = {}

    def install(repo: ChatRepository) -> FakeTurnsRepo:
        fake = FakeTurnsRepo(repo)
        holder["repo"] = fake
        return fake

    monkeypatch.setattr(durable_turns, "enabled", lambda: True)
    monkeypatch.setattr(durable_turns, "chat_turns_repo", lambda: holder["repo"])
    return install


async def _open(mgr: ChatManager):
    session = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
    ws = FakeWS()
    await mgr.attach(session.id, ws)
    await _wait_until(lambda: any(e.sink is ws for e in mgr._live[session.id].sinks))
    return session, ws, mgr._live[session.id]


def _user_msgs(handle):
    frames = [json.loads(b) for b in handle._stdin_buf if b.strip().startswith(b"{")]
    return [f for f in frames if f.get("type") == "user_msg"]


async def _stop(mgr: ChatManager, provider: FakeProvider):
    for chat_id in list(mgr._live):
        await mgr.kill(chat_id, reason="test_done")
    for handle in provider.spawned:
        handle.emit_eof()


def _crash(live) -> None:
    for task in [*live.tasks, live.inbound_task]:
        if task is not None:
            task.cancel()


def test_the_switch_off_leaves_the_durable_tables_alone(tmp_path, monkeypatch):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = FakeTurnsRepo(mgr._repo)
    monkeypatch.setattr(durable_turns, "enabled", lambda: False)
    monkeypatch.setattr(durable_turns, "chat_turns_repo", lambda: fake)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "a"})
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: not live.turns_undone)
        generation = live.owner_generation
        await _stop(mgr, provider)
        return generation, session.id

    generation, chat_id = asyncio.run(run())
    assert generation is None
    assert fake.calls == []
    assert [m.content for m in mgr._repo.list_messages(chat_id)][-1] == "a"


def test_dispatch_reserves_the_seq_in_stdin_order_and_marks_the_turn_delivered(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        rows = [
            (t["turn_id"], t["seq"], t["exec_state"], t["sandbox_id"], t["generation"])
            for t in fake.rows_for(session.id)
        ]
        order = [m["turn_id"] for m in _user_msgs(live.handle)]
        generation = live.owner_generation
        await _stop(mgr, provider)
        return rows, order, generation

    rows, order, generation = asyncio.run(run())
    assert generation == 1
    assert order == ["t1", "t2"]
    assert rows == [("t1", 1, "delivered", "fake-sbx-0", 1), ("t2", 2, "delivered", "fake-sbx-0", 1)]


def test_an_answer_persisted_before_done_leaves_the_turn_delivered_and_done_ends_it(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        live.handle.emit({"type": "assistant_message", "content": "answer one"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["outcome"] == "completed")
        before = (fake.turn(session.id, "t1")["exec_state"], fake.turn(session.id, "t2")["exec_state"])
        executing = [
            r["state"] for r in durable_turns.derive_turn_states(fake.rows_for(session.id), fake.get_owner(session.id))
        ]
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        after = fake.turn(session.id, "t1")
        await _stop(mgr, provider)
        return before, executing, after, [m["content"] for m in fake.messages]

    before, executing, after, contents = asyncio.run(run())
    assert before == ("delivered", "delivered")
    assert executing == ["completed", "queued"]
    assert (after["outcome"], after["evidence"], after["evidence_source"]) == ("completed", "verified", "executor_end")
    assert contents == ["answer one", ""]


@pytest.mark.parametrize(
    ("reason", "outcome", "live_outcome"),
    [
        (None, "completed", "completed"),
        ("stopped_by_user", "stopped", "cancelled"),
        ("turn_failed", "interrupted", "error"),
    ],
)
@pytest.mark.parametrize("answer", ["Saved output", ""])
def test_final_answer_metadata_distinguishes_user_stop_from_interruption_and_late_stop(
    tmp_path, durable, reason, outcome, live_outcome, answer
):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        frame = {"type": "assistant_message", "content": answer}
        if reason is not None:
            frame["interrupted_reason"] = reason
        live.handle.emit(frame)
        live.handle.emit({"type": "done"})
        assert await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        if reason is None:
            assert await _wait_until(lambda: "t1" not in live.turns_undone)
            assert await mgr.cancel(session.id, expected_turn_id="t1") == "turn_changed"
        turn = dict(fake.turn(session.id, "t1"))
        recorded = live.last_turn_outcome
        await _stop(mgr, provider)
        return turn, recorded

    turn, recorded = asyncio.run(run())
    assert (turn["outcome"], turn["outcome_reason"]) == (outcome, reason)
    assert recorded == live_outcome
    assert [message["content"] for message in fake.messages] == [answer]


def test_a_done_without_an_answer_fails_the_turn_and_an_unverified_done_is_not_proof(tmp_path, durable):
    provider = FakeProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        turn = dict(fake.turn(session.id, "t1"))
        await _stop(mgr, provider)
        return turn

    turn = asyncio.run(run())
    assert (turn["outcome"], turn["evidence"]) == ("failed", "unverified")


def test_a_prepared_row_taken_by_another_gateway_is_fenced_before_destructive_recovery(tmp_path, durable, server):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        for task in [*live.tasks, live.inbound_task]:
            if task is not None:
                task.cancel()
        await asyncio.gather(*live.tasks, live.inbound_task, return_exceptions=True)
        mgr._live.pop(session.id)
        destroyed = []

        async def stale_while_taken_over(row):
            fake.owners[row.id]["lease_live"] = False
            server["id"] = "gw-b"
            assert fake.acquire_owner(row.id, "gw-b", 60) is not None
            server["id"] = "gw-a"
            return True

        async def destroy(row):
            destroyed.append(row.id)
            return False

        mgr._retained_marketplace_snapshot_stale = stale_while_taken_over
        mgr._destroy_old_sandbox = destroy
        spawned_before = len(provider.spawned)
        row = mgr._repo.get_session(session.id)
        with pytest.raises(ChatOwnedElsewhere):
            await mgr._resume_from_row(row)
        after = mgr._repo.get_session(session.id)
        result = (
            destroyed,
            len(provider.spawned) - spawned_before,
            after.sandbox_id == row.sandbox_id,
            mgr._workdir_mgr.session_pinned_to_docker(session.id),
        )
        await _stop(mgr, provider)
        return result

    assert asyncio.run(run()) == ([], 0, True, False)


def test_a_server_that_lost_its_claim_cannot_dispatch(tmp_path, durable, server):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        fake.owners[session.id]["lease_live"] = False
        server["id"] = "gw-b"
        assert fake.acquire_owner(session.id, "gw-b", 60) == 2
        server["id"] = "gw-a"
        with pytest.raises(ChatOwnedElsewhere) as refused:
            await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        written = _user_msgs(live.handle)
        fenced = live.fenced
        queued = list(live.turns_undone)
        persisted = [m.role for m in mgr._repo.list_messages(session.id)]
        await _stop(mgr, provider)
        return refused.value, written, fenced, queued, dict(fake.turns), persisted

    exc, written, fenced, queued, turns, persisted = asyncio.run(run())
    assert isinstance(exc, ChatOwnedElsewhere)
    assert persisted == []
    assert written == []
    assert fenced is True
    assert queued == []
    assert turns == {}


def test_another_server_cannot_take_a_chat_while_a_live_claim_exists(tmp_path, durable, server):
    provider = VerifyingProvider()
    repo = ChatRepository(migrated_system_db())
    first = _manager(tmp_path / "a", provider, repo)
    second = _manager(tmp_path / "b", provider, repo)
    fake = durable(repo)

    async def run():
        session, _ws, _live = await _open(first)
        spawned = len(provider.spawned)
        server["id"] = "gw-b"
        with pytest.raises(ChatOwnedElsewhere):
            await second.attach(session.id, FakeWS())
        result = (len(provider.spawned) == spawned, provider.destroyed, session.id in second._live)
        server["id"] = "gw-a"
        await _stop(first, provider)
        return result

    kept, destroyed, hosted = asyncio.run(run())
    assert kept is True
    assert destroyed == []
    assert hosted is False
    assert fake.owners


def test_a_failure_before_the_write_is_not_answered_with_verified_evidence(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        real = live.handle
        live.handle = BrokenStdinHandle()
        live.handle.sandbox_id = real.sandbox_id
        with pytest.raises(UserMessagePersistedButUndelivered):
            await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle = real
        turn = dict(fake.turn(session.id, "t1"))
        quiescing = live.quiescing
        await _stop(mgr, provider)
        return turn, quiescing

    turn, quiescing = asyncio.run(run())
    assert (turn["outcome"], turn["outcome_reason"], turn["exec_state"]) == (
        "not_answered",
        "delivery_failed",
        "reserved",
    )
    assert (turn["evidence"], turn["evidence_source"]) == ("verified", "not_submitted")
    assert quiescing is False


def test_a_failure_during_the_write_is_ambiguous_and_ends_in_a_verified_recovery(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        real = live.handle
        failing = FailingWriteHandle()
        failing.sandbox_id = real.sandbox_id
        live.handle = failing
        with pytest.raises(UserMessagePersistedButUndelivered):
            await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await _wait_until(lambda: session.id not in mgr._live)
        turn = dict(fake.turn(session.id, "t1"))
        live_gone = session.id not in mgr._live
        refs = mgr._repo.get_session(session.id).sandbox_id
        for handle in provider.spawned:
            handle.emit_eof()
        return turn, live_gone, refs

    turn, live_gone, refs = asyncio.run(run())
    assert live_gone is True
    assert (turn["exec_state"], turn["outcome"], turn["outcome_reason"]) == (
        "quiesced",
        "interrupted",
        "delivery_uncertain",
    )
    assert (turn["evidence"], turn["evidence_source"]) == ("verified", "verified_termination")
    assert provider.destroyed.count("fake-sbx-0") >= 1
    assert provider.verified == ["fake-sbx-0"]
    assert refs is None


def test_shutdown_with_the_switch_on_keeps_the_partial_output_and_verifies_the_teardown(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        live.handle.emit({"type": "token", "text": "part of the "})
        live.handle.emit({"type": "token", "text": "answer"})
        await _wait_until(
            lambda: (
                "".join(f.get("text", "") for f in live.turn_buffer if f.get("type") == "token") == "part of the answer"
            )
        )
        await mgr.shutdown()
        return session, ws

    session, ws = asyncio.run(run())
    first, second = fake.turn(session.id, "t1"), fake.turn(session.id, "t2")
    assert (first["outcome"], first["outcome_reason"]) == ("interrupted", "server_restart")
    assert (second["outcome"], second["outcome_reason"]) == ("interrupted", "server_restart")
    assert [m["content"] for m in fake.messages] == ["part of the answer", ""]
    assert all(t["exec_state"] == "quiesced" and t["evidence"] == "verified" for t in (first, second))
    assert provider.destroyed[0] == "fake-sbx-0"
    assert provider.verified == ["fake-sbx-0"]
    assert provider.paused == {}
    assert mgr._repo.get_session(session.id).sandbox_id is None
    assert session.id not in mgr._live
    assert fake.owners[session.id]["lease_live"] is False
    assert fake.owners[session.id]["quiesce_generation"] is None
    assert any(f.get("kind") == "server_restarting" for f in ws.sent)
    assert not any(f.get("type") == "user_msg" for f in ws.sent)
    for handle in provider.spawned:
        handle.emit_eof()


def test_shutdown_with_the_switch_off_pauses_as_before(tmp_path, monkeypatch):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = FakeTurnsRepo(mgr._repo)
    monkeypatch.setattr(durable_turns, "enabled", lambda: False)
    monkeypatch.setattr(durable_turns, "chat_turns_repo", lambda: fake)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await mgr.shutdown()
        return session

    session = asyncio.run(run())
    assert provider.paused
    assert provider.destroyed == []
    assert mgr._repo.get_session(session.id).sandbox_id == "fake-sbx-0"
    assert fake.calls == []
    for handle in provider.spawned:
        handle.emit_eof()


def test_shutdown_with_the_switch_on_still_pauses_a_session_with_no_unfinished_turn(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "a"})
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        await mgr.shutdown()
        return session

    session = asyncio.run(run())
    assert provider.paused
    assert provider.destroyed == []
    assert mgr._repo.get_session(session.id).sandbox_id == "fake-sbx-0"
    assert "recover" not in fake.calls
    assert fake.owners[session.id]["lease_live"] is False
    for handle in provider.spawned:
        handle.emit_eof()


def test_a_session_already_paused_mid_turn_is_stopped_by_its_sandbox_id_at_shutdown(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await mgr._pause_live(live)
        assert live.state == SessionState.PAUSED
        await mgr.shutdown()
        return session

    session = asyncio.run(run())
    turn = fake.turn(session.id, "t1")
    assert (turn["exec_state"], turn["outcome"], turn["evidence"]) == ("quiesced", "interrupted", "verified")
    assert provider.destroyed[0] == "fake-sbx-0"
    assert mgr._repo.get_session(session.id).sandbox_id is None
    for handle in provider.spawned:
        handle.emit_eof()


def test_an_unverified_stop_at_shutdown_keeps_the_sandbox_reference_and_the_quiesce_flag(tmp_path, durable):
    provider = VerifyingProvider()
    provider.verify_results = [None]
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await mgr.shutdown()
        return session

    session = asyncio.run(run())
    turn = fake.turn(session.id, "t1")
    assert turn["exec_state"] == "delivered"
    assert turn["outcome"] is None
    assert fake.messages == []
    assert mgr._repo.get_session(session.id).sandbox_id == "fake-sbx-0"
    owner = fake.owners[session.id]
    assert (owner["quiesce_generation"], owner["quiesce_sandbox_id"], owner["lease_live"]) == (1, "fake-sbx-0", False)
    for handle in provider.spawned:
        handle.emit_eof()


def test_a_shutdown_budget_that_expires_after_the_flag_leaves_it_for_the_successor(tmp_path, durable, monkeypatch):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def slow_teardown(sandbox_id):
        await asyncio.Event().wait()

    monkeypatch.setattr(mgr, "_terminate_within_deadline", slow_teardown)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await mgr.shutdown(budget_s=1.5)
        return session

    session = asyncio.run(run())
    owner = fake.owners[session.id]
    assert owner["quiesce_generation"] == 1
    assert owner["quiesce_sandbox_id"] == "fake-sbx-0"
    assert owner["lease_live"] is False
    assert fake.turn(session.id, "t1")["exec_state"] == "delivered"
    assert mgr._repo.get_session(session.id).sandbox_id == "fake-sbx-0"
    for handle in provider.spawned:
        handle.emit_eof()


def test_a_successor_stops_the_abandoned_sandbox_before_it_accepts_input(tmp_path, durable, server):
    provider = VerifyingProvider()
    repo = ChatRepository(migrated_system_db())
    first = _manager(tmp_path / "a", provider, repo)
    second = _manager(tmp_path / "b", provider, repo)
    fake = durable(repo)

    async def run():
        session, _ws, live = await _open(first)
        await first.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await first.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        live.handle.emit({"type": "assistant_message", "content": "answer one"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["outcome"] == "completed")
        _crash(live)
        server["id"] = "gw-b"
        with pytest.raises(ChatOwnedElsewhere):
            await second.attach(session.id, FakeWS())
        fake.owners[session.id]["lease_live"] = False
        ws = FakeWS()
        await second.attach(session.id, ws)
        successor = second._live[session.id]
        await second.send_user_message(session.id, "q3", sender_email="u@x", turn_id="t3")
        sent_to_new = [m["turn_id"] for m in _user_msgs(successor.handle)]
        old_after = [m["turn_id"] for m in _user_msgs(live.handle)]
        generation = successor.owner_generation
        new_sandbox = successor.handle.sandbox_id
        await _stop(second, provider)
        return session, sent_to_new, old_after, generation, new_sandbox

    session, sent_to_new, old_after, generation, new_sandbox = asyncio.run(run())
    first_turn, second_turn = fake.turn(session.id, "t1"), fake.turn(session.id, "t2")
    assert provider.destroyed[0] == "fake-sbx-0"
    assert (first_turn["exec_state"], first_turn["outcome"], first_turn["evidence"]) == (
        "quiesced",
        "completed",
        "verified",
    )
    assert (second_turn["exec_state"], second_turn["outcome"], second_turn["outcome_reason"]) == (
        "quiesced",
        "interrupted",
        "owner_lost",
    )
    assert [m["content"] for m in fake.messages if m["turn_id"] in ("t1", "t2")] == ["answer one", ""]
    assert generation == 2
    assert new_sandbox != "fake-sbx-0"
    assert sent_to_new == ["t3"]
    assert old_after == ["t1", "t2"]
    assert fake.turn(session.id, "t3")["sandbox_id"] == new_sandbox


def test_an_unverified_stop_refuses_input_with_503_and_the_next_attach_starts_again(tmp_path, durable, server):
    provider = VerifyingProvider()
    repo = ChatRepository(migrated_system_db())
    first = _manager(tmp_path / "a", provider, repo)
    second = _manager(tmp_path / "b", provider, repo)
    fake = durable(repo)

    async def run():
        session, _ws, live = await _open(first)
        await first.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        _crash(live)
        server["id"] = "gw-b"
        fake.owners[session.id]["lease_live"] = False
        provider.verify_results = [None]
        with pytest.raises(ChatTurnQuiescing):
            await second.attach(session.id, FakeWS())
        owner = dict(fake.owners[session.id])
        refs = repo.get_session(session.id).sandbox_id
        turn = dict(fake.turn(session.id, "t1"))
        hosted = session.id in second._live
        await second.attach(session.id, FakeWS())
        recovered = dict(fake.turn(session.id, "t1"))
        await _stop(second, provider)
        return owner, refs, turn, hosted, recovered

    owner, refs, turn, hosted, recovered = asyncio.run(run())
    assert refs == "fake-sbx-0"
    assert (owner["quiesce_generation"], owner["quiesce_sandbox_id"], owner["lease_live"]) == (2, "fake-sbx-0", False)
    assert turn["exec_state"] == "delivered"
    assert hosted is False
    assert (recovered["exec_state"], recovered["outcome"]) == ("quiesced", "interrupted")
    assert provider.destroyed.count("fake-sbx-0") == 2


def test_an_engine_provider_recovers_without_verification_only_when_it_isolates_turns(tmp_path, durable, server):
    async def attempt(provider):
        repo = ChatRepository(migrated_system_db())
        first = _manager(tmp_path / f"a-{type(provider).__name__}", provider, repo)
        second = _manager(tmp_path / f"b-{type(provider).__name__}", provider, repo)
        fake = durable(repo)
        session, _ws, live = await _open(first)
        await first.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "answer"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["outcome"] == "completed")
        _crash(live)
        server["id"] = "gw-b"
        fake.owners[session.id]["lease_live"] = False
        try:
            await second.attach(session.id, FakeWS())
            raised = None
        except ChatTurnQuiescing as exc:
            raised = exc
        turn = dict(fake.turn(session.id, "t1"))
        refs = repo.get_session(session.id).sandbox_id
        await _stop(second, provider)
        server["id"] = "gw-a"
        return raised, turn, refs

    raised, turn, refs = asyncio.run(attempt(EngineLikeProvider()))
    assert raised is None
    assert (turn["exec_state"], turn["outcome"], turn["evidence"], turn["evidence_source"]) == (
        "quiesced",
        "completed",
        "unverified",
        "unverified_recovery",
    )
    assert refs != "fake-sbx-0"

    raised, turn, refs = asyncio.run(attempt(NonIsolatingEngineProvider()))
    assert isinstance(raised, ChatTurnQuiescing)
    assert turn["exec_state"] == "delivered"
    assert refs == "fake-sbx-0"


def test_a_turn_belonging_to_an_agent_job_is_not_tracked(tmp_path, durable, monkeypatch):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    monkeypatch.setattr(mgr._agent_job_turns, "get", lambda chat_id, turn_id: object() if turn_id == "job" else None)

    async def run():
        session, _ws, live = await _open(mgr)
        job = await mgr._durable.reserve(live, "job", "u@x")
        plain = await mgr._durable.reserve(live, "plain", "u@x")
        await _stop(mgr, provider)
        return session, job, plain

    session, job, plain = asyncio.run(run())
    assert (job, plain) == (False, True)
    assert [t["turn_id"] for t in fake.rows_for(session.id)] == ["plain"]


class TestDeriveTurnStates:
    OWNER: ClassVar[dict[str, Any]] = {"generation": 3, "lease_live": True, "quiesce_generation": None}

    @staticmethod
    def _row(turn_id, seq, exec_state, outcome=None, generation=3):
        return {
            "turn_id": turn_id,
            "seq": seq,
            "exec_state": exec_state,
            "outcome": outcome,
            "generation": generation,
            "evidence": "unknown",
        }

    def test_the_lowest_delivered_seq_is_running_and_the_rest_are_queued(self):
        rows = [self._row("a", 1, "delivered"), self._row("b", 2, "delivered"), self._row("c", 3, "reserved")]
        assert [r["state"] for r in derive_turn_states(rows, self.OWNER)] == ["running", "queued", "queued"]

    def test_an_answered_turn_reports_its_outcome_but_keeps_executing_by_exec_state(self):
        rows = [self._row("a", 1, "delivered", "completed"), self._row("b", 2, "delivered")]
        assert [r["state"] for r in derive_turn_states(rows, self.OWNER)] == ["completed", "queued"]
        assert derive_turn_states(rows, self.OWNER)[0]["exec_state"] == "delivered"

    def test_an_expired_lease_or_a_newer_owner_makes_pending_turns_stale(self):
        rows = [self._row("a", 1, "delivered")]
        assert derive_turn_states(rows, {**self.OWNER, "lease_live": False})[0]["state"] == "stale"
        assert derive_turn_states(rows, {**self.OWNER, "generation": 4})[0]["state"] == "stale"
        assert derive_turn_states(rows, None)[0]["state"] == "stale"
        pending = [self._row("not-dispatched", 2, "pending", generation=None)]
        assert derive_turn_states(pending, None)[0]["state"] == "queued"
        assert derive_turn_states(pending, {**self.OWNER, "quiesce_generation": 3})[0]["state"] == "queued"

    def test_the_quiesce_flag_reports_quiescing(self):
        rows = [self._row("a", 1, "delivered")]
        assert derive_turn_states(rows, {**self.OWNER, "quiesce_generation": 3})[0]["state"] == "quiescing"


def test_lease_and_retention_come_from_the_instance_config_on_every_call(monkeypatch):
    values = {"durable_turn_lease_seconds": 45, "durable_turn_retention_days": 9}
    monkeypatch.setattr("app.instance_config.get_value", lambda section, key, default=None: values.get(key, default))
    assert durable_turns.owner_lease_seconds() == 45
    assert durable_turns.retention_days() == 9
    values["durable_turn_lease_seconds"] = 60
    assert durable_turns.owner_lease_seconds() == 60
    values["durable_turn_lease_seconds"] = -1
    values["durable_turn_retention_days"] = True
    assert durable_turns.owner_lease_seconds() == 120
    assert durable_turns.retention_days() == 30


def test_the_purge_runs_at_most_once_per_interval(tmp_path, durable):
    mgr = _manager(tmp_path, VerifyingProvider())
    fake = durable(mgr._repo)
    fake.purge_ended = lambda days: fake.calls.append(f"purge:{days}") or 3

    async def run():
        first = await mgr._durable.purge_if_due()
        second = await mgr._durable.purge_if_due()
        return first, second

    assert asyncio.run(run()) == (3, 0)
    assert fake.calls == ["purge:30.0"]


def test_kill_keeps_ownership_until_the_session_cleanup_has_run(tmp_path, durable, monkeypatch):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    seen = {}
    real_clear = mgr._repo.clear_sandbox_ref

    def clear_and_look(chat_id):
        seen["lease_live"] = fake.owners[chat_id]["lease_live"]
        return real_clear(chat_id)

    monkeypatch.setattr(mgr._repo, "clear_sandbox_ref", clear_and_look)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.kill(session.id, reason="test")
        return session

    session = asyncio.run(run())
    assert seen == {"lease_live": True}
    assert fake.owners[session.id]["lease_live"] is False
    for handle in provider.spawned:
        handle.emit_eof()


def test_a_failed_finalization_fails_closed_and_writes_no_fallback_row(tmp_path, durable, monkeypatch):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    def broken(*args, **kwargs):
        raise RuntimeError("database went away")

    monkeypatch.setattr(fake, "finalize_outcome", broken)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "an answer"})
        await _wait_until(lambda: not live.turn_buffer and live.turn_in_flight is False)
        rows = [m.role for m in mgr._repo.list_messages(session.id)]
        await _stop(mgr, provider)
        return rows

    assert asyncio.run(run()) == ["user"]
    assert fake.messages == []


def test_shutdown_sets_the_quiesce_flag_before_stopping_anything_and_finalizes_only_in_recovery(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    observed = {}

    async def teardown(sandbox_id):
        chat_id = next(iter(fake.owners))
        observed["flag"] = fake.owners[chat_id]["quiesce_sandbox_id"]
        observed["outcome"] = fake.turn(chat_id, "t1")["outcome"]
        observed["messages"] = list(fake.messages)
        return True

    mgr._terminate_within_deadline = teardown

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "token", "text": "partial words"})
        await _wait_until(lambda: bool(live.turn_buffer))
        await mgr.shutdown()
        return session

    session = asyncio.run(run())
    assert observed == {"flag": "fake-sbx-0", "outcome": None, "messages": []}
    assert [m["content"] for m in fake.messages] == ["partial words"]
    assert fake.turn(session.id, "t1")["outcome"] == "interrupted"
    for handle in provider.spawned:
        handle.emit_eof()


def test_an_engine_session_is_not_recovered_while_its_handle_could_not_be_disposed(tmp_path, durable):
    provider = EngineLikeProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")

        async def stuck(*args, **kwargs):
            raise RuntimeError("cannot stop the turn")

        live.handle.kill = stuck
        await mgr.shutdown()
        return session

    session = asyncio.run(run())
    assert fake.turn(session.id, "t1")["exec_state"] == "delivered"
    assert mgr._repo.get_session(session.id).sandbox_id == "fake-sbx-0"
    assert fake.owners[session.id]["quiesce_generation"] == 1
    for handle in provider.spawned:
        handle.emit_eof()


@pytest.mark.parametrize("fixed", [False, True])
def test_an_engine_session_whose_handle_was_disposed_recovers_as_unverified(tmp_path, durable, fixed):
    provider = EngineLikeProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        if fixed:
            current = mgr._repo.get_session(session.id)
            mgr._repo._conn.execute("UPDATE chat_sessions SET relay_protocol_version = 4 WHERE id = ?", [current.id])
        await mgr.shutdown()
        return session

    session = asyncio.run(run())
    turn = fake.turn(session.id, "t1")
    assert (turn["exec_state"], turn["evidence"]) == (("delivered", "unknown") if fixed else ("quiesced", "unverified"))
    if fixed:
        assert mgr._repo.get_session(session.id).relay_protocol_version == 4
        assert fake.owners[session.id]["quiesce_generation"] == 1
    for handle in provider.spawned:
        handle.emit_eof()


def test_a_renewal_error_keeps_the_session_until_the_lease_could_have_lapsed_and_then_fences_it(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    def broken(*args, **kwargs):
        raise RuntimeError("database went away")

    async def run():
        session, _ws, live = await _open(mgr)
        fake.renew_owner = broken
        await mgr._durable.renew(session.id, live)
        kept = (live.fenced, session.id in mgr._live)
        live.owner_renewed_at -= 10_000
        await mgr._durable.renew(session.id, live)
        fenced = (live.fenced, session.id in mgr._live)
        return kept, fenced

    kept, fenced = asyncio.run(run())
    assert kept == (False, True)
    assert fenced == (True, False)
    for handle in provider.spawned:
        handle.emit_eof()


def test_a_crash_respawn_interrupts_the_unfinished_turn_instead_of_redelivering_it(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        first = live.handle
        first.emit_eof()
        first.killed = True
        await _wait_until(lambda: len(provider.spawned) == 2 and fake.turn(session.id, "t1")["outcome"] is not None)
        await _wait_until(lambda: any(f.get("type") == "ready" for f in ws.sent))
        second = provider.spawned[1]
        result = (dict(fake.turn(session.id, "t1")), _user_msgs(second), _user_msgs(first))
        await _stop(mgr, provider)
        return result

    turn, to_new, to_old = asyncio.run(run())
    assert (turn["seq"], turn["sandbox_id"], turn["generation"]) == (1, "fake-sbx-0", 1)
    assert (turn["exec_state"], turn["outcome"], turn["outcome_reason"]) == ("quiesced", "interrupted", "runner_lost")
    assert to_new == []
    assert [m["turn_id"] for m in to_old] == ["t1"]
    assert provider.destroyed[0] == "fake-sbx-0"


def test_cleanup_after_a_successor_took_over_leaves_the_successors_reference_alone(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, _live = await _open(mgr)
        fake.owners[session.id]["lease_live"] = False
        assert fake.acquire_owner(session.id, "gw-b", 60) == 2
        await mgr.kill(session.id, reason="test")
        return session

    session = asyncio.run(run())
    assert mgr._repo.get_session(session.id).sandbox_id == "fake-sbx-0"
    assert "clear_session_refs" in fake.calls
    assert fake.owners[session.id]["owner_gateway"] == "gw-b"
    for handle in provider.spawned:
        handle.emit_eof()


def test_a_blocked_renewal_fences_the_session_once_the_lease_has_lapsed(tmp_path, durable, monkeypatch):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    monkeypatch.setattr(durable_turns, "OPERATION_TIMEOUT_SECONDS", 0.05)
    release = threading.Event()
    returned: list[bool] = []

    def blocked(*args, **kwargs):
        release.wait(5)
        returned.append(True)
        return True

    async def run():
        session, _ws, live = await _open(mgr)
        fake.renew_owner = blocked
        live.owner_renewed_at -= 10_000
        await mgr._durable.renew(session.id, live)
        result = (live.fenced, session.id in mgr._live, returned == [])
        release.set()
        return result

    fenced, hosted, renewal_still_blocked = asyncio.run(run())
    assert (fenced, hosted, renewal_still_blocked) == (True, False, True)
    for handle in provider.spawned:
        handle.emit_eof()


def test_a_blocked_finalization_does_not_block_the_event_loop_and_writes_nothing(tmp_path, durable, monkeypatch):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    monkeypatch.setattr(durable_turns, "OPERATION_TIMEOUT_SECONDS", 0.05)
    release = threading.Event()
    returned: list[bool] = []

    def blocked(*args, **kwargs):
        release.wait(5)
        returned.append(True)
        raise RuntimeError("never committed")

    monkeypatch.setattr(fake, "finalize_outcome", blocked)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "an answer"})
        assert await _wait_until(lambda: not live.turn_in_flight)
        finalizer_still_blocked = returned == []
        rows = [m.role for m in mgr._repo.list_messages(session.id)]
        release.set()
        await _stop(mgr, provider)
        return finalizer_still_blocked, rows

    finalizer_still_blocked, rows = asyncio.run(run())
    assert finalizer_still_blocked
    assert rows == ["user"]


def test_a_crash_whose_old_sandbox_cannot_be_verified_stops_before_spawning_or_redelivering(tmp_path, durable):
    provider = VerifyingProvider()
    provider.verify_results = [None]
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        first = live.handle
        first.emit_eof()
        first.killed = True
        await _wait_until(lambda: live.state == SessionState.DEAD)
        result = (
            len(provider.spawned),
            dict(fake.turn(session.id, "t1")),
            mgr._repo.get_session(session.id).sandbox_id,
        )
        for handle in provider.spawned:
            handle.emit_eof()
        return result

    spawned, turn, refs = asyncio.run(run())
    assert spawned == 1
    assert (turn["exec_state"], turn["outcome"], turn["seq"], turn["sandbox_id"]) == (
        "delivered",
        None,
        1,
        "fake-sbx-0",
    )
    assert refs == "fake-sbx-0"


def test_a_finalizer_delayed_past_the_deadline_still_wins_over_a_done_that_arrives_meanwhile(
    tmp_path, durable, monkeypatch
):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    monkeypatch.setattr(durable_turns, "OPERATION_TIMEOUT_SECONDS", 0.05)
    real = fake.finalize_outcome
    release = threading.Event()

    def slow(*args, **kwargs):
        release.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(fake, "finalize_outcome", slow)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "a late answer"})
        live.handle.emit({"type": "done"})
        assert await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        outcome_before_the_finalizer = fake.turn(session.id, "t1")["outcome"]
        release.set()
        assert await _wait_until(lambda: not mgr._durable._finalizing)
        assert await _wait_until(lambda: fake.turn(session.id, "t1")["outcome"] is not None)
        assert outcome_before_the_finalizer is None
        turn = dict(fake.turn(session.id, "t1"))
        await _stop(mgr, provider)
        return turn

    turn = asyncio.run(run())
    assert (turn["outcome"], turn["exec_state"]) == ("completed", "ended")
    assert [m["content"] for m in fake.messages] == ["a late answer"]


def test_a_finalizer_that_fails_after_done_leaves_the_turn_failed_not_pending(tmp_path, durable, monkeypatch):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    monkeypatch.setattr(durable_turns, "OPERATION_TIMEOUT_SECONDS", 0.05)
    release = threading.Event()

    def slow_failure(*args, **kwargs):
        release.wait(5)
        raise RuntimeError("database went away")

    monkeypatch.setattr(fake, "finalize_outcome", slow_failure)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "an answer"})
        live.handle.emit({"type": "done"})
        assert await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        release.set()
        assert await _wait_until(lambda: fake.turn(session.id, "t1")["outcome"] is not None)
        turn = dict(fake.turn(session.id, "t1"))
        await _stop(mgr, provider)
        return turn

    turn = asyncio.run(run())
    assert (turn["outcome"], turn["exec_state"]) == ("failed", "ended")
    assert fake.messages == []


def test_a_dropped_interrupted_write_is_reported_as_not_persisted(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        working = fake.finalize_outcome

        def down(*args, **kwargs):
            raise RuntimeError("down")

        fake.finalize_outcome = down
        dropped = await mgr._persist_interrupted_message(live, reason="stop", content="half")
        fake.finalize_outcome = working
        durable_turns_ok = await mgr._persist_interrupted_message(live, reason="stop", content="half")
        await _stop(mgr, provider)
        return dropped, durable_turns_ok

    assert asyncio.run(run()) == (False, True)


def test_a_takeover_closes_a_turn_that_ended_without_an_outcome(tmp_path, durable, server):
    provider = VerifyingProvider()
    repo = ChatRepository(migrated_system_db())
    first = _manager(tmp_path / "a", provider, repo)
    second = _manager(tmp_path / "b", provider, repo)
    fake = durable(repo)

    async def run():
        session, _ws, live = await _open(first)
        await first.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.record_done(
            session.id, "t1", "gw-a", 1, evidence="verified", evidence_source="executor_end", failure_reason=None
        )
        _crash(live)
        server["id"] = "gw-b"
        fake.owners[session.id]["lease_live"] = False
        await second.attach(session.id, FakeWS())
        turn = dict(fake.turn(session.id, "t1"))
        await _stop(second, provider)
        return turn

    turn = asyncio.run(run())
    assert (turn["outcome"], turn["exec_state"], turn["outcome_reason"]) == ("failed", "ended", "owner_lost")
    assert [m["content"] for m in fake.messages] == [""]


def test_releasing_a_chat_cancels_and_forgets_its_pending_finalizations(tmp_path, durable, monkeypatch):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    monkeypatch.setattr(durable_turns, "OPERATION_TIMEOUT_SECONDS", 0.05)
    release = threading.Event()

    def blocked(*args, **kwargs):
        release.wait(5)
        raise RuntimeError("never committed")

    monkeypatch.setattr(fake, "finalize_outcome", blocked)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "an answer"})
        await _wait_until(lambda: bool(mgr._durable._finalizing))
        tracked = len(mgr._durable._finalizing)
        await mgr._durable.release_chat(session.id)
        left = dict(mgr._durable._finalizing)
        release.set()
        await _stop(mgr, provider)
        return tracked, left

    tracked, left = asyncio.run(run())
    assert tracked == 1
    assert left == {}


def test_a_reconnect_to_a_session_whose_ownership_was_lost_is_refused_and_the_local_session_dropped(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, _live = await _open(mgr)
        fake.owners[session.id]["lease_live"] = False
        assert fake.acquire_owner(session.id, "gw-b", 60) == 2
        with pytest.raises(ChatOwnedElsewhere):
            await mgr.attach(session.id, FakeWS())
        return session.id in mgr._live

    assert asyncio.run(run()) is False
    for handle in provider.spawned:
        handle.emit_eof()


def test_a_paused_session_whose_ownership_was_lost_is_not_resumed_and_nothing_is_persisted(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr._pause_live(live)
        fake.owners[session.id]["lease_live"] = False
        assert fake.acquire_owner(session.id, "gw-b", 60) == 2
        with pytest.raises(ChatOwnedElsewhere):
            await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        return session.id, [m.role for m in mgr._repo.list_messages(session.id)], provider.paused.copy()

    _chat_id, persisted, paused = asyncio.run(run())
    assert persisted == []
    assert "fake-sbx-0" in paused
    for handle in provider.spawned:
        handle.emit_eof()


def test_a_turn_that_was_never_submitted_is_not_executed_by_a_later_redelivery(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        real = live.handle
        live.handle = BrokenStdinHandle()
        live.handle.sandbox_id = real.sandbox_id
        with pytest.raises(UserMessagePersistedButUndelivered):
            await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle = real
        stored = mgr._repo.list_recent_messages

        def with_turn_ids(chat_id, limit=500):
            return [replace(m, turn_id="t1") if m.role == "user" else m for m in stored(chat_id, limit=limit)]

        mgr._repo.list_recent_messages = with_turn_ids
        with pytest.raises(TurnAlreadySettled):
            await mgr._durable.reserve(live, "t1", "u@x")
        await mgr._redeliver_pending_question(live)
        written = _user_msgs(real)
        await _stop(mgr, provider)
        return written

    assert asyncio.run(run()) == []


def test_recovery_announces_the_outcome_it_actually_wrote(tmp_path, durable):
    from src.repositories.chat_turns_pg import RecoveredTurn

    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    durable(mgr._repo)

    async def run():
        session, ws, _live = await _open(mgr)
        mgr._durable._announce_recovered(
            session.id,
            [RecoveredTurn("t1", True, "m1", "failed"), RecoveredTurn("t2", False, None, None)],
        )
        await _wait_until(lambda: len([f for f in ws.sent if f.get("type") == "turn_state"]) == 2)
        frames = [f for f in ws.sent if f.get("type") == "turn_state"]
        await _stop(mgr, provider)
        return frames

    frames = asyncio.run(run())
    assert [(f["turn_id"], f.get("outcome")) for f in frames] == [("t1", "failed"), ("t2", None)]


def test_a_finalizer_that_commits_after_the_deadline_announces_its_outcome_as_late(
    tmp_path, durable, monkeypatch, caplog
):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    monkeypatch.setattr(durable_turns, "OPERATION_TIMEOUT_SECONDS", 0.05)
    real = fake.finalize_outcome
    release = threading.Event()

    def slow(*args, **kwargs):
        release.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(fake, "finalize_outcome", slow)

    def _deadline_passed() -> bool:
        return any("recording the outcome of turn t1" in r.getMessage() for r in caplog.records)

    async def run():
        session, ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "a late answer"})
        assert await _wait_until(_deadline_passed)
        release.set()
        assert await _wait_until(lambda: any(f.get("late") for f in ws.sent))
        late = [f for f in ws.sent if f.get("type") == "turn_state" and f.get("late")]
        await _stop(mgr, provider)
        return late

    late = asyncio.run(run())
    assert [(f["turn_id"], f["outcome"]) for f in late] == [("t1", "completed")]


def test_the_switch_on_with_the_duckdb_backend_never_resolves_the_durable_repository(tmp_path, monkeypatch):
    from app import switches

    monkeypatch.setattr(switches, "switch_value", lambda name: name == "chat_durable_turns")
    monkeypatch.setattr(durable_turns, "use_pg", lambda: False)

    def forbidden():
        raise AssertionError("the durable repository must not be resolved on the DuckDB backend")

    monkeypatch.setattr(durable_turns, "chat_turns_repo", forbidden)
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "a"})
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: not live.turns_undone)
        status = durable_turns.turn_records(session.id, [])
        await mgr.shutdown()
        return live.owner_generation, status

    generation, status = asyncio.run(run())
    assert durable_turns.enabled() is False
    assert (generation, status) == (None, None)
    for handle in provider.spawned:
        handle.emit_eof()
