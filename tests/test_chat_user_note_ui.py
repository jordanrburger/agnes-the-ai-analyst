from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_CSS = Path("app/web/static/css/chat.css")

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _block() -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index('const _USER_NOTE_TOOL = "remember";')
    return js[start : js.index("\n// ---------- Copy transcript", start)]


def _function_source(name: str) -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index(f"function {name}(")
    return js[start : js.index("\n}\n", start) + 3] + "\n"


RESULT_HELPERS = "".join(_function_source(n) for n in ("_unwrapMcpEnvelope", "_unwrapPreviewToolResult"))


PRELUDE = r"""
class El {
  constructor(tag) {
    this.tag = tag; this.children = []; this.parent = null; this.className = "";
    this.dataset = {}; this.attrs = {}; this.listeners = {}; this._text = "";
    this.hidden = false; this.disabled = false; this.value = ""; this.type = "";
    const self = this;
    this.classList = {
      _t: () => self.className.split(/\s+/).filter(Boolean),
      add(n) { const t = this._t(); if (!t.includes(n)) t.push(n); self.className = t.join(" "); },
      remove(n) { self.className = this._t().filter((x) => x !== n).join(" "); },
      contains(n) { return this._t().includes(n); },
      toggle(n, force) { (force === undefined ? !this.contains(n) : force) ? this.add(n) : this.remove(n); },
    };
  }
  get isConnected() { for (let n = this; n; n = n.parent) if (n === messages) return true; return false; }
  set innerHTML(_v) { throw new Error("innerHTML is forbidden"); }
  get innerHTML() { return ""; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { this._text = String(v); this.children = []; }
  get parentElement() { return this.parent; }
  get nextSibling() {
    if (!this.parent) return null;
    const i = this.parent.children.indexOf(this);
    return this.parent.children[i + 1] || null;
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  appendChild(n) { if (n.parent) n.remove(); n.parent = this; this.children.push(n); return n; }
  insertBefore(n, ref) {
    if (!ref) return this.appendChild(n);
    if (n.parent) n.remove();
    n.parent = this;
    this.children.splice(this.children.indexOf(ref), 0, n);
    return n;
  }
  contains(node) {
    for (let n = node; n; n = n.parent) if (n === this) return true;
    return false;
  }
  replaceChildren(...nodes) {
    if (globalThis.activeEl && this.contains(globalThis.activeEl) && globalThis.activeEl !== this) globalThis.activeEl = null;
    this.children.forEach((c) => { c.parent = null; });
    this.children = [];
    nodes.forEach((n) => this.appendChild(n));
  }
  remove() {
    if (this.parent) this.parent.children = this.parent.children.filter((c) => c !== this);
    this.parent = null;
  }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  click() { if (this.disabled) return; (this.listeners.click || []).forEach((fn) => fn({})); }
  focus() { globalThis.activeEl = this; globalThis.focusLog.push(this); }
  matches(sel) {
    let m;
    if (sel === "*") return true;
    if ((m = /^\.([\w-]+)$/.exec(sel))) return this.classList.contains(m[1]);
    if ((m = /^\[data-([\w-]+)="(.*)"\]$/.exec(sel))) {
      const key = m[1].replace(/-(\w)/g, (_, c) => c.toUpperCase());
      return this.dataset[key] === m[2].replace(/\\(.)/g, "$1");
    }
    return this.tag === sel;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) {
    const direct = sel.startsWith(":scope > ");
    const s = direct ? sel.slice(9) : sel;
    const out = [];
    const walk = (node, depth) => {
      for (const c of node.children) {
        if (c.matches(s)) out.push(c);
        if (!direct) walk(c, depth + 1);
      }
    };
    walk(this, 0);
    return out;
  }
}
globalThis.focusLog = [];
globalThis.activeEl = null;
const messages = new El("div");
const _syncMemoryControl = () => {};
let _userMemoryOn = true;
const document = {
  body: { dataset: { userMemoryNotes: "2" } },
  get activeElement() { return globalThis.activeEl || null; },
  createElement: (t) => new El(t),
  getElementById: (id) => (id === "chat-messages" ? messages : null),
};
let now = 0; let seq = 0; let timers = [];
const setTimeout = (fn, ms) => { const id = ++seq; timers.push({ id, at: now + ms, fn }); return id; };
const clearTimeout = (id) => { timers = timers.filter((t) => t.id !== id); };
const advance = (ms) => {
  now += ms;
  for (const t of timers.filter((x) => x.at <= now)) { clearTimeout(t.id); t.fn(); }
};
const flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
let calls = [];
let respond = (path, init = {}) => (init.method === "PATCH" ? { status: "active" } : null);
const api = (path, init = {}) => {
  calls.push({ path, method: init.method || "GET", body: init.body ? JSON.parse(init.body) : null });
  try { return Promise.resolve(respond(path, init)); } catch (e) { return Promise.reject(e); }
};
let beacons = [];
const fetch = (url, init) => { beacons.push({ url, init }); return Promise.resolve({}); };
const iconEl = (name, cls) => { const e = new El("svg"); e.className = cls; e.iconName = name; return e; };
const _attrValue = (v) => String(v).replace(/["\\]/g, "\\$&");
const _plainToolName = (tool) => { const m = /^mcp__.+?__(.+)$/.exec(tool || ""); return m ? m[1] : tool || ""; };
let placed = [];
const _placeInTail = (bubble, node, selector) => { placed.push(selector); bubble.appendChild(node); };
let cleared = 0; let sealed = 0;
const clearThinkingPlaceholder = () => { cleared++; };
const _sealStreamingSegment = () => { sealed++; };
let lastAssistantArticle = null;
const newArticle = () => {
  const article = new El("article");
  const bubble = new El("div"); bubble.className = "msg-bubble";
  article.appendChild(bubble); messages.appendChild(article);
  lastAssistantArticle = article;
  return article;
};
"""

BLOCK_TAIL = r"""
const lines = () => messages.querySelectorAll(".cloud-chat-note");
const q = (el, cls) => { const n = el.querySelector("." + cls); return n ? n.textContent : null; };
const snap = (el) => {
  const input = el.querySelector(".cloud-chat-note-input");
  const err = el.querySelector(".cloud-chat-note-error");
  return {
    state: el.dataset.state,
    collapsed: el.classList.contains("is-collapsed"),
    heading: q(el, "cloud-chat-note-hd"),
    text: input ? input.value : q(el, "cloud-chat-note-text"),
    old: q(el, "cloud-chat-note-old"),
    reason: q(el, "cloud-chat-note-reason"),
    outcome: q(el, "cloud-chat-note-outcome"),
    buttons: el.querySelectorAll("button").map((b) => b.textContent),
    primary: el.querySelectorAll(".cloud-chat-note-save").map((b) => b.textContent),
    secondary: el.querySelectorAll("button").filter((b) => b.classList.contains("cloud-chat-note-link")).map((b) => b.textContent),
    links: el.querySelectorAll("a").map((a) => [a.textContent, a.getAttribute("href")]),
    error: err && !err.hidden ? err.textContent : "",
    tags: [...new Set(el.querySelectorAll("*").map((n) => n.tag))].sort(),
  };
};
const press = (el, label) => {
  const b = el.querySelectorAll("button").find((x) => x.textContent === label);
  if (!b) throw new Error("no button " + label);
  b.click();
};
const NOTE = { content: "Prefers short answers", origin: "stated" };
const enveloped = (payload) => JSON.stringify({ content: [{ type: "text", text: JSON.stringify(payload, null, 1) }] });
const deliver = (id, args, result) => {
  _userNoteToolCall({ tool: "mcp__host__remember", tool_use_id: id, args });
  return _userNoteToolResult({ tool: id, tool_use_id: id, result: enveloped(result) });
};
const ok = (extra = {}) => ({ ok: true, id: "n1", agent_id: "a1", status: "pending", ...extra });
const fail = (status) => { const e = new Error("x"); e.status = status; return e; };
const out = {};
"""


