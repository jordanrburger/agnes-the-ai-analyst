from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "app" / "web" / "static" / "artifacts" / "review-helper.js"
JSDOM = ROOT / "web" / "node_modules" / "jsdom"

SCRIPT = r"""
const { JSDOM } = require(process.argv[1]);
const source = require("fs").readFileSync(process.argv[2], "utf8");
const cases = JSON.parse(process.argv[3]);
const out = [];
for (const c of cases) {
  const dom = new JSDOM(c.html, { runScripts: "dangerously" });
  const { window } = dom;
  const sent = [];
  window.parent.postMessage = (m) => sent.push(m);
  const doc = window.document;
  const el = doc.querySelector("#t");
  const range = doc.createRange();
  if (c.mode === "element") {
    range.selectNodeContents(el);
  } else {
    range.setStart(doc.querySelector("#a").firstChild, c.start);
    range.setEnd(doc.querySelector("#a").firstChild, c.end);
  }
  const selection = {
    isCollapsed: false,
    rangeCount: 1,
    getRangeAt: () => range,
    toString: () => c.toString,
  };
  window.getSelection = () => selection;
  window.setTimeout = (fn) => fn();
  const tag = doc.createElement("script");
  tag.setAttribute("data-origin", "https://x.example");
  tag.textContent = source;
  doc.body.appendChild(tag);
  window.document.dispatchEvent(new window.Event("mouseup"));
  out.push(sent.filter((m) => m.type === "pub-select"));
}
console.log(JSON.stringify(out));
"""


def _run(cases: list[dict]) -> list:
    node = shutil.which("node")
    if not node or not JSDOM.exists():
        pytest.skip("node or jsdom not available")
    done = subprocess.run(
        [node, "-e", SCRIPT, str(JSDOM), str(HELPER), json.dumps(cases)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_element_boundary_selection_uses_source_text_not_uppercased_tostring():
    html = '<body><div id="t"><div id="a" class="k">OpenClaw Enterprise</div></div></body>'
    (result,) = _run([{"html": html, "mode": "element", "toString": "OPENCLAW ENTERPRISE"}])
    assert [m["exact"] for m in result] == ["OpenClaw Enterprise"]


def test_transformed_tostring_with_text_boundaries_maps_back_to_source_case():
    html = '<body><div id="t"><div id="a">OpenClaw Enterprise</div></div></body>'
    (result,) = _run([{"html": html, "mode": "text", "start": 0, "end": 8, "toString": "OPENCLAW"}])
    assert [m["exact"] for m in result] == ["OpenClaw"]
