"""The panel follows its host's candidates without forgetting a read that is still good.

A host that owns a list of eligible listers (the MCP builder's Tools toggles, a
fresh connection check) used to point the panel once, when the source first had
an id, and never again. Switching the selected lister off in Tools then left
"Read the app list" going through it: the apps were cataloged from a tool the
admin had just turned off, and the chooser still offered whatever it was handed
the first time.

The fix that suggests itself — point the panel again on every change — is wrong
in the other direction: `setSource` drops what was read, so flipping an
unrelated tool would throw away a good read, and a lister the admin picked in
the chooser would be replaced by the top-ranked one. `sync` is the middle: it
keeps the tool the panel is reading through while it is still offered, and
moves the read only when it is not.

Driven under node against the SHIPPED panel with a scripted ``fetch``, so what
is asserted is which tool the next read goes through, not a string in the source.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "app" / "web" / "static" / "js" / "components" / "linked_apps_panel.js"

_PRELUDE = r"""
global.window = {};
const calls = [];
const MATERIALIZED = { tables: [], errors: [], linked_projection: {
  created: 1, updated: 0, hidden: 0, skipped: 0, columns: ['id', 'url', 'name'], projection_map: null } };
global.fetch = function (url, opts) {
  opts = opts || {};
  calls.push({ url: String(url), method: opts.method || 'GET', body: opts.body || null });
  let body = {};
  if (String(url).indexOf('/materialize') >= 0) body = MATERIALIZED;
  else if (String(url).indexOf('/api/data-apps') >= 0)
    body = [{ id: 'app_1', slug: 'kbc-1-abc', name: 'Sales', external_url: 'https://example.com/a' }];
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
};
const src = require('fs').readFileSync(PANEL_PATH, 'utf8');
new Function('window', src)(global.window);
const T1 = { tool_id: 't1', name: 'get_data_apps', rank: 0 };
const T2 = { tool_id: 't2', name: 'list_data_apps', rank: 0 };
const panel = window.LinkedAppsPanel.create({
  sourceId: 'src1', toolId: 't1', candidates: [T1, T2], groups: () => [], onChange: () => {},
});
const settle = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setTimeout(r, 0)); };
const read = async () => { panel.handle({ hasAttribute: (a) => a === 'data-la-read' }); await settle(); };
// The tool the LAST read went through, by what it sent to /materialize.
const readVia = () => {
  const m = calls.filter((c) => c.url.indexOf('/materialize') >= 0).pop();
  return m ? JSON.parse(m.body).tool_id : null;
};
const pick = (toolId) => panel.handleInput({
  hasAttribute: (a) => a === 'data-la-lister', getAttribute: () => '1', value: toolId,
});
"""


def _run(steps: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        f"const PANEL_PATH = {str(PANEL)!r};\n"
        + _PRELUDE
        + "\n(async () => {\n"
        + steps
        + "\n})().catch((e) => { console.error(e); process.exit(1); });\n"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_a_tool_still_on_offer_keeps_what_was_read_and_the_choice():
    """A re-rank, or an unrelated toggle, is not a reason to forget a good read."""
    res = _run(
        r"""
  await read();
  const before = panel.state().fetched;
  panel.sync('src1', [T2, T1]);          // re-ranked; t1 is still offered
  const kept = panel.state().fetched;
  await read();
  console.log(JSON.stringify({ before, kept, via: readVia(), html: panel.html() }));
"""
    )
    assert res["before"] is True, "the first read never completed, so this measured nothing"
    assert res["kept"] is True, "a tool that is still offered lost what it had read"
    assert res["via"] == "t1", f"the read moved to another tool for no reason: {res['via']}"
    html = res["html"]
    assert html.index('value="t2"') < html.index('value="t1"'), "the chooser was not handed the new candidate order"
    assert 'value="t1" selected' in html, "the chooser no longer shows the tool the panel reads through"


def test_a_tool_no_longer_on_offer_moves_the_read_and_drops_what_was_read():
    """Devin's example: two listers, the first is switched off. The read must go
    through the other, and the first one's apps must not sit under its name."""
    res = _run(
        r"""
  await read();
  panel.sync('src1', [T2]);
  const dropped = !panel.state().fetched;
  await read();
  const puts = calls.filter((c) => c.method === 'PUT').map((c) => c.url);
  console.log(JSON.stringify({ dropped, via: readVia(), puts }));
"""
    )
    assert res["dropped"] is True, "a list read through a tool that is gone stayed on screen"
    assert res["via"] == "t2", f"Read went through a tool that is no longer offered: {res['via']}"
    assert res["puts"][-1].endswith("/api/admin/mcp-tools/t2"), res["puts"]
    assert not any(p.endswith("/api/admin/mcp-tools/t1") for p in res["puts"][1:]), (
        "the deselected tool was switched into materialize mode again"
    )


def test_a_lister_the_admin_picked_survives_a_re_rank():
    """The regression the obvious fix would introduce: pointing the panel at the
    top-ranked candidate on every change replaces what the admin chose."""
    res = _run(
        r"""
  pick('t2');
  panel.sync('src1', [T1, T2]);
  await read();
  console.log(JSON.stringify({ via: readVia() }));
"""
    )
    assert res["via"] == "t2", f"the admin's pick was replaced by the top-ranked tool: {res['via']}"


def test_a_different_source_is_a_different_context():
    res = _run(
        r"""
  await read();
  panel.sync('src2', [T1, T2]);
  console.log(JSON.stringify({ fetched: panel.state().fetched, source: panel.sourceId() }));
"""
    )
    assert res["source"] == "src2"
    assert res["fetched"] is False, "one source's apps were left showing under another's name"


def test_nothing_on_offer_leaves_nothing_to_read_through():
    res = _run(
        r"""
  panel.sync('src1', []);
  panel.sync('src1', []);                // idempotent, and must not throw
  const before = calls.length;
  await read();
  console.log(JSON.stringify({ requests: calls.length - before }));
"""
    )
    assert res["requests"] == 0, "Read sent a request with no tool to read through"


def test_syncing_what_is_already_true_changes_nothing():
    res = _run(
        r"""
  await read();
  panel.sync('src1', [T1, T2]);
  panel.sync('src1', [T1, T2]);
  console.log(JSON.stringify({ fetched: panel.state().fetched, via: readVia() }));
"""
    )
    assert res["fetched"] is True
    assert res["via"] == "t1"
