from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WATCH = ROOT / "app" / "web" / "static" / "js" / "identity_watch.js"
ACTIVITY = ROOT / "app" / "web" / "templates" / "me_activity.html"

_HARNESS = r"""
global.window = global;
const listeners = {};
const banner = {
  hidden: true,
  attrs: { 'data-account-id': 'admin1' },
  who: { textContent: '' },
  getAttribute(k) { return this.attrs[k]; },
  querySelector(sel) { return sel === '[data-identity-watch-who]' ? this.who : null; },
};
let hasBanner = true;
const errorEl = { hidden: true, textContent: '' };
const created = [];
global.document = {
  visibilityState: 'visible',
  body: { appendChild() {} },
  querySelector(sel) {
    if (sel === '.identity-watch') return hasBanner ? banner : null;
    if (sel === '#panel-sessions [data-download-error]') return errorEl;
    return null;
  },
  createElement() {
    const a = { clicked: false, click() { this.clicked = true; }, remove() {} };
    created.push(a);
    return a;
  },
  addEventListener(n, f) { (listeners[n] ||= []).push(f); },
};
window.addEventListener = (n, f) => { (listeners[n] ||= []).push(f); };
global.URL = { createObjectURL: () => 'blob:x', revokeObjectURL() {} };
const calls = [];
const replies = {};
global.fetch = (url) => {
  calls.push(url);
  const r = replies[url] || { status: 500 };
  return Promise.resolve({
    ok: r.status >= 200 && r.status < 300,
    status: r.status,
    redirected: !!r.redirected,
    json: () => Promise.resolve(r.body || null),
    blob: () => Promise.resolve('blob'),
  });
};
const tick = () => new Promise((r) => setTimeout(r, 0));
const out = {};
"""


def between(text: str, start: str, end: str) -> str:
    a = text.index(start)
    return text[a : text.index(end, a)]


def run(body: str, *, with_page: bool = False) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    page = ""
    if with_page:
        page = between(
            ACTIVITY.read_text(),
            "    function sessionDownloadError(status, change) {",
            "    document.querySelector('#panel-sessions [data-rows]')",
        )
    script = (
        _HARNESS
        + WATCH.read_text()
        + "\n"
        + page
        + "\n(async () => {\n"
        + body
        + "\nconsole.log(JSON.stringify(out));\n})();"
    )
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])
