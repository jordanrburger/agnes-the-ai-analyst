from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "chat.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

FAKE_DOM = r"""
class Ev {
  constructor(type, init = {}) {
    Object.assign(this, {
      bubbles: true, cancelable: true, key: "", repeat: false, isComposing: false, keyCode: 0,
      metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, inputType: undefined,
    }, init);
    this.type = type;
    this.defaultPrevented = false;
    this.target = null;
  }
  preventDefault() { if (this.cancelable) this.defaultPrevented = true; }
  stopPropagation() {}
}
class SubmitEvent extends Ev {}
class El {
  constructor(tag, id) {
    this.tagName = tag.toUpperCase();
    this.id = id || "";
    this.listeners = {};
    this.children = [];
    this.parentNode = null;
    this.attrs = {};
    this.hidden = false;
    this.className = "";
    this.textContent = "";
    this.isContentEditable = false;
    this.rects = [];
    this.classList = { add() {}, remove() {}, toggle() {}, contains() { return false; } };
  }
  addEventListener(type, fn, opts) {
    const capture = opts === true || Boolean(opts && opts.capture);
    (this.listeners[type] ||= []).push({ fn, capture });
  }
  removeEventListener() {}
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  set innerHTML(v) { this.children = []; }
  get innerHTML() { return ""; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  getAttribute(k) { return this.attrs[k] ?? null; }
  querySelectorAll() { return this.children.filter((c) => !c.className.includes("empty")); }
  getClientRects() { return this.rects; }
  scrollIntoView() {}
  dispatchEvent(ev) { return dispatch(this, ev); }
  focus() { moveFocus(this); }
  blur() { if (document.activeElement === this) moveFocus(document.body); }
}
class TextArea extends El {
  constructor(id) { super("textarea", id); this.value = ""; this.selectionStart = 0; this.selectionEnd = 0; this.readOnly = false; this.disabled = false; }
  setSelectionRange(a, b) { this.selectionStart = a; this.selectionEnd = b; }
}
const window = new El("window");
const document = new El("#document");
document.documentElement = new El("html");
document.body = new El("body");
document.body.parentNode = document.documentElement;
document.documentElement.parentNode = document;
document.activeElement = document.body;
document._byId = {};
document._modals = [];
document.getElementById = (id) => document._byId[id] || null;
document.createElement = (tag) => new El(tag);
document.querySelectorAll = (sel) => (sel.includes("dialog") || sel.includes("aria-modal") ? document._modals : []);
document.querySelector = (sel) => document.querySelectorAll(sel)[0] || null;
document.parentNode = window;
const selection = { rangeCount: 0, isCollapsed: true };
window.getSelection = () => selection;
document.getSelection = () => selection;
function add(el, parent) { document._byId[el.id] = el; (parent || document.body).appendChild(el); return el; }
function dispatch(target, ev) {
  ev.target = target;
  const path = [];
  for (let n = target; n; n = n.parentNode) path.push(n);
  for (const n of [...path].reverse()) for (const l of n.listeners[ev.type] || []) if (l.capture) l.fn.call(n, ev);
  const bubble = ev.bubbles ? path : [target];
  for (const n of bubble) {
    for (const l of n.listeners[ev.type] || []) if (!l.capture) l.fn.call(n, ev);
    if (n === target && typeof n["on" + ev.type] === "function") n["on" + ev.type](ev);
  }
  return !ev.defaultPrevented;
}
function moveFocus(next) {
  const prev = document.activeElement;
  if (prev === next) return;
  document.activeElement = next;
  if (prev && prev !== document.body) {
    dispatch(prev, new Ev("blur", { bubbles: false }));
    dispatch(prev, new Ev("focusout"));
  }
  if (next !== document.body) {
    dispatch(next, new Ev("focus", { bubbles: false }));
    dispatch(next, new Ev("focusin"));
  }
}
const form = add(new El("form", "chat-form"));
const ta = add(new TextArea("chat-input"), form);
const menu = add(new El("div", "chat-slash-menu"));
menu.hidden = true;
const results = add(new El("ul", "chat-slash-menu-results"), menu);
const other = add(new El("input", "other-input"));
const editable = add(new El("div", "editable"));
editable.isContentEditable = true;
add(new El("button", "cancel-btn"));
let composing = false;
function insertText(s, inputType = "insertText", isComposing = false) {
  if (!dispatch(ta, new Ev("beforeinput", { inputType, isComposing, data: s }))) return;
  ta.value = ta.value.slice(0, ta.selectionStart) + s + ta.value.slice(ta.selectionEnd);
  ta.selectionStart = ta.selectionEnd = ta.selectionStart + s.length;
  dispatch(ta, new Ev("input", { inputType, isComposing, data: s }));
}
function key(k, init = {}) {
  const target = document.activeElement || document.body;
  const ok = dispatch(target, new Ev("keydown", { key: k, ...init }));
  if (!ok || target !== ta || ta.readOnly || composing || init.isComposing) return;
  if (k.length === 1 && !init.ctrlKey && !init.metaKey) insertText(k);
  else if (k === "Enter" && init.shiftKey) insertText("\n");
}
function type(s) { for (const c of s) key(c); }
function paste(s) { insertText(s, "insertFromPaste"); }
function setDraft(s) { ta.focus(); insertText(s); }
function compose(text) {
  composing = true;
  dispatch(ta, new Ev("compositionstart"));
  dispatch(ta, new Ev("keydown", { key: "Process", keyCode: 229, isComposing: true }));
  dispatch(ta, new Ev("compositionupdate"));
  insertText(text, "insertCompositionText", true);
}
function commit() { composing = false; dispatch(ta, new Ev("compositionend")); }
const tick = () => new Promise((r) => setTimeout(r, 0));
var calls = [];
var currentChatId = null;
var ws = null;
var _promptHistory = [];
var _historyPos = 0;
var _historyDraft = "";
var _historyBrowsing = false;
function $(id) { return document.getElementById(id); }
function autosizeComposer() {}
function prewarmSession() {}
function _syncFoldCommentNote() {}
function api() { return Promise.resolve({ skills: [{ name: "agnes" }, { name: "x402" }], commands: [] }); }
function startNewChatFromGesture() { calls.push("NEW_CHAT"); }
async function submitUserMessage(t) { calls.push("SUBMIT:" + t); }
function _selectedAgent() { return null; }
function _agentPaused() { return false; }
function mentionQuery() { return null; }
const _lookNext = () => true;
function state() {
  return {
    value: ta.value,
    active: document.activeElement.id || document.activeElement.tagName,
    menu: !menu.hidden,
    calls,
  };
}
"""


