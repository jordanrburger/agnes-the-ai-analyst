from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.chat import durable_turns
from app.chat.persistence import ChatRepository
from app.chat.types import SessionState, Surface
from app.coordination.factory import reset_coordination_for_tests
from tests._fake_chat_turns import FakeTurnsRepo
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeWS, _wait_until
from tests.test_chat_durable_turns import (
    EngineLikeProvider,
    VerifyingProvider,
    _crash,
    _manager,
    _open,
    _stop,
)


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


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


class UnprovenDoneProvider(VerifyingProvider):
    done_completion_default = None


def test_a_stop_stays_requested_until_the_runner_ends_the_turn_with_proof(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        decision = fake.request_stop(session.id, "t1", "u")
        before = fake.stop_state(session.id, "t1")
        live.handle.emit({"type": "cancelled"})
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        turn = dict(fake.turn(session.id, "t1"))
        await _stop(mgr, provider)
        return decision, before, turn

    decision, before, turn = asyncio.run(run())
    assert decision.state == "requested" and before == "requested"
    assert (turn["outcome"], turn["outcome_reason"]) == ("stopped", "stopped_by_user")
    assert (turn["evidence"], turn["stop_confirmed_at"], turn["stop_confirm_source"]) == (
        "verified",
        True,
        "executor_end",
    )


def test_a_done_without_proof_leaves_the_stop_requested(tmp_path, durable):
    provider = UnprovenDoneProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        snapshot = dict(fake.turn(session.id, "t1")), fake.stop_state(session.id, "t1")
        await _stop(mgr, provider)
        return snapshot

    turn, state = asyncio.run(run())
    assert (turn["evidence"], turn["stop_confirmed_at"], state) == ("unverified", None, "requested")


def test_an_answer_that_finished_first_keeps_its_outcome_and_the_stop_is_confirmed_by_done(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        live.handle.emit({"type": "assistant_message", "content": "the answer"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["outcome"] == "completed")
        before = fake.stop_state(session.id, "t1"), fake.turn(session.id, "t1")["exec_state"]
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        after = dict(fake.turn(session.id, "t1"))
        contents = [m["content"] for m in fake.messages]
        await _stop(mgr, provider)
        return before, after, contents

    before, after, contents = asyncio.run(run())
    assert before == ("requested", "delivered")
    assert (after["outcome"], after["stop_confirmed_at"]) == ("completed", True)
    assert contents == ["the answer"]


def test_a_stop_after_proof_is_finished_and_records_nothing(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "a"})
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        decision = fake.request_stop(session.id, "t1", "u")
        recorded = fake.turn(session.id, "t1")["stop_requested_at"]
        await _stop(mgr, provider)
        return decision, recorded

    decision, recorded = asyncio.run(run())
    assert decision.state == "finished" and recorded is None


def test_a_delayed_escalation_after_the_turn_rolled_over_destroys_nothing(tmp_path, durable):
    provider = UnprovenDoneProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        live.handle.emit({"type": "assistant_message", "content": "a"})
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        torn_down = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        snapshot = (
            torn_down,
            list(provider.destroyed),
            fake.turn(session.id, "t2")["exec_state"],
            fake.get_owner(session.id)["quiesce_generation"],
            live.state,
            session.id in mgr._live,
        )
        await _stop(mgr, provider)
        return snapshot

    torn_down, destroyed, second, quiesce, state, hosted = asyncio.run(run())
    assert torn_down is False
    assert destroyed == []
    assert (second, quiesce, hosted) == ("delivered", None, True)
    assert state != SessionState.DEAD


def test_a_delayed_escalation_after_the_sandbox_was_replaced_destroys_nothing(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        mgr._repo.set_sandbox_ref(session.id, sandbox_id="replacement-sbx", runner_pid=9)
        torn_down = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        snapshot = (
            torn_down,
            list(provider.destroyed),
            fake.turn(session.id, "t1")["exec_state"],
            fake.get_owner(session.id)["quiesce_generation"],
            fake.stop_state(session.id, "t1"),
        )
        await _stop(mgr, provider)
        return snapshot

    torn_down, destroyed, exec_state, quiesce, state = asyncio.run(run())
    assert torn_down is False and destroyed == []
    assert (exec_state, quiesce, state) == ("delivered", None, "requested")


def test_a_queued_target_is_never_escalated(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        fake.request_stop(session.id, "t2", "u")
        torn_down = await mgr.stop_turn_teardown(session.id, "", turn_id="t2")
        snapshot = (torn_down, list(provider.destroyed), fake.turn(session.id, "t1")["exec_state"])
        await _stop(mgr, provider)
        return snapshot

    assert asyncio.run(run()) == (False, [], "delivered")


def test_an_executing_target_is_stopped_with_its_sandbox_and_queued_turns_end_as_not_answered(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        live.handle.emit({"type": "token", "text": "half"})
        fake.request_stop(session.id, "t1", "u")
        torn_down = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        rows = {t["turn_id"]: dict(t) for t in fake.rows_for(session.id)}
        owner = dict(fake.get_owner(session.id))
        ref = mgr._repo.get_session(session.id).sandbox_id
        hosted = session.id in mgr._live
        messages = [(m["turn_id"], m["content"]) for m in fake.messages]
        await _stop(mgr, provider)
        return torn_down, rows, owner, ref, hosted, messages

    torn_down, rows, owner, ref, hosted, messages = asyncio.run(run())
    assert torn_down is True
    assert provider.destroyed[0] == "fake-sbx-0"
    t1, t2 = rows["t1"], rows["t2"]
    assert (t1["exec_state"], t1["outcome"], t1["outcome_reason"], t1["evidence"]) == (
        "quiesced",
        "stopped",
        "stopped_by_user",
        "verified",
    )
    assert (t1["stop_confirmed_at"], t1["stop_confirm_source"]) == (True, "verified_termination")
    assert (t2["exec_state"], t2["outcome"], t2["outcome_reason"], t2["evidence"]) == (
        "quiesced",
        "interrupted",
        "stopped_with_previous",
        "verified",
    )
    assert t2["stop_requested_at"] is None
    assert owner["quiesce_generation"] is None
    assert ref is None and hosted is False
    assert [turn for turn, _ in messages] == ["t1", "t2"]


def test_an_unverified_teardown_leaves_the_stop_requested_and_input_refused(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        provider.verify_results = [None]
        torn_down = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        snapshot = (
            torn_down,
            dict(fake.turn(session.id, "t1")),
            dict(fake.get_owner(session.id)),
            mgr._repo.get_session(session.id).sandbox_id,
            fake.stop_state(session.id, "t1"),
        )
        await _stop(mgr, provider)
        return snapshot

    torn_down, turn, owner, ref, state = asyncio.run(run())
    assert torn_down is False
    assert (turn["exec_state"], turn["outcome"], turn["stop_confirmed_at"], state) == (
        "delivered",
        None,
        None,
        "requested",
    )
    assert owner["quiesce_generation"] == 1 and owner["quiesce_sandbox_id"] == "fake-sbx-0"
    assert owner["lease_live"] is False
    assert ref == "fake-sbx-0"


def test_a_provider_that_cannot_verify_termination_never_escalates_a_stop(tmp_path, durable):
    provider = EngineLikeProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        torn_down = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        snapshot = (torn_down, list(provider.destroyed), fake.stop_state(session.id, "t1"))
        await _stop(mgr, provider)
        return snapshot

    assert asyncio.run(run()) == (False, [], "requested")


def test_an_unowned_chat_is_escalated_only_after_acquiring_ownership(tmp_path, durable, server):
    provider = VerifyingProvider()
    repo = ChatRepository(migrated_system_db())
    first = _manager(tmp_path / "a", provider, repo)
    second = _manager(tmp_path / "b", provider, repo)
    fake = durable(repo)

    async def run():
        session, _ws, live = await _open(first)
        await first.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        _crash(live)
        server["id"] = "gw-b"
        refused = await second.stop_turn_teardown(session.id, "", turn_id="t1")
        fake.owners[session.id]["lease_live"] = False
        stopped = await second.stop_turn_teardown(session.id, "", turn_id="t1")
        snapshot = (
            refused,
            stopped,
            dict(fake.turn(session.id, "t1")),
            dict(fake.get_owner(session.id)),
            repo.get_session(session.id).sandbox_id,
        )
        await _stop(second, provider)
        return snapshot

    refused, stopped, turn, owner, ref = asyncio.run(run())
    assert refused is False and stopped is True
    assert (turn["outcome"], turn["stop_confirmed_at"], turn["generation"]) == ("stopped", True, 1)
    assert owner["generation"] == 2 and owner["lease_live"] is False and owner["quiesce_generation"] is None
    assert ref is None


def test_an_answer_then_a_restart_then_a_verified_teardown_confirms_the_stop(tmp_path, durable, server):
    provider = VerifyingProvider()
    repo = ChatRepository(migrated_system_db())
    first = _manager(tmp_path / "a", provider, repo)
    second = _manager(tmp_path / "b", provider, repo)
    fake = durable(repo)

    async def run():
        session, _ws, live = await _open(first)
        await first.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        live.handle.emit({"type": "assistant_message", "content": "the answer"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["outcome"] == "completed")
        before = fake.stop_state(session.id, "t1")
        _crash(live)
        server["id"] = "gw-b"
        fake.owners[session.id]["lease_live"] = False
        await second.attach(session.id, FakeWS())
        turn = dict(fake.turn(session.id, "t1"))
        records = durable_turns.derive_turn_states(fake.rows_for(session.id), fake.get_owner(session.id))
        contents = [m["content"] for m in fake.messages if m["turn_id"] == "t1"]
        await _stop(second, provider)
        return before, turn, records, contents

    before, turn, records, contents = asyncio.run(run())
    assert before == "requested"
    assert provider.destroyed[0] == "fake-sbx-0"
    assert (turn["exec_state"], turn["outcome"], turn["evidence"], turn["evidence_source"]) == (
        "quiesced",
        "completed",
        "verified",
        "verified_termination",
    )
    assert (turn["stop_confirmed_at"], turn["stop_confirm_source"]) == (True, "verified_termination")
    assert contents == ["the answer"]
    assert [(r["state"], r["stop"]) for r in records] == [("completed", "confirmed")]


def test_the_kai_variant_keeps_the_stop_requested_after_an_unverified_recovery(tmp_path, durable, server):
    provider = EngineLikeProvider()
    repo = ChatRepository(migrated_system_db())
    first = _manager(tmp_path / "a", provider, repo)
    second = _manager(tmp_path / "b", provider, repo)
    fake = durable(repo)

    async def run():
        session, _ws, live = await _open(first)
        await first.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        live.handle.emit({"type": "assistant_message", "content": "the answer"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["outcome"] == "completed")
        _crash(live)
        server["id"] = "gw-b"
        fake.owners[session.id]["lease_live"] = False
        await second.attach(session.id, FakeWS())
        turn = dict(fake.turn(session.id, "t1"))
        records = durable_turns.derive_turn_states(fake.rows_for(session.id), fake.get_owner(session.id))
        await _stop(second, provider)
        return turn, records

    turn, records = asyncio.run(run())
    assert (turn["exec_state"], turn["outcome"], turn["evidence"]) == ("quiesced", "completed", "unverified")
    assert turn["stop_confirmed_at"] is None
    assert [(r["state"], r["stop"]) for r in records] == [("completed", "requested")]


def test_a_remote_escalation_publishes_the_ack_for_its_operation(tmp_path, durable, monkeypatch):
    from app.chat import inbound

    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    acks = []
    monkeypatch.setattr(inbound, "publish_kill_ack", lambda chat_id, op_id, *, ok, reason="": acks.append((op_id, ok)))

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        await mgr.stop_turn_teardown(session.id, "op-1", turn_id="t1")
        await _stop(mgr, provider)

    asyncio.run(run())
    assert acks == [("op-1", True)]


def test_the_sweep_signals_three_times_then_escalates_through_the_owner(monkeypatch):
    from app.chat import agent_run_cancel, routing

    signalled, escalated = [], []
    monkeypatch.setattr(
        agent_run_cancel, "signal_turn", lambda chat_id, turn_id: signalled.append((chat_id, turn_id))
    )
    monkeypatch.setattr(
        agent_run_cancel,
        "_escalate_turn_stop",
        lambda chat_id, turn_id, owner: escalated.append((chat_id, turn_id, owner)) or "escalated",
    )
    monkeypatch.setattr(routing, "owner_state", lambda chat_id: SimpleNamespace(resolved=True, owner="gw-a"))
    outcomes = [
        agent_run_cancel._retry_one_turn_stop({"chat_id": "c1", "turn_id": "t1", "attempts": attempts})
        for attempts in (0, 1, 2, 3)
    ]
    assert outcomes == ["signalled", "signalled", "signalled", "escalated"]
    assert signalled == [("c1", "t1")] * 3
    assert escalated == [("c1", "t1", "gw-a")]


def test_a_durable_stop_signal_writes_only_the_targeted_frame_and_announces_nothing(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        before_frames = len(ws.sent)
        before_rows = len(mgr._repo.list_messages(session.id))
        results = [await mgr.signal_turn_cancel(session.id, "t1") for _ in range(3)]
        changed = await mgr.signal_turn_cancel(session.id, "other")
        cancels = [
            json.loads(b)
            for b in live.handle._stdin_buf
            if b.strip().startswith(b"{") and json.loads(b).get("type") == "cancel"
        ]
        snapshot = (
            results,
            changed,
            cancels,
            [f["type"] for f in ws.sent[before_frames:]],
            len(mgr._repo.list_messages(session.id)) - before_rows,
            live.last_turn_outcome,
        )
        await _stop(mgr, provider)
        return snapshot

    results, changed, cancels, frames, rows, outcome = asyncio.run(run())
    assert results == ["delivered"] * 3 and changed == "turn_changed"
    assert cancels == [{"type": "cancel", "turn_id": "t1"}] * 3
    assert "cancelled" not in frames and "tool_result" not in frames
    assert rows == 0 and outcome is None


def test_the_stop_request_signals_through_the_signal_only_path(monkeypatch):
    from app.chat import agent_run_cancel

    sent = []
    monkeypatch.setattr(agent_run_cancel, "signal_turn", lambda chat_id, turn_id: sent.append(turn_id) or "delivered")
    monkeypatch.setattr(
        agent_run_cancel,
        "signal_run",
        lambda *args: (_ for _ in ()).throw(AssertionError("the announcing cancel must not be used")),
    )
    fake = FakeTurnsRepo(sessions=None)
    fake.turns[("c1", "t1")] = {
        "chat_id": "c1",
        "turn_id": "t1",
        "seq": 1,
        "generation": 1,
        "sandbox_id": "sbx",
        "exec_state": "delivered",
        "outcome": None,
        "evidence": "unknown",
        "evidence_source": None,
        "stop_requested_at": None,
        "stop_confirmed_at": None,
        "stop_confirm_source": None,
        "stop_signal_attempts": 0,
    }
    monkeypatch.setattr("src.repositories.chat_turns_repo", lambda: fake)
    decisions = agent_run_cancel.request_turn_cancel("c1", ["t1"], "u")
    assert decisions == [{"turn_id": "t1", "state": "requested", "signal": "delivered"}]
    assert sent == ["t1"]


def test_a_failed_teardown_is_resumed_by_a_later_sweep_without_a_reconnect(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        provider.verify_results = [None]
        first = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        protected = (live.state, live.cancel_teardown_pending, session.id in mgr._live)
        flagged = fake.get_owner(session.id)["quiesce_generation"]
        second = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        snapshot = (
            first,
            protected,
            flagged,
            second,
            dict(fake.turn(session.id, "t1")),
            dict(fake.get_owner(session.id)),
            session.id in mgr._live,
            mgr._repo.get_session(session.id).sandbox_id,
        )
        await _stop(mgr, provider)
        return snapshot

    first, protected, flagged, second, turn, owner, hosted, ref = asyncio.run(run())
    assert first is False
    assert protected == (SessionState.DEAD, True, True)
    assert flagged == 1
    assert second is True
    assert (turn["exec_state"], turn["outcome"], turn["stop_confirmed_at"]) == ("quiesced", "stopped", True)
    assert owner["quiesce_generation"] is None
    assert hosted is False and ref is None
    assert provider.destroyed.count("fake-sbx-0") >= 2


def test_recovery_cleans_up_under_the_original_session_lock_and_never_uses_the_generic_kill(
    tmp_path, durable, monkeypatch
):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    seen = []
    original = mgr._kill_locked

    async def watching(chat_id, **kwargs):
        seen.append((mgr._get_session_lock(chat_id).locked(), mgr._live.get(chat_id) is not None))
        await original(chat_id, **kwargs)

    async def generic_kill(*args, **kwargs):
        raise AssertionError("the generic kill re-acquires the lock and can hit a replacement session")

    monkeypatch.setattr(mgr, "_kill_locked", watching)
    monkeypatch.setattr(mgr, "kill", generic_kill)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        recovered = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        hosted = session.id in mgr._live
        await _stop(mgr, provider)
        return recovered, hosted

    recovered, hosted = asyncio.run(run())
    assert recovered is True and hosted is False
    assert seen == [(True, True)]


def test_a_late_verified_done_for_an_ended_turn_confirms_the_stop_through_the_manager(tmp_path, durable):
    provider = UnprovenDoneProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "the answer"})
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        decision = fake.request_stop(session.id, "t1", "u")
        before = fake.stop_state(session.id, "t1")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        queue_before = list(live.turns_undone)
        live.handle.emit({"type": "done", "turn_id": "t1", "completion": "executor_end"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["stop_confirmed_at"] is not None)
        snapshot = (
            decision.state,
            before,
            dict(fake.turn(session.id, "t1")),
            queue_before,
            list(live.turns_undone),
            dict(fake.turn(session.id, "t2")),
        )
        await _stop(mgr, provider)
        return snapshot

    state, before, turn, queue_before, queue_after, second = asyncio.run(run())
    assert (state, before) == ("requested", "requested")
    assert (turn["exec_state"], turn["outcome"], turn["evidence"], turn["stop_confirm_source"]) == (
        "ended",
        "completed",
        "verified",
        "executor_end",
    )
    assert queue_after == queue_before == ["t2"]
    assert second["exec_state"] == "delivered"


def test_a_pending_quiesce_survives_an_ownership_change_and_a_later_sweep_finishes_it(tmp_path, durable, server):
    provider = VerifyingProvider()
    repo = ChatRepository(migrated_system_db())
    first = _manager(tmp_path / "a", provider, repo)
    second = _manager(tmp_path / "b", provider, repo)
    fake = durable(repo)

    async def run():
        session, _ws, live = await _open(first)
        await first.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        provider.verify_results = [None]
        failed = await first.stop_turn_teardown(session.id, "", turn_id="t1")
        _crash(live)
        server["id"] = "gw-b"
        fake.owners[session.id]["lease_live"] = False
        finished = await second.stop_turn_teardown(session.id, "", turn_id="t1")
        snapshot = (failed, finished, dict(fake.turn(session.id, "t1")), dict(fake.get_owner(session.id)))
        await _stop(second, provider)
        return snapshot

    failed, finished, turn, owner = asyncio.run(run())
    assert failed is False and finished is True
    assert (turn["outcome"], turn["stop_confirmed_at"], turn["evidence_source"]) == (
        "stopped",
        True,
        "verified_termination",
    )
    assert owner["generation"] == 2 and owner["quiesce_generation"] is None


def test_a_stop_that_ran_out_of_retries_is_reported_unconfirmed_and_late_proof_still_confirms_it(tmp_path, durable):
    from src.repositories.chat_turns_pg import MAX_STOP_ATTEMPTS

    provider = UnprovenDoneProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        fake.request_stop(session.id, "t1", "u")
        claimed = 0
        while fake.claim_unconfirmed_stops(10):
            claimed += 1
            fake.record_stop_attempt(session.id, "t1")
        after = (
            claimed,
            fake.stop_state(session.id, "t1"),
            fake.request_stop(session.id, "t1", "u").state,
            [r["stop"] for r in durable_turns.derive_turn_states(fake.rows_for(session.id), fake.get_owner(session.id))],
        )
        live.handle.emit({"type": "done", "turn_id": "t1", "completion": "executor_end"})
        await _wait_until(lambda: fake.stop_state(session.id, "t1") == "confirmed")
        await _stop(mgr, provider)
        return after

    claimed, state, repeated, derived = asyncio.run(run())
    assert claimed == MAX_STOP_ATTEMPTS
    assert (state, repeated, derived) == ("unconfirmed", "unconfirmed", ["unconfirmed"])


@pytest.mark.parametrize("failures", [2, 99])
def test_an_identified_late_done_is_never_treated_as_the_executing_turns_completion(
    tmp_path, durable, monkeypatch, failures
):
    monkeypatch.setattr(durable_turns, "LATE_EVIDENCE_RETRY_SECONDS", 0.0)
    provider = UnprovenDoneProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    original = fake.record_late_evidence
    attempts = {"late": 0}

    def flaky(chat_id, turn_id, **kwargs):
        attempts["late"] += 1
        if attempts["late"] <= failures:
            raise TimeoutError("database timed out")
        return original(chat_id, turn_id, **kwargs)

    monkeypatch.setattr(fake, "record_late_evidence", flaky)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "the answer"})
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        fake.request_stop(session.id, "t1", "u")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        live.handle.emit({"type": "done", "turn_id": "t1", "completion": "executor_end"})
        await _wait_until(lambda: attempts["late"] >= min(failures + 1, durable_turns.LATE_EVIDENCE_ATTEMPTS))
        await asyncio.sleep(0.05)
        snapshot = (
            list(live.turns_undone),
            dict(fake.turn(session.id, "t2")),
            dict(fake.turn(session.id, "t1")),
            session.id in mgr._live,
        )
        await _stop(mgr, provider)
        return snapshot

    queue, second, first, hosted = asyncio.run(run())
    assert queue == ["t2"] and hosted
    assert (second["exec_state"], second["evidence"], second["outcome"]) == ("delivered", "unknown", None)
    if failures == 2:
        assert first["stop_confirmed_at"] is True and first["evidence"] == "verified"
    else:
        assert first["stop_confirmed_at"] is None and first["evidence"] == "unverified"
        assert attempts["late"] == durable_turns.LATE_EVIDENCE_ATTEMPTS


def test_a_sweep_that_could_not_act_does_not_spend_the_retry_budget(monkeypatch):
    from types import SimpleNamespace

    from app.chat import agent_run_cancel, routing

    fake = FakeTurnsRepo(sessions=None)
    fake.turns[("c1", "t1")] = {
        "chat_id": "c1",
        "turn_id": "t1",
        "seq": 1,
        "generation": 1,
        "sandbox_id": "sbx",
        "exec_state": "delivered",
        "outcome": None,
        "evidence": "unknown",
        "evidence_source": None,
        "stop_requested_at": True,
        "stop_confirmed_at": None,
        "stop_confirm_source": None,
        "stop_signal_attempts": 0,
    }
    monkeypatch.setattr("src.repositories.chat_turns_repo", lambda: fake)
    monkeypatch.setattr(agent_run_cancel, "_use_pg", lambda: True)
    monkeypatch.setattr(agent_run_cancel, "signal_turn", lambda chat_id, turn_id: "delivered")
    owner = {"state": SimpleNamespace(resolved=False, owner=None)}
    monkeypatch.setattr(routing, "owner_state", lambda chat_id: owner["state"])
    for _ in range(10):
        agent_run_cancel._retry_turn_stops(10)
    assert fake.turn("c1", "t1")["stop_signal_attempts"] == 0
    owner["state"] = SimpleNamespace(resolved=True, owner="gw-a")
    agent_run_cancel._retry_turn_stops(10)
    assert fake.turn("c1", "t1")["stop_signal_attempts"] == 1


def test_the_outputs_are_harvested_before_the_sandbox_is_destroyed(tmp_path, durable, monkeypatch):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    order = []
    original = mgr.harvest_session_now
    original_close = mgr._close_harvests

    async def harvesting(chat_id, **kwargs):
        order.append(("harvest", len(provider.destroyed)))
        return await original(chat_id, **kwargs)

    def closing(chat_id):
        order.append(("quiesce", len(provider.destroyed)))
        return original_close(chat_id)

    monkeypatch.setattr(mgr, "harvest_session_now", harvesting)
    monkeypatch.setattr(mgr, "_close_harvests", closing)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        recovered = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        await _stop(mgr, provider)
        return recovered

    assert asyncio.run(run()) is True
    assert order == [("quiesce", 0), ("harvest", 0)]
    assert provider.destroyed


def test_a_refused_escalation_on_a_dead_session_leaves_it_to_the_reaper(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        fake.request_stop(session.id, "t2", "u")
        live.state = SessionState.DEAD
        refused = await mgr.stop_turn_teardown(session.id, "", turn_id="t2")
        snapshot = (refused, live.cancel_teardown_pending, list(provider.destroyed))
        live.state = SessionState.ACTIVE
        await _stop(mgr, provider)
        return snapshot

    assert asyncio.run(run()) == (False, False, [])


def test_a_recovery_whose_acknowledgement_was_lost_is_reconciled_and_cleaned_up(tmp_path, durable, monkeypatch):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    original = fake.recover

    def committing_then_failing(*args, **kwargs):
        original(*args, **kwargs)
        raise TimeoutError("acknowledgement lost")

    monkeypatch.setattr(fake, "recover", committing_then_failing)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        recovered = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        snapshot = (
            recovered,
            dict(fake.turn(session.id, "t1")),
            session.id in mgr._live,
            live.cancel_teardown_pending,
        )
        await _stop(mgr, provider)
        return snapshot

    recovered, turn, hosted, pending = asyncio.run(run())
    assert recovered is True
    assert (turn["outcome"], turn["stop_confirmed_at"]) == ("stopped", True)
    assert hosted is False and pending is False


def test_the_confirmation_frame_carries_the_outcome_that_was_already_persisted(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        live.handle.emit({"type": "assistant_message", "content": "the answer"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["outcome"] == "completed")
        live.handle.emit({"type": "done"})
        await _wait_until(
            lambda: any(f.get("type") == "turn_state" and f.get("stop") == "confirmed" for f in ws.sent)
        )
        frame = next(f for f in ws.sent if f.get("type") == "turn_state" and f.get("stop") == "confirmed")
        await _stop(mgr, provider)
        return frame

    frame = asyncio.run(run())
    assert frame["outcome"] == "completed" and frame["turn_id"] == "t1"


def test_late_proof_survives_an_ownership_handover_and_never_touches_the_executing_turn(tmp_path, durable, server):
    provider = UnprovenDoneProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        live.handle.emit({"type": "assistant_message", "content": "a"})
        live.handle.emit({"type": "done"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["exec_state"] == "ended")
        fake.request_stop(session.id, "t1", "u")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        fake.owners[session.id].update(owner_gateway="gw-b", generation=2)
        live.handle.emit({"type": "done", "turn_id": "t1", "completion": "executor_end"})
        await _wait_until(lambda: fake.turn(session.id, "t1")["stop_confirmed_at"] is not None)
        snapshot = (list(live.turns_undone), dict(fake.turn(session.id, "t1")), dict(fake.turn(session.id, "t2")))
        await _stop(mgr, provider)
        return snapshot

    queue, first, second = asyncio.run(run())
    assert queue == ["t2"]
    assert (first["exec_state"], first["evidence"], first["outcome"]) == ("ended", "verified", "completed")
    assert (second["exec_state"], second["evidence"], second["outcome"]) == ("delivered", "unknown", None)


def test_a_hanging_final_harvest_does_not_block_the_teardown_and_a_refused_stop_reopens_harvesting(
    tmp_path, durable, monkeypatch
):
    from app.chat import agent_run_cancel

    monkeypatch.setattr(agent_run_cancel, "teardown_deadline_seconds", lambda: 0.2)
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def hanging(chat_id, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(mgr, "harvest_session_now", hanging)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        fake.request_stop(session.id, "t2", "u")
        refused = await mgr.stop_turn_teardown(session.id, "", turn_id="t2")
        reopened = session.id not in mgr._harvest_closed
        fake.request_stop(session.id, "t1", "u")
        recovered = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        snapshot = (refused, reopened, recovered, list(provider.destroyed))
        await _stop(mgr, provider)
        return snapshot

    refused, reopened, recovered, destroyed = asyncio.run(run())
    assert refused is False and reopened is True
    assert recovered is True and destroyed


def test_a_recovery_cancelled_after_it_committed_is_reconciled_and_the_cancellation_propagates(
    tmp_path, durable, monkeypatch
):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    original = mgr._durable.quiesce_and_recover

    async def committing_then_cancelled(*args, **kwargs):
        await original(*args, **kwargs)
        raise asyncio.CancelledError()

    monkeypatch.setattr(mgr._durable, "quiesce_and_recover", committing_then_cancelled)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        propagated = False
        try:
            await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        except asyncio.CancelledError:
            propagated = True
        snapshot = (
            propagated,
            dict(fake.turn(session.id, "t1")),
            session.id in mgr._live,
            live.cancel_teardown_pending,
            live.stop_teardown_pending,
        )
        await _stop(mgr, provider)
        return snapshot

    propagated, turn, hosted, pending, stop_pending = asyncio.run(run())
    assert propagated is True
    assert turn["stop_confirmed_at"] is True
    assert hosted is False and pending is False and stop_pending is False


def test_the_reaper_clears_a_stop_teardown_whose_durable_row_is_already_settled(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        live.state = SessionState.DEAD
        live.cancel_teardown_pending = True
        live.stop_teardown_pending = True
        await mgr._reap_once()
        still_open = session.id in mgr._live
        fake.turn(session.id, "t1").update(exec_state="quiesced", outcome="stopped", evidence="verified")
        fake.turn(session.id, "t1")["stop_confirmed_at"] = True
        await mgr._reap_once()
        snapshot = (still_open, session.id in mgr._live)
        await _stop(mgr, provider)
        return snapshot

    assert asyncio.run(run()) == (True, False)


def test_failed_deliveries_count_toward_the_bound_and_an_unresolved_owner_does_not(monkeypatch):
    from types import SimpleNamespace

    from app.chat import agent_run_cancel, routing
    from src.repositories.chat_turns_pg import MAX_STOP_ATTEMPTS

    fake = FakeTurnsRepo(sessions=None)
    fake.turns[("c1", "t1")] = {
        "chat_id": "c1",
        "turn_id": "t1",
        "seq": 1,
        "generation": 1,
        "sandbox_id": "sbx",
        "exec_state": "delivered",
        "outcome": None,
        "evidence": "unknown",
        "evidence_source": None,
        "stop_requested_at": True,
        "stop_confirmed_at": None,
        "stop_confirm_source": None,
        "stop_signal_attempts": 0,
    }
    monkeypatch.setattr("src.repositories.chat_turns_repo", lambda: fake)

    def broken(chat_id, turn_id):
        raise BrokenPipeError("runner stdin is gone")

    monkeypatch.setattr(agent_run_cancel, "signal_turn", broken)
    monkeypatch.setattr(routing, "owner_state", lambda chat_id: SimpleNamespace(resolved=True, owner="gw-a"))
    counts = agent_run_cancel._retry_turn_stops(10)
    assert counts["errors"] == 1
    assert fake.turn("c1", "t1")["stop_signal_attempts"] == 1
    for _ in range(10):
        agent_run_cancel._retry_turn_stops(10)
    assert fake.turn("c1", "t1")["stop_signal_attempts"] == MAX_STOP_ATTEMPTS


def test_a_stuck_inflight_harvest_is_cancelled_with_its_gate_released_before_the_sandbox_is_destroyed(
    tmp_path, durable, monkeypatch
):
    from app.chat import agent_run_cancel

    monkeypatch.setattr(agent_run_cancel, "teardown_deadline_seconds", lambda: 0.2)
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)
    seen = {}
    original_destroy = provider.destroy

    async def destroy(*, sandbox_id):
        seen["cancelled_before_destroy"] = seen["inflight"].cancelled()
        seen["gate_released_before_destroy"] = seen["chat"] not in mgr._harvest_gates
        await original_destroy(sandbox_id=sandbox_id)

    monkeypatch.setattr(provider, "destroy", destroy)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")

        async def stuck_harvest():
            async with mgr.harvest_gate(session.id):
                await asyncio.Event().wait()

        inflight = asyncio.ensure_future(stuck_harvest())
        await asyncio.sleep(0)
        mgr._harvest_tasks[session.id] = inflight
        seen["inflight"] = inflight
        seen["chat"] = session.id
        recovered = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        await _stop(mgr, provider)
        return recovered

    assert asyncio.run(run()) is True
    assert seen["cancelled_before_destroy"] is True and seen["gate_released_before_destroy"] is True


def test_an_orphan_recovery_releases_the_harvest_barrier_it_closed(tmp_path, durable, server):
    provider = VerifyingProvider()
    repo = ChatRepository(migrated_system_db())
    first = _manager(tmp_path / "a", provider, repo)
    second = _manager(tmp_path / "b", provider, repo)
    fake = durable(repo)

    async def run():
        session, _ws, live = await _open(first)
        await first.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        _crash(live)
        server["id"] = "gw-b"
        fake.owners[session.id]["lease_live"] = False
        recovered = await second.stop_turn_teardown(session.id, "", turn_id="t1")
        snapshot = (recovered, session.id in second._live, session.id in second._harvest_closed)
        await _stop(second, provider)
        return snapshot

    assert asyncio.run(run()) == (True, False, False)


def test_an_exhausted_stop_makes_the_reaper_drop_only_the_local_entry_with_no_provider_calls(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        provider.verify_results = [None]
        failed = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        kills = {"n": 0}
        original_kill = live.handle.kill

        async def counting_kill():
            kills["n"] += 1
            await original_kill()

        live.handle.kill = counting_kill
        fake.turn(session.id, "t1").update(exec_state="ended", outcome="failed", evidence="unverified")
        await mgr._reap_once()
        retrying = (session.id in mgr._live, live.cancel_teardown_pending)
        fake.turn(session.id, "t1")["stop_signal_attempts"] = 99
        destroyed_before = list(provider.destroyed)
        verified_before = list(provider.verified)
        await mgr._reap_once()
        snapshot = (
            failed,
            retrying,
            session.id in mgr._live,
            kills["n"],
            list(provider.destroyed) == destroyed_before,
            list(provider.verified) == verified_before,
            mgr._repo.get_session(session.id).sandbox_id,
        )
        await _stop(mgr, provider)
        return snapshot

    failed, retrying, still_hosted, kills, destroy_unchanged, verify_unchanged, sandbox_ref = asyncio.run(run())
    assert failed is False
    assert retrying == (True, True)
    assert still_hosted is False and kills == 0
    assert destroy_unchanged is True and verify_unchanged is True
    assert sandbox_ref == "fake-sbx-0"


def test_a_verified_stop_makes_exactly_one_provider_destroy_and_no_second_handle_kill(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        kills = {"n": 0}
        original_kill = live.handle.kill

        async def counting_kill():
            kills["n"] += 1
            await original_kill()

        live.handle.kill = counting_kill
        recovered = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        snapshot = (recovered, list(provider.destroyed), kills["n"], session.id in mgr._live)
        await _stop(mgr, provider)
        return snapshot

    assert asyncio.run(run()) == (True, ["fake-sbx-0"], 1, False)


def test_a_refused_stop_does_not_reopen_a_harvest_barrier_closed_by_someone_else(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        fake.request_stop(session.id, "t2", "u")
        mgr._harvest_closed.add(session.id)
        refused = await mgr.stop_turn_teardown(session.id, "", turn_id="t2")
        stays_closed = session.id in mgr._harvest_closed
        mgr._harvest_closed.discard(session.id)
        own = await mgr.stop_turn_teardown(session.id, "", turn_id="t2")
        reopened = session.id not in mgr._harvest_closed
        await _stop(mgr, provider)
        return refused, stays_closed, own, reopened

    assert asyncio.run(run()) == (False, True, False, True)


def test_the_reaper_never_kills_a_replacement_session_installed_before_its_cleanup(tmp_path, durable):
    import copy

    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        live.state = SessionState.DEAD
        live.cancel_teardown_pending = True
        live.stop_teardown_pending = True
        fake.turn(session.id, "t1").update(
            exec_state="quiesced", outcome="stopped", evidence="verified", stop_confirmed_at=True
        )
        replacement = copy.copy(live)
        replacement.state = SessionState.ACTIVE
        replacement.cancel_teardown_pending = False
        replacement.stop_teardown_pending = False
        lock = mgr._get_session_lock(session.id)
        await lock.acquire()
        cleanup = asyncio.ensure_future(mgr._finish_settled_stop_teardown(session.id, live))
        await asyncio.sleep(0)
        mgr._live[session.id] = replacement
        lock.release()
        await cleanup
        snapshot = (mgr._live.get(session.id) is replacement, replacement.state, list(provider.destroyed))
        await _stop(mgr, provider)
        return snapshot

    survived, state, destroyed = asyncio.run(run())
    assert survived is True and state == SessionState.ACTIVE and destroyed == []


def test_a_new_stop_restarts_the_cycle_for_an_expired_turn_that_is_still_executing(monkeypatch):
    from app.chat import agent_run_cancel
    from src.repositories.chat_turns_pg import MAX_STOP_ATTEMPTS

    sent = []
    monkeypatch.setattr(agent_run_cancel, "signal_turn", lambda chat_id, turn_id: sent.append(turn_id) or "delivered")
    fake = FakeTurnsRepo(sessions=None)
    base = {
        "chat_id": "c1",
        "generation": 1,
        "sandbox_id": "sbx",
        "outcome": None,
        "evidence": "unknown",
        "evidence_source": None,
        "stop_requested_at": True,
        "stop_confirmed_at": None,
        "stop_confirm_source": None,
        "stop_signal_attempts": MAX_STOP_ATTEMPTS,
    }
    fake.turns[("c1", "live")] = {**base, "turn_id": "live", "seq": 1, "exec_state": "delivered"}
    fake.turns[("c1", "over")] = {**base, "turn_id": "over", "seq": 2, "exec_state": "ended"}
    monkeypatch.setattr("src.repositories.chat_turns_repo", lambda: fake)
    decisions = agent_run_cancel.request_turn_cancel("c1", ["live", "over"], "u")
    assert [(d["turn_id"], d["state"]) for d in decisions] == [("live", "requested"), ("over", "unconfirmed")]
    assert sent == ["live"]
    assert fake.turn("c1", "live")["stop_signal_attempts"] == 0
    assert fake.stop_state("c1", "live") == "requested"


def test_a_stop_cancelled_mid_harvest_releases_its_barrier_and_a_retry_still_works(tmp_path, durable, monkeypatch):
    from app.chat import agent_run_cancel

    monkeypatch.setattr(agent_run_cancel, "teardown_deadline_seconds", lambda: 100.0)
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        await mgr.send_user_message(session.id, "q2", sender_email="u@x", turn_id="t2")
        fake.request_stop(session.id, "t1", "u")
        fake.request_stop(session.id, "t2", "u")
        started = asyncio.Event()

        async def hanging(chat_id, **kwargs):
            started.set()
            await asyncio.Event().wait()

        monkeypatch.setattr(mgr, "harvest_session_now", hanging)
        task = asyncio.ensure_future(mgr.stop_turn_teardown(session.id, "", turn_id="t2"))
        await started.wait()
        task.cancel()
        cancelled = False
        try:
            await task
        except asyncio.CancelledError:
            cancelled = True
        leaked = session.id in mgr._harvest_closed
        monkeypatch.setattr(agent_run_cancel, "teardown_deadline_seconds", lambda: 0.2)
        refused = await mgr.stop_turn_teardown(session.id, "", turn_id="t2")
        after_refusal = session.id in mgr._harvest_closed
        recovered = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        await _stop(mgr, provider)
        return cancelled, leaked, refused, after_refusal, recovered

    assert asyncio.run(run()) == (True, False, False, False, True)


class _TicketStore:
    def __init__(self) -> None:
        self.revoked: list[str] = []

    def revoke_session(self, chat_id: str) -> None:
        self.revoked.append(chat_id)


def test_a_local_only_drop_leaves_the_session_wide_broker_tickets_alone(tmp_path, durable, monkeypatch):
    from app.chat import manager as manager_module

    store = _TicketStore()
    monkeypatch.setattr(manager_module, "ticket_repo", lambda: store)
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, _ws, _live = await _open(mgr)
        await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
        fake.request_stop(session.id, "t1", "u")
        recovered = await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
        after_stop = list(store.revoked)
        second, _ws2, _live2 = await _open(mgr)
        await mgr.kill(second.id, reason="user_closed")
        return recovered, after_stop, list(store.revoked), second.id

    recovered, after_stop, after_kill, killed_chat = asyncio.run(run())
    assert recovered is True and after_stop == []
    assert after_kill == [killed_chat]


def _expire_pause(mgr, chat_id):
    from datetime import UTC, datetime, timedelta

    mgr._repo.set_sandbox_paused_at(chat_id, datetime.now(UTC) - timedelta(seconds=mgr._config.paused_ttl_seconds + 1))


async def _settled_dead_stop_session(mgr, provider, fake):
    session, _ws, live = await _open(mgr)
    await mgr.send_user_message(session.id, "q1", sender_email="u@x", turn_id="t1")
    fake.request_stop(session.id, "t1", "u")
    provider.verify_results = [None]
    await mgr.stop_turn_teardown(session.id, "", turn_id="t1")
    fake.turn(session.id, "t1").update(
        exec_state="ended", outcome="failed", evidence="unverified", stop_signal_attempts=99
    )
    return session, live


def test_a_local_only_drop_marks_the_session_so_the_paused_sweep_destroys_the_sandbox(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, live = await _settled_dead_stop_session(mgr, provider, fake)
        await mgr._finish_settled_stop_teardown(session.id, live)
        marked = mgr._repo.get_session(session.id)
        before = (marked.sandbox_id, marked.sandbox_paused_at is not None, session.id in mgr._live)
        destroyed_before = provider.destroyed.count("fake-sbx-0")
        _expire_pause(mgr, session.id)
        await mgr._reap_once()
        after = mgr._repo.get_session(session.id)
        snapshot = (before, destroyed_before, provider.destroyed.count("fake-sbx-0"), after.sandbox_id)
        await _stop(mgr, provider)
        return snapshot

    before, destroyed_before, destroyed_after, ref_after = asyncio.run(run())
    assert before == ("fake-sbx-0", True, False)
    assert destroyed_after == destroyed_before + 1
    assert ref_after is None


def test_a_takeover_with_a_new_sandbox_before_the_drop_is_never_marked_or_swept(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    fake = durable(mgr._repo)

    async def run():
        session, live = await _settled_dead_stop_session(mgr, provider, fake)
        mgr._repo.set_sandbox_ref(session.id, sandbox_id="sbx-b", runner_pid=2)
        await mgr._finish_settled_stop_teardown(session.id, live)
        row = mgr._repo.get_session(session.id)
        marked = row.sandbox_paused_at is not None
        destroyed_before = list(provider.destroyed)
        await mgr._reap_once()
        after = mgr._repo.get_session(session.id)
        snapshot = (marked, row.sandbox_id, after.sandbox_id, list(provider.destroyed) == destroyed_before)
        await _stop(mgr, provider)
        return snapshot

    assert asyncio.run(run()) == (False, "sbx-b", "sbx-b", True)


def test_a_resume_of_the_same_sandbox_between_the_sweeps_list_and_destroy_makes_the_claim_lose(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    durable(mgr._repo)

    async def run():
        session, _ws, _live = await _open(mgr)
        sandbox_id = mgr._repo.get_session(session.id).sandbox_id
        mgr._live.clear()
        _expire_pause(mgr, session.id)
        original = mgr._repo.list_paused_sessions

        def listing_then_resumed(**kwargs):
            listed = original(**kwargs)
            mgr._repo.set_sandbox_paused_at(session.id, None)
            return listed

        mgr._repo.list_paused_sessions = listing_then_resumed
        destroyed_before = list(provider.destroyed)
        await mgr._reap_once()
        row = mgr._repo.get_session(session.id)
        snapshot = (sandbox_id, row.sandbox_id, list(provider.destroyed) == destroyed_before)
        await _stop(mgr, provider)
        return snapshot

    sandbox_id, ref_after, no_destroy = asyncio.run(run())
    assert ref_after == sandbox_id and no_destroy is True


def test_a_normally_paused_expired_session_is_still_reaped(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    durable(mgr._repo)

    async def run():
        session = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        mgr._repo.set_sandbox_ref(session.id, sandbox_id="sbx-old", runner_pid=1)
        _expire_pause(mgr, session.id)
        await mgr._reap_once()
        return list(provider.destroyed), mgr._repo.get_session(session.id).sandbox_id

    destroyed, ref = asyncio.run(run())
    assert destroyed == ["sbx-old"] and ref is None


def test_a_resume_cancelled_mid_reconnect_restores_the_paused_marker_and_the_sweep_reclaims_it(tmp_path, durable):
    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    durable(mgr._repo)

    async def run():
        session, _ws, live = await _open(mgr)
        await mgr._pause_live(live)
        paused_at = mgr._repo.get_session(session.id).sandbox_paused_at
        entered = asyncio.Event()

        async def blocked_resume(**kwargs):
            entered.set()
            await asyncio.Event().wait()

        provider.resume = blocked_resume
        resuming = asyncio.ensure_future(mgr.attach(session.id, FakeWS()))
        await entered.wait()
        cleared_during = mgr._repo.get_session(session.id).sandbox_paused_at is None
        resuming.cancel()
        try:
            await resuming
        except (asyncio.CancelledError, Exception):
            pass
        restored = mgr._repo.get_session(session.id)
        _expire_pause(mgr, session.id)
        await mgr._reap_once()
        after = mgr._repo.get_session(session.id)
        snapshot = (paused_at is not None, cleared_during, restored.sandbox_id, restored.sandbox_paused_at is not None, after.sandbox_id)
        await _stop(mgr, provider)
        return snapshot

    paused, cleared, ref, restored, reclaimed_ref = asyncio.run(run())
    assert paused and cleared and restored
    assert ref is not None and reclaimed_ref is None


def test_the_sweep_leaves_a_replacement_session_spawned_during_its_destroy_untouched(tmp_path, durable):
    from app.chat import routing

    provider = VerifyingProvider()
    mgr = _manager(tmp_path, provider)
    durable(mgr._repo)

    async def run():
        session, _ws, _live = await _open(mgr)
        old_sandbox = mgr._repo.get_session(session.id).sandbox_id
        mgr._live.clear()
        _expire_pause(mgr, session.id)
        entered = asyncio.Event()
        release = asyncio.Event()
        original_destroy = provider.destroy

        async def blocking_destroy(*, sandbox_id):
            if sandbox_id == old_sandbox:
                entered.set()
                await release.wait()
            await original_destroy(sandbox_id=sandbox_id)

        provider.destroy = blocking_destroy
        sweep = asyncio.ensure_future(mgr._reap_once())
        await entered.wait()
        await mgr.attach(session.id, FakeWS())
        replacement = mgr._live.get(session.id)
        release.set()
        await sweep
        snapshot = (
            replacement is not None and mgr._live.get(session.id) is replacement,
            routing.owner_of(session.id) is not None,
            mgr._repo.get_session(session.id).sandbox_id not in (None, old_sandbox),
        )
        await _stop(mgr, provider)
        return snapshot

    assert asyncio.run(run()) == (True, True, True)


def test_a_restart_resume_clears_the_marker_before_reconnecting_and_restores_it_when_cancelled(tmp_path, durable):
    provider = VerifyingProvider()
    repo = ChatRepository(migrated_system_db())
    first = _manager(tmp_path / "a", provider, repo)
    second = _manager(tmp_path / "b", provider, repo)
    durable(repo)

    async def run():
        session, _ws, live = await _open(first)
        await first._pause_live(live)
        first._live.clear()
        seen = {}

        async def cancelled_resume(**kwargs):
            seen["during"] = repo.get_session(session.id).sandbox_paused_at
            raise asyncio.CancelledError()

        provider.resume = cancelled_resume
        try:
            await second._resume_from_row(repo.get_session(session.id))
        except (asyncio.CancelledError, Exception):
            pass
        row = repo.get_session(session.id)
        return seen.get("during", "unset"), row.sandbox_id, row.sandbox_paused_at is not None

    during, sandbox_id, restored = asyncio.run(run())
    assert during is None
    assert sandbox_id is not None and restored is True
