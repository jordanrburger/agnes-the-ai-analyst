from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGE_JS = ROOT / "app" / "web" / "static" / "js" / "admin" / "data_sources_page.js"
HELPERS_JS = ROOT / "app" / "web" / "static" / "js" / "ds_helpers.js"
MODE_JS = ROOT / "app" / "web" / "static" / "js" / "enforcement_mode.js"
WIZARD = ROOT / "app" / "web" / "templates" / "_add_data_wizard.html"

FUNCTIONS = (
    "function _enforcementMode(row) {",
    "function _enforcementMeaning(mode) {",
    "function _enforcementTagHtml(row) {",
    "function _enforcementFactHtml(row) {",
    "function _enforcementFailure(body, fallback) {",
    "async function saveEnforcementMode(id) {",
    "async function deleteConn(id) {",
    "async function setDefaultConn(id) {",
    "async function _loadBqConnection() {",
    "async function _saveBigQueryAndContinue() {",
)


def _extract(source: str, signature: str) -> str:
    start = source.index(signature)
    depth = 0
    started = False
    for i in range(start, len(source)):
        if source[i] == "{":
            depth += 1
            started = True
        elif source[i] == "}":
            depth -= 1
            if started and depth == 0:
                return source[start : i + 1]
    raise AssertionError(signature)


def _const(source: str, name: str) -> str:
    start = source.index(f"const {name} =")
    return source[start : source.index(";\n", start) + 2]


PRELUDE = r"""
const calls = { fetch: [], confirm: [], toasts: [], steps: [], rendered: 0, reloaded: 0 };
let replies = [];
let confirmAnswer = true;
const els = new Map();
function el(id) {
  if (!els.has(id)) {
    els.set(id, { id, value: "", textContent: "", hidden: false, style: {}, focus() {},
      classList: { _s: new Set(), add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); },
        contains(c) { return this._s.has(c); },
        toggle(c) { this._s.has(c) ? this._s.delete(c) : this._s.add(c); } } });
  }
  return els.get(id);
}
const document = { getElementById: (id) => el(id), querySelector: () => null, querySelectorAll: () => [] };
const window = { confirmModal: async (opts) => { calls.confirm.push(opts); return confirmAnswer; } };
globalThis.window = window;
async function fetch(url, opts) {
  calls.fetch.push({ url, method: (opts || {}).method || "GET", body: (opts || {}).body || null });
  const next = replies.shift() || { status: 200, body: {} };
  return { ok: next.status < 400, status: next.status, json: async () => next.body };
}
globalThis.fetch = fetch;
const API_CONNECTIONS = "/api/admin/source-connections";
let _connections = [];
let _bqConnId = null;
let _bqConnMode = null;
function showToast(msg, ok) { calls.toasts.push({ msg, ok }); }
async function confirmModal(opts) { calls.confirm.push(opts); return true; }
function setSourceOpen() {}
async function refreshSourcePipelines() {}
async function loadConnections() { calls.reloaded++; }
function renderConnList() {}
function _syncDropdownFromSelect() {}
function _setWizStep(n) { calls.steps.push(n); }
function _renderBqRowsEditor() { calls.rendered++; }
"""


