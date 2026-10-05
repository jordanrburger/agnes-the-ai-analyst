from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TABLES = ROOT / "app" / "web" / "templates" / "admin_tables.html"
FORM_JS = ROOT / "app" / "web" / "static" / "js" / "register_table_form.js"
FORM_HTML = ROOT / "app" / "web" / "templates" / "_register_table_form.html"
MODE_JS = ROOT / "app" / "web" / "static" / "js" / "enforcement_mode.js"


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


PRELUDE = r"""
const els = new Map();
function el(id) {
  if (!els.has(id)) {
    els.set(id, { id, value: "", hidden: false, textContent: "", style: {},
      options: [{ textContent: "" }, { textContent: "Service" }, { textContent: "Passthrough" }] });
  }
  return els.get(id);
}
const document = { getElementById: (id) => el(id), querySelector: () => null, querySelectorAll: () => [] };
const window = {};
globalThis.window = window;
globalThis.document = document;
let rebuilt = [];
function _syncDropdownRebuild(sel) { rebuilt.push(sel.id); }
function escapeHtml(s) { return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }
function escapeHtmlAttr(s) { return escapeHtml(s).replace(/"/g, "&quot;"); }
function _apiErrorMessage(d, fallback) { return (d && d.detail && d.detail.error) || fallback; }
"""


def run(body: str, *, with_form: bool = False):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    tables = TABLES.read_text(encoding="utf-8")
    parts = [
        "var _editBqOriginalEnforcement = 'inherit';",
        "var _editBqEnforcementTable = null;",
        _extract(tables, "function _enforcementSharedText(table) {"),
        _extract(tables, "function _renderEditBqEffective() {"),
        _extract(tables, "function _setEditBqEnforcement(table) {"),
        _extract(tables, "function _editBqEnforcementChange() {"),
        _extract(tables, "function _enforcementErrorMessage(d, fallback) {"),
        _extract(tables, "function renderEnforcementNote(t) {"),
    ]
    form = FORM_JS.read_text(encoding="utf-8") if with_form else ""
    script = f"""
{PRELUDE}
{MODE_JS.read_text(encoding="utf-8")}
const enforcementModeLabel = window.enforcementModeLabel;
const enforcementRefusalText = window.enforcementRefusalText;
{chr(10).join(parts)}
{form}
let OUT;
(async () => {{
{body}
  console.log(JSON.stringify(OUT));
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_edit_modal_shows_the_inherited_mode_and_the_override():
    out = run(
        """
_setEditBqEnforcement({ enforcement_mode: null, inherited_enforcement_mode: "passthrough" });
const inheritLabel = el("editBqEnforcement").options[0].textContent;
const inheritValue = el("editBqEnforcement").value;
_setEditBqEnforcement({ enforcement_mode: "service", inherited_enforcement_mode: "passthrough" });
OUT = { inheritLabel, inheritValue, value: el("editBqEnforcement").value, rebuilt };
"""
    )
    assert out["inheritLabel"] == "Inherit (Passthrough)"
    assert out["inheritValue"] == "inherit"
    assert out["value"] == "service"
    assert out["rebuilt"] == ["editBqEnforcement", "editBqEnforcement"]


def test_the_edit_modal_sends_the_mode_only_when_it_changed():
    out = run(
        """
_setEditBqEnforcement({ enforcement_mode: null, inherited_enforcement_mode: "service" });
const unchanged = _editBqEnforcementChange();
el("editBqEnforcement").value = "passthrough";
const changed = _editBqEnforcementChange();
_setEditBqEnforcement({ enforcement_mode: "passthrough", inherited_enforcement_mode: "service" });
el("editBqEnforcement").value = "inherit";
const cleared = _editBqEnforcementChange();
OUT = { unchanged, changed, cleared };
"""
    )
    assert out == {"unchanged": None, "changed": "passthrough", "cleared": "inherit"}


def test_the_edit_modal_explains_a_blocked_override():
    out = run(
        """
OUT = [
  _enforcementErrorMessage({ detail: { reason: "passthrough_blocked_by_materialized", tables: ["bq.m"], hint: "Unregister." } }, "Update failed"),
  _enforcementErrorMessage({ detail: { error: "other" } }, "Update failed"),
];
"""
    )
    assert "materialized" in out[0] and "bq.m" in out[0] and out[0].endswith("Unregister.")
    assert out[1] == "other"


def test_the_list_shows_the_effective_mode_and_whether_the_table_overrides_it():
    out = run(
        """