def _run(scenario: str) -> dict:
    script = PRELUDE + RESULT_HELPERS + _block() + BLOCK_TAIL + "\n(async () => {\n" + scenario + "\nconsole.log(JSON.stringify(out));\n})();"
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_pending_result_draws_a_proposal():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
out.snap = snap(lines()[0]); out.n = lines().length;
out.placed = placed; out.cleared = cleared; out.sealed = sealed;
"""
    )
    assert out["n"] == 1
    assert out["snap"]["state"] == "proposal"
    assert out["snap"]["heading"] == "Remember for next time"
    assert out["snap"]["text"] == "Prefers short answers"
    assert out["snap"]["buttons"] == ["Save", "Edit", "Dismiss"]
    assert out["snap"]["old"] is None and out["snap"]["reason"] is None
    assert out["placed"] == [".cloud-chat-notes"]
    assert out["cleared"] == 1 and out["sealed"] == 1


def test_replacing_result_shows_the_old_text_once_the_index_resolves():
    out = _run(
        """
respond = () => ({ data: [{ id: "old1", content: "Old text" }] });
newArticle(); deliver("c1", NOTE, ok({ replaces: "old1" })); _renderTurnUserNotes();
const el = lines()[0];
out.before = snap(el);
await flush();
out.after = snap(el);
out.calls = calls;
"""
    )
    assert out["before"]["heading"] == "Update what I remember"
    assert out["before"]["buttons"] == ["Replace", "Edit", "Dismiss"]
    assert out["before"]["old"] is None
    assert out["after"]["old"] == "Old text"
    assert out["calls"][0]["path"] == "/api/v1/agents/a1/memories"


def test_observed_proposal_shows_its_reason():
    out = _run(
        """
newArticle();
deliver("c1", { content: "Works in EMEA", origin: "observed", reason: "Mentioned it twice" }, ok());
_renderTurnUserNotes();
out.snap = snap(lines()[0]);
"""
    )
    assert out["snap"]["reason"] == "Mentioned it twice"


def test_model_text_is_never_parsed():
    payload = "<img src=x onerror=alert(1)> **b**"
    out = _run(
        f"""
const hostile = {json.dumps(payload)};
respond = () => ({{ data: [{{ id: "old1", content: hostile }}] }});
newArticle();
deliver("c1", {{ content: hostile, origin: "observed", reason: hostile }}, ok({{ replaces: "old1" }}));
_renderTurnUserNotes();
await flush();
const el = lines()[0];
out.snap = snap(el);
out.all = el.querySelectorAll("*").map((n) => n.tag).sort();
"""
    )
    assert out["snap"]["text"] == payload
    assert out["snap"]["reason"] == payload
    assert out["snap"]["old"] == payload
    assert out["all"] == sorted(["svg", "div", "div", "p", "p", "p", "p", "p", "button", "button", "button"])


def test_a_running_turns_proposal_survives_a_send_and_a_reconnect():
    out = _run(
        """
newArticle();
deliver("c1", NOTE, ok());
_flushUserNoteDismissals();
_userNotesOnConversationChange("chat-1", "chat-1");
_renderTurnUserNotes();
out.same = lines().length;
deliver("c2", NOTE, ok({ id: "n2" }));
_userNotesOnConversationChange("chat-2", "chat-1");
_renderTurnUserNotes();
out.switched = lines().length;
"""
    )
    assert out["same"] == 1
    assert out["switched"] == 1


def test_switching_conversation_flushes_pending_dismissals():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
press(lines()[0], "Dismiss");
_userNotesOnConversationChange("chat-1", "chat-1"); await flush();
out.reconnect = calls.length;
_userNotesOnConversationChange("chat-2", "chat-1"); await flush();
out.switched = calls.map((c) => c.method);
"""
    )
    assert out["reconnect"] == 0
    assert out["switched"] == ["DELETE"]


def test_a_failed_edited_save_keeps_the_readers_text():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Edit");
el.querySelector(".cloud-chat-note-input").value = "My edited text";
let release;
respond = () => new Promise((_, rej) => { release = () => rej(fail(500)); });
press(el, "Save"); await flush();
const busy = el.querySelector(".cloud-chat-note-input");
out.busy = { value: busy.value, disabled: busy.disabled };
release(); await flush();
out.failed = snap(el);
respond = () => null;
el.querySelector(".cloud-chat-note-input").value = "   ";
press(el, "Save"); await flush();
out.blank = snap(el);
"""
    )
    assert out["busy"] == {"value": "My edited text", "disabled": True}
    assert out["failed"]["state"] == "editing"
    assert out["failed"]["text"] == "My edited text"
    assert out["failed"]["error"] == "Couldn't save this note. Try again."
    assert out["blank"]["error"] == "A note can't be empty."
    assert out["blank"]["text"] == "   "


def test_cancel_restores_the_original_text():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Edit");
el.querySelector(".cloud-chat-note-input").value = "something else";
press(el, "Cancel");
out.snap = snap(el);
"""
    )
    assert out["snap"]["state"] == "proposal"
    assert out["snap"]["text"] == "Prefers short answers"


def test_ids_that_could_change_the_request_path_are_refused():
    out = _run(
        """
newArticle();
deliver("c1", NOTE, ok({ id: ".." }));
deliver("c2", NOTE, ok({ agent_id: "a/b" }));
deliver("c3", NOTE, ok({ id: "n3", replaces: "../x" }));
deliver("c4", NOTE, ok({ id: "0b9f2c1e-7a4d-4e3a-9c55-1f2e3d4c5b6a" }));
deliver("c5", NOTE, ok({ id: "stub-note" }));
_renderTurnUserNotes();
out.ids = lines().map((l) => l.dataset.noteId);
out.headings = lines().map((l) => snap(l).heading);
const sink = [];
_collectUserNoteFromPart({ state: "output-available", args: NOTE, result: enveloped(ok({ id: ".." })) }, sink);
out.sink = sink.length;
"""
    )
    assert out["ids"] == ["n3", "0b9f2c1e-7a4d-4e3a-9c55-1f2e3d4c5b6a", "stub-note"]
    assert out["headings"][0] == "Remember for next time"
    assert out["sink"] == 0


@pytest.mark.parametrize("status", [500, 409])
def test_undo_and_remove_failures_stay_put(status):
    out = _run(
        f"""
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Save"); await flush();
respond = () => {{ throw fail({status}); }};
press(el, "Undo"); await flush();
out.undo = snap(el);
newArticle(); deliver("c2", NOTE, ok({{ id: "n2", status: "active" }})); _renderTurnUserNotes();
const el2 = lines()[1];
press(el2, "Remove"); await flush();
out.remove = snap(el2);
"""
    )
    assert out["undo"]["state"] == "saved"
    assert out["undo"]["error"] == "Couldn't undo. Try again."
    assert out["remove"]["state"] == "remembered"
    assert out["remove"]["error"] == "Couldn't remove this note. Try again."