def run(body: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    page = PAGE_JS.read_text(encoding="utf-8")
    parts = [_const(page, "ENFORCEMENT_PREREQUISITES")] + [_extract(page, sig) for sig in FUNCTIONS]
    script = f"""
{PRELUDE}
{HELPERS_JS.read_text(encoding="utf-8")}
{MODE_JS.read_text(encoding="utf-8")}
const enforcementModeLabel = window.enforcementModeLabel;
const enforcementRefusalText = window.enforcementRefusalText;
const sendWithWidenConfirm = window.sendWithWidenConfirm;
{chr(10).join(parts)}
let OUT;
(async () => {{
{body}
  console.log(JSON.stringify(OUT));
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


WIDEN = {
    "status": 409,
    "body": {"detail": {"reason": "enforcement_mode_would_widen", "tables": ["bq.fin.invoices"], "hint": "h"}},
}


def test_the_card_tag_and_fact_show_the_current_mode():
    out = run(
        """
const row = { id: "c1", source_type: "bigquery", enforcement_mode: "passthrough" };
OUT = { tag: _enforcementTagHtml(row), fact: _enforcementFactHtml(row), svc: _enforcementTagHtml({ id: "c2" }) };
"""
    )
    assert 'data-enforcement="passthrough"' in out["tag"] and ">Passthrough<" in out["tag"]
    assert 'data-enforcement="service"' in out["svc"]
    fact = out["fact"]
    assert '<option value="passthrough" selected>' in fact
    assert 'aria-describedby="ds-enforce-hint-c1"' in fact
    assert "roles/bigquery.jobUser" in fact and "Google account" in fact and "materialized" in fact


def test_a_derived_card_offers_the_wizard_instead_of_a_select():
    out = run(
        """
OUT = _enforcementFactHtml({ id: "derived:bigquery", source_type: "bigquery", derived: true });
"""
    )
    assert "openWizard('bigquery')" in out
    assert "<select" not in out


def test_saving_the_mode_puts_it_and_confirms_a_widening():
    out = run(
        f"""
el("ds-enforce-select-c1").value = "service";
replies = [{json.dumps(WIDEN)}, {{ status: 200, body: {{ id: "c1", enforcement_mode: "service" }} }}];
await saveEnforcementMode("c1");
OUT = calls;
"""
    )
    first, second = out["fetch"]
    assert first["url"] == "/api/admin/source-connections/c1" and first["method"] == "PUT"
    assert json.loads(first["body"]) == {"enforcement_mode": "service"}
    assert json.loads(second["body"]) == {"enforcement_mode": "service", "confirm_widen": True}
    assert out["toasts"][-1]["ok"] is True
    assert out["reloaded"] == 1


def test_a_blocked_switch_shows_the_reason_and_the_tables():
    out = run(
        """
el("ds-enforce-select-c1").value = "passthrough";
replies = [{ status: 409, body: { detail: { reason: "passthrough_blocked_by_materialized", tables: ["bq.m1"], hint: "Unregister them." } } }];
await saveEnforcementMode("c1");
OUT = calls;
"""
    )
    [toast] = out["toasts"]
    assert toast["ok"] is False
    assert "materialized" in toast["msg"] and "bq.m1" in toast["msg"] and "Unregister them." in toast["msg"]


def test_deleting_a_connection_confirms_a_widening_with_a_query_parameter():
    out = run(
        f"""
_connections = [{{ id: "c1", name: "BQ" }}];
replies = [{json.dumps(WIDEN)}, {{ status: 204, body: {{}} }}];
await deleteConn("c1");
OUT = calls;
"""
    )
    urls = [c["url"] for c in out["fetch"]]
    assert urls == ["/api/admin/source-connections/c1", "/api/admin/source-connections/c1?confirm_widen=true"]
    assert out["toasts"][-1]["ok"] is True


def test_declining_a_widening_default_change_writes_nothing():
    out = run(
        f"""
replies = [{json.dumps(WIDEN)}];
confirmAnswer = false;
await setDefaultConn("c2");
OUT = calls;
"""
    )
    assert len(out["fetch"]) == 1
    assert json.loads(out["fetch"][0]["body"]) == {"is_default": True}
    assert out["toasts"] == []


def test_the_wizard_reads_the_stored_mode_and_hides_the_project():
    out = run(
        """
replies = [{ status: 200, body: [{ id: "c1", source_type: "bigquery", is_default: true, enforcement_mode: "passthrough" }] }];
await _loadBqConnection();
OUT = { value: el("ds-bq-enforcement").value, hidden: el("ds-bq-project-field").hidden, id: _bqConnId, url: calls.fetch[0].url };
"""
    )
    assert out == {
        "value": "passthrough",
        "hidden": True,
        "id": "c1",
        "url": "/api/admin/source-connections?source_type=bigquery",
    }


def test_the_wizard_creates_the_default_connection_for_passthrough():
    out = run(
        """
replies = [{ status: 200, body: [] }];
await _loadBqConnection();
el("ds-bq-enforcement").value = "passthrough";
el("ds-bq-project").value = "  data-project ";
replies = [{ status: 201, body: { id: "new1", enforcement_mode: "passthrough" } }];
await _saveBigQueryAndContinue();
OUT = { calls, hidden: el("ds-bq-project-field").hidden, id: _bqConnId };
"""
    )
    create = out["calls"]["fetch"][1]
    assert create["method"] == "POST"
    assert json.loads(create["body"]) == {
        "name": "BigQuery",
        "source_type": "bigquery",
        "config": {"project": "data-project", "enforcement_mode": "passthrough"},
        "is_default": True,
    }
    assert out["calls"]["steps"] == [2] and out["id"] == "new1"


def test_the_wizard_needs_a_project_before_it_can_store_passthrough():
    out = run(
        """
replies = [{ status: 200, body: [] }];
await _loadBqConnection();
el("ds-bq-enforcement").value = "passthrough";
await _saveBigQueryAndContinue();
OUT = { calls, error: el("ds-wizard-error").textContent };
"""
    )
    assert len(out["calls"]["fetch"]) == 1
    assert out["calls"]["steps"] == []
    assert "project" in out["error"]


def test_the_wizard_leaves_an_unchanged_mode_alone():
    out = run(
        """
replies = [{ status: 200, body: [{ id: "c1", is_default: true, enforcement_mode: "service" }] }];
await _loadBqConnection();
await _saveBigQueryAndContinue();
OUT = calls;
"""
    )
    assert len(out["fetch"]) == 1
    assert out["steps"] == [2]


def test_the_wizard_shows_a_refusal_and_stays_on_the_step():
    out = run(
        """
replies = [{ status: 200, body: [{ id: "c1", is_default: true, enforcement_mode: "service" }] }];
await _loadBqConnection();
el("ds-bq-enforcement").value = "passthrough";
replies = [{ status: 409, body: { detail: { reason: "passthrough_blocked_by_ducklake_file_catalog", hint: "Move the catalog." } } }];
await _saveBigQueryAndContinue();
OUT = { calls, error: el("ds-wizard-error").textContent };
"""
    )
    assert out["calls"]["steps"] == []
    assert "DuckLake" in out["error"] and "Move the catalog." in out["error"]


def test_the_wizard_markup_carries_the_select_and_the_prerequisites():
    html = WIZARD.read_text(encoding="utf-8")
    form = html[html.index('data-wsrcform="bigquery"') :]
    form = form[: form.index('data-wsrcform="snowflake"')]
    assert 'id="ds-bq-enforcement"' in form
    assert 'aria-describedby="ds-bq-enforcement-hint"' in form
    assert "roles/bigquery.jobUser" in form
    assert 'id="ds-bq-project-field" hidden' in form
