from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
import sqlalchemy as sa

from app.chat.types import Surface
from src.repositories import chat_turns_pg
from src.repositories.chat_messages_pg import ChatMessagePgRepository
from src.repositories.chat_sessions_pg import ChatSessionPgRepository
from src.repositories.chat_turns_pg import (
    FINALIZE_ALREADY,
    FINALIZE_APPLIED,
    FINALIZE_FENCED,
    FINALIZE_UNTRACKED,
    RESERVATION_CONCURRENCY_CAP,
    RESERVATION_FENCED,
    RESERVATION_OK,
    RESERVATION_OPEN_TURN,
    RESERVATION_QUIESCING,
    RESERVATION_UNTRACKED,
    ChatTurnsPgRepository,
)

A = "gateway-a"
B = "gateway-b"
C = "gateway-c"
LEASE = 60.0


@pytest.fixture
def engine(pg_engine_with_schema):
    return pg_engine_with_schema


@pytest.fixture
def repo(engine):
    return ChatTurnsPgRepository(engine)


@pytest.fixture
def chat_id(engine):
    return ChatSessionPgRepository(engine).create_session(user_email="u@x", surface=Surface.WEB).id


def _expire(engine, chat_id):
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_owner SET lease_expires_at = now() - interval '1 second' WHERE chat_id = :c"),
            {"c": chat_id},
        )


def _reserve(repo, chat_id, turn_id, gateway, generation, sandbox="sbx-1"):
    return repo.reserve_turn(chat_id, turn_id, gateway, generation, sandbox, "u@x", LEASE)


def _deliver(repo, chat_id, turn_id, gateway, generation, sandbox="sbx-1"):
    reservation = _reserve(repo, chat_id, turn_id, gateway, generation, sandbox)
    assert reservation.status == RESERVATION_OK
    assert repo.mark_delivered(chat_id, turn_id, gateway, generation)
    return reservation.seq


def _message(content="answer"):
    return {
        "content": content,
        "tool_calls": None,
        "parts": None,
        "tokens_in": None,
        "tokens_out": None,
        "cache_read_tokens": None,
        "cache_creation_tokens": None,
        "llm_calls": None,
        "llm_duration_ms": None,
        "llm_ttfb_ms": None,
        "model": None,
    }


def _assistant_rows(engine, chat_id):
    return ChatMessagePgRepository(engine).list_messages(chat_id)


def _succeed(repo, engine, chat_id, taker, previous_generation, sandbox="sbx-1"):
    _expire(engine, chat_id)
    generation = repo.acquire_owner(chat_id, taker, LEASE)
    assert generation == previous_generation + 1
    assert repo.begin_quiesce(chat_id, taker, generation, sandbox)
    return generation


def test_acquire_is_refused_while_another_lease_is_live(repo, chat_id):
    assert repo.acquire_owner(chat_id, A, LEASE) == 1
    assert repo.acquire_owner(chat_id, B, LEASE) is None
    assert repo.get_owner(chat_id)["owner_gateway"] == A