def test_async_completion_moves_focus_only_when_the_line_held_it():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
const elsewhere = new El("input");
globalThis.activeEl = elsewhere;
press(el, "Save"); await flush();
out.away = focusLog.length;
press(el, "Undo"); await flush();
focusLog.length = 0;
const save = el.querySelectorAll("button").find((b) => b.textContent === "Save");
globalThis.activeEl = save;
press(el, "Save"); await flush();
out.held = focusLog.map((n) => n.textContent);
"""
    )
    assert out["away"] == 0
    assert out["held"] == ["Undo"]


def test_pageshow_from_the_cache_drops_undo_for_sent_deletes():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Dismiss");
_userNoteBeaconDismissals();
out.hidden = snap(el).buttons;
_userNotePageShow({ persisted: false });
out.notPersisted = snap(el).buttons;
_userNotePageShow({ persisted: true });
out.restored = snap(el);
"""
    )
    assert out["hidden"] == ["Undo"]
    assert out["notPersisted"] == ["Undo"]
    assert out["restored"]["state"] == "dismissed"
    assert out["restored"]["buttons"] == []


def test_the_count_is_once_per_note():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok({ status: "active" })); _renderTurnUserNotes();
out.first = _userNoteCount;
lines()[0].remove();
deliver("c1", NOTE, ok({ status: "active" })); _renderTurnUserNotes();
out.replayed = _userNoteCount;
newArticle(); deliver("c2", NOTE, ok({ id: "n2" })); _renderTurnUserNotes();
const el = lines()[1];
const start = _userNoteCount;
press(el, "Save"); await flush();
press(el, "Undo"); await flush();
press(el, "Save"); await flush();
out.net = _userNoteCount - start;
"""
    )
    assert out["first"] == 3
    assert out["replayed"] == 3
    assert out["net"] == 1


def test_two_dismissed_notes_are_both_deleted_by_one_flush():
    out = _run(
        """
newArticle();
deliver("c1", NOTE, ok()); deliver("c2", NOTE, ok({ id: "n2" })); _renderTurnUserNotes();
lines().forEach((l) => press(l, "Dismiss"));
_flushUserNoteDismissals(); await flush();
out.paths = calls.map((c) => c.path).sort();
"""
    )
    assert out["paths"] == ["/api/v1/agents/a1/memories/n1", "/api/v1/agents/a1/memories/n2"]


def test_pagehide_sends_a_keepalive_delete_per_pending_note():
    out = _run(
        """
newArticle();
deliver("c1", NOTE, ok()); deliver("c2", NOTE, ok({ id: "n2" })); _renderTurnUserNotes();
lines().forEach((l) => press(l, "Dismiss"));
_userNoteBeaconDismissals();
out.beacons = beacons.map((b) => [b.url, b.init]);
advance(60000); await flush();
out.calls = calls.length;
"""
    )
    init = {"method": "DELETE", "credentials": "same-origin", "keepalive": True}
    assert out["beacons"] == [
        ["/api/v1/agents/a1/memories/n1", init],
        ["/api/v1/agents/a1/memories/n2", init],
    ]
    assert out["calls"] == 0


def test_save_then_undo():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Save"); await flush();
out.saved = snap(el);
press(el, "Undo"); await flush();
out.undone = snap(el);
out.calls = calls;
"""
    )
    assert out["saved"]["state"] == "saved"
    assert out["saved"]["collapsed"] is True
    assert out["saved"]["outcome"] == "Saved. Applies from your next conversation."
    assert out["saved"]["buttons"] == ["Undo"]
    assert out["saved"]["links"] == [["See all notes", "/me/memories"]]
    assert out["undone"]["state"] == "proposal"
    assert [(c["method"], c["body"]) for c in out["calls"]] == [
        ("PATCH", {"action": "approve"}),
        ("PATCH", {"action": "revert"}),
    ]
    assert out["calls"][0]["path"] == "/api/v1/agents/a1/memories/n1"


def test_save_failures():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
respond = () => { throw fail(500); };
press(el, "Save"); await flush();
out.failed = snap(el);
press(el, "Edit");
out.cleared = snap(el).error;
press(el, "Cancel");
respond = () => { throw fail(404); };
press(el, "Save"); await flush();
out.gone = snap(el);
"""
    )
    assert out["failed"]["state"] == "proposal"
    assert out["failed"]["error"] == "Couldn't save this note. Try again."
    assert out["cleared"] == ""
    assert out["gone"]["state"] == "gone"
    assert out["gone"]["outcome"] == "This note is no longer waiting."
    assert out["gone"]["buttons"] == []


def test_edit_flow():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Edit");
out.editing = snap(el);
out.focused = globalThis.activeEl && globalThis.activeEl.className;
el.querySelector(".cloud-chat-note-input").value = "   ";
press(el, "Save"); await flush();
out.blank = snap(el); out.blankCalls = calls.length;
el.querySelector(".cloud-chat-note-input").value = "New text";
press(el, "Save"); await flush();
out.saved = snap(el);
out.body = calls[0].body;
press(el, "Undo"); await flush();
out.undone = snap(el);
"""
    )
    assert out["editing"]["state"] == "editing"
    assert out["editing"]["text"] == "Prefers short answers"
    assert out["editing"]["buttons"] == ["Save", "Cancel"]
    assert out["focused"] == "cloud-chat-note-input"
    assert out["blank"]["error"] == "A note can't be empty."
    assert out["blankCalls"] == 0
    assert out["body"] == {"action": "approve", "content": "New text"}
    assert out["saved"]["state"] == "saved"
    assert out["undone"]["state"] == "proposal"
    assert out["undone"]["text"] == "New text"


def test_dismiss_defers_the_delete():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Dismiss");
out.dismissed = snap(el); out.early = calls.length;
advance(7999); await flush(); out.almost = calls.length;
advance(1); await flush();
out.sent = snap(el); out.calls = calls;
newArticle(); deliver("c2", NOTE, ok({ id: "n2" })); _renderTurnUserNotes();
const el2 = lines()[1];
calls = [];
press(el2, "Dismiss"); press(el2, "Undo"); advance(60000); await flush();
out.undone = snap(el2); out.undoneCalls = calls.length;
"""
    )
    assert out["dismissed"]["state"] == "dismissed"
    assert out["dismissed"]["outcome"] == "Dismissed."
    assert out["dismissed"]["buttons"] == ["Undo"]
    assert out["early"] == 0 and out["almost"] == 0
    assert [c["method"] for c in out["calls"]] == ["DELETE"]
    assert out["sent"]["buttons"] == []
    assert out["undone"]["state"] == "proposal"
    assert out["undoneCalls"] == 0


def test_submit_flushes_a_pending_delete():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
press(lines()[0], "Dismiss");
_flushUserNoteDismissals(); await flush();
out.calls = calls;
advance(60000); await flush();
out.after = calls.length;
"""
    )
    assert [c["method"] for c in out["calls"]] == ["DELETE"]
    assert out["after"] == 1


