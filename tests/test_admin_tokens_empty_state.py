"""TCRD-347 item 11: /admin/tokens copy.

- The hero subtitle now says what a token grants/carries.
- The empty state said "No tokens match these filters" + a Clear filters
  button even when NO filter was set (e.g. an instance with zero tokens
  issued) — it now distinguishes the two cases.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_TEMPLATE = _ROOT / "app" / "web" / "templates" / "admin_tokens.html"


def _template_html() -> str:
    return _TEMPLATE.read_text(encoding="utf-8")


def _extract_function(tpl: str, signature: str) -> str:
    start = tpl.index(signature)
    depth = 0
    started = False
    for i in range(start, len(tpl)):
        ch = tpl[i]
        if ch == "{":
            depth += 1
            started = True
        elif ch == "}":
            depth -= 1
            if started and depth == 0:
                return tpl[start : i + 1]
    raise AssertionError(f"unbalanced braces extracting {signature!r}")


def test_hero_subtitle_explains_what_a_token_carries():
    html = _template_html()
    assert "carries the issuing user's own access" in html


def _run_render_list(*, status: str, user: str) -> dict:
    tpl = _template_html()
    fn = _extract_function(tpl, "function renderList() {")

    node = tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False)
    script = f"""
function makeEl() {{
  return {{ style: {{ display: "" }}, textContent: "" }};
}}
const elements = {{
  "tokens-list": {{ ...makeEl(), innerHTML: "", appendChild: () => {{}}, querySelectorAll: () => [] }},
  "tokens-loading": makeEl(),
  "tokens-empty": makeEl(),
  "clear-filters-btn": makeEl(),
}};
const queryElements = {{
  "#tokens-empty .empty-title": makeEl(),
  "#tokens-empty .empty-body": makeEl(),
}};
const document = {{
  getElementById: (id) => elements[id],
  querySelector: (sel) => queryElements[sel],
}};
function updateCounts() {{}}
function syncFilterChips() {{}}
function applyFilters(items) {{ return items; }}
function sortItems(items) {{ return items; }}
let allTokens = [];
let filters = {{ status: {json.dumps(status)}, user: {json.dumps(user)} }};
{fn}
renderList();
console.log(JSON.stringify({{
  emptyDisplay: elements["tokens-empty"].style.display,
  title: queryElements["#tokens-empty .empty-title"].textContent,
  body: queryElements["#tokens-empty .empty-body"].textContent,
  clearBtnDisplay: elements["clear-filters-btn"].style.display,
}}));
"""
    node.write(script)
    node.close()
    try:
        proc = subprocess.run(["node", node.name], capture_output=True, text=True)
    finally:
        Path(node.name).unlink(missing_ok=True)
    if proc.returncode == 127:
        pytest.skip("node unavailable")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


def test_no_filters_and_no_tokens_does_not_offer_to_clear_filters():
    out = _run_render_list(status="all", user="")
    assert out["emptyDisplay"] == "block"
    assert "match these filters" not in out["title"]
    assert out["clearBtnDisplay"] == "none"


def test_an_active_status_filter_still_offers_to_clear_filters():
    out = _run_render_list(status="expired", user="")
    assert "match these filters" in out["title"]
    assert out["clearBtnDisplay"] == ""


def test_an_active_owner_filter_still_offers_to_clear_filters():
    out = _run_render_list(status="all", user="alice@x.com")
    assert "match these filters" in out["title"]
    assert out["clearBtnDisplay"] == ""
