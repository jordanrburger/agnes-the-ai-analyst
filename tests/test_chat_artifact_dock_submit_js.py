from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_chat_artifact_attachment_wiring_js import (
    _HARNESS,
    _PICKER,
    _PICKER_JS,
    _compose_text_fn,
    _helpers_block,
    _run_submit,
)
from tests.test_chat_reconnect_lifecycle import _undelivered_submit_block

ROOT = Path(__file__).resolve().parents[1]
DOCK_JS = ROOT / "app" / "web" / "static" / "js" / "artifact_dock.js"
ONBOARDING_JS = ROOT / "app" / "web" / "static" / "js" / "chat_onboarding.js"

SELECTION = {
    "staged": {"kind": "text", "exact": "grew 12 %", "prefix": "", "suffix": ""},
    "wire": {"exact": "grew 12 %", "prefix": "", "suffix": "", "target": {"artifact": "shr_q3", "version": 3}},
}

_DOCK_STUBS = r"""
const dockCalls = [];
let dockRestorable = true;
function _canRestoreDockSelection(entry) { dockCalls.push(['can', entry && entry.wire.target.artifact]); return dockRestorable; }
function _restoreDockSelection(entry) { dockCalls.push(['restore', entry && entry.wire.target.artifact]); return dockRestorable; }
let _submitSeq = 0;
function _newSubmitId() { return 'n-' + (++_submitSeq); }
function _markUnsent(id, p) { p.unsent = true; if (!p.el) { p.el = _bubble(); p.el.isConnected = true; } }
"""