def test_failed_delete_returns_to_proposal():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
respond = () => { throw fail(500); };
press(el, "Dismiss"); advance(8000); await flush();
out.snap = snap(el);
"""
    )
    assert out["snap"]["state"] == "proposal"
    assert out["snap"]["error"] == "Couldn't dismiss this note. Try again."


def test_remembered_note_can_be_removed():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok({ status: "active" })); _renderTurnUserNotes();
const el = lines()[0];
out.shown = snap(el);
press(el, "Remove"); await flush();
out.removed = snap(el); out.calls = calls;
"""
    )
    assert out["shown"]["state"] == "remembered"
    assert out["shown"]["heading"] == "Remembered"
    assert out["shown"]["buttons"] == ["Remove"]
    assert out["removed"]["state"] == "removed"
    assert out["removed"]["outcome"] == "Removed."
    assert out["calls"][0]["body"] == {"action": "archive"}


def test_the_same_note_twice_draws_one_line():
    out = _run(
        """
newArticle();
deliver("c1", NOTE, ok()); deliver("c2", NOTE, ok()); _renderTurnUserNotes();
newArticle();
deliver("c3", NOTE, ok()); _renderTurnUserNotes();
out.n = lines().length;
"""
    )
    assert out["n"] == 1


def test_refusal_draws_nothing_and_unknown_results_are_left_alone():
    out = _run(
        """
newArticle();
out.refused = deliver("c1", NOTE, { ok: false, error: "disabled" });
_renderTurnUserNotes();
out.n = lines().length;
out.unknown = _userNoteToolResult({ tool: "zz", tool_use_id: "zz", result: enveloped({}) });
out.other = _userNoteToolCall({ tool: "mcp__other__remember", tool_use_id: "q" });
"""
    )
    assert out["refused"] is True
    assert out["n"] == 0
    assert out["unknown"] is False
    assert out["other"] is False


def test_tool_name_recognition():
    out = _run(
        """
out.r = ["remember", "mcp__host__remember", "mcp__agnes__remember",
         "mcp__other__remember", "rememberx", "source.remember"].map(_isUserNoteTool);
"""
    )
    assert out["r"] == [True, True, True, False, False, False]


def test_count_follows_saves_and_undos():
    out = _run(
        """
out.start = _userNoteCount;
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Save"); await flush(); out.saved = _userNoteCount;
press(el, "Undo"); await flush(); out.undone = _userNoteCount;
deliver("c2", NOTE, ok({ id: "n2", replaces: "old1" })); _renderTurnUserNotes();
press(lines()[1], "Replace"); await flush(); out.replaced = _userNoteCount;
"""
    )
    assert (out["start"], out["saved"], out["undone"], out["replaced"]) == (2, 3, 2, 2)


def _reload_scenario(body: str) -> str:
    return (
        """
const part = (id, over = {}, res = {}) => ({
  type: "tool", tool: "mcp__host__remember", state: "output-available",
  args: NOTE, result: enveloped(ok({ id, ...res })), ...over,
});
const tailBubble = () => newArticle().querySelector(".msg-bubble");
const reload = (bubble, parts) => {
  const sink = [];
  for (const p of parts) _collectUserNoteFromPart(p, sink);
  _renderReloadedUserNotes(bubble, sink);
  return sink;
};
const rowsOf = (list) => ({ data: list });
"""
        + body
    )


def test_reload_pending_note_becomes_a_proposal():
    out = _run(
        _reload_scenario(
            """
respond = () => rowsOf([{ id: "n1", status: "pending", content: "x" }]);
reload(tailBubble(), [part("n1")]);
const el = lines()[0];
out.checking = snap(el);
await flush();
out.snap = snap(el);
"""
        )
    )
    assert out["checking"]["state"] == "checking"
    assert out["checking"]["collapsed"] is True
    assert out["checking"]["outcome"] == "Checking this note\u2026"
    assert out["checking"]["buttons"] == []
    assert out["snap"]["state"] == "proposal"
    assert out["snap"]["buttons"] == ["Save", "Edit", "Dismiss"]


def test_reload_active_note_reads_saved_without_undo():
    out = _run(
        _reload_scenario(
            """
respond = () => rowsOf([{ id: "n1", status: "active" }, { id: "n2", status: "active" }]);
reload(tailBubble(), [part("n1"), part("n2", {}, { replaces: "old1" })]);
await flush();
out.a = snap(lines()[0]); out.b = snap(lines()[1]); out.count = _userNoteCount;
"""
        )
    )
    assert out["a"]["outcome"] == "Saved."
    assert out["a"]["buttons"] == []
    assert out["b"]["outcome"] == "Updated."
    assert out["count"] == 2


def test_reload_auto_written_note_is_remembered():
    out = _run(
        _reload_scenario(
            """
respond = () => rowsOf([{ id: "n1", status: "active" }]);
reload(tailBubble(), [part("n1", {}, { status: "active" })]);
await flush();
out.snap = snap(lines()[0]); out.count = _userNoteCount;
press(lines()[0], "Remove"); await flush();
out.removed = snap(lines()[0]); out.after = _userNoteCount;
"""
        )
    )
    assert out["snap"]["state"] == "remembered"
    assert out["snap"]["buttons"] == ["Remove"]
    assert out["count"] == 2
    assert out["removed"]["state"] == "removed"
    assert out["after"] == 1


def test_reload_missing_archived_and_failed_fetch():
    out = _run(
        _reload_scenario(
            """
respond = () => rowsOf([{ id: "n2", status: "archived" }]);
reload(tailBubble(), [part("n1"), part("n2")]);
await flush();
out.missing = snap(lines()[0]); out.archived = snap(lines()[1]);
respond = () => { throw fail(500); };
reload(tailBubble(), [part("n3", {}, { agent_id: "a2" })]);
await flush();
out.failed = snap(lines()[2]);
"""
        )
    )
    assert out["missing"]["outcome"] == "Dismissed."
    assert out["missing"]["buttons"] == []
    assert out["archived"]["outcome"] == "Removed."
    assert out["failed"]["state"] == "unchecked"


def test_reload_ignores_parts_without_a_result():
    out = _run(
        _reload_scenario(
            """
const sink = [];
_collectUserNoteFromPart(part("n1", { state: "input-available", result: undefined }), sink);
_collectUserNoteFromPart(part("n2", { result: enveloped({ ok: false }) }), sink);
_renderReloadedUserNotes(tailBubble(), sink);
out.n = lines().length; out.calls = calls.length;
_renderReloadedUserNotes(null, [{ id: "n9", agentId: "a1", content: "x" }]);
out.degenerate = lines().length;
"""
        )
    )
    assert out["n"] == 0 and out["calls"] == 0 and out["degenerate"] == 0


def test_reload_is_idempotent_and_deduplicates_against_live():
    out = _run(
        _reload_scenario(
            """
respond = () => rowsOf([{ id: "n1", status: "pending" }]);
const bubble = tailBubble();
reload(bubble, [part("n1")]);
reload(bubble, [part("n1")]);
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
out.n = lines().length;
"""
        )
    )
    assert out["n"] == 1


def test_reload_makes_one_fetch_per_agent():
    out = _run(
        _reload_scenario(
            """
respond = () => rowsOf([{ id: "n1", status: "pending" }, { id: "n2", status: "pending" }]);
reload(tailBubble(), [part("n1"), part("n2")]);
await flush();
out.gets = calls.filter((c) => c.method === "GET").length;
"""
        )
    )
    assert out["gets"] == 1


