from __future__ import annotations

import json

import pytest

from app.api.broker_answer_cap import (
    MIN_ANSWER_TOKENS,
    OPENAI_COMPLETIONS_WIRE,
    AnswerUnaffordable,
    cap_body,
)

OPUS = "claude-opus-5-5"


def _body(**over) -> bytes:
    return json.dumps(
        {"model": OPUS, "max_tokens": 128_000, "messages": [{"role": "user", "content": "hi"}], **over}
    ).encode()


def test_an_answer_is_cut_to_what_the_budget_has_left():
    capped = cap_body(_body(), (0.5, 0.0), OPUS)
    sent = json.loads(capped.body)
    assert capped.max_tokens == sent["max_tokens"]
    assert 24_000 < sent["max_tokens"] < 25_000
    assert sent["messages"] == [{"role": "user", "content": "hi"}]


def test_a_request_the_budget_covers_is_forwarded_as_sent():
    body = _body(max_tokens=2_000)
    capped = cap_body(body, (10.0, 1.0), OPUS)
    assert capped.body == body and capped.max_tokens is None


def test_no_budget_leaves_the_request_alone():
    body = _body()
    assert cap_body(body, None, OPUS).body == body


def test_a_remainder_that_cannot_pay_for_a_short_answer_refuses_the_call():
    with pytest.raises(AnswerUnaffordable):
        cap_body(_body(), (0.5, 0.5 - MIN_ANSWER_TOKENS * 20 / 1_000_000 / 2), OPUS)


def test_the_input_counts_against_what_is_left():
    small = cap_body(_body(), (0.5, 0.1), OPUS).max_tokens
    long_text = "x" * 40_000
    large = cap_body(_body(messages=[{"role": "user", "content": long_text}]), (0.5, 0.1), OPUS).max_tokens
    assert small is not None and large is not None and large < small


def test_a_thinking_budget_stays_below_the_cut_answer():
    capped = cap_body(_body(thinking={"type": "enabled", "budget_tokens": 64_000}), (0.1, 0.0), "claude-haiku-4-5")
    sent = json.loads(capped.body)
    assert sent["thinking"]["budget_tokens"] == sent["max_tokens"] - MIN_ANSWER_TOKENS


def test_the_openai_wire_caps_its_own_field():
    body = json.dumps({"model": "gpt-5", "messages": [{"role": "user", "content": "hi"}]}).encode()
    sent = json.loads(cap_body(body, (0.5, 0.0), "gpt-5", OPENAI_COMPLETIONS_WIRE, external_rates=True).body)
    assert sent["max_completion_tokens"] > MIN_ANSWER_TOKENS


def _priced(tokens: int, answer: int, *, warm: int = 0) -> float:
    return (warm * 0.2 + (tokens - warm) * 5.0 + answer * 20.0) / 1_000_000


def _cached_text(chars: int) -> bytes:
    block = {"type": "text", "text": "a" * chars, "cache_control": {"type": "ephemeral"}}
    return _body(max_tokens=64_000, messages=[{"role": "user", "content": [block]}])


def test_a_call_whose_input_tokenizes_densely_stays_within_the_budget():
    body = _cached_text(11_309)
    exact = cap_body(body, (0.08, 0.0), OPUS, input_tokens=3_573).max_tokens
    by_size = cap_body(body, (0.08, 0.0), OPUS).max_tokens
    old_estimate = -(-11_309 // 4)
    old_cap = int((0.08 - old_estimate * 5.0 / 1_000_000) * 1_000_000 / 20.0)
    assert _priced(3_573, old_cap) > 0.08
    assert exact is not None and _priced(3_573, exact) <= 0.08
    assert by_size is not None and by_size < exact and _priced(3_573, by_size) <= 0.08


def test_new_text_after_the_cached_prefix_is_priced_as_a_cache_write():
    body = _cached_text(50_000)
    warm_cap = cap_body(body, (1.0, 0.2), OPUS, input_tokens=50_000, warm_tokens=40_000).max_tokens
    cold_cap = cap_body(body, (1.0, 0.2), OPUS, input_tokens=50_000).max_tokens
    assert warm_cap is not None and cold_cap is not None and cold_cap < warm_cap
    assert _priced(50_000, warm_cap, warm=40_000) <= 0.8


def _cap(body: bytes, state, count):
    import asyncio

    from app.api import broker

    return asyncio.run(broker._capped_to_run_budget({"session_id": "s1"}, body, state, OPUS, count=count))


def test_the_broker_counts_the_input_only_when_the_budget_binds(monkeypatch):

    calls: list[int] = []

    async def count():
        calls.append(1)
        return 3_573

    roomy = _body(max_tokens=2_000)
    assert _cap(roomy, (10.0, 0.0), count).body == roomy
    assert calls == []
    tight = _cap(_cached_text(11_309), (0.08, 0.0), count)
    assert calls == [1]
    assert tight.max_tokens == cap_body(_cached_text(11_309), (0.08, 0.0), OPUS, input_tokens=3_573).max_tokens


def test_without_a_count_the_broker_caps_by_size_and_refuses_what_it_cannot_pay(monkeypatch):
    from fastapi import HTTPException

    from app.api import broker

    monkeypatch.setattr(broker, "mark_budget_refused", lambda session, code: None)

    async def unavailable():
        return None

    by_size = _cap(_cached_text(11_309), (0.08, 0.0), unavailable)
    assert by_size.max_tokens == cap_body(_cached_text(11_309), (0.08, 0.0), OPUS).max_tokens
    with pytest.raises(HTTPException) as refused:
        _cap(_cached_text(11_309), (0.08, 0.0675), unavailable)
    assert refused.value.status_code == 429


def test_a_completion_leaves_its_cached_prefix_for_the_next_call_of_the_same_model():
    from app.api.broker_agent_policy import cached_prefix_tokens, record_cache_prefix
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    record_cache_prefix("s1", OPUS, {"cache_read_tokens": 30_000, "cache_creation_tokens": 4_000})
    assert cached_prefix_tokens("s1", OPUS) == 34_000
    assert cached_prefix_tokens("s1", "claude-haiku-5-5") == 0
    record_cache_prefix("s1", OPUS, {"cache_read_tokens": 0, "cache_creation_tokens": 0})
    assert cached_prefix_tokens("s1", OPUS) == 0
    reset_coordination_for_tests()


def test_a_recorded_cached_prefix_never_discounts_the_cap_of_a_changed_request():
    from app.api.broker_agent_policy import record_cache_prefix
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    record_cache_prefix("s1", OPUS, {"cache_read_tokens": 40_000, "cache_creation_tokens": 0})

    async def count():
        return 50_000

    body = _cached_text(50_000)
    capped = _cap(body, (1.0, 0.2), count)
    reset_coordination_for_tests()
    assert capped.max_tokens == cap_body(body, (1.0, 0.2), OPUS, input_tokens=50_000).max_tokens
