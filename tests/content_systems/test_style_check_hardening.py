from __future__ import annotations

import time

from src.content_systems.schema import validate_payload
from src.content_systems.style_check import ABBREVIATIONS, _segment, check_style
from tests.content_systems.test_style_schema import _style


def _run(markdown, language="en", **over):
    payload = validate_payload(_style(**over))
    return check_style(payload, markdown, ref="agnes/plain@1", digest="d", language=language)


def test_czech_quotes_split_sentences():
    result = _run(
        "První věta. „Druhá věta.“ Další věta.\n",
        language="cs",
        sentence={"max_words_in_paragraphs": 5},
        paragraph={"max_sentences": 1},
        advisory=None,
    )
    assert [f["code"] for f in result["findings"]] == ["paragraph_too_long"]
    assert result["findings"][0]["observed"] == 3


def test_excluded_inline_code_keeps_its_newlines_in_reported_lines():
    result = _run("Start `some\ncode` now.\nWe do this in order to win.\n")
    avoid = [f for f in result["findings"] if f["code"] == "avoid_word"]
    assert avoid[0]["line"] == 3


def test_adversarial_input_is_linear():
    samples = ("." * 200_000, "!?" * 100_000, ". " * 100_000, "e.g. " * 40_000, "a.“" * 60_000, "x" * 200_000)
    for text in samples:
        started = time.perf_counter()
        _run(text + "\n")
        assert time.perf_counter() - started < 3.0
        started = time.perf_counter()
        _segment(text, ABBREVIATIONS["en"])
        assert time.perf_counter() - started < 0.5


def test_findings_are_bounded_while_collecting():
    avoid = [{"text": "in order to", "use": "to"}] * 150
    started = time.perf_counter()
    big = _run("We do this in order to win.\n\n" * 6000, avoid=avoid)
    assert time.perf_counter() - started < 3.0
    assert len(big["findings"]) == 200
    assert big["truncated"] is True
    lines = [f["line"] for f in big["findings"]]
    assert lines == sorted(lines)
    small = _run("We do this in order to win.\n", avoid=avoid)
    assert small["truncated"] is False
    assert len(small["findings"]) == 1
