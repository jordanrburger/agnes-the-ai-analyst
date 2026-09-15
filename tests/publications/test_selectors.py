"""Tests for src.publications.selectors: comment-anchor selectors, body
limits and the server-side anchor check.

``Selector``/``validate_body`` are ported from KBC Artifact Hub v0.20
(padak/kbc_ai_artifact) src/comments.py (renamed from ``_validate_body``).
``text_of_html``/``anchor_present`` are new (spec §8.4) -- the Hub never
needed a server-side re-anchor check.
"""

import pytest

from src.publications.selectors import (
    MAX_BODY_CHARS,
    MAX_QUOTE_CHARS,
    MAX_REPLIES_PER_THREAD,
    MAX_THREAD_BYTES,
    Selector,
    anchor_present,
    text_of_html,
    validate_body,
)


def test_constants_match_the_plan():
    assert MAX_BODY_CHARS == 10_000
    assert MAX_QUOTE_CHARS == 2_000
    assert MAX_REPLIES_PER_THREAD == 500
    assert MAX_THREAD_BYTES == 2_000_000


class TestSelector:
    def test_to_dict_and_from_dict_round_trip(self):
        sel = Selector(exact="grew 12%", prefix="Revenue ", suffix=" in Q3")
        data = sel.to_dict()
        assert data == {"exact": "grew 12%", "prefix": "Revenue ", "suffix": " in Q3"}
        assert Selector.from_dict(data) == sel

    def test_from_dict_defaults_missing_parts_to_empty_string(self):
        sel = Selector.from_dict({"exact": "x"})
        assert sel == Selector(exact="x", prefix="", suffix="")

    def test_from_dict_tolerates_a_non_dict(self):
        assert Selector.from_dict(None) == Selector(exact="")
        assert Selector.from_dict("nope") == Selector(exact="")


class TestTextOfHtml:
    def test_anchor_present_normalises_whitespace_and_tags(self):
        html = "<p>Revenue   grew <b>12%</b>\nin Q3.</p>"
        assert text_of_html(html) == "Revenue grew 12% in Q3."
        assert anchor_present(Selector(exact="grew 12% in"), text_of_html(html))
        assert not anchor_present(Selector(exact="fell"), text_of_html(html))

    def test_strips_script_and_style_content(self):
        html = "<style>body{color:red}</style><p>Hello</p><script>evil()</script>"
        assert text_of_html(html) == "Hello"

    def test_unescapes_entities(self):
        assert text_of_html("<p>A &amp; B</p>") == "A & B"

    def test_empty_html_yields_empty_text(self):
        assert text_of_html("") == ""
        assert text_of_html("<p></p>") == ""


class TestAnchorPresent:
    def test_empty_selector_is_never_present(self):
        assert not anchor_present(Selector(exact=""), "some text")

    def test_needle_is_normalised_too(self):
        text = text_of_html("<p>Revenue   grew 12%</p>")
        assert anchor_present(Selector(exact="grew   12%"), text)


class TestValidateBody:
    def test_validate_body_limits(self):
        with pytest.raises(ValueError):
            validate_body("x" * 10_001, "body")

    def test_empty_body_is_rejected(self):
        with pytest.raises(ValueError, match="must not be empty"):
            validate_body("   ", "Comment")

    def test_body_within_limits_is_accepted(self):
        validate_body("looks good", "Comment")  # must not raise
