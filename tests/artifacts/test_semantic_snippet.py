from __future__ import annotations

from src.artifacts.semantic_search import _best_section


def test_best_section_snippet_drops_html_comments():
    text = "Plan\n\n<!-- lang:cs --> **Kdo:** Petr\n<!-- lang:en --> **Who:** Peter"
    candidate = {
        "version_number": 1,
        "sections": [{"heading": "", "text": text, "page_id": None, "page_title": None}],
    }
    out = _best_section(candidate, {"head_version": 1, "title": "Plan"})
    assert out is not None
    assert out["snippet"].startswith("**Kdo:**")
    assert "<!--" not in out["snippet"]
