from __future__ import annotations


import pytest

from src.artifacts.semantic_search import _best_section
from src.artifacts.snippet_text import MAX_INPUT_CHARS, plain_markdown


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


@pytest.mark.parametrize(
    ("markdown", "plain"),
    [
        ("---\n## \n| --- | --- |\n```\n", ""),
        ("intro\n```sql\nselect 1", "intro select 1"),
    ],
    ids=["only-syntax-is-empty", "unclosed-fence-keeps-code-text"],
)
def test_plain_markdown_drops_syntax_and_keeps_text(markdown, plain):
    assert plain_markdown(markdown) == plain


def test_plain_markdown_mark_inside_bold_and_link_text():
    assert plain_markdown(f"**a {S}b{E} c**") == f"a {S}b{E} c"
    assert plain_markdown(f"[{S}b{E}](u)") == f"{S}b{E}"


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


def test_plain_markdown_hostile_input_finishes_with_a_bounded_result():
    hostile = [
        "-" * 20000 + "!",
        "__x " * 20000,
        "**x " * 20000,
        "[" * 20000,
        "](" * 20000,
        "<!--" * 20000,
        "<a " * 20000,
        "__a" + " " * 20000 + "!",
    ]
    for text in hostile:
        assert len(plain_markdown(text)) <= MAX_INPUT_CHARS
    assert plain_markdown("-" * 24 + "!") == "-" * 24 + "!"
    assert plain_markdown("**x " * 20000) == " ".join(["x"] * 150)


def test_plain_markdown_never_leaves_an_unmatched_mark():
    assert plain_markdown(f"{S}a\n```\n{E}b") == f"{S}a {E}b"
    assert plain_markdown(f"{S}a\n---\n{E}b") == f"{S}a {E}b"
    assert plain_markdown(f"{S}a<br\n{E}") == f"{S}a<br {E}"
    assert plain_markdown(f"{S}a\n```{E}\nb") == "a b"
    assert plain_markdown(f"x {E} y") == "x y"
    assert plain_markdown(f"x {S} y") == "x y"
    assert plain_markdown(f"{S}a{S}b{E}") == f"{S}ab{E}"
    assert plain_markdown("`" * 700 + f"{S}a{E}") == ""


def test_plain_markdown_keeps_real_text():
    assert plain_markdown("Array<T> x") == "Array<T> x"
    assert plain_markdown("a <b and c> d") == "a <b and c> d"
    assert plain_markdown("call __init__ now") == "call __init__ now"
    assert plain_markdown("a __bold words__ b <br/> c") == "a bold words b c"
    assert plain_markdown("2 * 3 and a*b") == "2 * 3 and a*b"


def test_plain_markdown_keeps_inline_code_contents():
    assert plain_markdown("Use `*args` and `**kw`") == "Use *args and **kw"
    assert plain_markdown("Use `a_b` and `__init__`") == "Use a_b and __init__"
    assert plain_markdown("*em* and `*x*`") == "em and *x*"


def test_plain_markdown_never_shows_comment_content():
    late = "x" * 590 + "<!-- secret note -->visible"
    assert "secret" not in plain_markdown(late)
    assert "secret" not in plain_markdown("a <!-- secret note")
    assert plain_markdown("a <!-- c --> b") == "a b"
    assert plain_markdown("<!--" * 20000) == ""
