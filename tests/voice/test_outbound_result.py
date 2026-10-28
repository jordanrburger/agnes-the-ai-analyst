from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from src.voice import outbound, outbound_result
from src.voice.outbound_result import build_result, compute_costs, validated_quotes

CHUNKS = [
    {"seq": 0, "speaker": "caller", "text": "We open at eight."},
    {"seq": 1, "speaker": "agent", "text": "Thank you."},
]


def row(**over) -> dict:
    values = {
        "id": "call-1",
        "state": "done",
        "created_at": datetime.now(UTC),
        "call_seconds": 0,
        "twilio_call_sid": None,
        "result": {"outcome": "answered"},
        "summary_cost_usd": None,
        "answered_at": None,
        "provider_status": "completed",
        "questions": ["When do you open?"],
    }
    values.update(over)
    return values


@pytest.fixture(autouse=True)
def _no_twilio(monkeypatch):
    monkeypatch.setattr(outbound, "_client", lambda: None)
    monkeypatch.setattr(outbound_result, "summary_cost", lambda r, conn=None: None)


def test_a_quote_from_the_first_chunk_is_kept():
    kept = validated_quotes([{"chunk": 0, "text": "open at eight"}], CHUNKS)
    assert [(q["chunk_id"], q["start"]) for q in kept] == [(0, 3)]
    assert validated_quotes([{"chunk": None, "text": "open"}, {"chunk": True, "text": "open"}], CHUNKS) == []


def test_an_unknown_result_model_cost_is_not_treated_as_zero_and_blocks_finality(monkeypatch):
    monkeypatch.setattr(outbound_result, "summary_cost", lambda r, conn=None: None)
    costs = compute_costs(row(), None, llm_called=True)
    assert costs.summary is None and costs.final is False and costs.total() is None
    monkeypatch.setattr(outbound_result, "summary_cost", lambda r, conn=None: Decimal(0))
    assert compute_costs(row(), None, llm_called=True).final is False
    monkeypatch.setattr(outbound_result, "summary_cost", lambda r, conn=None: Decimal("0.004"))
    known = compute_costs(row(), None, llm_called=True)
    assert known.summary == Decimal("0.004") and known.final is True and known.total() == Decimal("0.004")


def test_a_call_that_used_no_result_model_has_a_known_zero_summary_cost():
    costs = compute_costs(row(result=None), None)
    assert costs.summary == Decimal(0) and costs.final is True
    assert compute_costs(row(), None, llm_called=False).final is True


@pytest.mark.parametrize(
    "over", [{"provider_status": "completed"}, {"provider_status": "in-progress", "stop_reason": "time_limit"}]
)
def test_a_finished_call_with_no_callee_speech_is_not_reported_as_no_answer(over):
    result = build_result(row(**over), None, [CHUNKS[1]])
    assert result["outcome"] == "unknown" and result["processing_failed"] is True


def test_a_timed_out_ring_is_no_answer_only_when_nobody_answered():
    unanswered = row(provider_status="canceled", stop_reason="timeout_canceled", call_seconds=None)
    assert build_result(unanswered, None, [])["outcome"] == "no_answer"
    answered = row(provider_status="canceled", stop_reason="timeout_canceled", answered_at=datetime.now(UTC))
    assert build_result(answered, None, [])["outcome"] == "unknown"
    talked = row(provider_status="completed", stop_reason="timeout_canceled", call_seconds=42)
    assert build_result(talked, None, [])["outcome"] != "no_answer"
    assert build_result(row(provider_status="busy"), None, [])["outcome"] == "busy"


def test_a_recorded_result_model_charge_is_counted_even_when_the_result_was_never_published(monkeypatch):
    monkeypatch.setattr(outbound_result, "summary_cost", lambda r, conn=None: Decimal("0.003"))
    costs = compute_costs(row(result=None), None)
    assert costs.summary == Decimal("0.003")
    monkeypatch.setattr(outbound_result, "summary_cost", lambda r, conn=None: Decimal(0))
    assert compute_costs(row(result=None, model_attempts_started=1, model_attempts_finished=1), None).summary is None


def test_the_day_old_estimate_uses_the_reserved_allowance_for_an_unknown_result_model_cost():
    costs = outbound_result.Costs(Decimal(0), Decimal("0.1"), "USD", None, False)
    estimate = outbound_result.estimate_total(row(reserved_usd=Decimal(5), call_seconds=60), costs)
    assert estimate == Decimal("0.1") + outbound.SUMMARY_ALLOWANCE_USD


def test_a_result_model_attempt_in_flight_makes_the_summary_cost_unknown_until_it_finishes_or_ages_out(monkeypatch):
    monkeypatch.setattr(outbound_result, "summary_cost", lambda r, conn=None: Decimal("0.003"))
    now = datetime.now(UTC)
    running = row(result=None, model_attempts_started=2, model_attempts_finished=1, model_last_started_at=now)
    assert compute_costs(running, None).summary is None
    aged = {**running, "model_last_started_at": now - timedelta(minutes=11)}
    assert compute_costs(aged, None).summary == Decimal("0.003")
    done = {**running, "model_attempts_finished": 2}
    assert compute_costs(done, None).summary == Decimal("0.003")


def test_a_stored_summary_cost_never_hides_a_newer_ledger_charge_or_a_running_attempt(monkeypatch):
    now = datetime.now(UTC)
    stored = row(result=None, summary_cost_usd=Decimal("0.003"), model_attempts_started=1, model_attempts_finished=1)
    monkeypatch.setattr(outbound_result, "summary_cost", lambda r, conn=None: Decimal("0.007"))
    assert compute_costs(stored, None).summary == Decimal("0.007")
    running = {**stored, "model_attempts_started": 2, "model_last_started_at": now}
    assert compute_costs(running, None).summary is None