def _run_helpers(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        _HARNESS
        + _PICKER_JS.read_text()
        + "\n"
        + DOCK_JS.read_text()
        + "\n"
        + _undelivered_submit_block()
        + _helpers_block()
        + _compose_text_fn()
        + _PICKER
        + _DOCK_STUBS
        + body
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_restore_keeps_the_row_when_the_selection_cannot_go_back_onto_the_dock():
    out = _run_helpers(
        f"""
const el = _bubble(); el.isConnected = true;
const unsentRow = new El('div'); unsentRow.className = 'msg-unsent'; el.appendChild(unsentRow);
el.querySelector = (sel) => (sel === '.msg-unsent' ? unsentRow : (sel === '.msg-unsent__note' ? unsentRow.children.find((c) => c.className === 'msg-unsent__note') || null : null));
_pendingUndeliveredSubmits.set('s1', {{ chatId: 'c1', text: 'why?', el, afterMessageId: null, refused: true, unsent: true, selection: {json.dumps(SELECTION)} }});
dockRestorable = false;
const refused = _restoreRefusedSubmit('s1');
const kept = {{ tracked: _pendingUndeliveredSubmits.has('s1'), connected: el.isConnected, composer: _composer.value,
  note: (unsentRow.children.find((c) => c.className === 'msg-unsent__note') || {{}}).textContent || null, calls: dockCalls.slice() }};
dockRestorable = true;
const ok = _restoreRefusedSubmit('s1');
console.log(JSON.stringify({{ refused, kept, ok, tracked: _pendingUndeliveredSubmits.has('s1'), composer: _composer.value, calls: dockCalls }}));
"""
    )
    assert out["refused"] is False
    assert out["kept"]["tracked"] is True and out["kept"]["connected"] is True and out["kept"]["composer"] == ""
    assert out["kept"]["note"] == (
        "Show the same artifact version beside the chat, or clear the current selection, then Restore."
    )
    assert ["restore", "shr_q3"] not in out["kept"]["calls"]
    assert out["ok"] is True and out["tracked"] is False and out["composer"] == "why?"
    assert out["calls"][-1] == ["restore", "shr_q3"]


def test_a_selection_refused_by_nack_alone_becomes_a_not_sent_row_with_its_reason():
    out = _run_helpers(
        f"""
const el = _bubble(); el.isConnected = true;
_pendingUndeliveredSubmits.set('s1', {{ chatId: 'c1', text: 'why?', el, afterMessageId: null, selection: {json.dumps(SELECTION)} }});
_pendingUndeliveredSubmits.set('s2', {{ chatId: 'c1', text: 'plain', el: _bubble(), afterMessageId: null }});
_handleUserMessageNack({{ type: 'user_message_nack', client_msg_id: 's1', reason: 'selection_version_unavailable' }});
_handleUserMessageNack({{ type: 'user_message_nack', client_msg_id: 's2', reason: 'rate_limit' }});
const p = _pendingUndeliveredSubmits.get('s1');
console.log(JSON.stringify({{ refused: !!(p && p.refused), unsent: !!(p && p.unsent), plainTracked: _pendingUndeliveredSubmits.has('s2'),
  notes: notes.map((n) => [n.text, n.tone]) }}));
"""
    )
    assert out["refused"] is True and out["unsent"] is True
    assert out["plainTracked"] is False
    assert out["notes"] == [
        ["That version of the artifact is no longer available, so the selection was not sent.", "warn"]
    ]


def test_a_nack_on_a_submit_without_a_selection_only_ends_its_tracking():
    out = _run_helpers(
        r"""
_pendingUndeliveredSubmits.set('s1', { chatId: 'c1', text: 'why?', el: _bubble(), afterMessageId: null });
_handleUserMessageNack({ type: 'user_message_nack', client_msg_id: 's1', reason: 'artifact_not_found' });
console.log(JSON.stringify({ tracked: _pendingUndeliveredSubmits.has('s1'), notes: notes.length }));
"""
    )
    assert out == {"tracked": False, "notes": 0}


def test_the_gap_resolver_resubmit_carries_the_selection():
    out = _run_helpers(
        f"""
const id = _submitIdCarrying([], {json.dumps(SELECTION)});
console.log(JSON.stringify({{ carried: _resendSelections.get(id) || null, artifacts: _resendArtifacts.has(id) }}));
"""
    )
    assert out["carried"] == SELECTION and out["artifacts"] is False


@pytest.mark.parametrize(("took", "restored"), [("resubmit", False), (True, True), (False, False)])
def test_onboarding_gets_the_selection_and_it_comes_back_unless_a_resubmit_carries_it(took, restored):
    out = _run_submit(
        f"""
(async () => {{
  gate.fail = false;
  const seen = [];
  const back = [];
  globalThis._takeDockSelection = () => ({json.dumps(SELECTION)});
  globalThis._restoreDockSelection = (entry) => {{ back.push(entry.wire.target.artifact); return true; }};
  onboardingOnUserMessage = async (raw, opts) => {{ seen.push(opts.selection ? opts.selection.wire.target : null); return {json.dumps(took)}; }};
  _composer.value = 'why?';
  await submitUserMessage('why?');
  console.log(JSON.stringify({{ seen, back, sent: fakeWs.sent.map((f) => f.selection ? f.selection.target : null) }}));
  process.exit(0);
}})();
"""
    )
    assert out["seen"] == [{"artifact": "shr_q3", "version": 3}]
    assert out["back"] == (["shr_q3"] if restored else [])
    assert out["sent"] == ([] if took else [{"artifact": "shr_q3", "version": 3}])


def test_the_onboarding_module_forwards_the_selection_to_the_resubmit_and_says_it_will_resubmit():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    src = ONBOARDING_JS.read_text()
    gap = src[src.index("function reasonFor(item) {") : src.index('\n// ── "add <thing>" parity')]
    entry = src[src.index("export async function onUserMessage(") :]
    entry = entry[: entry.index("\n}\n") + 3].replace("export async function", "async function")
    script = (
        r"""
const document = { createElement: () => { const el = { set innerHTML(h) { el._cta = { _h: {}, addEventListener(n, f) { el._cta._h[n] = f; } }; },
  querySelector: () => el._cta, querySelectorAll: () => [{ getAttribute: (k) => (k === 'data-gap-id' ? 'pkg' : 'data_package') }] }; return el; } };
function escapeHtml(s) { return String(s); }
function escapeAttr(s) { return String(s); }
function inStackCount(items) { return items.filter((i) => i.in_stack).length; }
let journey = { stack_setup_done: false, first_asked: true };
async function patchJourney(f) { journey = { ...journey, ...f }; }
async function subscribe() {}
async function browseStack() { return [{ id: 'pkg', name: 'Sales', resource_type: 'data_package', in_stack: false }]; }
const ready = true;
const window = {};
function greetOnce() {}
let addCommand = false;
async function maybeHandleAddCommand() { return addCommand; }
const appended = [];
const resubmits = [];
const hooks = { renderAssistant() {}, appendNode(el) { appended.push(el); }, scrollToBottom() {},
  resubmit(text, bubble, artifacts, selection) { resubmits.push([text, selection || null]); } };
"""
        + gap
        + entry
        + f"""
(async () => {{
  const sel = {json.dumps(SELECTION)};
  const gapTook = await onUserMessage('why?', {{ composedText: 'why?', selection: sel }});
  await appended[0]._cta._h.click();
  addCommand = true;
  const addTook = await onUserMessage('add sales', {{ composedText: 'add sales', selection: sel }});
  console.log(JSON.stringify({{ gapTook, addTook, resubmits }}));
}})();
"""
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["gapTook"] == "resubmit" and got["addTook"] is True
    assert got["resubmits"] == [["why?", SELECTION]]


def test_the_dock_answers_whether_a_selection_can_go_back_without_staging_it():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    panel = (ROOT / "app" / "web" / "static" / "js" / "artifact_selection_panel.js").read_text()
    script = (
        "global.window = global;\n"
        + "Object.defineProperty(globalThis, 'navigator', { value: { userActivation: { isActive: true } }, configurable: true, writable: true });\n"
        + panel
        + DOCK_JS.read_text()
        + f"""
const mkFrame = () => ({{ attrs: {{}}, parentNode: null, setAttribute(k, v) {{ this.attrs[k] = v; }}, getAttribute(k) {{ return this.attrs[k] || null; }}, removeAttribute(k) {{ delete this.attrs[k]; }}, cloneNode() {{ return mkFrame(); }} }});
const dock = window.ArtifactDock.create({{ frame: mkFrame(), listen: false, readerOrigin: 'https://reader.example.com', fetch: () => Promise.resolve({{ ok: true, status: 201, json: () => Promise.resolve({{ codes: {{ '3': 'c' }} }}) }}) }});
const sel = {json.dumps(SELECTION)};
(async () => {{
  const none = dock.canRestore(sel);
  await dock.show({{ ref: 'shr_q3', version: 3, title: 'Q3', url: 'https://reader.example.com/p/shr_q3' }});
  const same = dock.canRestore(sel);
  const stagedAfterCheck = dock.staged();
  dock.restore(sel);
  const whileStaged = dock.canRestore(sel);
  dock.clear();
  await dock.show({{ ref: 'shr_q3', version: 4, title: 'Q3', url: 'https://reader.example.com/p/shr_q3' }});
  const otherVersion = dock.canRestore(sel);
  console.log(JSON.stringify({{ none, same, stagedAfterCheck, whileStaged, otherVersion,
    copy: window.ArtifactDock.selectionRefusalCopy('artifact_not_found'), fallback: window.ArtifactDock.selectionRefusalCopy('selection_invalid') }}));
}})();
"""
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["none"] is False and got["same"] is True and got["stagedAfterCheck"] is None
    assert got["whileStaged"] is False and got["otherVersion"] is False
    assert got["copy"] == "You cannot use a selection from that artifact with your access, so it was not sent."
    assert got["fallback"] == "The selection could not be sent."


@pytest.mark.parametrize("failure", ["mint", "gate"])
def test_restore_needs_the_version_actually_open_in_the_dock(failure):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    panel = (ROOT / "app" / "web" / "static" / "js" / "artifact_selection_panel.js").read_text()
    mint_ok = "true" if failure == "gate" else "false"
    script = (
        "global.window = global;\n"
        + "Object.defineProperty(globalThis, 'navigator', { value: { userActivation: { isActive: true } }, configurable: true, writable: true });\n"
        + panel
        + DOCK_JS.read_text()
        + f"""
const mkFrame = () => ({{ attrs: {{}}, parentNode: null, contentWindow: {{ postMessage() {{}} }}, setAttribute(k, v) {{ this.attrs[k] = v; }}, getAttribute(k) {{ return this.attrs[k] || null; }}, removeAttribute(k) {{ delete this.attrs[k]; }}, cloneNode() {{ return mkFrame(); }} }});
let ok = {mint_ok};
const dock = window.ArtifactDock.create({{ frame: mkFrame(), listen: false, readerOrigin: 'https://reader.example.com',
  fetch: () => Promise.resolve(ok ? {{ ok: true, status: 201, json: () => Promise.resolve({{ codes: {{ '3': 'c' }} }}) }} : {{ ok: false, status: 404, json: () => Promise.resolve({{ detail: {{ error: 'version_not_found' }} }}) }}) }});
const sel = {json.dumps(SELECTION)};
const T = {{ ref: 'shr_q3', version: 3, title: 'Q3', url: 'https://reader.example.com/p/shr_q3' }};
(async () => {{
  await dock.show(T);
  if ({json.dumps(failure)} === 'gate') dock.handleMessage({{ source: dock.frame().contentWindow, origin: 'null', data: {{ type: 'agnes-artifact-embed-gate', reason: 'password' }} }});
  const failed = dock.canRestore(sel);
  const restored = dock.restore(sel);
  ok = true;
  await dock.show(T);
  console.log(JSON.stringify({{ failed, restored, afterReopen: dock.canRestore(sel) }}));
}})();
"""
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got == {"failed": False, "restored": False, "afterReopen": True}


def _chat_function(name: str) -> str:
    js = (ROOT / "app" / "web" / "static" / "js" / "chat.js").read_text()
    start = js.index(f"function {name}(")
    depth = 0
    for i in range(js.index("{", start), len(js)):
        if js[i] == "{":
            depth += 1
        elif js[i] == "}":
            depth -= 1
            if depth == 0:
                return js[start : i + 1]
    raise AssertionError(name)


def test_a_persisted_pending_selection_never_carries_image_bytes():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    png = "data:image/png;base64," + "A" * 4000
    script = (
        _chat_function("_withoutImageData")
        + "\n"
        + _chat_function("_persistableSelection")
        + "\nconst png = "
        + json.dumps(png)
        + r""";
const pick = { staged: { kind: 'pick', text: '', image: png, keys: [] },
  wire: { kind: 'pick', text: '', image: png, keys: [], target: { artifact: 'shrA', version: 2 } } };
const region = { staged: { kind: 'region', text: 'x', images: [png, png], image_errors: ['blank', 'tainted'] },
  wire: { kind: 'region', text: 'x', images: [png, png], image_errors: ['blank', 'tainted'], target: { artifact: 'shrA', version: 2 } } };
const text = { staged: { kind: 'text', exact: 'grew' }, wire: { exact: 'grew', target: { artifact: 'shrA', version: 2 } } };
const out = [pick, region, text].map(_persistableSelection);
console.log(JSON.stringify({ out, size: JSON.stringify(out).length, original: pick.wire.image === png }));
"""
    )
    res = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout.strip().splitlines()[-1])
    pick, region, text = out["out"]
    assert pick["wire"] == {
        "kind": "pick",
        "text": "",
        "keys": [],
        "image_error": "failed",
        "target": {"artifact": "shrA", "version": 2},
    }
    assert pick["staged"]["image_error"] == "failed" and "image" not in pick["staged"]
    assert region["wire"]["image_errors"] == ["blank", "tainted", "failed"] and "images" not in region["wire"]
    assert text == {
        "staged": {"kind": "text", "exact": "grew"},
        "wire": {"exact": "grew", "target": {"artifact": "shrA", "version": 2}},
    }
    assert "base64" not in json.dumps(out["out"]) and out["original"] is True


def test_pending_submits_persist_the_selection_without_image_bytes():
    js = (ROOT / "app" / "web" / "static" / "js" / "chat.js").read_text()
    body = _chat_function("_persistPendingSubmits")
    assert "selection: _persistableSelection(p.selection)" in body
    assert "selection: p.selection }" not in body
    assert js.count("function _persistableSelection(") == 1