OUT = [
  renderEnforcementNote({ effective_enforcement_mode: "passthrough", enforcement_mode: null }),
  renderEnforcementNote({ effective_enforcement_mode: "service", enforcement_mode: "service" }),
  renderEnforcementNote({ effective_enforcement_mode: null }),
];
"""
    )
    assert 'data-enforcement="passthrough"' in out[0] and ">Passthrough<" in out[0]
    assert "set on table" in out[1]
    assert out[2] == ""


def test_the_register_drawer_sends_an_override_and_leaves_inherit_out():
    out = run(
        """
const bq = window.RegisterTableForm.CONNECTORS.bigquery;
const row = { name: "orders", bucket: "sales", sourceTable: "orders" };
OUT = [
  bq.buildPayload(row, "live", { enforcementMode: "passthrough" }),
  bq.buildPayload(row, "live", { enforcementMode: "inherit" }),
  bq.buildPayload(row, "synced_whole", { enforcementMode: "service" }),
];
""",
        with_form=True,
    )
    assert out[0]["enforcement_mode"] == "passthrough" and out[0]["query_mode"] == "remote"
    assert "enforcement_mode" not in out[1]
    assert out[2]["enforcement_mode"] == "service" and out[2]["query_mode"] == "materialized"


def test_the_register_drawer_markup_carries_the_select():
    html = FORM_HTML.read_text(encoding="utf-8")
    assert 'id="rtfEnforcementField" hidden' in html
    assert 'aria-describedby="rtfEnforcementHint"' in html
    for value in ("inherit", "service", "passthrough"):
        assert f'<option value="{value}"' in html


def test_the_edit_modal_markup_carries_the_select():
    html = TABLES.read_text(encoding="utf-8")
    modal = html[html.index('id="editBqModal"') :]
    modal = modal[: modal.index('id="editKeboolaModal"')]
    assert 'id="editBqEnforcement"' in modal
    assert 'aria-describedby="editBqEnforcementHint editBqEnforcementEffective"' in modal


def test_the_edit_modal_names_the_table_a_row_shares_its_source_with():
    out = run(
        """
_setEditBqEnforcement({
  enforcement_mode: null,
  inherited_enforcement_mode: "passthrough",
  effective_enforcement_mode: "passthrough",
  enforcement_shared_with: ["ue"],
});
const inheritLabel = el("editBqEnforcement").options[0].textContent;
const noteOnInherit = { text: el("editBqEnforcementEffective").textContent, hidden: el("editBqEnforcementEffective").hidden };
el("editBqEnforcement").value = "service";
_renderEditBqEffective();
const noteOnService = { text: el("editBqEnforcementEffective").textContent, hidden: el("editBqEnforcementEffective").hidden };
OUT = { inheritLabel, noteOnInherit, noteOnService };
"""
    )
    assert out["inheritLabel"] == "Inherit (Passthrough \u2014 shares its source with ue)"
    assert out["noteOnService"]["hidden"] is False
    assert "Passthrough" in out["noteOnService"]["text"] and "ue" in out["noteOnService"]["text"]
    assert out["noteOnInherit"]["hidden"] is True


def test_the_edit_modal_has_no_effective_note_for_a_row_without_a_shared_source():
    out = run(
        """
_setEditBqEnforcement({ enforcement_mode: null, inherited_enforcement_mode: "service", enforcement_shared_with: [] });
el("editBqEnforcement").value = "service";
_renderEditBqEffective();
OUT = { label: el("editBqEnforcement").options[0].textContent, hidden: el("editBqEnforcementEffective").hidden };
"""
    )
    assert out == {"label": "Inherit (Service)", "hidden": True}


def test_the_edit_modal_markup_carries_the_effective_note():
    html = TABLES.read_text(encoding="utf-8")
    modal = html[html.index('id="editBqModal"') :]
    modal = modal[: modal.index('id="editKeboolaModal"')]
    assert 'id="editBqEnforcementEffective"' in modal
    assert 'role="status"' in modal[modal.index('id="editBqEnforcementEffective"') - 200 :][:400]


@pytest.mark.parametrize(
    "anchor",
    [
        "function saveBqTabEdit(",
        "if (t.closest('#bulkDelete')) {",
        "function deleteTable(",
    ],
)
def test_every_table_write_that_can_widen_goes_through_the_widen_confirmation(anchor):
    html = TABLES.read_text(encoding="utf-8")
    body = _extract(html, anchor)
    assert "sendWithWidenConfirm('/api/admin/registry/'" in body
    assert "fetch('/api/admin/registry/'" not in body