def test_acquire_after_expiry_bumps_the_generation_and_fences_the_old_owner(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _expire(engine, chat_id)
    second = repo.acquire_owner(chat_id, B, LEASE)
    assert (first, second) == (1, 2)
    assert not repo.renew_owner(chat_id, A, first, LEASE)
    assert repo.renew_owner(chat_id, B, second, LEASE)
    assert _reserve(repo, chat_id, "t1", A, first).status == RESERVATION_FENCED
    assert repo.get_turn(chat_id, "t1") is None


def test_the_same_gateway_reacquiring_starts_a_new_generation(repo, chat_id):
    assert repo.acquire_owner(chat_id, A, LEASE) == 1
    assert repo.acquire_owner(chat_id, A, LEASE) == 2
    assert not repo.renew_owner(chat_id, A, 1, LEASE)


def test_release_lets_another_gateway_acquire_at_once(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    assert repo.release_owner(chat_id, A, generation)
    assert repo.acquire_owner(chat_id, B, LEASE) == generation + 1


def test_a_renew_does_not_need_a_live_lease_while_nobody_else_acquired(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _expire(engine, chat_id)
    assert repo.renew_owner(chat_id, A, generation, LEASE)
    assert _reserve(repo, chat_id, "t1", A, generation).status == RESERVATION_OK


def test_seq_follows_reservation_order(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    seqs = [_reserve(repo, chat_id, f"t{i}", A, generation).seq for i in range(1, 4)]
    assert seqs == [1, 2, 3]


def test_an_open_turn_is_never_reused_and_keeps_its_original_binding(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, generation)
    _reserve(repo, chat_id, "t2", A, generation)
    again = _reserve(repo, chat_id, "t1", A, generation, sandbox="sbx-2")
    assert again.status == RESERVATION_OPEN_TURN
    turn = repo.get_turn(chat_id, "t1")
    assert (turn["seq"], turn["sandbox_id"], turn["exec_state"]) == (1, "sbx-1", "delivered")
    assert _reserve(repo, chat_id, "t2", A, generation).status == RESERVATION_OPEN_TURN
    repo.record_done(
        chat_id, "t1", A, generation, evidence="verified", evidence_source="executor_end", failure_reason=None
    )
    assert _reserve(repo, chat_id, "t1", A, generation).status == RESERVATION_UNTRACKED


def test_dispatch_is_refused_on_every_gateway_while_the_quiesce_flag_is_set(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    assert repo.begin_quiesce(chat_id, A, generation, "sbx-1")
    assert _reserve(repo, chat_id, "t1", A, generation).status == RESERVATION_QUIESCING
    assert _reserve(repo, chat_id, "t1", B, generation).status == RESERVATION_FENCED
    assert repo.get_turn(chat_id, "t1") is None


def test_an_answer_persisted_before_done_leaves_the_turn_delivered_until_done(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, generation)
    result = repo.finalize_outcome(chat_id, "t1", A, generation, outcome="completed", reason=None, message=_message())
    assert result.status == FINALIZE_APPLIED
    turn = repo.get_turn(chat_id, "t1")
    assert (turn["outcome"], turn["exec_state"], turn["evidence"]) == ("completed", "delivered", "unknown")
    assert repo.record_done(
        chat_id, "t1", A, generation, evidence="verified", evidence_source="executor_end", failure_reason="no_answer"
    )
    turn = repo.get_turn(chat_id, "t1")
    assert (turn["outcome"], turn["exec_state"], turn["evidence"]) == ("completed", "ended", "verified")


def test_a_done_without_an_answer_fails_the_turn(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, generation)
    repo.record_done(
        chat_id, "t1", A, generation, evidence="unverified", evidence_source="done_unverified", failure_reason="boom"
    )
    turn = repo.get_turn(chat_id, "t1")
    assert (turn["outcome"], turn["outcome_reason"], turn["exec_state"]) == ("failed", "boom", "ended")
    assert turn["evidence"] == "unverified"


def test_finalizing_twice_writes_one_transcript_row(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, generation)
    first = repo.finalize_outcome(chat_id, "t1", A, generation, outcome="completed", reason=None, message=_message())
    second = repo.finalize_outcome(
        chat_id, "t1", A, generation, outcome="interrupted", reason="late", message=_message("late")
    )
    assert (first.status, second.status) == (FINALIZE_APPLIED, FINALIZE_ALREADY)
    assert second.assistant_message_id == first.assistant_message_id
    rows = _assistant_rows(engine, chat_id)
    assert [r.content for r in rows] == ["answer"]
    assert repo.get_turn(chat_id, "t1")["outcome"] == "completed"


def test_a_fenced_owner_cannot_finalize(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first)
    _expire(engine, chat_id)
    repo.acquire_owner(chat_id, B, LEASE)
    result = repo.finalize_outcome(chat_id, "t1", A, first, outcome="completed", reason=None, message=_message())
    assert result.status == FINALIZE_FENCED
    assert _assistant_rows(engine, chat_id) == []
    assert repo.get_turn(chat_id, "t1")["outcome"] is None


def test_finalizing_an_unknown_turn_reports_untracked(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    result = repo.finalize_outcome(chat_id, "nope", A, generation, outcome="completed", reason=None, message=None)
    assert result.status == FINALIZE_UNTRACKED


def test_a_crash_after_the_transcript_insert_leaves_neither_outcome_nor_row(repo, engine, chat_id, monkeypatch):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, generation)
    original = chat_turns_pg.insert_message_on

    def insert_then_crash(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("crash between the persistence steps")

    monkeypatch.setattr(chat_turns_pg, "insert_message_on", insert_then_crash)
    with pytest.raises(RuntimeError):
        repo.finalize_outcome(chat_id, "t1", A, generation, outcome="completed", reason=None, message=_message())
    assert _assistant_rows(engine, chat_id) == []
    assert repo.get_turn(chat_id, "t1")["outcome"] is None


def test_a_delivery_that_never_reached_the_runner_is_not_answered_with_verified_evidence(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    assert _reserve(repo, chat_id, "t1", A, generation).status == RESERVATION_OK
    assert repo.settle_not_submitted(chat_id, "t1", A, generation)
    turn = repo.get_turn(chat_id, "t1")
    assert (turn["outcome"], turn["outcome_reason"], turn["exec_state"]) == (
        "not_answered",
        "delivery_failed",
        "reserved",
    )
    assert (turn["evidence"], turn["evidence_source"]) == ("verified", "not_submitted")


def test_a_delivered_turn_cannot_be_settled_as_not_submitted(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, generation)
    assert not repo.settle_not_submitted(chat_id, "t1", A, generation)
    assert repo.mark_ambiguous(chat_id, "t1", A, generation)
    assert repo.get_turn(chat_id, "t1")["exec_state"] == "ambiguous"


def test_recovery_quiesces_an_answered_turn_without_touching_its_outcome_or_row(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first)
    repo.finalize_outcome(chat_id, "t1", A, first, outcome="completed", reason=None, message=_message())
    before = repo.get_turn(chat_id, "t1")["assistant_message_id"]
    second = _succeed(repo, engine, chat_id, B, first)
    recovered = repo.recover(chat_id, B, second, "sbx-1", first, verified=True, reason="owner_lost")
    assert [(r.turn_id, r.outcome_created) for r in recovered] == [("t1", False)]
    turn = repo.get_turn(chat_id, "t1")
    assert (turn["exec_state"], turn["outcome"], turn["evidence"]) == ("quiesced", "completed", "verified")
    assert turn["evidence_source"] == "verified_termination"
    assert turn["assistant_message_id"] == before
    assert [r.content for r in _assistant_rows(engine, chat_id)] == ["answer"]


def test_recovery_writes_an_interrupted_row_only_for_turns_without_an_outcome(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first)
    repo.finalize_outcome(chat_id, "t1", A, first, outcome="completed", reason=None, message=_message())
    _deliver(repo, chat_id, "t2", A, first)
    second = _succeed(repo, engine, chat_id, B, first)
    recovered = repo.recover(chat_id, B, second, "sbx-1", first, verified=True, reason="owner_lost")
    assert [(r.turn_id, r.outcome_created) for r in recovered] == [("t1", False), ("t2", True)]
    t2 = repo.get_turn(chat_id, "t2")
    assert (t2["outcome"], t2["outcome_reason"], t2["exec_state"]) == ("interrupted", "owner_lost", "quiesced")
    rows = _assistant_rows(engine, chat_id)
    assert len(rows) == 2
    interrupted = next(r for r in rows if r.turn_id == "t2")
    assert interrupted.tool_calls == [{"interrupted": True, "reason": "owner_lost"}]
    assert interrupted.id == t2["assistant_message_id"]


def test_an_ambiguous_turn_is_interrupted_as_delivery_uncertain(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _reserve(repo, chat_id, "t1", A, first)
    repo.mark_ambiguous(chat_id, "t1", A, first)
    second = _succeed(repo, engine, chat_id, B, first)
    repo.recover(chat_id, B, second, "sbx-1", first, verified=True, reason="owner_lost")
    assert repo.get_turn(chat_id, "t1")["outcome_reason"] == "delivery_uncertain"


def test_recovery_is_authorized_only_for_the_new_owner_with_the_old_sandbox(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first)
    second = _succeed(repo, engine, chat_id, B, first)
    assert repo.recover(chat_id, A, first, "sbx-1", first, verified=True, reason="owner_lost") is None
    assert repo.recover(chat_id, C, second, "sbx-1", first, verified=True, reason="owner_lost") is None
    assert repo.recover(chat_id, B, second, "other-sbx", first, verified=True, reason="owner_lost") is None
    assert repo.get_turn(chat_id, "t1")["exec_state"] == "delivered"
    assert repo.recover(chat_id, B, second, "sbx-1", first, verified=True, reason="owner_lost") is not None


def test_recovery_without_the_quiesce_flag_does_nothing(repo, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first)
    assert repo.recover(chat_id, A, first, "sbx-1", first, verified=True, reason="server_restart") is None
    assert repo.get_turn(chat_id, "t1")["exec_state"] == "delivered"


def test_a_generation_change_between_steps_makes_the_later_step_a_noop_and_the_next_owner_finishes(
    repo, engine, chat_id
):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first)
    second = _succeed(repo, engine, chat_id, B, first)
    _expire(engine, chat_id)
    third = repo.acquire_owner(chat_id, C, LEASE)
    assert repo.recover(chat_id, B, second, "sbx-1", first, verified=True, reason="owner_lost") is None
    assert repo.begin_quiesce(chat_id, C, third, "sbx-1")
    recovered = repo.recover(chat_id, C, third, "sbx-1", second, verified=True, reason="owner_lost")
    assert [r.turn_id for r in recovered] == ["t1"]
    assert repo.get_owner(chat_id)["quiesce_generation"] is None


def test_two_gateways_racing_recovery_produce_one_set_of_rows(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first)
    second = _succeed(repo, engine, chat_id, B, first)
    winner = repo.recover(chat_id, B, second, "sbx-1", first, verified=True, reason="owner_lost")
    loser = repo.recover(chat_id, B, second, "sbx-1", first, verified=True, reason="owner_lost")
    assert len(winner) == 1 and loser is None
    assert len(_assistant_rows(engine, chat_id)) == 1
    session = ChatSessionPgRepository(engine).get_session(chat_id)
    assert (session.message_count, session.archived, session.last_message_at) == (
        1,
        False,
        _assistant_rows(engine, chat_id)[0].created_at,
    )


def test_turns_of_a_newer_generation_than_the_one_recovered_are_left_alone(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first)
    _expire(engine, chat_id)
    second = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t2", A, second)
    assert repo.begin_quiesce(chat_id, A, second, "sbx-1")
    recovered = repo.recover(chat_id, A, second, "sbx-1", first, verified=True, reason="owner_lost")
    assert [r.turn_id for r in recovered] == ["t1"]
    assert repo.get_turn(chat_id, "t2")["exec_state"] == "delivered"


def test_unverified_recovery_never_reports_verified_and_a_later_done_upgrades_it(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, generation)
    assert repo.begin_quiesce(chat_id, A, generation, "sbx-1")
    repo.recover(chat_id, A, generation, "sbx-1", generation, verified=False, reason="server_restart")
    turn = repo.get_turn(chat_id, "t1")
    assert (turn["exec_state"], turn["evidence"], turn["evidence_source"]) == (
        "quiesced",
        "unverified",
        "unverified_recovery",
    )
    assert repo.record_done(
        chat_id, "t1", A, generation, evidence="verified", evidence_source="executor_end", failure_reason=None
    )
    turn = repo.get_turn(chat_id, "t1")
    assert (turn["exec_state"], turn["evidence"], turn["evidence_source"]) == ("quiesced", "verified", "executor_end")
    assert repo.record_done(
        chat_id, "t1", A, generation, evidence="unverified", evidence_source="done_unverified", failure_reason=None
    )
    assert repo.get_turn(chat_id, "t1")["evidence"] == "verified"


def test_evidence_only_rises(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, generation)
    repo.record_done(
        chat_id, "t1", A, generation, evidence="unverified", evidence_source="done_unverified", failure_reason=None
    )
    assert repo.get_turn(chat_id, "t1")["evidence"] == "unverified"
    _reserve(repo, chat_id, "t2", A, generation)
    repo.settle_not_submitted(chat_id, "t2", A, generation)
    repo.record_done(
        chat_id, "t2", A, generation, evidence="unverified", evidence_source="done_unverified", failure_reason=None
    )
    assert repo.get_turn(chat_id, "t2")["evidence"] == "verified"


def test_recovery_clears_the_session_refs_only_for_the_recovered_sandbox(repo, engine, chat_id):
    sessions = ChatSessionPgRepository(engine)
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first)
    sessions.set_sandbox_ref(chat_id, sandbox_id="sbx-2", runner_pid=7)
    second = _succeed(repo, engine, chat_id, B, first)
    repo.recover(chat_id, B, second, "sbx-1", first, verified=True, reason="owner_lost")
    assert sessions.get_session(chat_id).sandbox_id == "sbx-2"
    _deliver(repo, chat_id, "t2", B, second, sandbox="sbx-2")
    assert repo.begin_quiesce(chat_id, B, second, "sbx-2")
    repo.recover(chat_id, B, second, "sbx-2", second, verified=True, reason="server_restart")
    assert sessions.get_session(chat_id).sandbox_id is None


def test_a_turn_without_a_sandbox_is_recovered_by_a_null_sandbox_quiesce(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first, sandbox=None)
    second = _succeed(repo, engine, chat_id, B, first, sandbox=None)
    recovered = repo.recover(chat_id, B, second, None, first, verified=False, reason="owner_lost")
    assert [r.turn_id for r in recovered] == ["t1"]


def test_find_abandoned_groups_open_turns_by_sandbox_and_skips_ended_ones(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first, sandbox="sbx-1")
    _deliver(repo, chat_id, "t2", A, first, sandbox="sbx-2")
    _deliver(repo, chat_id, "t3", A, first, sandbox="sbx-3")
    repo.record_done(
        chat_id, "t3", A, first, evidence="verified", evidence_source="executor_end", failure_reason="no_answer"
    )
    assert repo.find_abandoned(chat_id, first) == []
    found = repo.find_abandoned(chat_id, first + 1)
    assert [(r["sandbox_id"], r["max_generation"]) for r in found] == [("sbx-1", first), ("sbx-2", first)]


def test_list_turns_returns_pending_turns_and_the_requested_terminal_ones(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, generation)
    repo.record_done(
        chat_id, "t1", A, generation, evidence="verified", evidence_source="executor_end", failure_reason="no_answer"
    )
    _deliver(repo, chat_id, "t2", A, generation)
    assert [t["turn_id"] for t in repo.list_turns(chat_id, [])] == ["t2"]
    assert [t["turn_id"] for t in repo.list_turns(chat_id, ["t1"])] == ["t1", "t2"]
    assert repo.list_turns(chat_id, ["t1"])[0]["outcome"] == "failed"


def test_the_tables_follow_their_session_when_it_is_deleted(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, generation)
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM chat_sessions WHERE id = :c"), {"c": chat_id})
    assert repo.get_owner(chat_id) is None
    assert repo.get_turn(chat_id, "t1") is None


def _age(engine, chat_id, turn_id, days):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE chat_turns SET created_at = now() - make_interval(days => :d), "
                "exec_at = now() - make_interval(days => :d) WHERE chat_id = :c AND turn_id = :t"
            ),
            {"d": days, "c": chat_id, "t": turn_id},
        )


def test_purge_deletes_only_old_finished_turns(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    for turn_id in ("old-done", "new-done", "old-open"):
        _deliver(repo, chat_id, turn_id, A, generation)
    for turn_id in ("old-done", "new-done"):
        repo.record_done(
            chat_id, turn_id, A, generation, evidence="verified", evidence_source="executor_end", failure_reason="x"
        )
    _age(engine, chat_id, "old-done", 40)
    _age(engine, chat_id, "old-open", 40)
    assert repo.purge_ended(30) == 1
    assert repo.get_turn(chat_id, "old-done") is None
    assert repo.get_turn(chat_id, "new-done") is not None
    assert repo.get_turn(chat_id, "old-open") is not None


def test_recovery_needs_a_live_lease(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first)
    second = _succeed(repo, engine, chat_id, B, first)
    _expire(engine, chat_id)
    assert repo.recover(chat_id, B, second, "sbx-1", first, verified=True, reason="owner_lost") is None
    assert repo.renew_owner(chat_id, B, second, LEASE)
    assert repo.recover(chat_id, B, second, "sbx-1", first, verified=True, reason="owner_lost") is not None


def test_a_taken_over_owner_cannot_write_any_turn_state(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first)
    _reserve(repo, chat_id, "t2", A, first)
    _expire(engine, chat_id)
    repo.acquire_owner(chat_id, B, LEASE)
    assert not repo.mark_delivered(chat_id, "t2", A, first)
    assert not repo.mark_ambiguous(chat_id, "t1", A, first)
    assert not repo.settle_not_submitted(chat_id, "t2", A, first)
    assert not repo.record_done(
        chat_id, "t1", A, first, evidence="verified", evidence_source="executor_end", failure_reason="x"
    )
    assert repo.finalize_outcome(chat_id, "t1", A, first, outcome="completed", reason=None, message=None).status == (
        FINALIZE_FENCED
    )
    assert repo.get_turn(chat_id, "t1")["exec_state"] == "delivered"
    assert repo.get_turn(chat_id, "t2")["exec_state"] == "reserved"


def test_a_partial_answer_given_to_recovery_becomes_the_interrupted_row(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first)
    _deliver(repo, chat_id, "t2", A, first)
    assert repo.begin_quiesce(chat_id, A, first, "sbx-1")
    partial = {"content": "half an answer", "tool_calls": [{"interrupted": True, "reason": "server_restart"}]}
    repo.recover(chat_id, A, first, "sbx-1", first, verified=True, reason="server_restart", partials={"t1": partial})
    rows = {r.turn_id: r for r in _assistant_rows(engine, chat_id)}
    assert rows["t1"].content == "half an answer"
    assert rows["t2"].content == ""


def test_recovery_closes_an_ended_turn_whose_outcome_never_landed_without_duplicating_an_answer(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t-open", A, first)
    repo.record_done(
        chat_id, "t-open", A, first, evidence="verified", evidence_source="executor_end", failure_reason=None
    )
    _deliver(repo, chat_id, "t-answered", A, first)
    repo.finalize_outcome(chat_id, "t-answered", A, first, outcome="completed", reason=None, message=_message())
    repo.record_done(
        chat_id, "t-answered", A, first, evidence="verified", evidence_source="executor_end", failure_reason=None
    )
    assert repo.get_turn(chat_id, "t-open")["outcome"] is None
    assert [r["sandbox_id"] for r in repo.find_abandoned(chat_id, first + 1)] == ["sbx-1"]
    second = _succeed(repo, engine, chat_id, B, first)
    late = repo.finalize_outcome(
        chat_id, "t-open", A, first, outcome="completed", reason=None, message=_message("too late")
    )
    assert late.status == FINALIZE_FENCED
    recovered = repo.recover(chat_id, B, second, "sbx-1", first, verified=True, reason="owner_lost")
    assert [(r.turn_id, r.outcome_created) for r in recovered] == [("t-open", True)]
    turn = repo.get_turn(chat_id, "t-open")
    assert (turn["outcome"], turn["exec_state"], turn["outcome_reason"]) == ("failed", "ended", "owner_lost")
    assert sorted(r.content for r in _assistant_rows(engine, chat_id)) == ["", "answer"]
    assert repo.find_abandoned(chat_id, second + 1) == []


def test_a_chat_with_several_abandoned_sandboxes_keeps_the_flag_until_the_last_one_is_recovered(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", A, first, sandbox="sbx-1")
    _deliver(repo, chat_id, "t2", A, first, sandbox="sbx-2")
    _expire(engine, chat_id)
    second = repo.acquire_owner(chat_id, B, LEASE)
    assert repo.begin_quiesce(chat_id, B, second, "sbx-1")
    repo.recover(chat_id, B, second, "sbx-1", first, verified=True, reason="owner_lost", clear_flag=False)
    assert repo.get_owner(chat_id)["quiesce_generation"] == second
    assert _reserve(repo, chat_id, "t3", B, second).status == RESERVATION_QUIESCING
    assert repo.begin_quiesce(chat_id, B, second, "sbx-2")
    repo.recover(chat_id, B, second, "sbx-2", first, verified=True, reason="owner_lost", clear_flag=True)
    assert repo.get_owner(chat_id)["quiesce_generation"] is None
    assert _reserve(repo, chat_id, "t3", B, second).status == RESERVATION_OK


def test_a_requested_turn_is_listed_even_behind_more_pending_turns_than_the_limit(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    for index in range(60):
        _reserve(repo, chat_id, f"pending-{index}", A, generation)
    _deliver(repo, chat_id, "finished", A, generation)
    repo.record_done(
        chat_id, "finished", A, generation, evidence="verified", evidence_source="executor_end", failure_reason="x"
    )
    listed = repo.list_turns(chat_id, ["finished"], limit=50)
    assert "finished" in [t["turn_id"] for t in listed]
    assert len(listed) == 50


@pytest.fixture
def admission_actor(engine):
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('admit-user', 'u@x'), ('peer-user', 'peer@x')"))
    return "admit-user"


def _admit(repo, chat_id, client_id, *, content="question", actor="admit-user", email="u@x", **overrides):
    import hashlib
    from datetime import UTC, datetime, timedelta

    options = {
        "sender_email": email,
        "actor_user_id": actor,
        "client_msg_id": client_id,
        "content": content,
        "request_digest": hashlib.sha256(content.encode()).hexdigest(),
        "admission_payload": {},
        "start_deadline_at": datetime.now(UTC) + timedelta(seconds=120),
        "max_pending": 8,
        "concurrency_limit": 3,
    }
    options.update(overrides)
    return repo.admit_user_turn(chat_id, **options)


def test_pending_admission_is_atomic_idempotent_and_never_claims_another_actor_receipt(
    repo, engine, chat_id, admission_actor
):
    from concurrent.futures import ThreadPoolExecutor

    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE chat_sessions SET archived = TRUE WHERE id = :chat"), {"chat": chat_id})
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: _admit(repo, chat_id, "same-submit"), range(8)))
    first = next(result for result in results if result.status == "accepted")
    assert {result.status for result in results} == {"accepted", "duplicate"}
    assert {(result.message_id, result.turn_id, result.seq) for result in results} == {
        (first.message_id, first.turn_id, 1)
    }
    row = repo.get_turn(chat_id, first.turn_id)
    assert (row["exec_state"], row["generation"], row["sandbox_id"], row["user_message_id"]) == (
        "pending",
        None,
        None,
        first.message_id,
    )
    assert repo.open_turn_sandboxes(chat_id, 1) == repo.find_abandoned(chat_id, 1) == []
    recomposed = _admit(
        repo,
        chat_id,
        "same-submit",
        content="question with a fresh context fence",
        request_digest=row["admission_payload"]["request_digest"],
    )
    assert (recomposed.status, recomposed.turn_id, recomposed.message_id) == (
        "duplicate",
        first.turn_id,
        first.message_id,
    )
    assert _assistant_rows(engine, chat_id)[0].content == "question"
    assert len(_assistant_rows(engine, chat_id)) == 1
    assert _admit(repo, chat_id, "same-submit", content="different").status == "conflict"
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE FUNCTION reject_pending_admission() RETURNS trigger LANGUAGE plpgsql AS $$ "
                "BEGIN IF NEW.admission_payload->'dispatch' ? 'response_format' THEN "
                "RAISE EXCEPTION 'synthetic rollback'; END IF; RETURN NEW; END $$"
            )
        )
        conn.execute(
            sa.text(
                "CREATE TRIGGER reject_pending_admission BEFORE INSERT ON chat_turns "
                "FOR EACH ROW EXECUTE FUNCTION reject_pending_admission()"
            )
        )
    try:
        with pytest.raises(sa.exc.DBAPIError):
            _admit(repo, chat_id, "rollback-submit", admission_payload={"response_format": {"type": "json_object"}})
    finally:
        with engine.begin() as conn:
            conn.execute(sa.text("DROP TRIGGER reject_pending_admission ON chat_turns"))
            conn.execute(sa.text("DROP FUNCTION reject_pending_admission()"))
    assert [message.id for message in _assistant_rows(engine, chat_id)] == [first.message_id]
    assert repo.get_admission_by_client_id(chat_id, "rollback-submit", "u@x") is None
    legacy = ChatMessagePgRepository(engine).append_message(
        session_id=chat_id, role="user", content="legacy", sender_email="u@x", client_msg_id="legacy-submit"
    )
    duplicate = _admit(repo, chat_id, "legacy-submit", content="legacy")
    assert (duplicate.status, duplicate.message_id, duplicate.turn_id) == ("duplicate", legacy.id, None)
    assert [turn["turn_id"] for turn in repo.list_pending_turns(chat_id)] == [first.turn_id]
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM chat_messages WHERE id = :message"), {"message": first.message_id})
    deleted = _admit(repo, chat_id, "same-submit")
    assert (deleted.status, deleted.turn_id, deleted.message_id, deleted.exec_state, deleted.outcome) == (
        "duplicate",
        first.turn_id,
        None,
        "ended",
        "not_answered",
    )
    assert repo.get_turn(chat_id, first.turn_id)["outcome_reason"] == "message_missing"
    assert repo.list_pending_turns(chat_id) == []
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_turns SET exec_at = now() - interval '31 days' WHERE turn_id = :turn"),
            {"turn": first.turn_id},
        )
    repo.purge_ended(30)
    assert repo.get_turn(chat_id, first.turn_id) is None
    assert repo.get_admission_by_client_id(chat_id, "same-submit", "u@x") is None
    retained = _admit(repo, chat_id, "legacy-submit", content="legacy")
    assert (retained.status, retained.message_id, retained.turn_id) == ("duplicate", legacy.id, None)
    assert repo.list_pending_turns(chat_id) == []


def test_pending_stop_and_claim_share_one_dispatch_boundary_with_fifo_and_expiry(
    repo, engine, chat_id, admission_actor
):
    from concurrent.futures import ThreadPoolExecutor

    ChatSessionPgRepository(engine).set_sandbox_ref(chat_id, sandbox_id="sbx-1", runner_pid=1)
    generation = repo.acquire_owner(chat_id, A, LEASE)

    def claim(turn_id, **kwargs):
        return repo.claim_pending_for_dispatch(
            chat_id,
            turn_id,
            gateway=A,
            generation=generation,
            sandbox_id="sbx-1",
            actor_user_id=admission_actor,
            **kwargs,
        )

    stopped = _admit(repo, chat_id, "stop-first")
    assert repo.request_stop(chat_id, stopped.turn_id, admission_actor).state == "stopped"
    assert claim(stopped.turn_id).status == "stopped"
    row = repo.get_turn(chat_id, stopped.turn_id)
    assert (row["outcome"], row["evidence_source"], row["stop_confirm_source"]) == (
        "stopped",
        "not_submitted",
        "not_submitted",
    )
    assert row["stop_requested_at"] and row["stop_confirmed_at"]
    stop_requested = _admit(repo, chat_id, "recorded-stop")
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_turns SET stop_requested_at = now() WHERE turn_id = :turn"),
            {"turn": stop_requested.turn_id},
        )
    assert claim(stop_requested.turn_id).status == "stopped"
    assert repo.get_turn(chat_id, stop_requested.turn_id)["evidence_source"] == "not_submitted"
    first = _admit(repo, chat_id, "head")
    second = _admit(repo, chat_id, "second")
    assert claim(second.turn_id).status == "not_head"
    assert claim(first.turn_id).status == "claimed"
    assert claim(first.turn_id).status == "not_pending"
    assert claim(second.turn_id).status == "not_head"
    assert repo.mark_delivered(chat_id, first.turn_id, A, generation)
    assert claim(second.turn_id, refusal_reason="agent_access_revoked").status == "refused"
    assert repo.get_turn(chat_id, second.turn_id)["evidence_source"] == "not_submitted"
    expiring = _admit(repo, chat_id, "expired")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE chat_turns SET admission_payload = jsonb_set(admission_payload, '{start_deadline_at}', "
                "to_jsonb('2020-01-01T00:00:00+00:00'::text)) WHERE turn_id = :turn"
            ),
            {"turn": expiring.turn_id},
        )
    assert claim(expiring.turn_id).status == "expired"
    assert repo.get_turn(chat_id, expiring.turn_id)["outcome_reason"] == "runner_not_ready"
    revoked = _admit(repo, chat_id, "revoked-at-dispatch")
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = :actor"), {"actor": admission_actor})
    assert claim(revoked.turn_id).status == "refused"
    assert repo.get_turn(chat_id, revoked.turn_id)["outcome_reason"] == "actor_access_revoked"
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = TRUE WHERE id = :actor"), {"actor": admission_actor})
    racing = _admit(repo, chat_id, "race")
    frames = []

    def dispatch():
        result = claim(racing.turn_id)
        if result.status == "claimed":
            frames.append(result.turn_id)
        return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        dispatching = pool.submit(dispatch)
        cancelling = pool.submit(repo.request_stop, chat_id, racing.turn_id, admission_actor)
        result, stop = dispatching.result(), cancelling.result()
    assert (result.status, stop.state, frames) in [
        ("claimed", "requested", [racing.turn_id]),
        ("stopped", "stopped", []),
    ]
    assert _admit(repo, chat_id, "race").turn_id == racing.turn_id
    waiting = _admit(repo, chat_id, "takeover")
    _expire(engine, chat_id)
    successor = repo.acquire_owner(chat_id, B, LEASE)
    assert (
        repo.claim_pending_for_dispatch(
            chat_id, waiting.turn_id, gateway=B, generation=successor, sandbox_id="sbx-1", actor_user_id=admission_actor
        ).status
        == "not_head"
    )
    assert repo.get_turn(chat_id, waiting.turn_id)["exec_state"] == "pending"


def test_admission_caps_count_conversations_and_share_sequence_allocation_with_legacy_reserve(
    repo, engine, chat_id, admission_actor
):
    from concurrent.futures import ThreadPoolExecutor

    generation = repo.acquire_owner(chat_id, A, LEASE)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = pool.submit(_admit, repo, chat_id, "mixed")
        legacy = pool.submit(_reserve, repo, chat_id, "legacy-turn", A, generation)
        accepted, reserved = pending.result(), legacy.result()
    assert sorted([accepted.seq, reserved.seq]) == [1, 2]
    another = _admit(repo, chat_id, "another", concurrency_limit=1)
    assert another.status == "accepted"
    other_chat = ChatSessionPgRepository(engine).create_session(user_email="u@x", surface=Surface.WEB).id
    assert _admit(repo, other_chat, "capped", concurrency_limit=1).status == "concurrency_cap"
    assert _admit(repo, chat_id, "full", max_pending=2).status == "queue_full"
    page = repo.list_pending_chats()
    assert page.chat_ids == [chat_id]
    assert page.cursor is not None
    assert repo.list_pending_chats(after=page.cursor).chat_ids == []
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = :actor"), {"actor": admission_actor})
    refused = _admit(repo, other_chat, "revoked")
    assert (refused.status, refused.message_id, refused.turn_id) == ("refused", None, None)


def test_a_turn_no_live_owner_holds_frees_its_concurrency_slot(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "left-behind", A, generation)
    other_chat = ChatSessionPgRepository(engine).create_session(user_email="u@x", surface=Surface.WEB).id
    other_generation = repo.acquire_owner(other_chat, B, LEASE)

    def reserve(turn_id):
        return repo.reserve_turn(
            other_chat, turn_id, B, other_generation, "sbx-2", "u@x", LEASE, concurrency_limit=1
        ).status

    assert reserve("while-owned") == RESERVATION_CONCURRENCY_CAP
    _expire(engine, chat_id)
    assert reserve("after-restart") == RESERVATION_OK
    assert repo.get_turn(chat_id, "left-behind")["exec_state"] == "delivered"


def test_a_turn_waiting_on_the_persons_answer_frees_its_slot_unless_another_turn_waits_behind_it(
    repo, engine, chat_id, admission_actor
):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "asks-a-question", A, generation)
    sessions = ChatSessionPgRepository(engine)
    second = sessions.create_session(user_email="u@x", surface=Surface.WEB).id
    third = sessions.create_session(user_email="u@x", surface=Surface.WEB).id
    second_generation = repo.acquire_owner(second, B, LEASE)
    waiting = (chat_id,)

    def reserve(chat, chat_generation, turn_id, limit, awaiting):
        return repo.reserve_turn(
            chat,
            turn_id,
            B,
            chat_generation,
            "sbx-2",
            "u@x",
            LEASE,
            concurrency_limit=limit,
            awaiting_answer_chat_ids=awaiting,
        ).status

    assert reserve(second, second_generation, "while-running", 1, ()) == RESERVATION_CONCURRENCY_CAP
    assert _admit(repo, second, "admit-while-running", concurrency_limit=1).status == "concurrency_cap"
    assert _admit(repo, third, "admit-while-waiting", concurrency_limit=1, awaiting_answer_chat_ids=waiting).status == (
        "accepted"
    )
    assert reserve(second, second_generation, "while-waiting", 2, waiting) == RESERVATION_OK
    fourth = sessions.create_session(user_email="u@x", surface=Surface.WEB).id
    fourth_generation = repo.acquire_owner(fourth, B, LEASE)
    assert reserve(fourth, fourth_generation, "before-follow-up", 3, waiting) == RESERVATION_OK
    _deliver(repo, chat_id, "follow-up-held-by-the-runner", A, generation)
    fifth = sessions.create_session(user_email="u@x", surface=Surface.WEB).id
    fifth_generation = repo.acquire_owner(fifth, B, LEASE)
    assert reserve(fifth, fifth_generation, "after-follow-up", 4, waiting) == RESERVATION_CONCURRENCY_CAP
    refused = _admit(repo, fifth, "admit-after-follow-up", concurrency_limit=4, awaiting_answer_chat_ids=waiting)
    assert refused.status == "concurrency_cap"


