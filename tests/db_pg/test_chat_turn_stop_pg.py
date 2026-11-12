from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from app.chat.types import Surface
from src.repositories import chat_turns_pg
from src.repositories.agent_runs_pg import AgentRunsPgRepository
from src.repositories.agents_pg import AgentsPgRepository
from src.repositories.chat_messages_pg import ChatMessagePgRepository
from src.repositories.chat_sessions_pg import ChatSessionPgRepository
from src.repositories.chat_turns_pg import (
    RESERVATION_OK,
    STOP_FINISHED,
    STOP_NOT_FOUND,
    STOP_REQUESTED,
    STOP_STOPPED,
    ChatTurnsPgRepository,
)

A = "gateway-a"
B = "gateway-b"
LEASE = 60.0
SANDBOX = "sbx-1"


@pytest.fixture
def engine(pg_engine_with_schema):
    return pg_engine_with_schema


@pytest.fixture
def repo(engine):
    return ChatTurnsPgRepository(engine)


@pytest.fixture
def chat_id(engine):
    sessions = ChatSessionPgRepository(engine)
    created = sessions.create_session(user_email="u@x", surface=Surface.WEB).id
    sessions.set_sandbox_ref(created, sandbox_id=SANDBOX, runner_pid=7)
    return created


def _reserve(repo, chat_id, turn_id, generation, sandbox=SANDBOX):
    reservation = repo.reserve_turn(chat_id, turn_id, A, generation, sandbox, "u@x", LEASE)
    assert reservation.status == RESERVATION_OK
    return reservation


def _deliver(repo, chat_id, turn_id, generation, sandbox=SANDBOX):
    _reserve(repo, chat_id, turn_id, generation, sandbox)
    assert repo.mark_delivered(chat_id, turn_id, A, generation)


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


def _done(repo, chat_id, turn_id, generation, *, verified, failure="no_answer"):
    return repo.record_done(
        chat_id,
        turn_id,
        A,
        generation,
        evidence="verified" if verified else "unverified",
        evidence_source="executor_end" if verified else "done_unverified",
        failure_reason=failure,
    )


def _open_chat_run(engine, chat_id, turn_id):
    agents = AgentsPgRepository(engine)
    if agents.get_by_id("ag_stop") is None:
        agents.create(id="ag_stop", owner_user_id="u_owner", name="ag_stop", slug="ag-stop", status="ready")
    AgentRunsPgRepository(engine).open_run(
        id="run_stop",
        agent_id="ag_stop",
        owner_user_id="u_owner",
        trigger_kind="chat",
        prompt="p",
        status="running",
        session_id=chat_id,
        turn_id=turn_id,
        started_at=datetime.now(UTC),
    )


def _run(engine):
    return AgentRunsPgRepository(engine).get("run_stop")


