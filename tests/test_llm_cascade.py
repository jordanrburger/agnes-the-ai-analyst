import threading

import pytest

from connectors.llm import cascade as cascade_module
from connectors.llm import fallback as fallback_module
from connectors.llm.cascade import CascadeExtractor
from connectors.llm.exceptions import (
    LLMAuthError,
    LLMFormatError,
    LLMModelNotFoundError,
    LLMQuotaExhaustedError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMTimeoutError,
    LLMTruncatedError,
    LLMUpstreamError,
)
from connectors.llm.fallback import FallbackExtractor
from src.observability import llm_tracing, trace_generation


class FakeExtractor:
    def __init__(self, model, answer=None, error=None, usage=None, clock=None, takes=0.0):
        self._model = model
        self.answer = answer
        self.error = error
        self.usage = usage
        self.clock = clock
        self.takes = takes
        self.calls = []
        self.last_usage = None

    def extract_json(
        self,
        prompt,
        max_tokens,
        json_schema,
        schema_name,
        system=None,
        *,
        timeout_s=None,
        max_attempts=None,
        before_attempt=None,
    ):
        self.calls.append(
            {
                "prompt": prompt,
                "max_tokens": max_tokens,
                "system": system,
                "timeout_s": timeout_s,
                "max_attempts": max_attempts,
                "before_attempt": before_attempt,
            }
        )
        if self.clock is not None:
            self.clock.now += self.takes
        self.last_usage = dict(self.usage) if self.usage is not None else None
        if self.error is not None:
            raise self.error
        return self.answer


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def call(extractor, **kwargs):
    return extractor.extract_json("p", 100, {"type": "object"}, "S", **kwargs)


def test_cascade_returns_primary_answer_when_it_passes():
    primary = FakeExtractor("small", answer={"a": 1})
    secondary = FakeExtractor("big", answer={"a": 2})
    assert call(CascadeExtractor(primary, secondary)) == {"a": 1}
    assert secondary.calls == []


@pytest.mark.parametrize("error", [LLMFormatError("x"), LLMTruncatedError("x"), LLMRefusalError("x")])
def test_cascade_reruns_on_format_error_and_refusal(error):
    primary = FakeExtractor("small", error=error)
    secondary = FakeExtractor("big", answer={"a": 2})
    cascade = CascadeExtractor(primary, secondary)
    assert call(cascade, system="rules", max_attempts=2) == {"a": 2}
    assert secondary.calls[0]["system"] == "rules"
    assert secondary.calls[0]["max_attempts"] == 2
    assert secondary.calls[0]["max_tokens"] == 100


def test_cascade_does_not_rerun_on_rate_limit():
    primary = FakeExtractor("small", error=LLMRateLimitError("slow"))
    secondary = FakeExtractor("big", answer={"a": 2})
    with pytest.raises(LLMRateLimitError):
        call(CascadeExtractor(primary, secondary))
    assert secondary.calls == []


def test_cascade_does_not_check_the_secondary_answer():
    primary = FakeExtractor("small", error=LLMFormatError("x"))
    secondary = FakeExtractor("big", error=LLMRefusalError("no"))
    with pytest.raises(LLMRefusalError):
        call(CascadeExtractor(primary, secondary))
    assert len(secondary.calls) == 1