def test_a_turn_of_an_older_owner_generation_does_not_hold_a_slot(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "old-generation", A, generation)
    _expire(engine, chat_id)
    assert repo.acquire_owner(chat_id, B, LEASE) != generation
    other_chat = ChatSessionPgRepository(engine).create_session(user_email="u@x", surface=Surface.WEB).id
    other_generation = repo.acquire_owner(other_chat, B, LEASE)
    reservation = repo.reserve_turn(other_chat, "next", B, other_generation, "sbx-2", "u@x", LEASE, concurrency_limit=1)
    assert reservation.status == RESERVATION_OK


def test_accepted_retry_and_answer_finalization_use_the_same_lock_order(repo, engine, chat_id, admission_actor):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from tests._wait import wait_until

    ChatSessionPgRepository(engine).set_sandbox_ref(chat_id, sandbox_id="sbx-1", runner_pid=1)
    generation = repo.acquire_owner(chat_id, A, LEASE)
    admitted = _admit(repo, chat_id, "retry-after-ack-loss")
    assert (
        repo.claim_pending_for_dispatch(
            chat_id,
            admitted.turn_id,
            gateway=A,
            generation=generation,
            sandbox_id="sbx-1",
            actor_user_id=admission_actor,
        ).status
        == "claimed"
    )
    assert repo.mark_delivered(chat_id, admitted.turn_id, A, generation)
    finalizer_at_insert = threading.Event()
    release_finalizer = threading.Event()
    threads = {}
    duplicate_pid = []

    def observe(conn, cursor, statement, parameters, context, executemany):
        identity = threading.get_ident()
        if identity == threads.get("duplicate") and not duplicate_pid:
            duplicate_pid.append(conn.connection.driver_connection.info.backend_pid)
        if identity == threads.get("finalizer") and statement.startswith("INSERT INTO chat_messages "):
            finalizer_at_insert.set()
            assert release_finalizer.wait(5)

    def finalize():
        threads["finalizer"] = threading.get_ident()
        return repo.finalize_outcome(
            chat_id, admitted.turn_id, A, generation, outcome="completed", reason=None, message=_message()
        )

    def duplicate():
        threads["duplicate"] = threading.get_ident()
        return _admit(repo, chat_id, "retry-after-ack-loss")

    def duplicate_waits_for_turn():
        if not duplicate_pid:
            return False
        with engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT cardinality(pg_blocking_pids(:pid)) > 0"), {"pid": duplicate_pid[0]}
            ).scalar_one()

    sa.event.listen(engine, "before_cursor_execute", observe)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            finalizing = pool.submit(finalize)
            try:
                assert finalizer_at_insert.wait(5)
                retrying = pool.submit(duplicate)
                assert wait_until(duplicate_waits_for_turn)
            finally:
                release_finalizer.set()
            finalized = finalizing.result(timeout=5)
            receipt = retrying.result(timeout=5)
    finally:
        release_finalizer.set()
        sa.event.remove(engine, "before_cursor_execute", observe)
    assert finalized.status == FINALIZE_APPLIED
    assert (receipt.status, receipt.turn_id, receipt.message_id, receipt.outcome) == (
        "duplicate",
        admitted.turn_id,
        admitted.message_id,
        "completed",
    )
    messages = _assistant_rows(engine, chat_id)
    assert [(message.role, message.content) for message in messages] == [("user", "question"), ("assistant", "answer")]
    assert ChatSessionPgRepository(engine).get_session(chat_id).message_count == 2
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = :actor"), {"actor": admission_actor})
    revoked = _admit(repo, chat_id, "retry-after-ack-loss")
    assert (revoked.status, revoked.turn_id, revoked.message_id) == ("refused", None, None)