def _slice(js: str, start: str, end: str) -> str:
    return js[js.index(start) : js.index(end)]


def _shipped() -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    return "\n".join(
        [
            _slice(js, "let _composerSeed = null;", "function renderNextActions("),
            _slice(js, '$("chat-form").onsubmit', '$("cancel-btn").onclick'),
        ]
    )


def _run(body: str) -> dict:
    script = (
        '"use strict";\n'
        + FAKE_DOM
        + _shipped()
        + "\n(async () => {\n"
        + body
        + "\nawait tick();\nconsole.log(JSON.stringify(state()));\n})();"
    )
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


URL = "use https://agnes.example.com/x"


def test_focused_url_typing_is_kept_whole() -> None:
    out = _run(f'ta.focus(); type("{URL}"); await tick(); key("Enter");')
    assert out["calls"] == [f"SUBMIT:{URL}"]
    assert out["menu"] is False


def test_paste_into_focused_composer_is_kept_whole() -> None:
    out = _run('ta.focus(); paste("see https://a.b/c"); await tick();')
    assert out["value"] == "see https://a.b/c"
    assert out["menu"] is False
    assert out["calls"] == []


@pytest.mark.parametrize(
    "text",
    [URL, "open https://agnes.example.com/x", "no thanks", "N", "/agnes", "//agnes"],
)
def test_typing_on_the_page_background_fires_no_shortcut(text: str) -> None:
    out = _run(f'ta.blur(); type({json.dumps(text)}); await tick(); key("Enter");')
    assert out == {"value": "", "active": "BODY", "menu": False, "calls": []}


def test_page_load_does_not_arm_shortcuts() -> None:
    out = _run('key("n"); key("/");')
    assert out["calls"] == []
    assert out["active"] == "BODY"


def test_blur_mid_url_keeps_the_text_and_swallows_nothing_into_a_shortcut() -> None:
    out = _run('ta.focus(); type("use https:"); ta.blur(); type("//agnes.example.com/x"); await tick();')
    assert out == {"value": "use https:", "active": "BODY", "menu": False, "calls": []}


def test_blur_mid_url_then_refocus_keeps_typing_plain() -> None:
    out = _run('ta.focus(); type("use https:"); ta.blur(); ta.focus(); type("//a.b/c"); await tick(); key("Enter");')
    assert out["calls"] == ["SUBMIT:use https://a.b/c"]


def test_escape_then_slash_focuses_the_composer_without_inserting() -> None:
    out = _run('ta.focus(); key("Escape"); key("/"); await tick();')
    assert out == {"value": "", "active": "chat-input", "menu": False, "calls": []}


