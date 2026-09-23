"""A read that skips every row must not read as "the server has no apps".

``linked_projection.skipped`` was added so that "0 new, 0 updated" over N
dropped rows sends the reader at the columns rather than upstream (#1373).
The shared panel carried the count but rendered it only under the app rows —
and when every row is skipped there are no rows, so the one case the counter
exists for showed "The server listed no apps. It answered, and the list was
empty." Live case: a Keboola project with one running app, read through
``get_data_apps``, reported as empty.

Driven under node against the SHIPPED panel with a scripted ``fetch``, so the
assertion is on what an admin sees after a real read sequence (PUT the tool
into materialize mode → POST materialize → GET the linked rows), not on a
string in the source.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "app" / "web" / "static" / "js" / "components" / "linked_apps_panel.js"

#: What ``POST /materialize`` answered on the live run: the tool wrote a
#: one-row table, the projection could link none of it, and it named the
#: columns on offer.
_ALL_SKIPPED = {
    "tables": [{"table": "get_data_apps", "rows": 1, "size_bytes": 6572}],
    "errors": [],
    "linked_projection": {
        "created": 0,
        "updated": 0,
        "hidden": 0,
        "skipped": 1,
        "columns": ["component_id", "configuration_id", "deployment_url", "state"],
        "projection_map": None,
    },
}


def _read_then_render(materialize_response: dict, apps: list) -> dict:
    """Run one read through the shipped panel and return what it renders.

    Returns ``{"html": ..., "summary": ..., "state": ..., "calls": [...]}``.
    """
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = f"""
      global.window = {{}};
      const calls = [];
      global.fetch = function (url, opts) {{
        opts = opts || {{}};
        calls.push({{ url: String(url), method: opts.method || 'GET', body: opts.body || null }});
        let body = null;
        if (url.indexOf('/materialize') >= 0) body = {json.dumps(materialize_response)};
        else if (url.indexOf('/api/data-apps') >= 0) body = {json.dumps(apps)};
        else body = {{}};
        return Promise.resolve({{ ok: true, status: 200, json: () => Promise.resolve(body) }});
      }};
      const src = require('fs').readFileSync({str(PANEL)!r}, 'utf8');
      new Function('window', src)(global.window);
      const panel = window.LinkedAppsPanel.create({{
        sourceId: 'src1', toolId: 'src1__get_data_apps',
        candidates: [{{ tool_id: 'src1__get_data_apps', name: 'get_data_apps', rank: 0 }}],
        groups: () => [], onChange: () => {{}},
      }});
      panel.handle({{ hasAttribute: (a) => a === 'data-la-read' }});
      (async () => {{
        for (let i = 0; i < 20; i++) await new Promise((r) => setTimeout(r, 0));
        console.log(JSON.stringify({{ html: panel.html(), summary: panel.summary(), state: panel.state(), calls }}));
      }})();
    """
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_a_read_that_skipped_every_row_says_so():
    got = _read_then_render(_ALL_SKIPPED, [])
    html = got["html"]
    assert "The server listed no apps" not in html, "every row was skipped, yet the panel reports an empty upstream"
    assert "could not be read" in html
    assert "The server listed 1 app, but none could be read" in html, "the count is not stated"


def test_the_columns_on_offer_are_named_so_the_admin_can_map_them():
    html = _read_then_render(_ALL_SKIPPED, [])["html"]
    for col in ("configuration_id", "deployment_url"):
        assert col in html, f"{col} was on offer and the panel does not say so"


def test_the_panel_hands_the_page_the_skipped_count():
    """The standalone page's left pane reads ``state()``; this is the contract
    its preview branch depends on, exercised as behavior rather than as text."""
    assert _read_then_render(_ALL_SKIPPED, [])["state"]["skipped"] == 1
    assert _read_then_render(_ALL_SKIPPED, [])["state"]["total"] == 0


def test_the_summary_does_not_call_a_fully_skipped_read_empty():
    got = _read_then_render(_ALL_SKIPPED, [])
    assert got["summary"] != "none listed"
    assert "1" in got["summary"]


def test_a_genuinely_empty_read_still_reads_as_empty():
    """The other branch stays: skipped 0 and no rows IS an empty upstream."""
    empty = json.loads(json.dumps(_ALL_SKIPPED))
    empty["tables"] = []
    empty["linked_projection"].update({"skipped": 0, "columns": []})
    got = _read_then_render(empty, [])
    assert "The server listed no apps" in got["html"]
    assert got["summary"] == "none listed"


def test_the_standalone_pages_preview_does_not_call_a_fully_skipped_read_empty():
    """The left pane of ``/admin/linked-apps`` previews the outcome from the
    panel's ``state()``; with every row skipped it said "That server lists no
    apps" while the panel beside it said the opposite. Two panes, one read,
    two verdicts — the drift the shared panel exists to prevent."""
    import re

    page = (ROOT / "app" / "web" / "static" / "js" / "components" / "linked_apps_page.js").read_text(encoding="utf-8")
    body = re.search(r"function previewBody\(\) \{(.*?)\n  \}", page, re.DOTALL)
    assert body, "previewBody moved — re-point this guard"
    body = body.group(1)
    # A source-level check, and only as strong as one can be: the state it reads
    # is proven as behavior above, so this pins that the EMPTY branch asks it,
    # and asks BEFORE it says "lists no apps" — a skipped case moved behind that
    # return, or a condition that can no longer be reached, is what it must catch.
    block = re.search(r"\n    if \(!progress\.total\) \{\n(.*?)\n    \}\n", body, re.DOTALL)
    assert block, "the empty branch of previewBody moved — re-point this guard"
    inner = block.group(1)
    assert "if (progress.skipped) {" in inner, "the empty branch never asks about skipped rows"
    assert inner.index("if (progress.skipped) {") < inner.index("That server lists no apps"), (
        "the skipped case is answered after the empty verdict has already returned"
    )