@pytest.fixture
def pending_manager(tmp_path, monkeypatch, pg_engine_at_head):
    from app import instance_config
    from app.chat.persistence import ChatRepository
    from app.coordination.factory import reset_coordination_for_tests
    from src import db_pg
    from src.duckdb_conn import _open_duckdb
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo
    from tests.db_pg._schema_replay import url_string
    from tests.test_chat_durable_turns import VerifyingProvider, _manager

    monkeypatch.setenv("DATABASE_URL", url_string(pg_engine_at_head))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "runtime-data"))
    settings = {
        "features": {
            "chat_durable_turns": True,
            "copilot_conversations": True,
            "agent_job_durable_runs": True,
            "agent_run_cancel": True,
        }
    }
    monkeypatch.setattr(instance_config, "_instance_config", settings)
    db_pg.dispose()
    reset_coordination_for_tests()
    conn = _open_duckdb(":memory:")
    group = user_groups_repo().create("Pending readers")
    resource_grants_repo().create(group["id"], "chat", "chat")
    users_repo().create("pending-owner", "pending@example.com", "Pending owner")
    user_group_members_repo().add_member("pending-owner", group["id"], "manual")

    class GatedProvider(VerifyingProvider):
        def __init__(self):
            super().__init__()
            self.entered = asyncio.Event()
            self.release = asyncio.Event()

        async def spawn(self, **kwargs):
            self.entered.set()
            await self.release.wait()
            handle = await super().spawn(**kwargs)
            handle.emit({"type": "runner_ready", "relay_protocol_version": 3, "harness": "copilot"})
            return handle

    provider = GatedProvider()
    mgr = _manager(tmp_path, provider, ChatRepository(conn))
    mgr._config = replace(mgr.config, harness="copilot")
    monkeypatch.setattr(mgr, "_maybe_start_auto_title", lambda live: None)
    try:
        yield mgr, provider, settings
    finally:
        conn.close()
        db_pg.dispose()