def test_escape_then_slash_then_typing_goes_into_the_composer() -> None:
    out = _run('ta.focus(); key("Escape"); key("/"); type("hello"); await tick();')
    assert out["value"] == "hello"
    assert out["calls"] == []


@pytest.mark.parametrize("letter", ["n", "N"])
def test_escape_then_n_starts_exactly_one_new_chat(letter: str) -> None:
    out = _run(f'ta.focus(); key("Escape"); key("{letter}"); key("{letter}"); key("/");')
    assert out["calls"] == ["NEW_CHAT"]
    assert out["active"] == "BODY"


def test_held_n_after_escape_starts_one_new_chat() -> None:
    out = _run('ta.focus(); key("Escape"); key("n"); key("n", { repeat: true }); key("n", { repeat: true });')
    assert out["calls"] == ["NEW_CHAT"]


@pytest.mark.parametrize("letter", ["N", "/"])
def test_shift_before_a_shifted_shortcut_keeps_it_armed(letter: str) -> None:
    out = _run(f'ta.focus(); key("Escape"); key("Shift", {{ shiftKey: true }}); key("{letter}", {{ shiftKey: true }});')
    assert out["calls"] == (["NEW_CHAT"] if letter == "N" else [])
    assert out["active"] == ("BODY" if letter == "N" else "chat-input")


def test_repeating_key_cannot_be_the_shortcut() -> None:
    out = _run('ta.focus(); key("Escape"); key("n", { repeat: true }); key("n");')
    assert out["calls"] == []


@pytest.mark.parametrize("draft", ["draft", "   ", "\n"])
def test_escape_from_a_draft_does_not_arm(draft: str) -> None:
    out = _run(f'setDraft({json.dumps(draft)}); key("Escape"); key("n"); key("/");')
    assert out == {"value": draft, "active": "BODY", "menu": False, "calls": []}


@pytest.mark.parametrize(
    "between",
    [
        'key("a");',
        'dispatch(document.body, new Ev("pointerdown"));',
        "other.focus(); other.blur();",
        'dispatch(document.body, new Ev("compositionstart"));',
        'key("x", { ctrlKey: true });',
        'key("ArrowDown");',
        'key("Escape");',
        'key("Tab");',
        'key("Enter");',
    ],
    ids=["printable", "pointer", "focus", "composition", "modified", "arrow", "escape", "tab", "enter"],
)
def test_armed_context_is_disarmed(between: str) -> None:
    out = _run(f'ta.focus(); key("Escape"); {between} key("n"); key("/");')
    assert out["calls"] == []
    assert out["value"] == ""


@pytest.mark.parametrize(
    "setup",
    [
        "selection.rangeCount = 1; selection.isCollapsed = false;",
        'const d = new El("dialog"); d.rects = [1]; document._modals.push(d);',
        "ta.readOnly = true;",
        "ta.disabled = true;",
    ],
    ids=["selection", "dialog", "readonly", "disabled"],
)
def test_armed_shortcut_refused_when_context_is_not_clean(setup: str) -> None:
    out = _run(f'ta.focus(); key("Escape"); {setup} key("n");')
    assert out["calls"] == []


def test_hidden_modal_does_not_block_an_armed_shortcut() -> None:
    out = _run('const d = new El("div"); document._modals.push(d); ta.focus(); key("Escape"); key("n");')
    assert out["calls"] == ["NEW_CHAT"]


@pytest.mark.parametrize("modifier", ["metaKey", "ctrlKey", "altKey"])
def test_modified_n_is_not_the_shortcut(modifier: str) -> None:
    out = _run(f'ta.focus(); key("Escape"); key("n", {{ {modifier}: true }});')
    assert out["calls"] == []


def test_prevented_event_is_not_the_shortcut() -> None:
    out = _run(
        'document.body.addEventListener("keydown", (e) => e.preventDefault(), true);'
        'ta.focus(); key("Escape"); key("n");'
    )
    assert out["calls"] == []


@pytest.mark.parametrize("owner", ["other", "editable"])
def test_focused_controls_keep_their_keys(owner: str) -> None:
    out = _run(f'ta.focus(); key("Escape"); {owner}.focus(); key("n"); key("/");')
    assert out["calls"] == []
    assert out["active"] == ("other-input" if owner == "other" else "editable")


def test_ime_keys_on_the_page_background_fire_nothing() -> None:
    out = _run(
        'ta.focus(); key("Escape");'
        'dispatch(document.body, new Ev("compositionstart"));'
        'key("n", { keyCode: 229, isComposing: true });'
        'dispatch(document.body, new Ev("compositionend"));'
        'key("n", { keyCode: 229 });'
    )
    assert out["calls"] == []


