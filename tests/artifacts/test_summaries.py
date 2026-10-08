"""Version summaries and keywords — normalization and model-output clamping.

Pure functions, no database: ``src/artifacts/summaries.py`` is the single
normalizer every writer (REST, reader host, CLI, MCP, the LLM job) goes
through, so its bounds are pinned here once.
"""

from __future__ import annotations

import pytest

from src.artifacts.errors import InvalidContent
from src.artifacts.summaries import (
    LLM_MAX_KEYWORDS,
    LLM_MAX_SUMMARY_CHARS,
    MAX_KEYWORD_CHARS,
    MAX_KEYWORDS,
    MAX_SUMMARY_CHARS,
    build_prompt,
    clamp_llm_result,
    normalize_keywords,
    normalize_summary,
)


def test_summary_is_trimmed_and_blank_means_none():
    assert normalize_summary("  Q3 revenue by region.  ") == "Q3 revenue by region."
    assert normalize_summary("   ") is None
    assert normalize_summary(None) is None


def test_summary_at_the_bound_passes_and_over_it_is_refused():
    assert normalize_summary("x" * MAX_SUMMARY_CHARS) == "x" * MAX_SUMMARY_CHARS
    with pytest.raises(InvalidContent) as exc:
        normalize_summary("x" * (MAX_SUMMARY_CHARS + 1))
    assert exc.value.code == "invalid_content" and exc.value.status == 400


def test_summary_must_be_text():
    with pytest.raises(InvalidContent):
        normalize_summary(42)


def test_keywords_are_trimmed_lowercased_collapsed_and_deduplicated():
    assert normalize_keywords(["  Revenue ", "Q3", "revenue", "Board   Pack", ""]) == ["revenue", "q3", "board pack"]


def test_keywords_accept_a_comma_separated_string():
    assert normalize_keywords("Revenue, q3,,board") == ["revenue", "q3", "board"]


def test_keywords_none_is_not_given_and_empty_is_none_given():
    assert normalize_keywords(None) is None
    assert normalize_keywords([]) == []


def test_keyword_over_the_length_bound_is_refused():
    assert normalize_keywords(["k" * MAX_KEYWORD_CHARS]) == ["k" * MAX_KEYWORD_CHARS]
    with pytest.raises(InvalidContent):
        normalize_keywords(["k" * (MAX_KEYWORD_CHARS + 1)])


def test_more_than_the_keyword_cap_is_refused_after_deduplication():
    assert len(normalize_keywords([f"k{i}" for i in range(MAX_KEYWORDS)] + ["k0"])) == MAX_KEYWORDS
    with pytest.raises(InvalidContent):
        normalize_keywords([f"k{i}" for i in range(MAX_KEYWORDS + 1)])


def test_keywords_must_be_strings():
    with pytest.raises(InvalidContent):
        normalize_keywords([1, 2])
    with pytest.raises(InvalidContent):
        normalize_keywords({"a": 1})


def test_model_output_is_clamped_not_refused():
    summary, keywords = clamp_llm_result(
        {
            "summary": "s" * (LLM_MAX_SUMMARY_CHARS + 50),
            "keywords": ["Alpha", "alpha", "k" * (MAX_KEYWORD_CHARS + 1), 7] + [f"w{i}" for i in range(20)],
        }
    )
    assert summary is not None and len(summary) == LLM_MAX_SUMMARY_CHARS and summary.endswith("…")
    assert keywords[0] == "alpha" and len(keywords) == LLM_MAX_KEYWORDS
    assert all(len(k) <= MAX_KEYWORD_CHARS for k in keywords)


def test_unusable_model_output_yields_nothing():
    assert clamp_llm_result(None) == (None, [])
    assert clamp_llm_result({"summary": "  ", "keywords": "nope"}) == (None, [])


def test_prompt_fences_the_document_and_caps_its_length():
    prompt = build_prompt("Title", "a" * 50_000)
    assert prompt.startswith("Title: Title") and "<document>" in prompt and "</document>" in prompt
    assert len(prompt) < 21_000