@pytest.mark.parametrize("mode", ["dispatch", "stop", "revoke", "notice_failure", "rollout_off"])
def test_managed_admission_survives_boot_and_only_the_claimed_question_reaches_stdin(pending_manager, mode):
    from app.chat.early_admission import request_digest
    from src.repositories import chat_turns_repo, users_repo
    from tests.test_chat_durable_turns import _stop, _user_msgs

    mgr, provider, settings = pending_manager
    turns = chat_turns_repo()
    if mode == "notice_failure":
        broadcast = mgr._broadcast

        async def interrupted_notice(live, frame):
            if frame["type"] == "turn_state":
                raise OSError("controlled notice delivery failure")
            await broadcast(live, frame)

        mgr._broadcast = interrupted_notice

    async def run():
        session = await mgr.create_session(user_email="pending@example.com", surface=Surface.WEB)
        accepted = await mgr.admit_user_message(
            session.id,
            "synthetic queued question",
            sender_email="pending@example.com",
            client_msg_id="pending-one",
            request_digest=request_digest("synthetic queued question", {}),
            dispatch_options={},
        )
        assert accepted.status == "accepted"
        assert session.id not in mgr._live and provider.spawned == []
        assert turns.get_turn(session.id, accepted.turn_id)["exec_state"] == "pending"
        from app.chat.runtime_handoff import history_messages

        assert history_messages(mgr._repo, session) == []
        mgr.schedule_pending_dispatch(session.id)
        mgr.schedule_pending_dispatch(session.id)
        try:
            await asyncio.wait_for(provider.entered.wait(), 5)
            assert turns.get_turn(session.id, accepted.turn_id)["exec_state"] == "pending"
            if mode == "stop":
                assert turns.request_stop(session.id, accepted.turn_id, "pending-owner").state == "stopped"
                await mgr.publish_admitted_turn_state(session.id, accepted.turn_id)
            elif mode == "revoke":
                users_repo().update("pending-owner", active=False)
            elif mode == "rollout_off":
                settings["features"]["copilot_conversations"] = False
            provider.release.set()
            await asyncio.wait_for(mgr._pending_dispatch_tasks[session.id], 5)
            row = turns.get_turn(session.id, accepted.turn_id)
            assert len(provider.spawned) == 1
            frames = _user_msgs(provider.spawned[0])
            if mode in ("dispatch", "notice_failure"):
                assert len(frames) == 1 and frames[0]["turn_id"] == accepted.turn_id
                assert "synthetic queued question" in frames[0]["text"]
                assert row["exec_state"] == "delivered"
                assert row["user_message_id"] == accepted.message_id
                assert [m.id for m in history_messages(mgr._repo, session)] == [accepted.message_id]
                await mgr._redeliver_pending_question(mgr._live[session.id])
                assert _user_msgs(provider.spawned[0]) == frames
            else:
                assert frames == []
                assert (row["exec_state"], row["evidence_source"]) == ("ended", "not_submitted")
                assert row["outcome"] == ("stopped" if mode == "stop" else "not_answered")
                if mode == "rollout_off":
                    assert row["outcome_reason"] == "admission_disabled"
                assert history_messages(mgr._repo, session) == []
            assert len([m for m in mgr._repo.list_messages(session.id) if m.role == "user"]) == 1
        finally:
            provider.release.set()
            await mgr.shutdown(budget_s=5)
            await _stop(mgr, provider)

    asyncio.run(run())


