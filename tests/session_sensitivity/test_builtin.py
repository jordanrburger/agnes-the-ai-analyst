from __future__ import annotations

from src.session_sensitivity.builtin import BuiltinProvider
from src.session_sensitivity.events import SessionEvent
from src.session_sensitivity.policy import SensitivityConfig

CONFIG = SensitivityConfig(seal_chars=100)


class FakeExtractor:
    model = "test-model"

    def __init__(self, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, **kwargs):
        self.calls += 1
        if self.fail:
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
