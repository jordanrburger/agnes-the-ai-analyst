import html
import json
import re
from pathlib import Path

import pytest

from src.artifacts.builder import build_from_markdown, render_markdown

CORPUS = json.loads((Path(__file__).parents[1] / "fixtures" / "artifact_math_corpus.json").read_text())["cases"]
SLIDES = "---\ntitle: Deck\nagnes:\n  mode: slides\n---\n"
KATEX_SCRIPT = "/_static/katex.min.js"
KATEX_STYLE = "/_static/katex.min.css"


def _formulas(page: str, css_class: str, tag: str) -> list[str]:
    found = re.findall(rf'<(span|div) class="{css_class}">(.*?)</\1>', page, re.DOTALL)
    return [html.unescape(item[1]).strip() for item in found]


@pytest.mark.parametrize("case", CORPUS, ids=[c["name"] for c in CORPUS])
def test_math_corpus(case):
    page = build_from_markdown(case["source"], math=True).html
    assert _formulas(page, "math-inline", "span") == case["inline"]
    assert _formulas(page, "math-display", "div") == case["display"]
    for fragment in case["plain"]:
        assert fragment in page


def test_katex_loads_only_when_the_page_has_formulas():
    with_math = build_from_markdown("Euler $e^{i\\pi}$", math=True).html
    without = build_from_markdown("Costs $5 and $10", math=True).html
    assert KATEX_SCRIPT in with_math and KATEX_STYLE in with_math
    assert KATEX_SCRIPT not in without and KATEX_STYLE not in without


def test_formula_script_uses_the_safe_options():
    page = build_from_markdown("$x^2$", math=True).html
    for option in ("trust: false", "throwOnError: false", "maxExpand: 1000", "maxSize: 10"):
        assert option in page


def test_switch_off_output_is_unchanged():
    source = "# T\n\nEuler $e^{i\\pi}$ and \\(x\\)\n\n$$\ny\n$$\n"
    off = render_markdown(source, None, web_editor=False, media=None).html
    assert off == build_from_markdown(source).html
    assert "math-inline" not in off and "math-display" not in off and KATEX_SCRIPT not in off
    assert "math-inline" in render_markdown(source, None, web_editor=True, media=None).html


def test_slides_render_formulas_and_load_katex():
    deck = SLIDES + "First $a^2$\n\n---\n\n$$\nb\n$$\n"
    page = build_from_markdown(deck, slides=True, math=True).html
    assert page.count('<section class="slide">') == 2
    assert _formulas(page, "math-inline", "span") == ["a^2"]
    assert _formulas(page, "math-display", "div") == ["b"]
    assert KATEX_SCRIPT in page
    plain = build_from_markdown(SLIDES + "Only text\n", slides=True, math=True).html
    assert KATEX_SCRIPT not in plain


def test_display_formula_inside_a_paragraph_is_not_a_block_in_a_paragraph():
    page = build_from_markdown("Intro $$x^2$$ outro", math=True).html
    assert '<p>Intro <span class="math-display">x^2</span> outro</p>' in page
    assert "<div" not in page.split("<main>")[1].split("</main>")[0]


def test_formula_only_in_image_alt_does_not_load_katex():
    page = build_from_markdown("![formula $x$](a.png)", math=True).html
    assert KATEX_SCRIPT not in page


def test_assistant_firewall_accepts_formula_content_and_still_flags_html(monkeypatch):
    from src.artifacts import editor_assistant_firewall as firewall
    from src.artifacts.errors import ProposalRejected

    monkeypatch.setattr("app.switches.switch_value", lambda name: True)
    assert firewall.check_text("Sizes $a<b>c$ hold", known=set()) == "Sizes $a<b>c$ hold"
    with pytest.raises(ProposalRejected):
        firewall.check_text("Sizes $a<b>c$ and <b>bold</b>", known=set())
