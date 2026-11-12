import html
import re

import pytest

from src.content_systems import starters

EXPECTED = {
    "data-report",
    "decision-report",
    "design-proposal",
    "findings-report",
    "living-register",
    "strategy-brief",
    "runbook",
    "company-strategy",
    "product-feature",
    "e2e-test-plan",
}
SLUGS = sorted(p.stem for p in starters.EXAMPLES_DIR.glob("*.html"))


def test_every_expected_example_has_html():
    assert EXPECTED <= set(SLUGS)


def _text(doc: str) -> str:
    doc = re.sub(r"<style.*?</style>", " ", doc, flags=re.DOTALL)
    doc = re.sub(r"<!--.*?-->", " ", doc, flags=re.DOTALL)
    return html.unescape(re.sub(r"<[^>]+>", "", doc))


@pytest.mark.parametrize("slug", SLUGS)
def test_html_carries_every_markdown_number(slug):
    doc = starters.example_html(slug)
    md = starters.example_markdown(slug)
    md = re.sub(r"^\d+\. ", "", md, flags=re.MULTILINE)
    md = re.sub(r"<!--.*?-->", "", md)
    text = _text(doc)
    missing = sorted({t for t in re.findall(r"\d[\d.,%]*", md) if t not in text})
    assert not missing


@pytest.mark.parametrize("slug", ["nope", "../etc/passwd", "Data Report", ""])
def test_example_html_unknown_slug_is_none(slug):
    assert starters.example_html(slug) is None
