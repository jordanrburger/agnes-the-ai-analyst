from __future__ import annotations

from pathlib import Path

CHAT = Path("app/web/static/js/chat.js").read_text(encoding="utf-8")


def _loader() -> str:
    start = CHAT.index("async function _loadArtifacts(q)")
    return CHAT[start : CHAT.index("const res = await fetch", start)]


def test_a_search_lets_the_server_rank_by_relevance():
    body = _loader()
    assert 'sort: "updated"' not in body
    assert 'if (q) qs.set("q", q.slice(0, 200));\n      else qs.set("sort", "updated");' in body
