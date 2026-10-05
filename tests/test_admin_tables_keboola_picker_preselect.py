from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "app/web/templates/admin_tables.html"

NAMED_FIRST = {"id": "conn-a", "name": "Alpha", "is_default": False}
NAMED_DEFAULT = {"id": "conn-b", "name": "Beta", "is_default": True}
NAMED_OTHER = {"id": "conn-c", "name": "Gamma", "is_default": False}

HARNESS = r"""
const src = %(src)s;
const a = src.indexOf('async function _populateKbProjectPicker');
const b = src.indexOf('// Normalizes a failed-fetch response body', a);
if (a < 0 || b < 0) throw new Error('picker markers missing');
const code = src.slice(a, b);
const scenario = %(scenario)s;
function makeSelect() {
  const options = [];
  let index = -1;
  return {
    options,
    set innerHTML(_) { options.length = 0; index = -1; },
    appendChild(o) { options.push(o); if (index === -1) index = 0; },
    get selectedIndex() { return index; },
    set selectedIndex(i) { index = i >= 0 && i < options.length ? i : -1; },
    get value() { return index >= 0 ? options[index].value : ''; },
    set value(v) { index = options.findIndex((o) => o.value === String(v)); },
  };
}
const selects = { editKbProjectSelect: makeSelect(), kbProjectSelect: makeSelect() };
const groups = { editKbProjectPickerGroup: { style: {} }, kbProjectPickerGroup: { style: {} } };
const document = {
  getElementById: (id) => selects[id] || groups[id] || null,
  createElement: () => ({ value: '', textContent: '' }),
};
const fetch = async () => ({ ok: true, json: async () => scenario.rows });
(async () => {
  const picker = new Function('document', 'fetch', 'DATA_SOURCE_TYPE', '_syncDropdownRebuild',
    code + '; return _populateKbProjectPicker;')(document, fetch, scenario.dataSourceType, () => {});
  await picker(scenario.prefix, scenario.preselect);
  const sel = selects[scenario.prefix + 'ProjectSelect'];
  console.log(JSON.stringify({
    value: sel.value,
    selectedIndex: sel.selectedIndex,
    options: sel.options.map((o) => o.value),
  }));
})();
"""


def _run(*, prefix: str, preselect: str | None, rows: list[dict], data_source_type: str = "keboola") -> dict:
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    scenario = {"prefix": prefix, "preselect": preselect, "rows": rows, "dataSourceType": data_source_type}
    script = HARNESS % {"src": json.dumps(TEMPLATE.read_text()), "scenario": json.dumps(scenario)}
    out = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_null_connection_with_legacy_offered_preselects_legacy():
    r = _run(prefix="editKb", preselect=None, rows=[NAMED_FIRST, NAMED_DEFAULT])
    assert r["options"][-1] == ""
    assert r["value"] == ""
    assert r["selectedIndex"] == len(r["options"]) - 1


def test_null_connection_without_legacy_preselects_the_default_connection():
    r = _run(
        prefix="editKb",
        preselect=None,
        rows=[NAMED_FIRST, NAMED_DEFAULT, NAMED_OTHER],
        data_source_type="bigquery",
    )
    assert "" not in r["options"]
    assert r["value"] == "conn-b"


def test_null_connection_without_legacy_or_default_selects_nothing():
    r = _run(prefix="editKb", preselect=None, rows=[NAMED_FIRST, NAMED_OTHER], data_source_type="bigquery")
    assert r["selectedIndex"] == -1
    assert r["value"] == ""


def test_row_with_connection_keeps_preselecting_it():
    r = _run(prefix="editKb", preselect="conn-c", rows=[NAMED_FIRST, NAMED_DEFAULT, NAMED_OTHER])
    assert r["value"] == "conn-c"


def test_register_modal_selection_is_unchanged():
    r = _run(prefix="kb", preselect=None, rows=[NAMED_FIRST, NAMED_DEFAULT])
    assert r["value"] == "conn-a"
