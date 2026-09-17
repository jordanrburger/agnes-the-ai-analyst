"""Run the /admin/data-sources wizard's own functions under node.

The page's behaviour used to be assertable only as a text scan of the
template — the trade-off `tests/test_snowflake_wizard_conn_error_banner.py`
states in its docstring. `tests/test_admin_access_renderers.py` showed the
way out for the Access page: slice the shipped static module's declarations,
run them under a stub browser, and assert on what the functions actually
return. This is the same thing for the Data-sources wizard.

Two contiguous slices, each executed in its real top-level order rather than
lifted function-by-function:

* ``PICKER``  — the default-mode constant, the shared mode-option list and
  ``_renderBucketPicker``.
* ``BOARD``   — the whole of step 3, from ``_seedBoard`` to
  ``_createPackagesAndContinue``.

``app/web/static/js/ds_helpers.js`` is loaded whole and for real (it is a
classic script of pure functions with no top-level side effects), so ``_esc``
and ``_dropdownMarkupHtml`` in these tests are the shipped ones.

What is stubbed is only the browser: a `document` whose elements remember
what was written to them, a `fetch` that records and replies, and the few
cross-section functions the slices call out to (`_setWizStep`,
`_renderShareStep`, `refreshSourcePipelines`, `showToast`).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_PAGE_JS = _ROOT / "app" / "web" / "static" / "js" / "admin" / "data_sources_page.js"
_HELPERS_JS = _ROOT / "app" / "web" / "static" / "js" / "ds_helpers.js"

#: (start marker, end marker) per slice. Both markers are comment headers the
#: module already carries, so a slice tracks the section rather than a line
#: number.
_SLICES = {
    "PICKER": (
        "/* One list for the native select and its branded twin",
        "/* ── Picker interaction",
    ),
    "BOARD": (
        "/* ── Step 3: the bundle board",
        "/* ── Step 4: share",
    ),
}


def page_js() -> str:
    return _PAGE_JS.read_text(encoding="utf-8")


def helpers_js() -> str:
    return _HELPERS_JS.read_text(encoding="utf-8")


def slice_of(name: str) -> str:
    start, end = _SLICES[name]
    js = page_js()
    a = js.index(start)
    b = js.index(end, a)
    return js[a:b]


#: The stub browser. Elements are memoized per id, so a test reads back the
#: same object the code under test wrote to. `querySelectorAll` answers the
#: three selector shapes these slices use; everything else is empty, which is
#: what a board with no rendered rows really looks like.
_PRELUDE = r"""
const __els = new Map();
const __calls = { querySelector: [], focused: [], toasts: [], steps: [], fetch: [] };
let __checked = [];
function __el(id) {
  if (!__els.has(id)) {
    __els.set(id, {
      id, innerHTML: "", textContent: "", value: "", title: "",
      disabled: false, hidden: false, style: {},
      classList: { _s: new Set(),
        add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); },
        contains(c) { return this._s.has(c); },
        toggle(c, on) { if (on === undefined) on = !this._s.has(c); on ? this._s.add(c) : this._s.delete(c); } },
      focus() { __calls.focused.push(id); }, select() {}, scrollIntoView() {},
      querySelector: () => null, querySelectorAll: () => [],
      addEventListener() {},
    });
  }
  return __els.get(id);
}
// The two selectors below stand for markup `_renderBoard` has just written,
// so they answer off the board rather than off a list the test hand-feeds —
// a focus assertion that agreed with a hand-fed list would prove nothing.
function __editableTrayNames() {
  return ((_wizardBoard && _wizardBoard.trays) || [])
    .filter((t) => !t.committed && !t.existing)
    .map((t) => __el("trayname:" + t.id));
}
const document = {
  getElementById: (id) => __el(id),
  querySelector: (sel) => {
    __calls.querySelector.push(sel);
    const m = /^\.ds-btray\[data-tray="([^"]+)"\] \.ds-tray-name$/.exec(sel);
    return m ? __el("trayname:" + m[1]) : null;
  },
  querySelectorAll: (sel) => {
    if (sel === ".ds-bt-check:checked") return __checked.map((t) => ({ dataset: { table: t } }));
    if (sel === ".ds-tray-name:not([readonly])") return __editableTrayNames();
    return [];
  },
  addEventListener() {},
};
const window = { dsDropdownInit: null };

let _wizardBoard = null;
let _wizardTables = [];
let _wizardTrayIdSeq = 0;
let _wizardPackages = [];
let _wizardShares = null;
let _wizardStep = 3;
let _wizardConnId = null;
let _wizardExistPkgs = null;
let _wizardExistingAdds = [];
let _connections = [];

let __fetchImpl = async () => ({ ok: true, status: 200, json: async () => ({ id: "pkg1" }) });
async function fetch(url, opts) {
  __calls.fetch.push({ url, method: (opts || {}).method || "GET", body: (opts || {}).body });
  return __fetchImpl(url, opts);
}
function showToast(msg, ok) { __calls.toasts.push({ msg, ok }); }
function _setWizStep(n) { __calls.steps.push(n); _wizardStep = n; }
async function _renderShareStep() {}
async function refreshSourcePipelines() {}
function _syncDropdownRebuild() {}
"""


def _harness(body: str, slices: tuple[str, ...]) -> str:
    parts = "\n".join(slice_of(s) for s in slices)
    return f"""
{_PRELUDE}
{helpers_js()}
{parts}
let OUT;
(async () => {{
{body}
  console.log(JSON.stringify(OUT));
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""


def run_js(body: str, *, slices: tuple[str, ...] = ("BOARD",)):
    """Execute `body` after the named slices; returns the JSON in `OUT`."""
    node = shutil.which("node")
    if not node:  # pragma: no cover - environment-dependent
        pytest.skip("node not available")
    out = subprocess.run([node, "-e", _harness(body, slices)], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)