@pytest.mark.parametrize("phase", ["before_claim", "after_claim_before_drain"])
def test_pending_gateway_recovery_never_replays_an_already_claimed_question(
    pending_manager, tmp_path, monkeypatch, phase
):
    import json

    from app.chat import routing
    from app.chat.early_admission import request_digest
    from app.chat.runtime_handoff import history_messages
    from src.repositories import chat_turns_repo
    from tests.chat_fakes import FakeHandle, _wait_until
    from tests.test_chat_durable_turns import _crash, _manager, _stop, _user_msgs

    first, provider, _settings = pending_manager
    gateway = {"id": "before-gateway"}
    monkeypatch.setattr(routing, "this_gateway_id", lambda: gateway["id"])
    turns = chat_turns_repo()
    written = asyncio.Event()
    release_drain = asyncio.Event()
    ordinary_spawn = provider.spawn

    class HeldDrain(FakeHandle):
        @property
        def stdin(self):
            outer = self

            class Writer:
                def write(self, data):
                    outer._stdin_buf.append(data)
                    if json.loads(data).get("type") == "user_msg":
                        written.set()

                async def drain(self):
                    if written.is_set():
                        await release_drain.wait()

            return Writer()

    async def spawn(**kwargs):
        if phase == "after_claim_before_drain" and not provider.spawned:
            handle = HeldDrain()
            handle.sandbox_id = "held-before-drain"
            handle.emit({"type": "runner_ready", "relay_protocol_version": 3, "harness": "copilot"})
            provider.spawned.append(handle)
            return handle
        return await ordinary_spawn(**kwargs)

    provider.spawn = spawn

    async def run():
        second = None
        session = await first.create_session(user_email="pending@example.com", surface=Surface.WEB)
        accepted = await first.admit_user_message(
            session.id,
            "first admitted question",
            sender_email="pending@example.com",
            client_msg_id="handoff-one",
            request_digest=request_digest("first admitted question", {}),
            dispatch_options={},
        )
        first.schedule_pending_dispatch(session.id)
        try:
            if phase == "before_claim":
                await asyncio.wait_for(provider.entered.wait(), 5)
            else:
                await asyncio.wait_for(written.wait(), 5)
                assert turns.get_turn(session.id, accepted.turn_id)["exec_state"] == "reserved"
            next_question = await first.admit_user_message(
                session.id,
                "second admitted question",
                sender_email="pending@example.com",
                client_msg_id="handoff-two",
                request_digest=request_digest("second admitted question", {}),
                dispatch_options={},
            )
            first._pending_dispatch_poll.cancel()
            first._pending_dispatch_tasks[session.id].cancel()
            await asyncio.gather(
                first._pending_dispatch_poll, first._pending_dispatch_tasks[session.id], return_exceptions=True
            )
            for live in first._live.values():
                _crash(live)
            first._live.clear()
            old_generation = turns.get_owner(session.id)["generation"]
            gateway["id"] = "after-gateway"
            second = _manager(tmp_path / "successor", provider, first._repo)
            second._config = first.config
            await second._dispatch_pending_chat(session.id)
            assert turns.get_owner(session.id)["generation"] == old_generation
            assert session.id not in second._live
            _expire(turns._engine, session.id)
            routing.release_session(session.id, "before-gateway")
            provider.release.set()
            second.start_idle_reaper()
            assert await _wait_until(
                lambda: any(
                    frame["turn_id"] == next_question.turn_id
                    for handle in provider.spawned
                    for frame in _user_msgs(handle)
                ),
                timeout=8,
            )
            dispatch = second._pending_dispatch_tasks.get(session.id)
            if dispatch is not None:
                await asyncio.wait_for(dispatch, 5)
            frames = [frame for handle in provider.spawned for frame in _user_msgs(handle)]
            assert [frame["turn_id"] for frame in frames] == [accepted.turn_id, next_question.turn_id]
            latest = second._live[session.id]
            owner = turns.get_owner(session.id)
            assert owner["owner_gateway"] == "after-gateway" and owner["generation"] > old_generation
            if phase == "after_claim_before_drain":
                assert [frame["turn_id"] for frame in _user_msgs(latest.handle)] == [next_question.turn_id]
                assert turns.get_turn(session.id, accepted.turn_id)["outcome"] == "interrupted"
            assert turns.get_turn(session.id, next_question.turn_id)["exec_state"] == "delivered"
            await second._redeliver_pending_question(latest)
            assert [frame["turn_id"] for handle in provider.spawned for frame in _user_msgs(handle)] == [
                accepted.turn_id,
                next_question.turn_id,
            ]
            assert {message.id for message in history_messages(first._repo, session)} >= {
                accepted.message_id,
                next_question.message_id,
            }
        finally:
            provider.release.set()
            release_drain.set()
            if second is not None:
                await second.shutdown(budget_s=5)
                await _stop(second, provider)
            await first.shutdown(budget_s=5)
            await _stop(first, provider)

    asyncio.run(run())


