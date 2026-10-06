from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "web" / "static" / "js" / "agents_spending.js"

_HARNESS = r"""
global.window = global;
const handlers = {};
const body = { innerHTML: '' };
const copied = [];
Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: (t) => { copied.push(t); return Promise.resolve(); } } }, configurable: true, writable: true });
window.location = { origin: 'https://agnes.example.com' };
window.BuilderShell = {
  esc: (s) => String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;'),
  section: (o) => o.body,
};
global.document = {
  getElementById: (id) => id === 'ag-wallet-data' ? { textContent: JSON.stringify({ available: true, allowance: null }) } : null,
  querySelector: (sel) => sel === '[data-sp-body]' ? body : null,
  addEventListener: (n, f) => { (handlers[n] ||= []).push(f); },
};
const calls = [];
let reply = (url, init) => ({ ok: true, status: 200, body: [] });
global.fetch = (url, init) => {
  calls.push({ url, method: init.method, body: init.body ? JSON.parse(init.body) : null });
  const r = reply(url, init);
  return Promise.resolve({ ok: r.ok, status: r.status, json: () => Promise.resolve(r.body) });
};
const tick = () => new Promise((r) => setTimeout(r, 0));
function fire(name, attrs, value) {
  const target = {
    value,
    disabled: false,
    getAttribute: (k) => Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null,
    hasAttribute: (k) => Object.prototype.hasOwnProperty.call(attrs, k),
  };
  target.closest = () => target;
  (handlers[name] || []).forEach((f) => f({ target }));
}
function agent(over) {
  return Object.assign({ id: 'ag1', slug: 'researcher', name: 'Researcher', mine: true,
    plugins_mode: 'selected', connections_mode: 'selected', tables_mode: 'selected', memory_mode: 'selected' }, over || {});
}
const out = {};
"""


def _run(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = _HARNESS + JS.read_text() + "\n(async () => {\n" + body + "\nconsole.log(JSON.stringify(out));\n})();"
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_owner_sees_the_token_control():
    out = _run(
        "const a = agent(); await window.AgentSpending.open(a); await tick();"
        "out.html = window.AgentSpending.sectionHtml(a, 7, false);"
    )
    assert "Create agent token for desktop use" in out["html"]
    assert "data-sp-tok-create" in out["html"]
    assert 'data-sp-tok="name"' in out["html"]
    assert 'data-sp-tok="days"' in out["html"]


def test_non_owner_sees_no_token_control():
    out = _run(
        "const a = agent({ mine: false }); await window.AgentSpending.open(a); await tick();"
        "out.html = window.AgentSpending.sectionHtml(a, 7, false);"
    )
    assert "Create agent token" not in out["html"]


def test_unscoped_agent_explains_why_it_cannot_get_a_token():
    out = _run(
        "const a = agent({ tables_mode: 'all' }); await window.AgentSpending.open(a); await tick();"
        "out.html = window.AgentSpending.sectionHtml(a, 7, false);"
    )
    assert "Create agent token for desktop use" in out["html"]
    assert "data-sp-tok-create" not in out["html"]
    assert "everything you can" in out["html"]


def test_create_posts_name_and_expiry_and_shows_the_token_once_with_next_commands():
    out = _run(
        "const a = agent({ slug: 'res<b>' }); await window.AgentSpending.open(a); await tick();"
        "window.AgentSpending.sectionHtml(a, 7, false);"
        "reply = (url) => url.indexOf('/tokens') > 0"
        "  ? { ok: true, status: 200, body: { id: 't1', token: 'eyJ<tok>', expires_at: '2027-01-01' } }"
        "  : { ok: true, status: 200, body: [] };"
        "fire('input', { 'data-sp-tok': 'name' }, 'laptop <x>');"
        "fire('change', { 'data-sp-tok': 'days' }, '30');"
        "fire('click', { 'data-sp-tok-create': '' });"
        "await tick(); await tick();"
        "out.calls = calls; out.html = body.innerHTML;"
        "fire('click', { 'data-sp-tok-copy': '' }); await tick();"
        "out.copied = copied;"
        "window.AgentSpending.close(); await window.AgentSpending.open(a); await tick();"
        "out.reopened = window.AgentSpending.sectionHtml(a, 7, false);"
    )
    post = [c for c in out["calls"] if c["method"] == "POST"]
    assert post == [{"url": "/api/v1/agents/ag1/tokens", "method": "POST", "body": {"name": "laptop <x>", "expires_in_days": 30}}]
    html = out["html"]
    assert "eyJ&lt;tok&gt;" in html and "eyJ<tok>" not in html
    assert (
        "agnes auth import-token --server https://agnes.example.com --skip-verify" in html
    )
    assert (
        "import-token --token" not in html
    )
    assert "agnes wallet status" in html
    assert "AGNES_CONFIG_DIR=~/.config/agnes-res&lt;b&gt;" in html
    assert "shown once" in html
    assert "data-sp-tok-copy" in html
    assert out["copied"] == ["eyJ<tok>"]
    assert "eyJ" not in out["reopened"]


def test_refusal_is_shown_readably():
    out = _run(
        "const a = agent(); await window.AgentSpending.open(a); await tick();"
        "window.AgentSpending.sectionHtml(a, 7, false);"
        "reply = (url) => url.indexOf('/tokens') > 0"
        "  ? { ok: false, status: 403, body: { detail: { code: 'agent_not_selected_mode', message: 'raw' } } }"
        "  : { ok: true, status: 200, body: [] };"
        "fire('click', { 'data-sp-tok-create': '' });"
        "await tick(); await tick();"
        "out.html = body.innerHTML;"
        "reply = (url) => url.indexOf('/tokens') > 0"
        "  ? { ok: false, status: 403, body: { detail: 'This endpoint requires an interactive session, not a PAT' } }"
        "  : { ok: true, status: 200, body: [] };"
        "fire('click', { 'data-sp-tok-create': '' });"
        "await tick(); await tick();"
        "out.session = body.innerHTML;"
    )
    assert "everything you can" in out["html"]
    assert "requires an interactive session" in out["session"]


def test_empty_name_is_refused_before_calling_the_server():
    out = _run(
        "const a = agent(); await window.AgentSpending.open(a); await tick();"
        "window.AgentSpending.sectionHtml(a, 7, false);"
        "fire('input', { 'data-sp-tok': 'name' }, '   ');"
        "fire('click', { 'data-sp-tok-create': '' });"
        "await tick();"
        "out.calls = calls; out.html = body.innerHTML;"
    )
    assert not [c for c in out["calls"] if c["method"] == "POST"]
    assert "Give the token a name." in out["html"]


def test_structured_credential_refusal_shows_its_message():
    out = _run(
        "const a = agent(); await window.AgentSpending.open(a); await tick();"
        "window.AgentSpending.sectionHtml(a, 7, false);"
        "reply = (url) => url.indexOf('/tokens') > 0"
        "  ? { ok: false, status: 403, body: { detail: { code: 'sandbox_credential_not_allowed',"
        " message: 'Ask the person to do it in the web UI.' } } }"
        "  : { ok: true, status: 200, body: [] };"
        "fire('click', { 'data-sp-tok-create': '' });"
        "await tick(); await tick();"
        "out.html = body.innerHTML;"
    )
    assert "Ask the person to do it in the web UI." in out["html"]
    assert "Something went wrong" not in out["html"]
