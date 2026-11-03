from __future__ import annotations

from src.artifacts.semantic_search import _best_section
from src.artifacts.snippet_text import plain_markdown


def test_best_section_snippet_drops_html_comments():
    text = "Plan\n\n<!-- lang:cs --> **Kdo:** Petr\n<!-- lang:en --> **Who:** Peter"
    candidate = {
        "version_number": 1,
        "sections": [{"heading": "", "text": text, "page_id": None, "page_title": None}],
    }
    out = _best_section(candidate, {"head_version": 1, "title": "Plan"})
    assert out is not None
    assert out["snippet"].startswith("Kdo: Petr")
    assert "<!--" not in out["snippet"]


S, E = "\ue000", "\ue001"


def test_plain_markdown_strips_syntax_and_keeps_marks():
    text = f"## Plan\n\n- **{S}Revenue{E}** grew, see [the {S}report{E}](https://x.test/a) and `code`."
    assert plain_markdown(text) == f"Plan {S}Revenue{E} grew, see the {S}report{E} and code."


def test_plain_markdown_only_syntax_is_empty():
    assert plain_markdown("---\n## \n| --- | --- |\n```\n") == ""


def test_plain_markdown_mark_inside_bold_and_link_text():
    assert plain_markdown(f"**a {S}b{E} c**") == f"a {S}b{E} c"
    assert plain_markdown(f"[{S}b{E}](u)") == f"{S}b{E}"


def test_plain_markdown_unclosed_fence_keeps_code_text():
    assert plain_markdown("intro\n```sql\nselect 1") == "intro select 1"


def test_plain_markdown_table_rows_become_cells():
    table = "| Name | Value |\n| --- | --- |\n| a | 1 |"
    assert plain_markdown(table) == "Name · Value a · 1"


def test_best_section_without_snippet_text_is_none_snippet():
    candidate = {
        "version_number": 1,
        "sections": [{"heading": "H", "text": "Plan > H\n\n---", "page_id": None, "page_title": None}],
    }
    out = _best_section(candidate, {"head_version": 1, "title": "Plan"})
    assert out is not None and out["snippet"] == ""
    assert _best_section({"version_number": 1, "sections": []}, {"head_version": 1}) is None
