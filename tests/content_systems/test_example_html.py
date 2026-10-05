import html
import re

import pytest

from src.content_systems import starters

EXPECTED = {
    "data-report",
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


def _plain(s: str) -> str:
    return re.sub(r"[`*]", "", s).strip()


@pytest.mark.parametrize("slug", SLUGS)
def test_html_is_self_contained(slug):
    doc = starters.example_html(slug)
    assert doc is not None
    assert "<script" not in doc.lower()
    assert "@import" not in doc
    assert "url(http" not in doc
    for attr in re.findall(r'\b(?:src|href)="([^"]*)"', doc):
        assert attr.startswith("#"), attr
    assert "prefers-color-scheme:dark" in doc


@pytest.mark.parametrize("slug", SLUGS)
def test_html_keeps_markers_and_prose(slug):
    doc = starters.example_html(slug)
    md = starters.example_markdown(slug)
    text = _text(doc)
    for marker in re.findall(r"<!-- cs:[\w-]+ -->", md):
        assert marker in doc
    for heading in re.findall(r"^#{2,3} (.+)$", md, flags=re.MULTILINE):
        assert _plain(heading) in text, heading
    assert "<svg" in doc
    assert "Text equivalent:" in text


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
