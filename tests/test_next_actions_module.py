"""Pure helpers behind the next-actions loop (spec 2026-09-16)."""

from __future__ import annotations

import pytest

from src import next_actions as na


def test_extract_mirrors_the_client_extractor():
    # The same table `tests/test_chat_tool_rendering_ui.py` runs against chat.js.
    assert na.extract_next_actions(
        "Done.\n\n```next_actions\n- Break it down by country\n- Chart the trend\n```\n"
    ) == [
        "Break it down by country",
        "Chart the trend",
    ]
    assert na.extract_next_actions("Done.") == []
    assert na.extract_next_actions("Done.\n\n```next_actions\n- Break it down") == [], (
        "an unterminated opener is not a block"
    )
    assert na.extract_next_actions("a\n\n```next_actions\n- x\n```\n\nb\n\n```next_actions\n- y\n```\n") == ["x", "y"]
    assert na.extract_next_actions("See:\n\n```sql\nSELECT 1\n```\n\n```next_actions\n- Next\n```\n") == ["Next"]
    assert na.extract_next_actions("t\n\n```next_actions\n- a\n- b\n- c\n- d\n- e\n```\n") == ["a", "b", "c"], (
        "at most 3, like the buttons"
    )
    assert na.extract_next_actions("```NEXT_ACTIONS\n-   spaced  \n```") == ["spaced"], (
        "case-insensitive fence, trimmed lines"
    )


def test_normalize_is_idempotent_and_ignores_case_punctuation_and_width():
    a = na.normalize_suggestion("Break it down by country!")
    assert a == "break it down by country"
    assert na.normalize_suggestion(a) == a
    assert na.normalize_suggestion("  Break   it, down —by country ") == a
    assert na.normalize_suggestion("Ｂreak it down by country") == a, "NFKC folds full-width letters"
    assert na.normalize_suggestion("Tržby podle země") == "tržby podle země", "non-ASCII letters survive"


def test_parse_ref_accepts_the_sources_vocabulary_only():
    assert na.parse_ref("table:fin_revenue") == ("table", "fin_revenue")
    assert na.parse_ref(" metric: revenue/mrr ") == ("metric", "revenue/mrr")
    assert na.parse_ref("document:Q3 Board Review.pdf") == ("document", "Q3 Board Review.pdf")
    for bad in ("fin_revenue", "assumption:x", "table:", ":x", "TABLE:x"):
        with pytest.raises(ValueError):
            na.parse_ref(bad)


def test_claims_to_refs_keeps_verifiable_kinds_in_order_without_duplicates():
    class C:
        def __init__(self, kind, ref):
            self.kind, self.ref = kind, ref

    claims = [C("table", "fin_revenue"), C("assumption", "x"), C("metric", "revenue/mrr"), C("table", "fin_revenue")]
    assert na.claims_to_refs(claims) == ["table:fin_revenue", "metric:revenue/mrr"]


def test_follow_up_line_grammar_round_trips():
    fu = na.parse_follow_up_line("Compare margin by country @ table:fin_revenue, table:fin_margin")
    assert fu == {"text": "Compare margin by country", "applies_to": ["table:fin_revenue", "table:fin_margin"]}
    assert na.format_follow_up_line(fu) == "Compare margin by country @ table:fin_revenue, table:fin_margin"
    assert na.parse_follow_up_line("Just a prompt") == {"text": "Just a prompt", "applies_to": []}
    assert na.format_follow_up_line({"text": "Just a prompt", "applies_to": []}) == "Just a prompt"
    with pytest.raises(ValueError):
        na.parse_follow_up_line("@ table:x")  # no text
    with pytest.raises(ValueError):
        na.parse_follow_up_line("Prompt @ nonsense")  # bad ref


def test_validate_follow_ups_enforces_caps_and_shape():
    ok = na.validate_follow_ups([{"text": " Trend ", "applies_to": ["metric:revenue/mrr"]}])
    assert ok == [{"text": "Trend", "applies_to": ["metric:revenue/mrr"]}]
    with pytest.raises(ValueError, match="max 12"):
        na.validate_follow_ups([{"text": f"q{i}", "applies_to": []} for i in range(13)])
    with pytest.raises(ValueError, match="200"):
        na.validate_follow_ups([{"text": "x" * 201, "applies_to": []}])
    with pytest.raises(ValueError):
        na.validate_follow_ups([{"text": "", "applies_to": []}])
    with pytest.raises(ValueError):
        na.validate_follow_ups([{"text": "ok", "applies_to": ["bogus"]}])
    with pytest.raises(ValueError):
        na.validate_follow_ups(["not a dict"])


def test_ref_kinds_match_the_sources_verifiable_kinds():
    from app.chat.sources import VERIFIABLE_KINDS

    assert na.REF_KINDS == VERIFIABLE_KINDS