@pytest.mark.parametrize("price", ["-0.0200", "-0.0000"])
def test_a_zero_second_call_with_a_sid_is_priced_from_twilio_and_never_assumed_free(monkeypatch, price):
    class Twilio:
        def get_call(self, sid):
            return {"Price": price, "PriceUnit": "USD"}

    monkeypatch.setattr(outbound, "_client", lambda: Twilio())
    monkeypatch.setattr(outbound_result, "summary_cost", lambda r, conn=None: Decimal(0))
    costs = compute_costs(row(call_seconds=0, twilio_call_sid="CA" + "a" * 32, result=None), None)
    assert costs.twilio == Decimal(price).copy_abs() and costs.final is True
    monkeypatch.setattr(outbound, "_client", lambda: None)
    unknown = compute_costs(row(call_seconds=0, twilio_call_sid="CA" + "a" * 32, result=None), None)
    assert unknown.twilio is None and unknown.final is False


def _verdict(monkeypatch, **verdict):
    monkeypatch.setattr(outbound_result, "classify", lambda r, c: verdict)


def test_a_clear_refusal_is_a_declined_result_with_its_reason_and_no_invented_answers(monkeypatch):
    _verdict(monkeypatch, conversation_outcome="declined", decline_reason="not_now", summary="", quotes=[])
    result = build_result(row(), None, CHUNKS)
    assert result["outcome"] == "declined" and result["reason"] == "not_now"
    assert result["summary"] == "The person could not talk now." and result["quotes"] == []


def test_a_declined_result_drops_the_models_summary_and_keeps_only_verbatim_callee_quotes(monkeypatch):
    _verdict(
        monkeypatch,
        conversation_outcome="declined",
        decline_reason="refused",
        summary="Delivery is Friday.",
        quotes=[{"chunk": 0, "text": "We open at eight."}, {"chunk": 0, "text": "Delivery is Friday."}],
    )
    result = build_result(row(), None, CHUNKS)
    assert result["summary"] == "The person declined the call."
    assert [q["text"] for q in result["quotes"]] == ["We open at eight."]


def test_words_captured_before_the_stream_are_stored_once_and_make_a_refusal_declined_not_unknown(monkeypatch):
    import asyncio

    from src.voice import session as session_module
    from src.voice.session import VoiceSession

    stored = []
    monkeypatch.setattr(session_module, "append_transcript", lambda *a, **k: stored.append(a))
    s = VoiceSession.__new__(VoiceSession)
    s._heard = "Nechci s vámi mluvit."
    s._answer = ""
    s.call_id = "c1"
    s._seq = 0
    asyncio.run(s._persist_opening_heard())
    assert len(stored) == 1 and stored[0][1:3] == (0, "caller") and "Nechci s vámi mluvit." in stored[0][3]
    assert s._seq == 1
    chunks = [{"seq": a[1], "speaker": a[2], "text": a[3]} for a in stored]
    _verdict(monkeypatch, conversation_outcome="declined", decline_reason="refused", summary="", quotes=[])
    result = build_result(row(), None, chunks)
    assert result["outcome"] == "declined" and result["reason"] == "refused"
    s._heard = "  "
    asyncio.run(s._persist_opening_heard())
    assert len(stored) == 1


@pytest.mark.parametrize(
    ("language", "reason", "expected"),
    [
        ("cs", "not_now", "Volaný teď nemohl mluvit."),
        ("cs", "refused", "Volaný hovor odmítl."),
        ("en", "not_now", "The person could not talk now."),
        ("en", "refused", "The person declined the call."),
    ],
)
def test_the_decline_summary_is_a_fixed_line_in_the_language_of_the_call(monkeypatch, language, reason, expected):
    _verdict(monkeypatch, conversation_outcome="declined", decline_reason=reason, summary="x", quotes=[])
    result = build_result(row(language=language), None, CHUNKS)
    assert result["summary"] == expected and result["reason"] == reason


def test_a_decline_with_an_unknown_reason_keeps_the_outcome_and_drops_the_reason(monkeypatch):
    _verdict(monkeypatch, conversation_outcome="declined", decline_reason="whatever", summary="", quotes=[])
    result = build_result(row(), None, CHUNKS)
    assert result["outcome"] == "declined" and result["reason"] is None


def test_silence_or_a_hang_up_with_no_callee_speech_is_never_declined():
    result = build_result(row(provider_status="completed"), None, [CHUNKS[1]])
    assert result["outcome"] != "declined" and "reason" not in result


def test_declined_is_a_contract_outcome_and_the_classifier_may_return_it():
    from src.workflows.contracts import PHONE_OUTCOMES

    assert "declined" in PHONE_OUTCOMES and "declined" in outbound_result.CONVERSATION_OUTCOMES
    assert outbound_result.CLASSIFY_SCHEMA["properties"]["decline_reason"]["enum"] == ["none", "not_now", "refused"]


@pytest.mark.parametrize("where", ["row", "voice"])
def test_a_callee_who_stayed_silent_until_the_agent_ended_the_call_is_no_answer_not_a_failed_summary(where):
    over = {"stop_reason": "silence"} if where == "row" else {}
    voice = {"end_reason": "silence"} if where == "voice" else None
    result = build_result(row(provider_status="completed", **over), voice, [CHUNKS[1]])
    assert result["outcome"] == "no_answer" and result["processing_failed"] is False
    assert build_result(row(provider_status="completed", **over), voice, [])["outcome"] == "no_answer"