def test_a_request_is_recorded_once_and_stays_requested_until_proof(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    first = repo.request_stop(chat_id, "t1", "u_one")
    again = repo.request_stop(chat_id, "t1", "u_two")
    turn = repo.get_turn(chat_id, "t1")
    assert (first.state, first.created) == (STOP_REQUESTED, True)
    assert (again.state, again.created) == (STOP_REQUESTED, False)
    assert turn["stop_requested_by"] == "u_one"
    assert turn["stop_confirmed_at"] is None
    assert repo.stop_state(chat_id, "t1") == "requested"


def test_a_turn_of_another_chat_or_an_unknown_turn_is_not_found(repo, chat_id):
    repo.acquire_owner(chat_id, A, LEASE)
    assert repo.request_stop(chat_id, "missing", "u_one").state == STOP_NOT_FOUND
    assert repo.stop_state(chat_id, "missing") is None


def test_a_turn_that_ended_with_proof_and_an_outcome_is_finished_and_records_nothing(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    assert _done(repo, chat_id, "t1", generation, verified=True)
    decision = repo.request_stop(chat_id, "t1", "u_one")
    assert decision.state == STOP_FINISHED
    assert repo.get_turn(chat_id, "t1")["stop_requested_at"] is None


def test_a_request_flags_the_chat_run_and_a_verified_done_confirms_both(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    _open_chat_run(engine, chat_id, "t1")
    decision = repo.request_stop(chat_id, "t1", "u_one")
    assert decision.run_id == "run_stop"
    flagged = _run(engine)
    assert flagged["cancel_requested_at"] is not None and flagged["cancel_requested_by"] == "u_one"
    assert flagged["cancel_confirmed_at"] is None
    assert _done(repo, chat_id, "t1", generation, verified=True, failure="cancelled")
    turn = repo.get_turn(chat_id, "t1")
    assert turn["stop_confirmed_at"] is not None and turn["stop_confirm_source"] == "executor_end"
    assert _run(engine)["cancel_confirmed_at"] is not None
    assert repo.stop_state(chat_id, "t1") == "confirmed"


def test_an_unverified_done_does_not_confirm_a_stop(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    assert _done(repo, chat_id, "t1", generation, verified=False)
    turn = repo.get_turn(chat_id, "t1")
    assert (turn["evidence"], turn["stop_confirmed_at"]) == ("unverified", None)
    assert repo.request_stop(chat_id, "t1", "u_one").state == STOP_REQUESTED
    assert repo.stop_state(chat_id, "t1") == "requested"
    assert [c["turn_id"] for c in repo.claim_unconfirmed_stops(10)] == ["t1"]


def test_a_later_verified_proof_for_an_ended_turn_upgrades_evidence_without_a_second_transition(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    assert _done(repo, chat_id, "t1", generation, verified=False)
    ended = repo.get_turn(chat_id, "t1")
    assert (ended["exec_state"], ended["outcome"], ended["evidence"]) == ("ended", "stopped", "unverified")
    assert _done(repo, chat_id, "t1", generation, verified=True, failure="cancelled")
    proven = repo.get_turn(chat_id, "t1")
    assert (proven["exec_state"], proven["outcome"], proven["evidence"]) == ("ended", "stopped", "verified")
    assert proven["exec_at"] == ended["exec_at"]
    assert proven["stop_confirmed_at"] is not None and proven["stop_confirm_source"] == "executor_end"
    assert _done(repo, chat_id, "t1", generation, verified=False)
    assert repo.get_turn(chat_id, "t1")["evidence"] == "verified"


def test_a_later_verified_proof_upgrades_unverified_evidence_and_confirms_the_stop(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    assert repo.begin_quiesce(chat_id, A, generation, SANDBOX)
    repo.recover(chat_id, A, generation, SANDBOX, generation, verified=False, reason="delivery_uncertain")
    unproven = repo.get_turn(chat_id, "t1")
    assert (unproven["exec_state"], unproven["evidence"], unproven["stop_confirmed_at"]) == (
        "quiesced",
        "unverified",
        None,
    )
    assert _done(repo, chat_id, "t1", generation, verified=True)
    proven = repo.get_turn(chat_id, "t1")
    assert (proven["exec_state"], proven["evidence"], proven["outcome"]) == ("quiesced", "verified", "interrupted")
    assert proven["stop_confirmed_at"] is not None and proven["stop_confirm_source"] == "executor_end"


def test_an_answer_persisted_before_done_is_confirmed_by_done_without_rewriting_the_outcome(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    repo.finalize_outcome(chat_id, "t1", A, generation, outcome="completed", reason=None, message=_message())
    before = repo.get_turn(chat_id, "t1")
    assert before["stop_confirmed_at"] is None and before["exec_state"] == "delivered"
    assert _done(repo, chat_id, "t1", generation, verified=True, failure="cancelled")
    after = repo.get_turn(chat_id, "t1")
    assert (after["outcome"], after["outcome_reason"]) == ("completed", None)
    assert after["assistant_message_id"] == before["assistant_message_id"]
    assert after["stop_confirmed_at"] is not None
    assert [r.content for r in ChatMessagePgRepository(engine).list_messages(chat_id)] == ["answer"]


def test_a_cancelled_turn_that_was_stopped_ends_as_stopped_not_failed(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    _deliver(repo, chat_id, "t2", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    assert _done(repo, chat_id, "t1", generation, verified=True, failure="cancelled")
    assert _done(repo, chat_id, "t2", generation, verified=True, failure="cancelled")
    stopped, other = repo.get_turn(chat_id, "t1"), repo.get_turn(chat_id, "t2")
    assert (stopped["outcome"], stopped["outcome_reason"]) == ("stopped", "stopped_by_user")
    assert (other["outcome"], other["outcome_reason"]) == ("failed", "cancelled")


def test_a_queued_turn_dropped_with_proof_confirms_its_own_stop(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    _deliver(repo, chat_id, "t2", generation)
    repo.request_stop(chat_id, "t2", "u_one")
    assert repo.get_turn(chat_id, "t2")["stop_confirmed_at"] is None
    assert _done(repo, chat_id, "t2", generation, verified=True, failure="cancelled")
    assert repo.get_turn(chat_id, "t2")["stop_confirmed_at"] is not None
    assert repo.get_turn(chat_id, "t1")["stop_requested_at"] is None


def test_escalation_is_refused_unless_the_request_the_turn_and_the_sandbox_still_match(repo, engine, chat_id):
    sessions = ChatSessionPgRepository(engine)
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    _deliver(repo, chat_id, "t2", generation)
    assert repo.begin_stop_quiesce(chat_id, A, generation, "t1", SANDBOX).reason == "no_stop_request"
    repo.request_stop(chat_id, "t1", "u_one")
    repo.request_stop(chat_id, "t2", "u_one")
    assert repo.begin_stop_quiesce(chat_id, A, generation, "t2", SANDBOX).reason == "not_executing"
    assert repo.begin_stop_quiesce(chat_id, B, generation, "t1", SANDBOX).reason == "not_owner"
    assert repo.begin_stop_quiesce(chat_id, A, generation, "t1", "other-sbx").reason == "sandbox_mismatch"
    sessions.set_sandbox_ref(chat_id, sandbox_id="sbx-2", runner_pid=8)
    assert repo.begin_stop_quiesce(chat_id, A, generation, "t1", SANDBOX).reason == "sandbox_replaced"
    sessions.set_sandbox_ref(chat_id, sandbox_id=SANDBOX, runner_pid=9)
    assert repo.get_owner(chat_id)["quiesce_generation"] is None
    assert repo.begin_stop_quiesce(chat_id, A, generation, "t1", SANDBOX).begun
    assert repo.get_owner(chat_id)["quiesce_generation"] == generation
    assert repo.begin_stop_quiesce(chat_id, A, generation, "t1", SANDBOX).begun
    assert repo.begin_quiesce(chat_id, A, generation, "other-sbx")
    assert repo.begin_stop_quiesce(chat_id, A, generation, "t1", SANDBOX).reason == "quiescing"


def test_escalation_is_refused_after_the_turn_ended_or_the_stop_was_confirmed(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    assert _done(repo, chat_id, "t1", generation, verified=False)
    assert repo.begin_stop_quiesce(chat_id, A, generation, "t1", SANDBOX).reason == "not_executing"
    _deliver(repo, chat_id, "t2", generation)
    repo.request_stop(chat_id, "t2", "u_one")
    assert _done(repo, chat_id, "t2", generation, verified=True)
    assert repo.begin_stop_quiesce(chat_id, A, generation, "t2", SANDBOX).reason == "stop_resolved"


def test_a_stop_recovery_stops_the_target_interrupts_delivered_turns_and_spares_unwritten_ones(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    _deliver(repo, chat_id, "t2", generation)
    _reserve(repo, chat_id, "t3", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    assert repo.begin_stop_quiesce(chat_id, A, generation, "t1", SANDBOX).begun
    partial = {"t1": {**_message("half an answer"), "tool_calls": [{"interrupted": True, "reason": "stopped_by_user"}]}}
    recovered = repo.recover(
        chat_id,
        A,
        generation,
        SANDBOX,
        generation,
        verified=True,
        reason="stopped_with_previous",
        partials=partial,
        stop_turn_id="t1",
    )
    by_id = {r.turn_id: r for r in recovered}
    assert by_id["t1"].stop_confirmed and by_id["t1"].outcome == "stopped"
    assert not by_id["t2"].stop_confirmed and by_id["t2"].outcome == "interrupted"
    assert by_id["t3"].outcome == "not_answered" and by_id["t3"].assistant_message_id is None
    t1, t2, t3 = (repo.get_turn(chat_id, t) for t in ("t1", "t2", "t3"))
    assert (t1["exec_state"], t1["outcome"], t1["outcome_reason"], t1["evidence"]) == (
        "quiesced",
        "stopped",
        "stopped_by_user",
        "verified",
    )
    assert t1["stop_confirmed_at"] is not None and t1["stop_confirm_source"] == "verified_termination"
    assert (t2["exec_state"], t2["outcome"], t2["outcome_reason"]) == (
        "quiesced",
        "interrupted",
        "stopped_with_previous",
    )
    assert t2["stop_requested_at"] is None
    assert (t3["exec_state"], t3["outcome"], t3["outcome_reason"], t3["evidence_source"]) == (
        "quiesced",
        "not_answered",
        "stopped_with_previous",
        "not_submitted",
    )
    rows = ChatMessagePgRepository(engine).list_messages(chat_id)
    assert sorted((r.turn_id, r.content) for r in rows) == [("t1", "half an answer"), ("t2", "")]
    assert repo.get_owner(chat_id)["quiesce_generation"] is None
    assert ChatSessionPgRepository(engine).get_session(chat_id).sandbox_id is None


def test_an_answered_target_keeps_its_outcome_and_row_when_the_stop_recovery_confirms_it(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    repo.finalize_outcome(chat_id, "t1", A, generation, outcome="completed", reason=None, message=_message())
    assert repo.begin_stop_quiesce(chat_id, A, generation, "t1", SANDBOX).begun
    repo.recover(
        chat_id, A, generation, SANDBOX, generation, verified=True, reason="stopped_with_previous", stop_turn_id="t1"
    )
    turn = repo.get_turn(chat_id, "t1")
    assert (turn["outcome"], turn["exec_state"], turn["stop_confirm_source"]) == (
        "completed",
        "quiesced",
        "verified_termination",
    )
    assert turn["stop_confirmed_at"] is not None
    assert [r.content for r in ChatMessagePgRepository(engine).list_messages(chat_id)] == ["answer"]


def test_an_unverified_recovery_never_confirms_a_stop(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", first)
    repo.request_stop(chat_id, "t1", "u_one")
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_owner SET lease_expires_at = now() - interval '1 second' WHERE chat_id = :c"),
            {"c": chat_id},
        )
    second = repo.acquire_owner(chat_id, B, LEASE)
    assert repo.begin_quiesce(chat_id, B, second, SANDBOX)
    recovered = repo.recover(chat_id, B, second, SANDBOX, first, verified=False, reason="owner_lost")
    assert not recovered[0].stop_confirmed
    turn = repo.get_turn(chat_id, "t1")
    assert (turn["evidence"], turn["stop_confirmed_at"]) == ("unverified", None)
    assert repo.stop_state(chat_id, "t1") == "requested"


def test_the_sweep_claims_an_unconfirmed_request_with_backoff_and_skips_resolved_ones(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    _deliver(repo, chat_id, "t2", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    repo.request_stop(chat_id, "t2", "u_one")
    assert _done(repo, chat_id, "t2", generation, verified=True)
    claimed = repo.claim_unconfirmed_stops(10)
    assert [(c["turn_id"], c["attempts"]) for c in claimed] == [("t1", 0)]
    assert repo.claim_unconfirmed_stops(10) == []


def test_an_unconfirmed_request_is_listed_even_after_the_turn_ended(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    assert _done(repo, chat_id, "t1", generation, verified=False)
    listed = repo.list_turns(chat_id, [])
    assert [(t["turn_id"], t["stop_requested_at"] is not None) for t in listed] == [("t1", True)]
    assert repo.request_stop(chat_id, "t1", "u_one").state != STOP_STOPPED


def test_a_pending_quiesce_for_the_same_sandbox_is_resumed_and_another_one_is_not(repo, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    assert repo.begin_stop_quiesce(chat_id, A, generation, "t1", SANDBOX).begun
    assert repo.begin_stop_quiesce(chat_id, A, generation, "t1", SANDBOX).begun
    assert repo.begin_quiesce(chat_id, A, generation, "other-sbx")
    assert repo.begin_stop_quiesce(chat_id, A, generation, "t1", SANDBOX).reason == "quiescing"


def test_a_new_owner_adopts_a_pending_quiesce_for_the_same_sandbox_and_recovers(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", first)
    repo.request_stop(chat_id, "t1", "u_one")
    assert repo.begin_stop_quiesce(chat_id, A, first, "t1", SANDBOX).begun
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_owner SET lease_expires_at = now() - interval '1 second' WHERE chat_id = :c"),
            {"c": chat_id},
        )
    second = repo.acquire_owner(chat_id, B, LEASE)
    assert second == first + 1
    assert repo.get_owner(chat_id)["quiesce_generation"] == first
    assert repo.begin_stop_quiesce(chat_id, B, second, "t1", "other-sbx").reason in ("quiescing", "sandbox_mismatch")
    assert repo.begin_stop_quiesce(chat_id, B, second, "t1", SANDBOX).begun
    assert repo.get_owner(chat_id)["quiesce_generation"] == second
    recovered = repo.recover(
        chat_id, B, second, SANDBOX, second, verified=True, reason="stopped_with_previous", stop_turn_id="t1"
    )
    assert [r.turn_id for r in recovered] == ["t1"]
    turn = repo.get_turn(chat_id, "t1")
    assert (turn["outcome"], turn["exec_state"]) == ("stopped", "quiesced")
    assert turn["stop_confirmed_at"] is not None


def test_a_stop_request_is_unconfirmed_after_bounded_retries_and_later_proof_still_confirms_it(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    assert _done(repo, chat_id, "t1", generation, verified=False)
    for _ in range(chat_turns_pg.MAX_STOP_ATTEMPTS):
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_turns SET stop_signalled_at = now() - interval '1 day' WHERE chat_id = :c"),
                {"c": chat_id},
            )
        assert [c["turn_id"] for c in repo.claim_unconfirmed_stops(10)] == ["t1"]
        repo.record_stop_attempt(chat_id, "t1")
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_turns SET stop_signalled_at = now() - interval '1 day' WHERE chat_id = :c"),
            {"c": chat_id},
        )
    assert repo.claim_unconfirmed_stops(10) == []
    assert repo.stop_state(chat_id, "t1") == "unconfirmed"
    assert repo.request_stop(chat_id, "t1", "u_one").state == chat_turns_pg.STOP_UNCONFIRMED
    assert repo.get_turn(chat_id, "t1")["outcome"] == "stopped"
    assert _done(repo, chat_id, "t1", generation, verified=True)
    assert repo.stop_state(chat_id, "t1") == "confirmed"


def test_a_claim_alone_does_not_spend_an_attempt(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    for _ in range(chat_turns_pg.MAX_STOP_ATTEMPTS + 2):
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_turns SET stop_signalled_at = now() - interval '1 day' WHERE chat_id = :c"),
                {"c": chat_id},
            )
        assert [c["attempts"] for c in repo.claim_unconfirmed_stops(10)] == [0]
    assert repo.stop_state(chat_id, "t1") == "requested"
    repo.record_stop_attempt(chat_id, "t1")
    assert repo.get_turn(chat_id, "t1")["stop_signal_attempts"] == 1


def test_late_evidence_is_by_turn_identity_not_by_owner_and_only_for_ended_turns(repo, engine, chat_id):
    first = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", first)
    _deliver(repo, chat_id, "t2", first)
    repo.request_stop(chat_id, "t1", "u_one")
    assert _done(repo, chat_id, "t1", first, verified=False)
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_owner SET lease_expires_at = now() - interval '1 second' WHERE chat_id = :c"),
            {"c": chat_id},
        )
    assert repo.acquire_owner(chat_id, B, LEASE) == first + 1
    assert not repo.record_late_evidence(chat_id, "t2", evidence="verified", evidence_source="executor_end")
    assert repo.get_turn(chat_id, "t2")["evidence"] == "unknown"
    assert repo.record_late_evidence(chat_id, "t1", evidence="verified", evidence_source="executor_end")
    turn = repo.get_turn(chat_id, "t1")
    assert (turn["exec_state"], turn["evidence"], turn["outcome"]) == ("ended", "verified", "stopped")
    assert turn["stop_confirmed_at"] is not None
    assert repo.record_late_evidence(chat_id, "t1", evidence="unverified", evidence_source="done_unverified")
    assert repo.get_turn(chat_id, "t1")["evidence"] == "verified"


@pytest.mark.parametrize("source", ["x'); DROP TABLE chat_turns; --", "a" * 400, "executor_end"])
def test_a_crafted_evidence_source_is_bound_not_interpolated_and_normalized(repo, engine, chat_id, source):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    assert repo.record_done(
        chat_id, "t1", A, generation, evidence="verified", evidence_source=source, failure_reason=None
    )
    turn = repo.get_turn(chat_id, "t1")
    expected = source if source in chat_turns_pg.EVIDENCE_SOURCES else chat_turns_pg.UNKNOWN_EVIDENCE_SOURCE
    assert turn["evidence_source"] == expected and turn["stop_confirm_source"] == expected
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM chat_turns")).scalar_one() == 1


def test_a_request_older_than_the_expiry_is_unconfirmed_and_no_longer_swept(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "t1", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    assert repo.stop_state(chat_id, "t1") == "requested"
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_turns SET stop_requested_at = now() - interval '2 hours' WHERE chat_id = :c"),
            {"c": chat_id},
        )
    assert repo.stop_state(chat_id, "t1") == "unconfirmed"
    assert repo.claim_unconfirmed_stops(10) == []
    assert repo.list_turns(chat_id, [])[0]["stop_expired"] is True
    restarted = repo.request_stop(chat_id, "t1", "u_one")
    assert (restarted.state, restarted.created) == (chat_turns_pg.STOP_REQUESTED, True)
    assert repo.stop_state(chat_id, "t1") == "requested"
    assert _done(repo, chat_id, "t1", generation, verified=True)
    assert repo.stop_state(chat_id, "t1") == "confirmed"


def test_an_explicit_new_stop_restarts_the_bounded_cycle_for_an_open_turn_only(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    _deliver(repo, chat_id, "open", generation)
    _deliver(repo, chat_id, "done", generation)
    repo.request_stop(chat_id, "open", "u_one")
    repo.request_stop(chat_id, "done", "u_one")
    assert _done(repo, chat_id, "done", generation, verified=False)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE chat_turns SET stop_signal_attempts = :n, stop_requested_at = now() - interval '2 hours' "
                "WHERE chat_id = :c"
            ),
            {"n": chat_turns_pg.MAX_STOP_ATTEMPTS, "c": chat_id},
        )
    assert repo.stop_state(chat_id, "open") == "unconfirmed"
    assert repo.request_stop(chat_id, "done", "u_two").state == chat_turns_pg.STOP_UNCONFIRMED
    restarted = repo.request_stop(chat_id, "open", "u_two")
    assert (restarted.state, restarted.created) == (chat_turns_pg.STOP_REQUESTED, True)
    turn = repo.get_turn(chat_id, "open")
    assert turn["stop_signal_attempts"] == 0 and turn["stop_requested_by"] == "u_two"
    assert repo.stop_state(chat_id, "open") == "requested"
    assert [c["turn_id"] for c in repo.claim_unconfirmed_stops(10)] == ["open"]


def test_unresolved_stops_are_those_neither_confirmed_exhausted_nor_expired(repo, engine, chat_id):
    generation = repo.acquire_owner(chat_id, A, LEASE)
    assert repo.has_unresolved_stops(chat_id) is False
    _deliver(repo, chat_id, "t1", generation)
    repo.request_stop(chat_id, "t1", "u_one")
    assert repo.has_unresolved_stops(chat_id) is True
    assert _done(repo, chat_id, "t1", generation, verified=False)
    assert repo.has_unresolved_stops(chat_id) is True
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_turns SET stop_signal_attempts = :n WHERE chat_id = :c"),
            {"n": chat_turns_pg.MAX_STOP_ATTEMPTS, "c": chat_id},
        )
    assert repo.has_unresolved_stops(chat_id) is False
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE chat_turns SET stop_signal_attempts = 0 WHERE chat_id = :c"), {"c": chat_id})
    assert repo.has_unresolved_stops(chat_id) is True
    assert _done(repo, chat_id, "t1", generation, verified=True)
    assert repo.has_unresolved_stops(chat_id) is False
