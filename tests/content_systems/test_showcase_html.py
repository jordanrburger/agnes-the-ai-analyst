import html
import re

import pytest

from src.content_systems import starters

RENDITIONS = starters.showcase_renditions()
DOC = starters.showcase_html()


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _text(doc: str) -> str:
    doc = re.sub(r"<style.*?</style>", " ", doc, flags=re.DOTALL)
    doc = re.sub(r"<script.*?</script>", " ", doc, flags=re.DOTALL)
    doc = re.sub(r"<[^>]+>", " ", doc)
    return _norm(html.unescape(doc))


def _block(slug: str) -> str:
    match = re.search(
        rf'<section class="rend" id="style={re.escape(slug)}".*?</section>',
        DOC,
        flags=re.DOTALL,
    )
    assert match
    return match.group(0)


def test_one_block_per_style_slug():
    found = re.findall(r'<section class="rend" id="style=([a-z0-9-]+)"', DOC)
    assert sorted(found) == sorted(RENDITIONS)
    assert len(found) == len(set(found)) == 6


def test_switcher_lists_every_style_with_title_and_description():
    entries = {e["slug"]: e for e in starters.manifest()["starters"]}
    text = _text(DOC)
    for slug in RENDITIONS:
        payload = starters.get(slug, entries[slug]["latest"]).payload
        assert f'data-style="{slug}"' in DOC
        assert f'href="#style={slug}"' in DOC
        assert html.escape(payload["skill"]["title"], quote=False) in DOC
        assert payload["purpose"].split(". ")[0].rstrip(".") in text
        assert f"Sentences up to {payload['sentence']['max_words_in_paragraphs']} words" in text


@pytest.mark.parametrize("slug", sorted(RENDITIONS))
def test_rendition_carries_headings_and_sentences_verbatim(slug):
    text = _text(_block(slug))
    md = RENDITIONS[slug]
    for heading in re.findall(r"^#{1,2} (.+)$", md, flags=re.MULTILINE):
        assert _norm(heading) in text, heading
    body = re.sub(r"^#{1,2} .*$", "", md, flags=re.MULTILINE)
    body = re.sub(r"^\d+\. ", "", body, flags=re.MULTILINE)
    body = re.sub(r"^\|[-| ]+\|$", "", body, flags=re.MULTILINE)
    body = body.replace("**", "").replace("`", "")
    for paragraph in (p for p in body.split("\n") if p.strip() and not p.startswith("|")):
        for sentence in re.split(r"(?<=[.!?:]) ", _norm(paragraph)):
            assert sentence in text, sentence
    for row in (r for r in md.split("\n") if r.startswith("|") and not re.match(r"^\|[-| ]+\|$", r)):
        for cell in row.strip("|").split("|"):
            assert _norm(cell) in text, cell


def test_shared_visuals_are_outside_the_renditions_and_described():
    assert DOC.count("<svg") == 2
    assert not any("<svg" in _block(slug) for slug in RENDITIONS)
    text = _text(DOC)
    assert "09:00" in text and "09:30" in text
    assert text.count("Text equivalent:") == 2
    assert text.count("Takeaway:") == 2
    assert "Illustrative and fictional" in text


def test_switcher_script_is_dom_only():
    script = re.search(r"<script>(.*?)</script>", DOC, flags=re.DOTALL).group(1)
    for banned in (
        "localStorage",
        "sessionStorage",
        "parent",
        "fetch",
        "XMLHttpRequest",
        "src=",
        "eval",
        "postMessage",
        "document.cookie",
    ):
        assert banned not in script, banned
    assert "slugs.indexOf" in script


def test_page_is_self_contained():
    assert "<script src" not in DOC
    for attr in re.findall(r'\b(?:src|href)="([^"]*)"', DOC):
        assert attr.startswith("#"), attr
    assert "@import" not in DOC
    assert "prefers-color-scheme:dark" in DOC
