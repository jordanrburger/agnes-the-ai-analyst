from __future__ import annotations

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