def test_reloaded_proposal_saves_and_counts_like_a_live_one():
    out = _run(
        _reload_scenario(
            """
respond = (path, init) => (init.method === "PATCH" ? { status: "active" } : init.method ? null : rowsOf([{ id: "n1", status: "pending" }]));
reload(tailBubble(), [part("n1")]);
await flush();
press(lines()[0], "Save"); await flush();
out.saved = snap(lines()[0]); out.count = _userNoteCount;
"""
        )
    )
    assert out["saved"]["outcome"] == "Saved. Applies from your next conversation."
    assert out["saved"]["buttons"] == ["Undo"]
    assert out["count"] == 3


@pytest.mark.parametrize(
    "overrides, expected",
    [
        ({"state": "input-available", "result": None}, 0),
        ({"state": "output-error"}, 0),
        ({"result": json.dumps({"content": [{"type": "text", "text": '{"ok": false}'}]})}, 0),
        ({}, 1),
    ],
)
def test_collecting_a_part_needs_a_successful_result(overrides, expected):
    out = _run(
        _reload_scenario(
            f"""
const sink = [];
_collectUserNoteFromPart(part("n1", {json.dumps(overrides)}), sink);
out.n = sink.length;
"""
        )
    )
    assert out["n"] == expected


def test_unknown_row_status_reconciles_to_gone():
    out = _run(
        _reload_scenario(
            """
respond = () => rowsOf([{ id: "n1", status: "weird" }]);
reload(tailBubble(), [part("n1")]);
await flush();
out.snap = snap(lines()[0]);
"""
        )
    )
    assert out["snap"]["state"] == "gone"


def test_a_new_history_render_asks_the_index_again():
    out = _run(
        _reload_scenario(
            """
let status = "pending";
respond = () => rowsOf([{ id: "n1", status }, { id: "n2", status }]);
reload(tailBubble(), [part("n1")]);
await flush();
out.first = snap(lines()[0]).state;
status = "active";
_resetUserNoteIndex();
reload(tailBubble(), [part("n2")]);
await flush();
out.second = snap(lines()[1]).outcome;
out.gets = calls.filter((c) => c.method === "GET").length;
"""
        )
    )
    assert out["first"] == "proposal"
    assert out["second"] == "Saved."
    assert out["gets"] == 2


def test_a_note_whose_delete_was_sent_is_not_redrawn_as_a_proposal():
    out = _run(
        _reload_scenario(
            """
respond = (path, init) => (init.method ? null : rowsOf([{ id: "n1", status: "pending" }]));
reload(tailBubble(), [part("n1")]);
await flush();
press(lines()[0], "Dismiss");
_flushUserNoteDismissals(); await flush();
_resetUserNoteIndex();
lines()[0].remove();
reload(tailBubble(), [part("n1")]);
await flush();
out.snap = snap(lines()[0]);
"""
        )
    )
    assert out["snap"]["outcome"] == "Dismissed."
    assert out["snap"]["buttons"] == []


def test_a_failed_delete_releases_the_id():
    out = _run(
        _reload_scenario(
            """
respond = (path, init) => {
  if (init.method === "DELETE") throw fail(500);
  return rowsOf([{ id: "n1", status: "pending" }]);
};
reload(tailBubble(), [part("n1")]);
await flush();
press(lines()[0], "Dismiss");
_flushUserNoteDismissals(); await flush();
out.failed = snap(lines()[0]).state;
_resetUserNoteIndex();
lines()[0].remove();
reload(tailBubble(), [part("n1")]);
await flush();
out.snap = snap(lines()[0]);
"""
        )
    )
    assert out["failed"] == "proposal"
    assert out["snap"]["state"] == "proposal"


class TestWiring:
    def test_render_message_skips_the_card_for_a_user_note(self):
        js = CHAT_JS.read_text(encoding="utf-8")
        start = js.index("function renderMessage(m) {")
        body = js[start : js.index("// ---------- Result table enhancement", start)]
        assert "const reloadedNotes = [];" in body
        assert "_collectUserNoteFromPart(part, reloadedNotes);" in body
        assert "if (_isUserNoteTool(tc.tool)) continue;" in body
        assert "_renderReloadedUserNotes(tailBubble, reloadedNotes);" in body

    def test_the_card_skip_is_pinned_to_the_exact_statement_pair(self):
        import re

        js = CHAT_JS.read_text(encoding="utf-8")
        start = js.index("function renderMessage(m) {")
        body = js[start : js.index("// ---------- Result table enhancement", start)]
        parts_skip = re.search(
            r'if \(part\.type === "tool" && _isUserNoteTool\(part\.tool\)\) \{\s*'
            r"_collectUserNoteFromPart\(part, reloadedNotes\);\s*continue;\s*\}",
            body,
        )
        assert parts_skip, "the parts loop must collect the note and continue"
        assert parts_skip.start() < body.index("_buildToolCard({\n            tool: part.tool")
        legacy = re.search(r"if \(_isUserNoteTool\(tc\.tool\)\) continue;", body)
        assert legacy, "the legacy loop must skip a user-note tool"
        assert legacy.start() < body.index("_buildToolCard({ tool: tc.tool")

    def test_history_render_resets_the_note_index(self):
        js = CHAT_JS.read_text(encoding="utf-8")
        start = js.index("async function loadAndRenderHistory(")
        head = js[start : start + 1200]
        assert head.index('$("chat-messages").innerHTML = "";') < head.index("_resetUserNoteIndex();")

    def test_frames_route_through_the_block(self):
        js = CHAT_JS.read_text(encoding="utf-8")
        assert "if (_userNoteToolCall(frame)) break;" in js
        assert "if (_userNoteToolResult(frame)) break;" in js
        send = js[js.index("async function submitUserMessage(") :]
        assert "_resetTurnUserNotes();" not in send[: send.index("\n}\n")]
        assert "finalizeAssistantMessage(frame);\n      _renderTurnUserNotes();" in js
        assert js.count("_resetTurnUserNotes();") >= 2

    def test_tail_order_places_notes_between_actions_and_suggestions(self):
        js = CHAT_JS.read_text(encoding="utf-8")
        order = js[js.index("const _BUBBLE_TAIL_ORDER") : js.index("function _placeInTail")]
        assert order.index('".msg-actions"') < order.index('".cloud-chat-notes"') < order.index(
            '".cloud-chat-next-actions"'
        )

    def test_conversation_changes_flush_pending_dismissals(self):
        js = CHAT_JS.read_text(encoding="utf-8")
        for header in ("async function submitUserMessage(", "async function newChat("):
            start = js.index(header)
            assert "_flushUserNoteDismissals();" in js[start : start + 2500]
        start = js.index("async function openSession(")
        assert "_userNotesOnConversationChange(chatId, currentChatId);" in js[start : start + 2500]

    def test_block_has_no_inner_html_and_no_comments(self):
        block = _block()
        assert "innerHTML" not in block
        assert "//" not in block
        assert "/*" not in block

    def test_styles_use_design_tokens_only(self):
        css = CHAT_CSS.read_text(encoding="utf-8")
        start = css.index(".cloud-chat-notes {")
        section = css[start : css.index("}", css.rindex(".cloud-chat-note-", start)) + 1]
        assert "#" not in section.replace("#chat", "")
        assert "var(--ds-primary-ink" in section


