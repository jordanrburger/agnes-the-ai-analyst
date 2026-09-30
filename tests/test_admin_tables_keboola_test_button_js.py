"""#2727: the Edit Keboola Table "Test connection" button probes the project
picked in the modal (executed under node, not grepped).

`onTestKeboola` and `_kbSelectedConnectionId` are lifted verbatim out of the
template and run against a fake DOM + fetch: a selected project must hit
`/api/admin/source-connections/{id}/test`, the legacy (empty) choice the
instance probe, and a click before the picker finished loading must wait for it.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "app/web/templates/admin_tables.html"

HARNESS = r"""
const src = %(src)s;
function slice(startMarker, endMarker) {
  const a = src.indexOf(startMarker); const b = src.indexOf(endMarker, a);
  if (a < 0 || b < 0) throw new Error('marker missing: ' + startMarker);
  return src.slice(a, b);
}
const code = slice('var _editKbPickerReady = null;', 'async function _populateKbProjectPicker')
  + slice('async function onTestKeboola', '// Discovery shims.')
  + slice('function _kbSelectedConnectionId', '// Populates + shows the per-project picker');
const scenario = %(scenario)s;
const calls = [];
const state = { groupHidden: scenario.groupHidden, value: scenario.value };
const resultEl = { hidden: true, textContent: '', style: {} };
const btn = { disabled: false, parentElement: { querySelector: () => resultEl } };
const document = { getElementById: (id) => id === 'editKbProjectPickerGroup'
  ? { style: { display: state.groupHidden ? 'none' : '' } }
  : id === 'editKbProjectSelect' ? { value: state.value } : null };
const fetch = async (url) => { calls.push(url); return { ok: true, json: async () => scenario.body }; };
(async () => {
  const fn = new Function('document', 'fetch', code + '; return {onTestKeboola, arm: (p) => { _editKbPickerReady = p; }};')(document, fetch);
  if (scenario.lateSelect) {
    // Picker still loading: hidden, no value until the promise resolves.
    fn.arm(new Promise((res) => setTimeout(() => { state.groupHidden = false; state.value = scenario.lateSelect; res(); }, 20)));
  }
  await fn.onTestKeboola(btn, 'editKb');
  console.log(JSON.stringify({ calls, text: resultEl.textContent }));
})();
"""


def _run(scenario: dict) -> dict:
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    # Script goes over stdin: the whole template as one argv string exceeds
    # Linux's per-argument limit (MAX_ARG_STRLEN, 128 KiB).
    script = HARNESS % {"src": json.dumps(TEMPLATE.read_text()), "scenario": json.dumps(scenario)}
    out = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_selected_project_probes_its_own_connection():
    r = _run({"groupHidden": False, "value": "conn-1", "body": {"ok": True, "project_name": "Demo"}})
    assert r["calls"] == ["/api/admin/source-connections/conn-1/test"]
    assert r["text"] == "✓ ok — Demo"


def test_selected_project_failure_shows_its_error():
    r = _run({"groupHidden": False, "value": "conn-1", "body": {"ok": False, "error": "No credential stored"}})
    assert r["calls"] == ["/api/admin/source-connections/conn-1/test"]
    assert r["text"] == "✗ No credential stored"


def test_legacy_choice_uses_the_instance_probe():
    r = _run({"groupHidden": False, "value": "", "body": {"elapsed_ms": 5, "bucket_count": 2}})
    assert r["calls"] == ["/api/admin/keboola/test-connection"]
    assert r["text"] == "✓ ok (5 ms; 2 buckets)"


def test_click_before_the_picker_loads_waits_for_it():
    r = _run(
        {"groupHidden": True, "value": "", "lateSelect": "conn-9", "body": {"ok": True, "project_name": "P"}}
    )
    assert r["calls"] == ["/api/admin/source-connections/conn-9/test"]