def test_cascade_passes_remaining_timeout(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(cascade_module.time, "monotonic", clock)
    primary = FakeExtractor("small", error=LLMFormatError("x"), clock=clock, takes=3.0)
    secondary = FakeExtractor("big", answer={"a": 2})
    call(CascadeExtractor(primary, secondary), timeout_s=10)
    assert primary.calls[0]["timeout_s"] == 10
    assert secondary.calls[0]["timeout_s"] <= 7


def test_cascade_raises_timeout_when_nothing_is_left(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(cascade_module.time, "monotonic", clock)
    primary = FakeExtractor("small", error=LLMFormatError("x"), clock=clock, takes=10.0)
    secondary = FakeExtractor("big", answer={"a": 2})
    with pytest.raises(LLMTimeoutError):
        call(CascadeExtractor(primary, secondary), timeout_s=10)
    assert secondary.calls == []


def test_cascade_passes_no_timeout_when_none_given():
    primary = FakeExtractor("small", error=LLMFormatError("x"))
    secondary = FakeExtractor("big", answer={"a": 2})
    call(CascadeExtractor(primary, secondary))
    assert secondary.calls[0]["timeout_s"] is None


def test_cascade_sums_last_usage():
    primary = FakeExtractor("small", error=LLMFormatError("x"), usage={"input_tokens": 10, "output_tokens": 5})
    secondary = FakeExtractor("big", answer={"a": 2}, usage={"input_tokens": 30, "cache_read_input_tokens": 4})
    cascade = CascadeExtractor(primary, secondary)
    call(cascade)
    assert cascade.last_usage["input_tokens"] == 40
    assert cascade.last_usage["output_tokens"] == 5
    assert cascade.last_usage["cache_read_input_tokens"] == 4


def test_cascade_last_usage_equals_primary_when_not_escalated():
    primary = FakeExtractor("small", answer={"a": 1}, usage={"input_tokens": 10, "output_tokens": 5})
    secondary = FakeExtractor("big", answer={"a": 2}, usage={"input_tokens": 30})
    cascade = CascadeExtractor(primary, secondary)
    call(cascade)
    assert cascade.last_usage == {"input_tokens": 10, "output_tokens": 5}


def test_cascade_delegates_private_model():
    primary = FakeExtractor("small")
    secondary = FakeExtractor("big")
    assert CascadeExtractor(primary, secondary)._model == "small"


class TracedExtractor(FakeExtractor):
    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, **kwargs):
        with trace_generation(provider="anthropic", model=self._model):
            return super().extract_json(prompt, max_tokens, json_schema, schema_name, system, **kwargs)


def _unbuildable():
    raise ValueError("ai.provider is required")


@pytest.mark.parametrize(
    "error",
    [LLMUpstreamError("500"), LLMModelNotFoundError("404"), LLMRateLimitError("429"), LLMQuotaExhaustedError("spent")],
)
def test_fallback_answers_a_failed_call_as_its_own_ledger_row(monkeypatch, error):
    records = []
    monkeypatch.setattr(llm_tracing, "record_call", records.append)
    chain = TracedExtractor("small", error=error, usage={"input_tokens": 10})
    spare = TracedExtractor("spare", answer={"a": 2}, usage={"input_tokens": 30})
    extractor = FallbackExtractor(chain, [("broken", _unbuildable), ("spare", lambda: spare)])
    assert call(extractor, system="rules") == {"a": 2}
    assert [(r.model_requested, r.status, r.route_hop) for r in records] == [
        ("small", "error", None),
        ("spare", "ok", "fallback"),
    ]
    assert spare.calls[0]["system"] == "rules"
    assert (extractor.model, extractor.last_usage) == ("spare", {"input_tokens": 40})


@pytest.mark.parametrize("error", [LLMTimeoutError("slow"), LLMAuthError("key"), LLMFormatError("bad")])
def test_fallback_leaves_other_failures_alone(error):
    spare = FakeExtractor("spare", answer={"a": 2})
    with pytest.raises(type(error)):
        call(FallbackExtractor(FakeExtractor("small", error=error), [("spare", lambda: spare)]))
    assert spare.calls == []


def test_fallback_raises_timeout_when_nothing_is_left(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(fallback_module.time, "monotonic", clock)
    chain = FakeExtractor("small", error=LLMUpstreamError("500"), clock=clock, takes=10.0)
    spare = FakeExtractor("spare", answer={"a": 2})
    with pytest.raises(LLMTimeoutError) as raised:
        call(FallbackExtractor(chain, [("spare", lambda: spare)]), timeout_s=10)
    assert type(raised.value) is LLMTimeoutError
    assert isinstance(raised.value.__cause__, LLMUpstreamError)
    assert spare.calls == []


@pytest.mark.parametrize(("error", "chain_calls"), [(LLMModelNotFoundError("404"), 1), (LLMRateLimitError("429"), 2)])
def test_only_a_permanent_failure_sends_later_calls_straight_to_the_fallback(error, chain_calls):
    chain = FakeExtractor("small", error=error)
    spare = FakeExtractor("spare", answer={"a": 2})
    extractor = FallbackExtractor(chain, [("spare", lambda: spare)])
    call(extractor)
    call(extractor)
    assert (len(chain.calls), len(spare.calls)) == (chain_calls, 2)


def test_a_failed_cascade_model_does_not_retire_the_route_model():
    route = FakeExtractor("small", error=LLMFormatError("bad"))
    stronger = FakeExtractor("big", error=LLMModelNotFoundError("404"))
    spare = FakeExtractor("spare", answer={"a": 2}, usage={"input_tokens": 30})
    extractor = FallbackExtractor(CascadeExtractor(route, stronger), [("spare", lambda: spare)])
    call(extractor)
    route.error, route.answer = None, {"a": 1}
    assert call(extractor) == {"a": 1}
    assert (len(route.calls), extractor.model) == (2, "small")


def test_concurrent_calls_keep_their_own_answering_model_and_usage():
    answered, other_done = threading.Event(), threading.Event()

    class Chain(FakeExtractor):
        def extract_json(self, prompt, *args, **kwargs):
            self.error = LLMUpstreamError("500") if prompt == "a" else None
            self.usage = {"input_tokens": 10}
            return super().extract_json(prompt, *args, **kwargs)

    spare = FakeExtractor("spare", answer={"a": 2}, usage={"input_tokens": 30})
    extractor = FallbackExtractor(Chain("small", answer={"a": 1}), [("spare", lambda: spare)])
    seen = {}

    def first():
        extractor.extract_json("a", 100, {"type": "object"}, "S")
        answered.set()
        other_done.wait(5)
        seen["a"] = (extractor.model, extractor.last_usage_by_model)

    thread = threading.Thread(target=first)
    thread.start()
    answered.wait(5)
    extractor.extract_json("b", 100, {"type": "object"}, "S")
    seen["b"] = (extractor.model, extractor.last_usage_by_model)
    other_done.set()
    thread.join(5)
    assert seen == {
        "a": ("spare", {"small": {"input_tokens": 10}, "spare": {"input_tokens": 30}}),
        "b": ("small", {"small": {"input_tokens": 10}}),
    }
