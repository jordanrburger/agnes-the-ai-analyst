from __future__ import annotations

import pytest

from src.content_systems.check import MAX_INPUT_CHARS, DraftTooLarge, check
from src.content_systems.schema import validate_payload


def _payload(**over):
    payload = {
        "schema": 1,
        "skill": {"name": "content-system-test", "title": "Test", "description": "A test content system."},
        "purpose": "Say what happened.",
        "lead": {"guidance": "One paragraph.", "max_words": 8},
        "sections": [
            {"id": "impact", "title": "Impact", "answers": "Who?", "presence": "required", "max_words": 6},
            {"id": "cause", "title": "Cause", "answers": "Why?", "presence": "required"},
            {"id": "changes", "title": "Changes", "answers": "Since?", "presence": "when-earlier-version"},
            {"id": "prep", "title": "Preparation", "answers": "Before?", "presence": "required", "variant": "pre-read"},
        ],
        "variants": [{"id": "pre-read", "title": "Pre-read", "when": "Before a meeting.", "adds": ["prep"]}],
        "voice": {"rules": ["Plain words."], "banned_phrases": ["it's worth noting", "going forward"]},
        "checklist": ["Every claim names its evidence."],
    }
    payload.update(over)
    return validate_payload(payload)


def _check(markdown, **kw):
    return check(_payload(), markdown, ref="agnes/test@1", digest="d" * 64, **kw)


def _codes(result):
    return [f["code"] for f in result["findings"]]


GOOD = """Short lead here.

<!-- cs:impact -->
## Impact

Two teams lost access.

<!-- cs:cause -->
## Cause

A certificate expired.
"""


def test_a_well_formed_draft_is_checked_clean():
    result = _check(GOOD, has_earlier_version=False)
    assert result["status"] == "checked"
    assert result["findings"] == []
    assert result["checklist"] == ["Every claim names its evidence."]
    assert result["source"] == "markdown"
    assert "not a verdict" in result["note"]


def test_a_section_ends_at_the_next_start_of_either_kind():
    draft = GOOD.replace("<!-- cs:cause -->\n## Cause", "## Cause")
    result = _check(draft, has_earlier_version=False)
    assert "over_budget" not in _codes(result)
    assert result["status"] == "partial"


def test_a_heading_only_section_is_empty():
    draft = GOOD.replace("Two teams lost access.\n", "")
    result = _check(draft, has_earlier_version=False)
    assert next(f for f in result["findings"] if f["code"] == "empty_section")["section"] == "impact"


def test_variant_sections_count_only_when_the_variant_is_chosen():
    assert "missing_section" not in _codes(_check(GOOD, has_earlier_version=False))
    result = _check(GOOD, has_earlier_version=False, variant="pre-read")
    assert {"code": "missing_section", "section": "prep"}.items() <= next(
        f for f in result["findings"] if f["code"] == "missing_section"
    ).items()


def test_an_unresolved_presence_condition_is_info_and_partial():
    result = _check(GOOD)
    unknown = [f for f in result["findings"] if f["code"] == "presence_unknown"]
    assert unknown and unknown[0]["severity"] == "info"
    assert "missing_section" not in _codes(result)
    assert result["status"] == "partial"
    assert "missing_section" in _codes(_check(GOOD, has_earlier_version=True))


def test_line_numbers_are_the_original_source_lines():
    draft = "---\ntitle: x\n---\n" + GOOD.replace("Two teams lost access.", "Two teams lost access going forward.")
    result = _check(draft, has_earlier_version=False)
    banned = next(f for f in result["findings"] if f["code"] == "banned_phrase")
    assert banned["line"] == 9


def test_inline_code_and_html_are_excluded():
    draft = GOOD.replace(
        "A certificate expired.", "A certificate expired. `it's worth noting`\n\n<div>going forward</div>"
    )
    assert "banned_phrase" not in _codes(_check(draft, has_earlier_version=False))


def test_markers_and_headings_in_code_fences_are_ignored():
    draft = GOOD + "\n```\n<!-- cs:impact -->\n## Impact\nit's worth noting\n```\n"
    result = _check(draft, has_earlier_version=False)
    assert "duplicate_marker" not in _codes(result)
    assert "banned_phrase" not in _codes(result)


def test_markers_in_blockquotes_are_ignored():
    draft = "Lead.\n\n> <!-- cs:impact -->\n> ## Impact\n> quoted\n\n<!-- cs:cause -->\n## Cause\n\nBecause.\n"
    result = _check(draft, has_earlier_version=False)
    missing = [f["section"] for f in result["findings"] if f["code"] == "missing_section"]
    assert missing == ["impact"]


def test_duplicate_and_unknown_markers_are_reported():
    draft = GOOD + "\n<!-- cs:impact -->\n## Impact again\n\nMore.\n\n<!-- cs:nonsense -->\n"
    codes = _codes(_check(draft, has_earlier_version=False))
    assert "duplicate_marker" in codes
    assert "unknown_marker" in codes


def test_out_of_order_sections_are_reported():
    draft = "Lead.\n\n<!-- cs:cause -->\n## Cause\n\nBecause.\n\n<!-- cs:impact -->\n## Impact\n\nTeams.\n"
    result = _check(draft, has_earlier_version=False)
    assert [f["section"] for f in result["findings"] if f["code"] == "order"] == ["impact"]


def test_the_lead_and_section_budgets():
    draft = GOOD.replace("Short lead here.", "This lead runs on for far more than eight words in total.")
    draft = draft.replace("Two teams lost access.", "Two whole teams lost all of their access today.")
    over = {f["section"] for f in _check(draft, has_earlier_version=False)["findings"] if f["code"] == "over_budget"}
    assert over == {"lead", "impact"}


def test_an_ambiguous_title_is_a_finding_not_a_guess():
    draft = "Lead.\n\n## Impact\n\nOne.\n\n## Impact\n\nTwo.\n\n<!-- cs:cause -->\n## Cause\n\nWhy.\n"
    result = _check(draft, has_earlier_version=False)
    assert "ambiguous_title" in _codes(result)
    assert "missing_section" not in _codes(result)


def test_unicode_folding_in_phrase_matching():
    draft = GOOD.replace("A certificate expired.", "A certificate expired. IT’S WORTH NOTING that ﬁles moved.")
    banned = [f for f in _check(draft, has_earlier_version=False)["findings"] if f["code"] == "banned_phrase"]
    assert banned and banned[0]["phrase"] == "it's worth noting"


def test_a_banned_phrase_needs_word_boundaries():
    draft = GOOD.replace("A certificate expired.", "Ongoing forwarding was fine.")
    assert "banned_phrase" not in _codes(_check(draft, has_earlier_version=False))


def test_the_draft_size_is_capped():
    with pytest.raises(DraftTooLarge):
        _check("x" * (MAX_INPUT_CHARS + 1))


def test_findings_are_capped():
    phrases = [f"filler {i}" for i in range(100)]
    payload = _payload(voice={"rules": [], "banned_phrases": phrases})
    draft = GOOD + "\n" + " ".join(phrases) + "\n" + "<!-- cs:nope -->\n\n" * 150
    result = check(payload, draft, ref="r", digest="d", has_earlier_version=False)
    assert len(result["findings"]) == 200
    assert result["truncated"] is True


def test_a_banned_phrase_in_a_heading_is_reported():
    draft = GOOD.replace("## Cause", "## Cause going forward")
    banned = [f for f in _check(draft, has_earlier_version=False)["findings"] if f["code"] == "banned_phrase"]
    assert banned and banned[0]["line"] == 9
