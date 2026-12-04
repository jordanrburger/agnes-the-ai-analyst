from __future__ import annotations

from src.session_sensitivity.builtin import BuiltinProvider
from src.session_sensitivity.events import SessionEvent
from src.session_sensitivity.policy import SensitivityConfig

CONFIG = SensitivityConfig(seal_chars=100)


class FakeExtractor:
    model = "test-model"

    def __init__(self, fail: bool = False, fail_on: str | None = None) -> None:
        self.calls = 0
        self.fail = fail
        self.fail_on = fail_on
        self.asked: list[str] = []

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, **kwargs):
        self.calls += 1
        self.asked.extend(mark for mark in "abcdef" if mark * 10 in prompt)
        if self.fail or (self.fail_on is not None and self.fail_on in prompt):
            raise RuntimeError("model down")
        personal = 0.9 if "zzprivate" in prompt else 0.0
        return {
            "mnpi": {"probability": 0.0},
            "personal": {"probability": personal},
            "pii_high": {"probability": 0.0},
        }


def _events(*texts: str) -> list[SessionEvent]:
    return [SessionEvent(f"k{i}", "user", text, None, f"h{i}") for i, text in enumerate(texts)]


def _rate(provider: BuiltinProvider, events: list[SessionEvent], previous=()):
    return provider.rate(content_id="c1", source="claude_code", events=events, raw_lines=[], previous=list(previous))


def test_builtin_reuses_previous_chunks():
    extractor = FakeExtractor()
    provider = BuiltinProvider(CONFIG, extractor_factory=lambda: extractor)
    first_events = _events("a" * 50, "b" * 50)
    first = _rate(provider, first_events)
    assert first.status == "ok"
    assert extractor.calls == 2
    assert first.covered_through_key == "k1"

    second = _rate(provider, first_events, first.chunks)
    assert extractor.calls == 2
    assert second.chunks == first.chunks

    grown = _rate(provider, _events("a" * 50, "b" * 50, "c" * 50), second.chunks)
    assert extractor.calls == 3
    assert len(grown.chunks) == 3
    assert grown.versions["model"] == "test-model"


def test_builtin_share_aggregate():
    extractor = FakeExtractor()
    provider = BuiltinProvider(CONFIG, extractor_factory=lambda: extractor)
    events = _events("zzprivate" + "x" * 41, "y" * 50, "zzprivate" + "z" * 41, "w" * 50)
    rating = _rate(provider, events)
    assert rating.status == "ok"
    assert len(rating.chunks) == 4
    assert rating.categories["personal"].score == 50.0
    assert rating.categories["personal"].decision == "yes"
    assert rating.categories["mnpi"].decision == "no"
    assert rating.chunks[0].details["scores"]["personal"] == 90.0


def test_builtin_error_when_extractor_fails():
    provider = BuiltinProvider(CONFIG, extractor_factory=lambda: FakeExtractor(fail=True))
    rating = _rate(provider, _events("hello"))
    assert rating.status == "error"


def test_builtin_failed_chunk_keeps_the_answered_prefix():
    events = _events("a" * 50, "b" * 50, "c" * 50, "d" * 50)
    failing = FakeExtractor(fail_on="c" * 10)
    first = _rate(BuiltinProvider(CONFIG, extractor_factory=lambda: failing), events)
    assert first.status == "ok"
    assert first.covered_through_key == "k1"
    assert [chunk.index for chunk in first.chunks] == [0, 1]
    assert failing.asked == ["a", "b", "c"]

    healthy = FakeExtractor()
    second = _rate(BuiltinProvider(CONFIG, extractor_factory=lambda: healthy), events, first.chunks)
    assert second.covered_through_key == "k3"
    assert healthy.asked == ["c", "d"]


def test_builtin_event_split_over_chunks_is_covered_only_when_whole():
    events = _events("a" * 50, "e" * 250, "f" * 50)
    extractor = FakeExtractor(fail_on="continued")
    rating = _rate(BuiltinProvider(CONFIG, extractor_factory=lambda: extractor), events)
    assert rating.status == "ok"
    assert rating.covered_through_key == "k0"
    assert [chunk.index for chunk in rating.chunks] == [0, 1]


def test_builtin_scores_with_the_decision_model_without_the_llm():
    from dataclasses import replace
    from unittest import mock

    from src.decision_model import Answer, Settings
    from src.session_sensitivity.builtin import chunk_cost_usd

    config = replace(CONFIG, builtin_scorer="decision_model")

    def ask(state, questions, deadline=None):
        assert set(questions) == {"mnpi", "personal", "pii_high"}
        personal = 0.9 if "zzprivate" in state else 0.1
        return Answer({"mnpi": 0.0, "personal": personal, "pii_high": 0.0}, 10, 2, 5)

    def no_llm():
        raise AssertionError("the LLM is not asked")

    with (
        mock.patch("src.decision_model.settings", return_value=Settings("https://kev.test/a", "kev-latest", 5.0)),
        mock.patch("src.decision_model.ask", side_effect=ask),
    ):
        rating = _rate(BuiltinProvider(config, extractor_factory=no_llm), _events("zzprivate" + "x" * 41, "y" * 50))
    assert rating.status == "ok"
    assert rating.versions["model"].startswith("decision_model/kev-latest@")
    assert [c.details["scores"]["personal"] for c in rating.chunks] == [90.0, 10.0]
    assert rating.categories["personal"].decision == "yes"
    assert chunk_cost_usd(config) == 0.0
