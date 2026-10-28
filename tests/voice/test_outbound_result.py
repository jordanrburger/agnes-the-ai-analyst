from __future__ import annotations

from datetime import UTC, datetime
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


def test_a_quote_from_the_first_chunk_is_kept():
    kept = validated_quotes([{"chunk": 0, "text": "open at eight"}], CHUNKS)
    assert [(q["chunk_id"], q["start"]) for q in kept] == [(0, 3)]
    assert validated_quotes([{"chunk": None, "text": "open"}, {"chunk": True, "text": "open"}], CHUNKS) == []


def test_an_unknown_result_model_cost_is_not_treated_as_zero_and_blocks_finality(monkeypatch):
    monkeypatch.setattr(outbound_result, "summary_cost", lambda r: None)
    costs = compute_costs(row(), None, llm_called=True)
    assert costs.summary is None and costs.final is False and costs.total() is None
    monkeypatch.setattr(outbound_result, "summary_cost", lambda r: Decimal(0))
    assert compute_costs(row(), None, llm_called=True).final is False
    monkeypatch.setattr(outbound_result, "summary_cost", lambda r: Decimal("0.004"))
    known = compute_costs(row(), None, llm_called=True)
    assert known.summary == Decimal("0.004") and known.final is True and known.total() == Decimal("0.004")


def test_a_call_that_used_no_result_model_has_a_known_zero_summary_cost():
    costs = compute_costs(row(result=None), None)
    assert costs.summary == Decimal(0) and costs.final is True
    assert compute_costs(row(), None, llm_called=False).final is True


@pytest.mark.parametrize("provider", ["completed", "time_limit"])
def test_a_finished_call_with_no_callee_speech_is_not_reported_as_no_answer(provider):
    result = build_result(row(provider_status=provider), None, [CHUNKS[1]])
    assert result["outcome"] == "unknown" and result["processing_failed"] is True


def test_a_timed_out_ring_is_no_answer_only_when_nobody_answered():
    assert build_result(row(provider_status="timeout_canceled"), None, [])["outcome"] == "no_answer"
    answered = build_result(row(provider_status="timeout_canceled", answered_at=datetime.now(UTC)), None, [])
    assert answered["outcome"] == "unknown"
    assert build_result(row(provider_status="busy"), None, [])["outcome"] == "busy"