@pytest.mark.parametrize("refusal", ["runner_not_ready", "admission_disabled"])
def test_saved_pending_deadline_or_withdrawn_prerequisite_settles_without_boot(
    pending_manager, pg_engine_at_head, refusal
):
    from app.chat.durable_turns import turn_snapshot
    from app.chat.early_admission import request_digest
    from src.repositories import chat_turns_repo

    mgr, provider, settings = pending_manager
    turns = chat_turns_repo()

    async def run():
        session = await mgr.create_session(user_email="pending@example.com", surface=Surface.WEB)
        accepted = await mgr.admit_user_message(
            session.id,
            "question that cannot start",
            sender_email="pending@example.com",
            client_msg_id="cannot-start",
            request_digest=request_digest("question that cannot start", {}),
            dispatch_options={},
        )
        if refusal == "runner_not_ready":
            with pg_engine_at_head.begin() as conn:
                conn.execute(
                    sa.text(
                        "UPDATE chat_turns SET admission_payload = jsonb_set(admission_payload, "
                        "'{start_deadline_at}', to_jsonb((now() - interval '1 second')::text)) WHERE turn_id = :turn"
                    ),
                    {"turn": accepted.turn_id},
                )
        else:
            settings["features"]["chat_durable_turns"] = False
        try:
            mgr.schedule_pending_dispatch(session.id)
            await asyncio.wait_for(mgr._pending_dispatch_tasks[session.id], 5)
            assert provider.spawned == [] and not provider.entered.is_set()
            row = turns.get_turn(session.id, accepted.turn_id)
            assert (row["outcome"], row["outcome_reason"], row["evidence_source"]) == (
                "not_answered",
                refusal,
                "not_submitted",
            )
            snapshot = turn_snapshot(session.id, [accepted.turn_id])
            assert snapshot.tracked and snapshot.records[0]["state"] == "not_answered"
        finally:
            await mgr.shutdown(budget_s=5)

    asyncio.run(run())


