from __future__ import annotations

from src.content_systems.schema import validate_payload
from src.content_systems.style_check import check_style
from tests.content_systems.test_style_schema import _style


def _run(markdown, language="en", **over):
    payload = validate_payload(_style(**over))
    return check_style(payload, markdown, ref="agnes/plain@1", digest="d", language=language)


def _codes(result):
    return [f["code"] for f in result["findings"]]


def test_abbreviations_and_decimals_do_not_split_sentences():
    text = "Use a tool, e.g. a wrench, with Dr. Smith at 3.5 bar and 1.5 % loss.\n"
    result = _run(text, sentence={"max_words_in_paragraphs": 5})
    assert _codes(result) == ["sentence_too_long"]
    assert result["findings"][0]["observed"] == 15


def test_czech_abbreviations_do_not_split():
    text = "Použijte klíč, např. imbus, atd. Potom pokračujte dál.\n"
    result = _run(text, language="cs", sentence={"max_words_in_paragraphs": 8}, advisory=None)
    assert result["findings"] == []


def test_list_items_use_the_list_limit_and_nested_items_too():
    text = (
        "- one two three four five six\n  - one two three four five six seven\n\none two three four five six seven.\n"
    )
    result = _run(text, sentence={"max_words_in_lists": 6, "max_words_in_paragraphs": 25})
    findings = [(f["kind"], f["line"]) for f in result["findings"] if f["code"] == "sentence_too_long"]
    assert findings == [("list_item", 2)]


def test_excluded_blocks_are_not_checked():
    text = (
        "# A very long heading with many many many words in it for sure yes\n\n"
        "```\nsome long code line with many many many many words in it for sure yes indeed\n```\n\n"
        "> a quoted line with many many many many many many words in it for sure yes indeed\n\n"
        "| a | b |\n|---|---|\n| many many many many many many many many many many many many | x |\n\n"
        "<!-- cs:summary -->\n\n"
        "See https://example.com/a/very/long/path/that/goes/on/and/on and `many many many many many many many`.\n"
    )
    result = _run(text, sentence={"max_words_in_paragraphs": 8})
    assert result["findings"] == []
    assert result["status"] == "checked"
    assert "Configured checks passed" in result["note"]


def test_paragraph_with_too_many_sentences():
    result = _run("One. Two. Three. Four.\n", paragraph={"max_sentences": 3})
    assert _codes(result) == ["paragraph_too_long"]
    assert result["findings"][0]["observed"] == 4
    assert result["findings"][0]["limit"] == 3


def test_avoid_word_carries_its_suggestion():
    result = _run("We do this in order to win.\n")
    hit = result["findings"][0]
    assert hit["code"] == "avoid_word"
    assert hit["suggestion"] == "to"
    assert hit["line"] == 1
    assert hit["severity"] == "warning"


def test_english_advisory_flags_passive_and_progressive():
    result = _run("The valve is closed by the operator.\n\nThe pump is running.\n")
    assert _codes(result) == ["passive_voice", "progressive"]


def test_unknown_language_skips_advisory():
    result = _run("The valve is closed by the operator. We do this in order to win.\n", language=None)
    assert result["effective_language"] == "unknown"
    assert "passive_voice" in result["skipped_checks"]
    assert "progressive" in result["skipped_checks"]
    assert result["status"] == "partial"
    assert sorted(_codes(result)) == ["avoid_word", "not_checked", "not_checked"]


def test_czech_language_skips_advisory():
    result = _run("Ventil je zavřen.\n", language="cs")
    assert result["skipped_checks"] == ["passive_voice", "progressive"]
    assert result["effective_language"] == "cs"


def test_result_keeps_the_existing_shape_and_adds_the_style_fields():
    result = _run("Select Save.\n")
    assert result["segmenter_version"] == 1
    assert result["skipped_checks"] == []
    assert result["checklist"] == ["Facts survive the rewrite."]
    assert result["status"] == "checked"
    for key in (
        "content_system",
        "digest",
        "checker_version",
        "draft_sha256",
        "source",
        "note",
        "findings",
        "truncated",
    ):
        assert key in result
