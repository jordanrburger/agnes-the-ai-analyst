from __future__ import annotations

import pytest

from src.content_systems.schema import PayloadError, content_kind, validate_payload


def _style(**over):
    payload = {
        "schema": 1,
        "kind": "style",
        "skill": {"name": "content-system-plain", "title": "Plain", "description": "Short plain sentences."},
        "purpose": "Write so a hurried reader understands.",
        "languages": ["en"],
        "sentence": {"max_words_in_lists": 20, "max_words_in_paragraphs": 25},
        "paragraph": {"max_sentences": 6},
        "avoid": [{"text": "in order to", "use": "to"}],
        "advisory": ["passive_voice", "progressive"],
        "rules": ["Give one action per instruction."],
        "examples": [{"before": "You should proceed to select Save.", "after": "Select Save."}],
        "checklist": ["Facts survive the rewrite."],
    }
    payload.update(over)
    return payload


def _structure():
    return {
        "schema": 1,
        "skill": {"name": "content-system-test", "title": "Test", "description": "A test."},
        "purpose": "Say what happened.",
        "sections": [{"id": "summary", "title": "Summary", "answers": "What happened?", "presence": "required"}],
        "checklist": ["The summary comes first."],
    }


def _codes(raw):
    with pytest.raises(PayloadError) as exc:
        validate_payload(raw)
    return {(f["path"], f["code"]) for f in exc.value.findings}


def test_a_valid_style_keeps_its_kind_and_round_trips():
    out = validate_payload(_style())
    assert out["kind"] == "style"
    assert content_kind(out) == "style"
    assert validate_payload(out) == out


def test_a_structure_payload_never_gains_a_kind():
    out = validate_payload(_structure())
    assert "kind" not in out
    assert content_kind(out) == "structure"


def test_a_style_without_rules_is_invalid():
    raw = _style()
    del raw["rules"]
    assert ("rules", "required") in _codes(raw)


def test_a_style_refuses_structure_fields():
    codes = _codes(_style(sections=[], lead={}, method=[], hierarchy="x", variants=[]))
    assert {path for path, _ in codes} >= {"sections", "lead", "method", "hierarchy", "variants"}


def test_an_unknown_advisory_value_is_invalid():
    assert any(path == "advisory/0" for path, _ in _codes(_style(advisory=["foo"])))


@pytest.mark.parametrize(
    "over",
    [
        {"paragraph": {"max_sentences": 0}},
        {"paragraph": {"max_sentences": 201}},
        {"paragraph": {"max_sentences": True}},
        {"sentence": {"max_words_in_lists": 4}},
        {"sentence": {"max_words_in_paragraphs": 201}},
        {"sentence": {"max_words_in_lists": True}},
    ],
)
def test_style_limits_are_bounded_integers(over):
    assert _codes(_style(**over))


@pytest.mark.parametrize(
    "over",
    [
        {"avoid": [{"text": f"phrase {i}"} for i in range(151)]},
        {"rules": [f"rule {i}" for i in range(26)]},
        {"checklist": [f"item {i}" for i in range(26)]},
        {"examples": [{"before": "a", "after": "b"}] * 9},
        {"avoid": [{"text": "x" * 61}]},
        {"languages": []},
        {"languages": ["english"]},
    ],
)
def test_style_collections_are_bounded(over):
    assert _codes(_style(**over))


def test_an_unknown_kind_is_invalid():
    assert ("kind", "invalid") in _codes(_style() | {"kind": "voice"})