def test_restore_history_excludes_admission_committed_while_the_transcript_is_read(pending_manager, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app.chat.early_admission import request_digest
    from app.chat.runtime_handoff import history_messages
    from src.repositories import chat_turns_repo

    mgr, _provider, _settings = pending_manager
    session = mgr._repo.create_session(user_email="pending@example.com", surface=Surface.WEB)
    mgr._repo.append_message(session_id=session.id, role="assistant", content="earlier answer")
    original = mgr._repo.list_messages
    accepted = []

    def concurrent_page(*args, **kwargs):
        if not accepted:
            accepted.append(
                chat_turns_repo().admit_user_turn(
                    session.id,
                    sender_email="pending@example.com",
                    actor_user_id="pending-owner",
                    client_msg_id="during-restore",
                    content="pending question must not seed history",
                    request_digest=request_digest("pending question must not seed history", {}),
                    admission_payload={},
                    start_deadline_at=datetime.now(UTC) + timedelta(seconds=120),
                    max_pending=8,
                    concurrency_limit=5,
                )
            )
        return original(*args, **kwargs)

    monkeypatch.setattr(mgr._repo, "list_messages", concurrent_page)
    restored = history_messages(mgr._repo, session)
    assert accepted[0].status == "accepted"
    assert [message.content for message in restored] == ["earlier answer"]
    assert mgr._provider.spawned == []


def test_cancellation_during_pending_claim_owns_the_unknown_commit_and_settles_no_input(
    pending_manager, pg_engine_at_head
):
    import threading

    from app.chat.early_admission import request_digest
    from src.repositories import chat_turns_repo
    from tests.test_chat_durable_turns import _stop, _user_msgs

    mgr, provider, _settings = pending_manager
    entered, release = threading.Event(), threading.Event()
    turns = chat_turns_repo()

    def gate(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE chat_turns SET exec_state = 'reserved'"):
            entered.set()
            assert release.wait(5)

    async def run():
        session = await mgr.create_session(user_email="pending@example.com", surface=Surface.WEB)
        accepted = await mgr.admit_user_message(
            session.id,
            "never submitted",
            sender_email="pending@example.com",
            client_msg_id="claim-cancel",
            request_digest=request_digest("never submitted", {}),
            dispatch_options={},
        )
        sa.event.listen(turns._engine, "before_cursor_execute", gate)
        provider.release.set()
        mgr.schedule_pending_dispatch(session.id)
        dispatch = mgr._pending_dispatch_tasks[session.id]
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            dispatch.cancel()
            progressed = asyncio.Event()
            asyncio.get_running_loop().call_soon(progressed.set)
            await progressed.wait()
            assert not dispatch.done() and mgr._durable._pending_claims
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await dispatch
            row = turns.get_turn(session.id, accepted.turn_id)
            assert (row["exec_state"], row["outcome"], row["evidence_source"]) == (
                "ended",
                "not_answered",
                "not_submitted",
            )
            assert len(provider.spawned) == 1 and _user_msgs(provider.spawned[0]) == []
        finally:
            release.set()
            sa.event.remove(turns._engine, "before_cursor_execute", gate)
            await mgr.shutdown(budget_s=5)
            await _stop(mgr, provider)

    asyncio.run(run())


def test_pending_scan_passes_blocked_prefix_and_reaches_ready_chats_beyond_its_first_page(pending_manager, monkeypatch):
    import threading
    from datetime import UTC, datetime, timedelta

    from app.chat import manager as manager_module
    from app.chat.early_admission import request_digest
    from src.repositories import chat_turns_repo
    from tests.test_chat_durable_turns import _stop, _user_msgs

    mgr, provider, _settings = pending_manager
    turns = chat_turns_repo()
    ready = {}
    for index in range(101):
        chat = mgr._repo.create_session(
            user_email="pending@example.com", surface=Surface.WEB, session_id=f"chat_fair_{index:03d}"
        )
        accepted = turns.admit_user_turn(
            chat.id,
            sender_email="pending@example.com",
            actor_user_id="pending-owner",
            client_msg_id="fair-submit",
            content=f"fair question {index}",
            request_digest=request_digest(f"fair question {index}", {}),
            admission_payload={},
            start_deadline_at=datetime.now(UTC) + timedelta(seconds=120),
            max_pending=8,
            concurrency_limit=None,
        )
        assert accepted.status == "accepted"
        if index in (8, 100):
            ready[chat.id] = accepted.turn_id
        else:
            assert turns.acquire_owner(chat.id, "foreign-gateway", 600) is not None
    paused, release = threading.Event(), threading.Event()
    scans = []
    original = type(turns).list_pending_chats

    def bounded_scan(self, *args, **kwargs):
        scans.append(1)
        if len(scans) == 4:
            paused.set()
            assert release.wait(10)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(type(turns), "list_pending_chats", bounded_scan)
    monkeypatch.setattr(manager_module, "_INBOUND_POLL_INTERVAL_SEC", 0)

    async def run():
        mgr._start_pending_dispatcher()
        try:
            assert await asyncio.to_thread(paused.wait, 10)
            provider.release.set()
            pending = list(mgr._pending_dispatch_tasks.values())
            if pending:
                await asyncio.wait_for(asyncio.gather(*pending), 5)
            assert set(ready) <= set(mgr._live)
            frames = [frame for handle in provider.spawned for frame in _user_msgs(handle)]
            assert {frame["turn_id"] for frame in frames} == set(ready.values())
            assert len(frames) == 2 and len(provider.spawned) == 2
            assert all(
                turns.get_turn(chat_id, turn_id)["exec_state"] == "delivered" for chat_id, turn_id in ready.items()
            )
        finally:
            release.set()
            provider.release.set()
            await mgr.shutdown(budget_s=5)
            await _stop(mgr, provider)

    asyncio.run(run())
