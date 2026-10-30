from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class _Elements(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag, attrs):
        self.found.append((tag, dict(attrs)))


def _element(html: str, element_id: str) -> tuple[str, dict[str, str | None]]:
    parser = _Elements()
    parser.feed(html)
    matches = [(tag, attrs) for tag, attrs in parser.found if attrs.get("id") == element_id]
    assert len(matches) == 1, f"expected exactly one #{element_id}, found {len(matches)}"
    return matches[0]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _page(seeded_app, path: str, token_key: str = "admin_token") -> str:
    response = seeded_app["client"].get(path, headers=_auth(seeded_app[token_key]))
    assert response.status_code == 200, path
    return response.text


def _named(attrs: dict[str, str | None]) -> str:
    return (attrs.get("aria-label") or "").strip()


class TestGlobalSearchHasAName:
    def test_the_rail_search_box_is_named_by_more_than_its_placeholder(self, seeded_app):
        _, attrs = _element(_page(seeded_app, "/library", "analyst_token"), "global-search")
        assert _named(attrs)


def _function_body(source: str, name: str) -> str:
    match = re.search(rf"function {name}\(.*?\n  \}}\n", source, re.DOTALL)
    assert match, f"{name} not found"
    return match.group(0)


FOCUS_HARNESS = r"""
class El {
  constructor(id, cls) {
    this.id = id; this.attrs = {}; this.connected = true;
    this.classList = { contains: (c) => c === cls };
  }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  focus(opts) { document.activeElement = this; focusOpts.push(opts || null); }
}
const focusOpts = [];
let current = new El('pv-conv', 'ag-conv');
const document = {
  activeElement: null,
  contains: (el) => el.connected,
  querySelector: (sel) => (sel === '[id="pv-conv"]' || sel === '.ag-conv[id="pv-conv"]') && current.connected ? current : null,
};
Object.defineProperty(El.prototype, 'outerHTML', {
  set(html) { this.connected = false; current = new El('pv-conv', 'ag-conv'); },
});
"""
