import html
import re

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
