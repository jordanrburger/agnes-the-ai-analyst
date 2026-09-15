"""chat_dashboard.js's suggestions fetch, executed under node (review round 1, I1).

Two callers can invoke ``updateDashboardSuggestions`` for the same page load
— ``initChatDashboard`` at boot, and chat.js again after its sidebar sync —
and before the fetch-coalescing fix both started their own
``GET /api/chat/suggestions`` request. If the second call's response landed
while the first was still in flight, both cleared-then-appended onto the
list independently and duplicated every card. This test runs the real
module (not a text scan — the precedent is
``tests/test_admin_access_renderers.py``) under a stubbed ``document`` and
``fetch``, fires two overlapping calls, and asserts on the ACTUAL count of
network calls and rendered cards rather than inferring it from source text.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

MODULE_PATH = Path("app/web/static/js/chat_dashboard.js").resolve()

_SCRIPT = r"""
(async () => {
  const { pathToFileURL } = require("url");

  let fetchCalls = 0;
  let resolveFetch;
  const responseBody = {
    items: [
      { id: "summarize", label: "Summarize a document", icon: "doc",
        description: "Key points from any document in your company knowledge",
        action: { kind: "prompt", text: "opener text" }, sources: [] },
    ],
  };

  globalThis.fetch = () => {
    fetchCalls += 1;
    return new Promise((resolve) => { resolveFetch = resolve; });
  };

  // Minimal DOM: enough for `$`, `_renderActionCard` (createElement/append/
  // appendChild/setAttribute/dataset) and the three state toggles (.hidden).
  function makeEl() {
    const el = {
      className: "",
      hidden: false,
      dataset: {},
      _children: [],
      textContent: "",
      get innerHTML() { return this._html || ""; },
      set innerHTML(v) { this._html = v; if (v === "") this._children = []; },
      appendChild(child) { this._children.push(child); return child; },
      append(...items) { this._children.push(...items); },
      setAttribute() {},
      addEventListener() {},
      closest() { return null; },
    };
    return el;
  }

  const nodes = {};
  for (const id of [
    "rdb-actions", "rdb-actions-list", "rdb-actions-loading",
    "rdb-actions-empty", "rdb-actions-failed", "rdb-actions-retry",
  ]) {
    nodes[id] = makeEl();
  }

  globalThis.document = {
    getElementById: (id) => nodes[id] || null,
    createElement: () => makeEl(),
    createDocumentFragment: () => makeEl(),
  };

  const mod = await import(pathToFileURL(process.argv[1]).href);

  // Simulate the real overlap: initChatDashboard's call, then chat.js's
  // second call BEFORE the first has resolved.
  const p1 = mod.updateDashboardSuggestions(null);
  const p2 = mod.updateDashboardSuggestions(null);

  // Let both calls run up to their `await fetch(...)` before the response
  // lands, same as a real network round-trip.
  await new Promise((r) => setTimeout(r, 0));
  const callsBeforeResponse = fetchCalls;

  resolveFetch({ ok: true, json: async () => responseBody });
  await Promise.all([p1, p2]);

  console.log(JSON.stringify({
    fetchCalls,
    callsBeforeResponse,
    listChildren: nodes["rdb-actions-list"]._children.length,
    failedHidden: nodes["rdb-actions-failed"].hidden,
    emptyHidden: nodes["rdb-actions-empty"].hidden,
  }));
})().catch((err) => {
  console.error(err.stack || String(err));
  process.exit(1);
});
"""


def _run() -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-e", _SCRIPT, str(MODULE_PATH)], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_two_concurrent_callers_share_one_fetch_and_render_once():
    result = _run()
    assert result["callsBeforeResponse"] == 1, "both concurrent callers must await the SAME in-flight fetch"
    assert result["fetchCalls"] == 1, "exactly one GET /api/chat/suggestions per page load"
    assert result["listChildren"] == 1, "one server item must render as exactly one card, not duplicated"
    assert result["failedHidden"] is True
    assert result["emptyHidden"] is True
