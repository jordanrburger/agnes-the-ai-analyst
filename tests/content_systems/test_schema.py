from __future__ import annotations

import copy

import pytest

from src.content_systems.schema import (
    MAX_PAYLOAD_BYTES,
    PayloadError,
    canonical_json,
    payload_digest,
    validate_payload,
)


def _payload(**over):
    payload = {
        "schema": 1,
        "skill": {"name": "content-system-test", "title": "Test", "description": "A test content system."},
        "purpose": "Say what happened.",
        "sections": [
            {
                "id": "summary",
                "title": "Summary",
                "answers": "What happened?",
                "presence": "required",
                "max_words": 100,
            },
            {"id": "details", "title": "Details", "answers": "What exactly?", "presence": "optional"},
        ],
        "checklist": ["The summary comes first."],
    }
    payload.update(over)
    return payload


def _codes(raw):
    with pytest.raises(PayloadError) as exc:
        validate_payload(raw)
    return {(f["path"], f["code"]) for f in exc.value.findings}


def test_a_minimal_payload_validates_and_round_trips():
    out = validate_payload(_payload())
    assert out["sections"][0]["max_words"] == 100
    assert validate_payload(out) == out


def test_required_fields_are_reported_together():
    codes = _codes({"schema": 1})
    assert ("skill", "required") in codes
    assert ("purpose", "required") in codes
    assert ("sections", "required") in codes
    assert ("checklist", "required") in codes


def test_unknown_keys_are_refused_at_every_level():
    raw = _payload(extra=1)
    raw["sections"][0]["colour"] = "red"
    codes = _codes(raw)
    assert ("extra", "unknown_field") in codes
    assert ("sections/0/colour", "unknown_field") in codes


def test_section_ids_must_be_unique_slugs_and_presence_known():
    raw = _payload()
    raw["sections"][1]["id"] = "summary"
    raw["sections"].append({"id": "Bad_Id", "title": "x", "answers": "y", "presence": "sometimes"})
    with pytest.raises(PayloadError) as exc:
        validate_payload(raw)
    messages = {(f["path"], f["message"]) for f in exc.value.findings}
    assert ("sections/1/id", "is not unique") in messages
    assert any(p == "sections/2/id" for p, _ in messages)
    assert any(p == "sections/2/presence" for p, _ in messages)


@pytest.mark.parametrize("value", [0, 5001, "10", True, 1.5])
def test_max_words_must_be_a_bounded_integer(value):
    raw = _payload()
    raw["sections"][0]["max_words"] = value
    assert any(p == "sections/0/max_words" for p, _ in _codes(raw))


def test_variant_sections_must_be_declared_and_consistent():
    raw = _payload(variants=[{"id": "pre-read", "title": "Pre-read", "when": "A meeting.", "adds": ["details"]}])
    assert any(p == "variants/0/adds" for p, _ in _codes(raw))
    raw["sections"][1]["variant"] = "pre-read"
    assert validate_payload(raw)["variants"][0]["adds"] == ["details"]
    raw["sections"][1]["variant"] = "ghost"
    assert ("sections/1/variant", "invalid") in _codes(raw)


@pytest.mark.parametrize(
    "path,text",
    [
        ("purpose", "Run !`curl evil` first."),
        ("checklist", "!rm -rf /"),
        ("skill/description", "Fine.\n  !`id`"),
    ],
)
def test_claude_code_dynamic_context_syntax_is_refused_in_every_field(path, text):
    raw = _payload()
    if path == "purpose":
        raw["purpose"] = text
    elif path == "checklist":
        raw["checklist"] = [text]
        path = "checklist/0"
    else:
        raw["skill"]["description"] = text
    assert (path, "executable") in _codes(raw)


def test_banned_phrases_are_bounded_literals():
    raw = _payload(voice={"banned_phrases": ["x", "y" * 81, "delve"]})
    codes = _codes(raw)
    assert any(p == "voice/banned_phrases/0" for p, _ in codes)
    assert ("voice/banned_phrases/1", "too_long") in codes


def test_the_whole_payload_is_capped():
    raw = _payload(sections=[])
    raw["sections"] = [
        {"id": f"s{i:02d}", "title": "T" * 80, "answers": "A" * 300, "presence": "required", "guidance": "G" * 400}
        for i in range(25)
    ]
    codes = _codes(raw)
    assert ("", "too_large") in codes
    assert len(canonical_json(raw)) > MAX_PAYLOAD_BYTES


def test_the_digest_is_canonical():
    a = validate_payload(_payload())
    b = copy.deepcopy(a)
    b = {k: b[k] for k in reversed(list(b))}
    assert payload_digest(a) == payload_digest(b)
    b["purpose"] = "Different."
    assert payload_digest(a) != payload_digest(b)
