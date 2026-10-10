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


_MANDATE = (
    "const m = { id: 'm1', agent_id: 'ag1', session_id: null, status: 'active', amount_usd: '5', period: 'none',"
    " per_purchase_cap_usd: '1', expires_at: '2026-12-01T00:00:00Z', task: 'buy data', revision: 3 };"
    "reply = (url, init) => init.method === 'PATCH' ? { ok: true, status: 200, body: Object.assign({}, m, JSON.parse(init.body), { revision: 4 }) }"
    " : { ok: true, status: 200, body: [m] };"
)


def test_mandate_offers_edit_instead_of_revoke_and_recreate():
    out = _run(
        _MANDATE + "const a = agent(); await window.AgentSpending.open(a); await tick();"
        "out.html = window.AgentSpending.sectionHtml(a, 7, false);"
    )
    assert "data-sp-edit-open" in out["html"]
    assert "revoke it and set a new one" not in out["html"]
    assert "data-sp-revoke" in out["html"]


@pytest.mark.parametrize(("seconds", "shown"), [("900", "up to 15 min"), ("90", "up to 90 s"), ("7200", "up to 2 h")])
def test_mandate_shows_the_payment_window_for_newly_signed_payments(seconds, shown):
    out = _run(
        _MANDATE + f"m.authorization_ceiling_seconds = {seconds}; m.authorization_ceiling_error = null;"
        "const a = agent(); await window.AgentSpending.open(a); await tick();"
        "out.html = window.AgentSpending.sectionHtml(a, 7, false);"
    )
    assert f"Payment window for newly signed payments: {shown}." in out["html"]
    assert "until its window ends" in out["html"]
    assert "not a payment the merchant already holds" in out["html"]


def test_mandate_says_when_the_payment_window_is_misconfigured():
    out = _run(
        _MANDATE + "m.authorization_ceiling_seconds = null; m.authorization_ceiling_error = 'invalid';"
        "const a = agent(); await window.AgentSpending.open(a); await tick();"
        "out.html = window.AgentSpending.sectionHtml(a, 7, false);"
    )
    assert "Payment window: misconfigured" in out["html"]
    assert "up to" not in out["html"]


def test_edit_sends_only_changed_fields_with_the_revision_it_read():
    out = _run(
        _MANDATE + "const a = agent(); await window.AgentSpending.open(a); await tick();"
        "fire('click', { 'data-sp-edit-open': '' }); "
        "window.AgentSpending.sectionHtml(a, 7, false);"
        "fire('input', { 'data-sp-edit-field': 'amount' }, '8');"
        "fire('input', { 'data-sp-edit-field': 'cap' }, '');"
        "fire('click', { 'data-sp-edit-save': '' }); await tick();"
        "out.call = calls.filter((c) => c.method === 'PATCH')[0];"
        "out.html = window.AgentSpending.sectionHtml(a, 7, false);"
    )
    assert out["call"]["url"] == "/api/v1/wallet/mandates/m1"
    assert out["call"]["body"] == {"expected_revision": 3, "amount_usd": "8", "per_purchase_cap_usd": None}
    assert "$8" in out["html"] and "data-sp-edit-save" not in out["html"]


def test_edit_with_no_changes_does_not_call_the_server():
    out = _run(
        _MANDATE + "const a = agent(); await window.AgentSpending.open(a); await tick();"
        "fire('click', { 'data-sp-edit-open': '' }); "
        "fire('click', { 'data-sp-edit-save': '' }); await tick();"
        "out.patches = calls.filter((c) => c.method === 'PATCH').length;"
    )
    assert out["patches"] == 0


def test_revision_conflict_reloads_the_mandate_and_keeps_the_message():
    out = _run(
        _MANDATE + "let patched = false;"
        "reply = (url, init) => init.method === 'PATCH' ? { ok: false, status: 409, body: { detail: { code: 'mandate_revision_conflict' } } }"
        " : { ok: true, status: 200, body: [Object.assign({}, m, { amount_usd: '9', revision: 5 })] };"
        "const a = agent(); await window.AgentSpending.open(a); await tick();"
        "fire('click', { 'data-sp-edit-open': '' }); "
        "fire('input', { 'data-sp-edit-field': 'amount' }, '8');"
        "fire('click', { 'data-sp-edit-save': '' }); await tick(); await tick();"
        "out.html = window.AgentSpending.sectionHtml(a, 7, false);"
    )
    assert "$9" in out["html"]
    assert "changed while you were editing" in out["html"]
    assert "data-sp-edit-save" not in out["html"]


@pytest.mark.parametrize(
    "pattern",
    [
        r"=>",
        r"\w\?\.[\w\[(]",
        r"\?\?",
        r"(^|[\s;(])(let|const)\s",
        r"`",
        r"(^|[\s;(])(async|await)\s",
        r"\.\.\.\w",
        r"\|\|=|&&=",
    ],
)
def test_spending_script_stays_at_the_syntax_level_of_older_browsers(pattern):
    import re

    source = JS.read_text()
    assert re.search(pattern, source, re.MULTILINE) is None


def test_shared_agent_teammate_sees_own_budget_form_without_token_or_pat_promise():
    out = _run(
        "const a = agent({ mine: false }); await window.AgentSpending.open(a); await tick();"
        "out.html = window.AgentSpending.sectionHtml(a, 6, false);"
    )
    html = out["html"]
    assert "data-sp-save" in html
    assert "your own budget for your runs of this agent" in html
    assert "agent tokens (PATs) can spend this budget" not in html
    assert "Create agent token" not in html


def test_shared_agent_teammate_can_create_their_own_mandate():
    out = _run(
        "const a = agent({ mine: false }); await window.AgentSpending.open(a); await tick();"
        "window.AgentSpending.sectionHtml(a, 6, false);"
        "fire('input', { 'data-sp-field': 'amount' }, '5.00');"
        "fire('input', { 'data-sp-field': 'task' }, 'buy the weekly report');"
        "fire('input', { 'data-sp-field': 'expires' }, '2030-01-01');"
        "reply = (url, init) => init.method === 'POST'"
        "  ? { ok: true, status: 200, body: { id: 'm1', agent_id: 'ag1', amount_usd: '5.00', period: 'none', task: 'buy the weekly report', expires_at: '2030-01-01T23:59:59Z', revision: 1 } }"
        "  : { ok: true, status: 200, body: [] };"
        "fire('click', { 'data-sp-save': '' });"
        "await tick(); await tick();"
        "out.calls = calls; out.html = body.innerHTML;"
    )
    post = [c for c in out["calls"] if c["method"] == "POST"]
    assert len(post) == 1 and post[0]["url"] == "/api/v1/wallet/mandates"
    assert post[0]["body"]["agent_id"] == "ag1"
    assert "data-sp-revoke" in out["html"]