def test_a_pending_dismissal_is_sent_before_a_redraw_and_not_twice():
    out = _run(
        _reload_scenario(
            """
respond = (path, init) => (init.method ? null : rowsOf([{ id: "n1", status: "pending" }]));
const bubble = tailBubble();
reload(bubble, [part("n1")]);
await flush();
press(lines()[0], "Dismiss");
_flushUserNoteDismissals();
_resetUserNoteIndex();
messages.replaceChildren();
const bubble2 = tailBubble();
reload(bubble2, [part("n1")]);
await flush();
advance(8000); await flush();
const el = lines()[0];
out.deletes = calls.filter((c) => c.method === "DELETE").length;
out.snap = snap(el);
"""
        )
    )
    assert out["deletes"] == 1
    assert out["snap"]["outcome"] == "Dismissed."
    assert out["snap"]["buttons"] == []


def test_the_redraw_flushes_dismissals_before_resetting_the_index():
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index("async function loadAndRenderHistory(")
    body = js[start : js.index("/** Put the newest message in view.", start)]
    assert body.index("_flushUserNoteDismissals();") < body.index("_resetUserNoteIndex();")


@pytest.mark.parametrize(
    "result",
    ['{ ok: true }', '{ ok: true, id: 5, agent_id: "a1" }', '{ ok: true, id: "n1", agent_id: ["a"] }'],
)
def test_a_result_without_string_ids_draws_nothing(result):
    out = _run(
        f"""
newArticle();
_userNoteToolCall({{ tool: "mcp__host__remember", tool_use_id: "c1", args: NOTE }});
_userNoteToolResult({{ tool: "c1", tool_use_id: "c1", result: enveloped({result}) }});
_renderTurnUserNotes();
out.n = lines().length;
"""
    )
    assert out["n"] == 0


def test_a_non_string_replaces_is_dropped():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok({ replaces: 7 })); _renderTurnUserNotes();
out.snap = snap(lines()[0]);
"""
    )
    assert out["snap"]["old"] is None
    assert out["snap"]["buttons"] == ["Save", "Edit", "Dismiss"]


def test_a_save_resolving_after_the_line_left_the_page_moves_no_focus():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
let release;
respond = () => new Promise((res) => { release = () => res(null); });
globalThis.activeEl = el.querySelectorAll("button").find((b) => b.textContent === "Save");
press(el, "Save"); await flush();
focusLog.length = 0;
el.remove();
release(); await flush();
out.focus = focusLog.length;
"""
    )
    assert out["focus"] == 0


ENGINE_PAYLOAD = {
    "ok": True,
    "id": "note-p1",
    "status": "pending",
    "replaces": None,
    "agent_id": "d63cb69e-2b53-4b07-ae50-2e49ff80e68c",
}


def _engine_envelope(payload: dict) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(payload, indent=1)}]}


def _lines_for(result: object) -> dict:
    return _run(
        f"""
newArticle();
_userNoteToolCall({{ tool: "mcp__host__remember", tool_use_id: "c1", args: NOTE }});
_userNoteToolResult({{ tool: "c1", tool_use_id: "c1", result: {json.dumps(result)} }});
_renderTurnUserNotes();
out.n = lines().length;
out.text = out.n ? snap(lines()[0]) : null;
"""
    )


def test_the_engines_enveloped_string_result_draws_the_line():
    out = _lines_for(json.dumps(_engine_envelope(ENGINE_PAYLOAD)))
    assert out["n"] == 1
    assert out["text"]["state"] == "proposal"
    assert out["text"]["text"] == "Prefers short answers"


@pytest.mark.parametrize(
    "result",
    [
        _engine_envelope(ENGINE_PAYLOAD),
        json.dumps(ENGINE_PAYLOAD),
        ENGINE_PAYLOAD,
    ],
    ids=["envelope-object", "bare-json-string", "plain-object"],
)
def test_other_result_shapes_draw_the_line(result):
    assert _lines_for(result)["n"] == 1


def test_an_enveloped_refusal_draws_nothing():
    refusal = {"ok": False, "code": "memory_off_for_session"}
    assert _lines_for(json.dumps(_engine_envelope(refusal)))["n"] == 0


def test_a_non_json_error_string_draws_nothing_and_does_not_throw():
    assert _lines_for("tool failed")["n"] == 0


def test_reload_collects_a_note_from_the_enveloped_string_result():
    out = _run(
        _reload_scenario(
            f"""
const sink = [];
_collectUserNoteFromPart({{ state: "output-available", args: NOTE, result: {json.dumps(json.dumps(_engine_envelope(ENGINE_PAYLOAD)))} }}, sink);
out.n = sink.length;
out.id = sink[0] && sink[0].id;
"""
        )
    )
    assert out["n"] == 1
    assert out["id"] == "note-p1"


def test_a_save_answered_with_a_note_that_is_not_active_reads_gone():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
const start = _userNoteCount;
respond = () => ({ status: "archived" });
press(el, "Save"); await flush();
out.archived = snap(el); out.count = _userNoteCount - start;
newArticle(); deliver("c2", NOTE, ok({ id: "n2" })); _renderTurnUserNotes();
const second = lines()[1];
respond = () => ({ status: "active" });
press(second, "Save"); await flush();
out.active = snap(second); out.after = _userNoteCount - start;
newArticle(); deliver("c3", NOTE, ok({ id: "n3" })); _renderTurnUserNotes();
const edited = lines()[2];
press(edited, "Edit");
edited.querySelector(".cloud-chat-note-input").value = "Edited";
respond = () => ({ status: "pending" });
press(edited, "Save"); await flush();
out.edited = snap(edited);
"""
    )
    assert out["archived"]["state"] == "gone"
    assert out["count"] == 0
    assert out["active"]["state"] == "saved"
    assert out["after"] == 1
    assert out["edited"]["state"] == "gone"


def test_memory_off_draws_no_line_but_still_hides_the_tool_card():
    out = _run(
        """
_userMemoryOn = false;
newArticle();
out.card = _userNoteToolCall({ tool: "mcp__host__remember", tool_use_id: "c1", args: NOTE });
out.result = _userNoteToolResult({ tool: "c1", tool_use_id: "c1", result: enveloped(ok()) });
_renderTurnUserNotes();
out.live = lines().length;
const bubble = newArticle().querySelector(".msg-bubble");
const sink = [];
_collectUserNoteFromPart({ type: "tool", tool: "mcp__host__remember", state: "output-available", args: NOTE, result: enveloped(ok({ id: "n5" })) }, sink);
_renderReloadedUserNotes(bubble, sink);
await flush();
out.reloaded = lines().length;
out.requests = calls.length;
_userMemoryOn = true;
newArticle(); deliver("c2", NOTE, ok({ id: "n6" })); _renderTurnUserNotes();
out.on = lines().length;
"""
    )
    assert out["card"] is True
    assert out["result"] is True
    assert out["live"] == 0
    assert out["reloaded"] == 0
    assert out["requests"] == 0
    assert out["on"] == 1


def test_a_reloaded_line_shows_the_stored_text():
    out = _run(
        _reload_scenario(
            """
respond = (path, init = {}) => (init.method === "PATCH" ? { status: "active" } : rowsOf([{ id: "n1", status: "pending", content: "B", reason: "Because" }]));
reload(tailBubble(), [part("n1", { args: { content: "A", origin: "observed" } })]);
await flush();
const el = lines()[0];
out.snap = snap(el);
press(el, "Save"); await flush();
out.body = calls.filter((c) => c.method === "PATCH")[0].body;
"""
        )
    )
    assert out["snap"]["text"] == "B"
    assert out["snap"]["reason"] == "Because"
    assert out["body"] == {"action": "approve"}


def test_an_index_that_cannot_be_read_says_so_truthfully():
    out = _run(
        _reload_scenario(
            """
