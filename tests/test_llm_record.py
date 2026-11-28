"""``LlmCallRecord`` — the one shape both sinks (span, ledger) consume."""

from __future__ import annotations

import pytest

from src.llm_pricing import DEFAULT_PRICE, call_cost_usd
from src.observability.llm_context import LlmCallContext
from src.observability.llm_record import (
    build_record,
    usage_from_anthropic,
    usage_from_openai,
)

_USAGE = {"input_tokens": 1000, "output_tokens": 100, "cache_read_tokens": 5000, "cache_creation_tokens": 200}


def test_an_unknown_model_prices_at_the_default_and_says_so():
    rec = build_record(
        kind="generation",
        context=LlmCallContext(),
        provider="openai_compat",
        upstream="openai_compat",
        model_requested="mystery-9",
        model_response=None,
        usage=_USAGE,
        latency_ms=1,
        status="ok",
    )
    assert rec.priced_as["price_key"] == "default"
    assert rec.priced_as["input_per_mtok"] == DEFAULT_PRICE.input_per_mtok


def test_batch_pricing_halves_every_term():
    rec = build_record(
        kind="generation",
        context=LlmCallContext(),
        provider="anthropic",
        upstream="anthropic",
        model_requested="claude-haiku-4-5",
        model_response=None,
        usage=_USAGE,
        latency_ms=None,
        status="ok",
        batch=True,
    )
    assert rec.priced_as["batch_multiplier"] == 0.5
    assert rec.cost_usd == round(call_cost_usd(model="claude-haiku-4-5", batch=True, **_USAGE), 6)


def test_one_hour_cache_writes_are_priced_at_twice_the_input_rate():
    usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_creation_tokens": 1_000_000}
    common = dict(
        kind="generation",
        context=LlmCallContext(),
        provider="anthropic",
        upstream="vertex",
        model_requested="claude-opus-5-5",
        model_response=None,
        latency_ms=1,
        status="ok",
    )
    five_minutes = build_record(usage=usage, **common)
    one_hour = build_record(usage={**usage, "cache_creation_1h_tokens": 1_000_000}, **common)
    assert five_minutes.cost_usd == 5.0
    assert one_hour.cost_usd == 8.0
    assert one_hour.priced_as["cache_write_1h_tokens"] == 1_000_000


def test_usage_from_anthropic_reads_the_cache_fields():
    class _U:
        input_tokens = 10
        output_tokens = 3
        cache_read_input_tokens = 70
        cache_creation_input_tokens = 4

    assert usage_from_anthropic(_U()) == {
        "input_tokens": 10,
        "output_tokens": 3,
        "cache_read_tokens": 70,
        "cache_creation_tokens": 4,
    }
    assert usage_from_anthropic(None) == {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
    }


def test_usage_from_openai_splits_cached_prompt_tokens():
    class _Details:
        cached_tokens = 30

    class _U:
        prompt_tokens = 100
        completion_tokens = 9
        prompt_tokens_details = _Details()

    assert usage_from_openai(_U()) == {
        "input_tokens": 70,
        "output_tokens": 9,
        "cache_read_tokens": 30,
        "cache_creation_tokens": 0,
    }

    class _Plain:
        prompt_tokens = 5
        completion_tokens = 1

    assert usage_from_openai(_Plain())["input_tokens"] == 5

    reasoning_apart = {
        "prompt_tokens": 6,
        "completion_tokens": 5,
        "total_tokens": 164,
        "completion_tokens_details": {"reasoning_tokens": 153},
    }
    assert usage_from_openai(reasoning_apart)["output_tokens"] == 158
    assert usage_from_openai({**reasoning_apart, "completion_tokens": 158})["output_tokens"] == 158


# ---------------------------------------------------------------------------
# The ledger sink — Postgres-only by construction, never fails the call
# ---------------------------------------------------------------------------


def test_record_call_is_a_silent_noop_on_duckdb(monkeypatch):
    import src.repositories as repos
    from src.observability import llm_ledger

    monkeypatch.setattr(repos, "use_pg", lambda: False)
    calls = []
    monkeypatch.setattr(repos, "llm_calls_repo", lambda: calls.append("repo"), raising=False)
    rec = build_record(
        kind="generation",
        context=LlmCallContext(),
        provider="anthropic",
        upstream="anthropic",
        model_requested="m",
        model_response=None,
        usage=_USAGE,
        latency_ms=1,
        status="ok",
    )
    llm_ledger.record_call(rec)
    assert calls == []


def test_record_call_inserts_one_row_when_the_repo_exists(monkeypatch):
    import src.repositories as repos
    from src.observability import llm_ledger

    captured: list[list[dict]] = []

    class _Repo:
        def insert_batch(self, rows):
            captured.append([dict(r) for r in rows])
            return len(captured[-1])

    monkeypatch.setattr(repos, "use_pg", lambda: True)
    monkeypatch.setattr(repos, "llm_calls_repo", lambda: _Repo(), raising=False)
    rec = build_record(
        kind="generation",
        context=LlmCallContext(purpose="p"),
        provider="anthropic",
        upstream="anthropic",
        model_requested="m",
        model_response=None,
        usage=_USAGE,
        latency_ms=1,
        status="ok",
    )
    llm_ledger.record_call(rec)
    assert captured == [[rec.to_row()]]


def test_record_call_swallows_a_failing_repo(monkeypatch):
    import src.repositories as repos
    from src.observability import llm_ledger

    attempts = []

    class _Boom:
        def insert_batch(self, rows):
            attempts.append(rows)
            raise RuntimeError("db down")

    monkeypatch.setattr(repos, "use_pg", lambda: True)
    monkeypatch.setattr(repos, "llm_calls_repo", lambda: _Boom(), raising=False)
    rec = build_record(
        kind="generation",
        context=LlmCallContext(),
        provider="anthropic",
        upstream="anthropic",
        model_requested="m",
        model_response=None,
        usage=None,
        latency_ms=1,
        status="ok",
    )
    llm_ledger.record_call(rec)
    assert attempts == [[rec.to_row()]]


@pytest.mark.parametrize(
    ("status", "stream_complete", "reported_output", "expected_output", "expected_estimate"),
    [
        ("incomplete", False, 8, 331, True),
        ("ok", True, 8, 8, False),
        ("incomplete", False, 900, 900, False),
    ],
)
def test_a_cut_stream_prices_the_streamed_text_and_says_the_count_is_an_estimate(
    status, stream_complete, reported_output, expected_output, expected_estimate
):
    usage = {"input_tokens": 20, "output_tokens": reported_output, "cache_read_tokens": 0, "cache_creation_tokens": 0}
    rec = build_record(
        kind="completion",
        context=LlmCallContext(),
        provider="anthropic",
        upstream="anthropic",
        model_requested="claude-sonnet-4-5",
        model_response=None,
        usage=usage,
        latency_ms=1,
        status=status,
        completion_chars=1326,
        stream_complete=stream_complete,
    )
    assert rec.output_tokens == expected_output
    assert rec.priced_as.get("output_tokens_estimated", False) is expected_estimate
    assert rec.cost_usd == round(
        call_cost_usd(model="claude-sonnet-4-5", **{**usage, "output_tokens": expected_output}), 6
    )