def test_ime_composition_in_the_composer_is_never_submitted_or_completed() -> None:
    out = _run(
        'ta.focus(); compose("/");'
        'key("Enter", { keyCode: 229, isComposing: true });'
        'key("Escape", { keyCode: 229, isComposing: true });'
        "await tick(); commit();"
        'key("Enter", { keyCode: 229 });'
        "await tick();"
    )
    assert out == {"value": "/", "active": "chat-input", "menu": False, "calls": []}


def test_composition_starting_inside_a_slash_session_ends_it() -> None:
    out = _run(
        'ta.focus(); type("/ag"); await tick();'
        'compose("n"); key("Enter", { keyCode: 229, isComposing: true }); commit();'
        'key("Enter", { keyCode: 229 }); await tick();'
    )
    assert out["value"] == "/agn"
    assert out["menu"] is False
    assert out["calls"] == []


def test_shift_enter_inserts_a_newline_and_enter_sends() -> None:
    out = _run('ta.focus(); type("a"); key("Enter", { shiftKey: true }); type("b"); key("Enter");')
    assert out["calls"] == ["SUBMIT:a\nb"]


@pytest.mark.parametrize("confirm", ["Enter", "Tab"])
def test_deliberate_slash_completion_still_completes(confirm: str) -> None:
    out = _run(f'ta.focus(); type("/ag"); await tick(); key("{confirm}");')
    assert out == {"value": "/agnes ", "active": "chat-input", "menu": False, "calls": []}


def test_click_on_a_completion_still_completes() -> None:
    out = _run(
        'ta.focus(); type("/ag"); await tick();'
        "const li = results.children[0];"
        'if (dispatch(li, new Ev("mousedown"))) ta.blur();'
        "li.onclick();"
    )
    assert out["value"] == "/agnes "
    assert out["active"] == "chat-input"


def test_pasted_slash_token_is_never_completed() -> None:
    out = _run('ta.focus(); paste("/agnes"); await tick(); key("Enter");')
    assert out["calls"] == ["SUBMIT:/agnes"]
    assert out["menu"] is False


def test_programmatic_slash_token_is_never_completed() -> None:
    out = _run('ta.focus(); ta.value = "/agnes"; dispatch(ta, new Ev("input")); await tick(); key("Enter");')
    assert out["calls"] == ["SUBMIT:/agnes"]


def test_slash_typed_after_existing_text_is_punctuation() -> None:
    out = _run('setDraft("x"); ta.setSelectionRange(0, 1); type("/agnes"); await tick(); key("Enter");')
    assert out["calls"] == ["SUBMIT:/agnes"]


def test_blur_ends_a_slash_session() -> None:
    out = _run('ta.focus(); type("/ag"); await tick(); ta.blur(); ta.focus(); type("n"); await tick(); key("Enter");')
    assert out["calls"] == ["SUBMIT:/agn"]
    assert out["menu"] is False


def test_caret_away_from_the_end_refuses_the_replacement() -> None:
    out = _run('ta.focus(); type("/ag"); await tick(); ta.setSelectionRange(1, 1); key("Enter");')
    assert out["value"] == "/ag"
    assert out["calls"] == ["SUBMIT:/ag"]


def test_stale_completion_results_are_not_rendered() -> None:
    out = _run('ta.focus(); type("/ag"); type(" x"); await tick();')
    assert out["menu"] is False
    assert out["value"] == "/ag x"


def test_escape_in_the_slash_menu_closes_it_and_keeps_focus() -> None:
    out = _run('ta.focus(); type("/ag"); await tick(); key("Escape"); type("n"); await tick(); key("Enter");')
    assert out["calls"] == ["SUBMIT:/agn"]
    assert out["active"] == "chat-input"


def test_slash_replacing_a_selected_draft_is_not_a_completion_session() -> None:
    out = _run('setDraft("foo"); ta.setSelectionRange(0, 3); type("/ag"); await tick(); key("Enter");')
    assert out["calls"] == ["SUBMIT:/ag"]
    assert out["menu"] is False


def test_slash_typed_on_a_virtual_keyboard_still_opens_completion() -> None:
    out = _run(
        'ta.focus(); dispatch(ta, new Ev("keydown", { key: "Unidentified", keyCode: 229 }));'
        'insertText("/"); type("ag"); await tick(); key("Enter");'
    )
    assert out["value"] == "/agnes "
    assert out["calls"] == []