respond = () => { throw fail(500); };
reload(tailBubble(), [part("n1")]);
await flush();
out.server = snap(lines()[0]);
respond = () => { throw fail(401); };
reload(tailBubble(), [part("n2", {}, { agent_id: "a2" })]);
await flush();
out.auth = snap(lines()[1]);
respond = () => { throw new Error("network"); };
reload(tailBubble(), [part("n3", {}, { agent_id: "a3" })]);
await flush();
out.network = snap(lines()[2]);
"""
        )
    )
    for key in ("server", "auth", "network"):
        assert out[key]["state"] == "unchecked"
        assert out[key]["collapsed"] is True
        assert out[key]["outcome"] == "Couldn't check this note. Reload to try again."
        assert out[key]["buttons"] == []


@pytest.mark.parametrize("status", [403, 404])
def test_an_index_refused_to_the_viewer_removes_the_line(status):
    out = _run(
        _reload_scenario(
            f"""
respond = () => {{ throw fail({status}); }};
const bubble = tailBubble();
reload(bubble, [part("n1")]);
await flush();
out.lines = lines().length;
out.box = bubble.querySelectorAll(".cloud-chat-notes").length;
"""
        )
    )
    assert out["lines"] == 0
    assert out["box"] == 0


@pytest.mark.parametrize("button", ["Save", "Remove", "Undo"])
def test_a_refused_write_reads_locked(button):
    out = _run(
        f"""
newArticle(); deliver("c1", NOTE, ok({{ status: "{"active" if button == "Remove" else "pending"}" }})); _renderTurnUserNotes();
const el = lines()[0];
if ("{button}" === "Undo") {{ press(el, "Save"); await flush(); }}
respond = () => {{ throw fail(403); }};
press(el, "{button}"); await flush();
out.snap = snap(el);
"""
    )
    assert out["snap"]["state"] == "locked"
    assert out["snap"]["collapsed"] is True
    assert out["snap"]["outcome"] == "Only the note's owner can change it."
    assert out["snap"]["buttons"] == []


def test_a_refused_deferred_delete_reads_locked():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Dismiss");
respond = () => { throw fail(403); };
advance(9000); await flush();
out.snap = snap(el);
"""
    )
    assert out["snap"]["state"] == "locked"
    assert out["snap"]["outcome"] == "Only the note's owner can change it."


def test_focus_lands_on_the_sentence_when_the_line_loses_its_last_control():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok({ status: "active" })); _renderTurnUserNotes();
const el = lines()[0];
globalThis.activeEl = el.querySelectorAll("button").find((b) => b.textContent === "Remove");
focusLog.length = 0;
press(el, "Remove"); await flush();
const outcome = el.querySelector(".cloud-chat-note-outcome");
out.focused = focusLog.map((n) => n.className);
out.tabindex = outcome.getAttribute("tabindex");
out.active = globalThis.activeEl === outcome;
"""
    )
    assert out["focused"] == ["cloud-chat-note-outcome"]
    assert out["tabindex"] == "-1"
    assert out["active"] is True


def test_focus_lands_on_the_sentence_when_an_expired_undo_collapses_the_line():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Dismiss");
globalThis.activeEl = el.querySelectorAll("button").find((b) => b.textContent === "Undo");
focusLog.length = 0;
advance(9000); await flush();
out.active = globalThis.activeEl === el.querySelector(".cloud-chat-note-outcome");
"""
    )
    assert out["active"] is True


FLAG_SENTENCE = "This note reads like an instruction to the assistant. Check it before saving."
FLAG_SHORT = "This note reads like an instruction to the assistant."
FLAG_EXCERPT = "type /exit with recaps disabled"
FLAG_ROW = (
    '{ kind: "directive", reason: "reads as an order", excerpt: "'
    + FLAG_EXCERPT
    + '", line: 1 }'
)


def test_a_flagged_proposal_shows_the_warning_sentence():
    out = _run(
        f"""
newArticle(); deliver("c1", NOTE, ok({{ flags: [{FLAG_ROW}] }})); _renderTurnUserNotes();
const el = lines()[0];
out.flag = q(el, "cloud-chat-note-flag");
out.all = el.textContent;
press(el, "Edit");
out.editingFlag = q(el, "cloud-chat-note-flag");
"""
    )
    assert out["flag"] == FLAG_SENTENCE
    assert out["editingFlag"] == FLAG_SENTENCE
    assert FLAG_EXCERPT not in out["all"]


def test_empty_or_missing_flags_show_no_warning_and_do_not_throw():
    out = _run(
        """
newArticle();
deliver("c1", NOTE, ok({ flags: [] }));
deliver("c2", NOTE, ok({ id: "n2" }));
deliver("c3", NOTE, ok({ id: "n3", flags: "directive" }));
_renderTurnUserNotes();
out.n = lines().length;
out.flags = lines().map((el) => q(el, "cloud-chat-note-flag"));
"""
    )
    assert out["n"] == 3
    assert out["flags"] == [None, None, None]


def test_a_reloaded_row_with_flags_shows_the_warning():
    out = _run(
        _reload_scenario(
            f"""
respond = () => rowsOf([{{ id: "n1", status: "pending", content: "x", flags: [{FLAG_ROW}] }}]);
reload(tailBubble(), [part("n1")]);
await flush();
const el = lines()[0];
out.state = el.dataset.state;
out.flag = q(el, "cloud-chat-note-flag");
out.all = el.textContent;
"""
        )
    )
    assert out["state"] == "proposal"
    assert out["flag"] == FLAG_SENTENCE
    assert FLAG_EXCERPT not in out["all"]


def test_a_remembered_note_with_flags_shows_the_short_sentence():
    out = _run(
        f"""
newArticle(); deliver("c1", NOTE, ok({{ status: "active", flags: [{FLAG_ROW}] }})); _renderTurnUserNotes();
const el = lines()[0];
out.state = el.dataset.state;
out.flag = q(el, "cloud-chat-note-flag");
out.all = el.textContent;
"""
    )
    assert out["state"] == "remembered"
    assert out["flag"] == FLAG_SHORT
    assert FLAG_EXCERPT not in out["all"]


def test_an_edited_save_takes_flags_from_the_response():
    out = _run(
        f"""
newArticle(); deliver("c1", NOTE, ok({{ flags: [{FLAG_ROW}] }})); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Edit");
el.querySelector(".cloud-chat-note-input").value = "New text";
respond = () => ({{ status: "active", flags: [] }});
press(el, "Save"); await flush();
press(el, "Undo"); await flush();
out.flag = q(el, "cloud-chat-note-flag");
out.state = el.dataset.state;
"""
    )
    assert out["state"] == "proposal"
    assert out["flag"] is None


CONTACT_SENTENCE = "This note contains an email address or phone number. Check it before saving."
CONTACT_ROW = '{ kind: "contact_details", reason: "email", excerpt: "", line: 0 }'


def test_a_note_with_contact_details_says_so_and_not_that_it_is_an_instruction():
    out = _run(
        f"""
newArticle(); deliver("c1", NOTE, ok({{ flags: [{CONTACT_ROW}] }})); _renderTurnUserNotes();
out.flags = [...lines()[0].querySelectorAll(".cloud-chat-note-flag")].map((p) => p.textContent);
"""
    )
    assert out["flags"] == [CONTACT_SENTENCE]


def test_a_note_with_both_kinds_of_flag_shows_both_sentences():
    out = _run(
        f"""
newArticle(); deliver("c1", NOTE, ok({{ flags: [{CONTACT_ROW}, {FLAG_ROW}] }})); _renderTurnUserNotes();
out.flags = [...lines()[0].querySelectorAll(".cloud-chat-note-flag")].map((p) => p.textContent);
"""
    )
    assert out["flags"] == [FLAG_SENTENCE, CONTACT_SENTENCE]


CONTACT_SHORT = "This note contains an email address or phone number."


def test_an_edit_that_adds_contact_details_is_flagged_on_the_saved_line_beside_undo():
    out = _run(
        f"""
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Edit");
el.querySelector(".cloud-chat-note-input").value = "Use concise answers and email jane@example.com";
respond = (path, init = {{}}) => (init.method === "PATCH" ? {{ status: "active", flags: [{CONTACT_ROW}] }} : null);
press(el, "Save"); await flush();
out.state = el.dataset.state;
out.flags = [...el.querySelectorAll(".cloud-chat-note-flag")].map((p) => p.textContent);
out.undo = snap(el).buttons.includes("Undo");
"""
    )
    assert out["state"] == "saved"
    assert out["flags"] == [CONTACT_SHORT]
    assert out["undo"] is True


def test_a_saved_note_without_flags_shows_no_warning():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Save"); await flush();
out.state = el.dataset.state;
out.flags = el.querySelectorAll(".cloud-chat-note-flag").length;
"""
    )
    assert out["state"] == "saved"
    assert out["flags"] == 0


def test_a_line_that_may_suggest_offers_both_choices_with_the_models_scope_first():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok({ scope: "organization", can_suggest: true })); _renderTurnUserNotes();
out.line = snap(lines()[0]);
"""
    )
    assert out["line"]["heading"] == "Remember for everyone"
    assert out["line"]["primary"] == ["Suggest for everyone"]
    assert out["line"]["secondary"] == ["Save for me", "Edit", "Dismiss"]


def test_a_personal_line_that_may_suggest_preselects_save_for_me():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok({ scope: "personal", can_suggest: true })); _renderTurnUserNotes();
out.line = snap(lines()[0]);
"""
    )
    assert out["line"]["heading"] == "Remember for next time"
    assert out["line"]["primary"] == ["Save for me"]
    assert out["line"]["secondary"] == ["Suggest for everyone", "Edit", "Dismiss"]


def test_without_suggest_the_line_is_unchanged():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok({ scope: "organization" })); _renderTurnUserNotes();
out.line = snap(lines()[0]);
"""
    )
    assert out["line"]["heading"] == "Remember for next time"
    assert out["line"]["buttons"] == ["Save", "Edit", "Dismiss"]


def test_suggest_for_everyone_patches_suggest_and_collapses():
    out = _run(
        """
respond = () => ({ status: "suggested" });
newArticle(); deliver("c1", NOTE, ok({ scope: "organization", can_suggest: true })); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Suggest for everyone"); await flush();
out.line = snap(el);
out.calls = calls;
"""
    )
    assert [(c["method"], c["body"]) for c in out["calls"]] == [("PATCH", {"action": "suggest"})]
    assert out["line"]["state"] == "suggested"
    assert out["line"]["collapsed"] is True
    assert out["line"]["outcome"] == "Suggested for everyone. A reviewer decides whether everyone gets it."
    assert out["line"]["buttons"] == [] and out["line"]["links"] == []


def test_an_edited_suggestion_sends_the_new_text():
    out = _run(
        """
respond = () => ({ status: "suggested" });
newArticle(); deliver("c1", NOTE, ok({ can_suggest: true })); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Edit"); await flush();
out.editing = snap(el);
el.querySelector(".cloud-chat-note-input").value = "Our fiscal year starts on 1 July.";
press(el, "Suggest for everyone"); await flush();
out.line = snap(el);
out.calls = calls;
"""
    )
    assert out["editing"]["buttons"] == ["Save for me", "Suggest for everyone", "Cancel"]
    assert out["calls"][0]["body"] == {"action": "suggest", "content": "Our fiscal year starts on 1 July."}
    assert out["line"]["state"] == "suggested"


def test_save_for_me_still_approves():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok({ scope: "organization", can_suggest: true })); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Save for me"); await flush();
out.line = snap(el);
out.calls = calls;
""".replace("newArticle();", 'respond = () => ({ status: "active" }); newArticle();', 1)
    )
    assert [(c["method"], c["body"]) for c in out["calls"]] == [("PATCH", {"action": "approve"})]
    assert out["line"]["state"] == "saved"


def test_a_replacing_note_never_offers_suggest():
    out = _run(
        """
newArticle(); deliver("c1", NOTE, ok({ replaces: "m0", can_suggest: true })); _renderTurnUserNotes();
out.line = snap(lines()[0]);
"""
    )
    assert out["line"]["buttons"] == ["Replace", "Edit", "Dismiss"]


def test_a_failed_suggest_stays_put_and_says_so():
    out = _run(
        """
respond = () => { throw fail(500); };
newArticle(); deliver("c1", NOTE, ok({ can_suggest: true })); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Suggest for everyone"); await flush();
out.line = snap(el);
"""
    )
    assert out["line"]["state"] == "proposal"
    assert out["line"]["error"] == "Couldn't suggest this note. Try again."


def test_a_reloaded_suggested_note_reads_suggested():
    out = _run(
        _reload_scenario(
            """
respond = () => rowsOf([{ id: "n1", status: "suggested", content: "Our fiscal year starts in July." }]);
reload(tailBubble(), [part("n1", {}, { can_suggest: true })]);
await flush();
out.line = snap(lines()[0]);
"""
        )
    )
    assert out["line"]["state"] == "suggested"
    assert out["line"]["outcome"] == "Suggested for everyone. A reviewer decides whether everyone gets it."


def test_an_observed_note_never_offers_suggest():
    out = _run(
        """
newArticle();
deliver("c1", { content: "Works in EMEA", origin: "observed", reason: "Mentioned it twice" }, ok({ scope: "organization", can_suggest: true }));
_renderTurnUserNotes();
out.line = snap(lines()[0]);
"""
    )
    assert "Suggest for everyone" not in out["line"]["buttons"]
    assert out["line"]["buttons"] == ["Save", "Edit", "Dismiss"]


@pytest.mark.parametrize("status", [400, 501])
def test_a_suggest_refused_as_unavailable_says_so(status):
    out = _run(
        f"""
respond = () => {{ throw fail({status}); }};
newArticle(); deliver("c1", NOTE, ok({{ can_suggest: true }})); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Suggest for everyone"); await flush();
out.line = snap(el);
"""
    )
    assert out["line"]["state"] == "proposal"
    assert out["line"]["error"] == "Suggesting for everyone isn't available here."


def test_a_save_refused_with_501_keeps_the_save_message():
    out = _run(
        """
respond = () => { throw fail(501); };
newArticle(); deliver("c1", NOTE, ok()); _renderTurnUserNotes();
const el = lines()[0];
press(el, "Save"); await flush();
out.line = snap(el);
"""
    )
    assert out["line"]["error"] == "Couldn't save this note. Try again."
