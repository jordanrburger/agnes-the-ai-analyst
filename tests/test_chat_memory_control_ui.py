from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _function(js: str, signature: str) -> str:
    start = js.index(signature)
    return js[start : js.index("\n}\n", start) + 3]


def _block() -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index("const _userMemoryOn =")
    end = js.index("\n}\n", js.index("function _adoptSessionMemoryChoice")) + 3
    return js[start:end]


def _new_chat() -> str:
    return _function(CHAT_JS.read_text(encoding="utf-8"), "async function newChat(")


PRELUDE = r"""
class El {
  constructor(id) {
    this.id = id; this.hidden = true; this.className = ""; this.listeners = {};
    this.attrs = {}; this._text = ""; this.title = "";
    const self = this;
    this.classList = {
      contains: (n) => self.className.split(/\s+/).includes(n),
      toggle(n, force) {
        const t = self.className.split(/\s+/).filter(Boolean).filter((x) => x !== n);
        if (force) t.push(n);
        self.className = t.join(" ");
      },
    };
  }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  click() { (this.listeners.click || []).forEach((fn) => fn({})); }
}
const els = {};
for (const id of ["chat-memory-toggle", "chat-memory-chip", "chat-memory-hint", "chat-thread-memory"]) els[id] = new El(id);
els["chat-memory-toggle"].setAttribute("aria-label", "Chat without memory");
const $ = (id) => els[id] || null;
const document = { body: { dataset: { userMemory: "__FLAG__", userMemoryNotes: "3" } }, getElementById: $ };
let _userNoteCount = 3;
let _sessionHasTurns = false;
let currentChatId = null;
let _sessionsCache = [];
let _pendingAgentId = null;
let _pendingAgentPicked = false;
let _agentsCache = [{ id: "d", slug: "agnes", is_default: true }, { id: "r", slug: "revenue", is_default: false }];
const state = () => ({
  toggle: !els["chat-memory-toggle"].hidden,
  pressed: els["chat-memory-toggle"].getAttribute("aria-pressed"),
  off: els["chat-memory-toggle"].classList.contains("is-off"),
  label: els["chat-memory-toggle"].getAttribute("aria-label"),
  title: els["chat-memory-toggle"].title,
  chip: !els["chat-memory-chip"].hidden,
  hint: els["chat-memory-hint"].hidden ? null : els["chat-memory-hint"].textContent,
  header: !els["chat-thread-memory"].hidden,
});
const out = {};
"""

NEW_CHAT_SHIMS = r"""
let apiBodies = [];
let forcedReply;
let apiImpl = null;
const api = (path, init) => {
  if (apiImpl) return apiImpl(path, init);
  apiBodies.push(JSON.parse(init.body));
  const reply = forcedReply === undefined ? JSON.parse(init.body).memory_off === true : forcedReply;
  return Promise.resolve({ id: "s1", surface: "web", agent_id: null, memory_off: reply });
};
const _flushUserNoteDismissals = () => {};
const _releaseEmptyCurrentSession = async () => {};
const _chipsThatFollowANewChat = () => [];
const _followersStillUploaded = async (ids) => ids;
const setThreadTitle = () => {};
const _journeyTag = () => {};
const opened = [];
const openSession = (id) => { opened.push(id); };
let _openGeneration = 0;
const _agentsLoaded = Promise.resolve();
const _agentById = () => null;
const showCapabilities = () => {};
const _journeyEndAfterPaint = () => {};
const loadSidebar = async () => {};
"""

HEADER_FLAG = "__FLAG__"


def _run(scenario: str, *, flag: str = "1", extra: str = "") -> dict:
    script = (
        PRELUDE.replace(HEADER_FLAG, flag)
        + NEW_CHAT_SHIMS
        + extra
        + _block()
        + "\n"
        + _new_chat()
        + "\n(async () => {\n"
        + scenario
        + "\nconsole.log(JSON.stringify(out));\n})();"
    )
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_feature_off_hides_everything():
    out = _run(
        """
_sessionHasTurns = true; currentChatId = "s1"; _sessionsCache = [{ id: "s1", memory_off: true, agent_is_default: true }];
_syncMemoryControl();
out.started = state();
_sessionHasTurns = false; currentChatId = null; _sessionsCache = [];
_syncMemoryControl();
out.empty = state();
""",
        flag="0",
    )
    hidden = {"toggle": False, "chip": False, "hint": None, "header": False}
    for key in ("started", "empty"):
        assert {k: out[key][k] for k in hidden} == hidden


def test_new_empty_conversation_offers_the_toggle_and_counts_notes():
    out = _run(
        """
_syncMemoryControl();
out.three = state();
_userNoteCount = 1; _syncMemoryControl();
out.one = state();
_userNoteCount = 0; _syncMemoryControl();
out.zero = state();
"""
    )
    assert out["three"]["toggle"] is True
    assert out["three"]["pressed"] == "false"
    assert out["three"]["off"] is False
    assert out["three"]["chip"] is False
    assert out["three"]["label"] == "Chat without memory"
    assert out["three"]["title"] == "Start this chat without memory"
    assert out["three"]["hint"] == "Using your 3 saved notes."
    assert out["one"]["hint"] == "Using your 1 saved note."
    assert out["zero"]["hint"] is None
    assert out["zero"]["toggle"] is True


def test_click_turns_memory_off_and_back():
    out = _run(
        """
_syncMemoryControl();
els["chat-memory-toggle"].click();
out.pressed = state();
els["chat-memory-toggle"].click();
out.back = state();
"""
    )
    assert out["pressed"]["pressed"] == "true"
    assert out["pressed"]["off"] is True
    assert out["pressed"]["chip"] is True
    assert out["pressed"]["label"] == "Chat without memory"
    assert out["pressed"]["title"] == "This chat won't use memory — click to use it"
    assert out["pressed"]["hint"] == "This chat won't use your saved notes or suggest new ones."
    assert out["back"]["pressed"] == "false"
    assert out["back"]["chip"] is False
    assert out["back"]["hint"] == "Using your 3 saved notes."


def test_a_non_default_agent_hides_the_control():
    out = _run(
        """
_pendingAgentId = "agent-x"; _pendingAgentPicked = true;
_syncMemoryControl();
out.picked = state();
_pendingAgentId = null; _pendingAgentPicked = false;
currentChatId = "s1"; _sessionsCache = [{ id: "s1", agent_is_default: false }];
_syncMemoryControl();
out.bound = state();
_sessionsCache = [{ id: "s1", agent_is_default: true, subject: { kind: "artifact" } }];
_syncMemoryControl();
out.subject = state();
_sessionsCache = [{ id: "s1", agent_is_default: true, artifact_chat: { id: "a" } }];
_syncMemoryControl();
out.artifact = state();
_sessionsCache = [{ id: "s1", agent_is_default: true }];
_syncMemoryControl();
out.plain = state();
"""
    )
    for key in ("picked", "bound", "subject", "artifact"):
        assert out[key]["toggle"] is False
        assert out[key]["chip"] is False
        assert out[key]["hint"] is None
    assert out["plain"]["toggle"] is True


def test_started_conversation_shows_the_header_label_only_when_memory_was_off():
    out = _run(
        """
currentChatId = "s1"; _sessionHasTurns = true;
_sessionsCache = [{ id: "s1", agent_is_default: true, memory_off: true }];
_syncMemoryControl();
out.off = state();
_sessionsCache = [{ id: "s1", agent_is_default: true, memory_off: false }];
_syncMemoryControl();
out.on = state();
_sessionHasTurns = false;
_sessionsCache = [{ id: "s1", agent_is_default: true, memory_off: true }];
_syncMemoryControl();
out.empty = state();
"""
    )
    assert out["off"]["header"] is True
    assert out["off"]["toggle"] is False
    assert out["off"]["chip"] is False
    assert out["off"]["hint"] is None
    assert out["on"]["header"] is False
    assert out["empty"]["header"] is False


def test_new_chat_body_carries_memory_off_only_for_a_plain_default_chat():
    out = _run(
        """
_pendingMemoryOff = true;
await newChat();
out.plain = apiBodies.pop();
await newChat("some-agent");
out.agent = apiBodies.pop();
await newChat(null, "artifact-1");
out.artifact = apiBodies.pop();
_pendingMemoryOff = false;
await newChat();
out.unpressed = apiBodies.pop();
out.cached = _sessionsCache[0].memory_off;
await (async () => { _pendingMemoryOff = true; await newChat(); })();
out.cachedOff = _sessionsCache[0].memory_off;
"""
    )
    assert out["plain"]["memory_off"] is True
    assert "memory_off" not in out["agent"]
    assert "memory_off" not in out["artifact"]
    assert "memory_off" not in out["unpressed"]
    assert out["cached"] is False
    assert out["cachedOff"] is True


def test_new_chat_body_omits_memory_off_when_the_feature_is_off():
    out = _run(
        """
_pendingMemoryOff = true;
await newChat();
out.body = apiBodies.pop();
""",
        flag="0",
    )
    assert "memory_off" not in out["body"]


def test_a_differing_memory_choice_replaces_the_empty_session():
    out = _run(
        """
const row = (memory_off) => ({ id: "s1", agent_is_default: true, memory_off });
_pendingMemoryOff = true;
out.differs = _memoryOffDiffers(row(false));
out.equal = _memoryOffDiffers(row(true));
_pendingMemoryOff = false;
out.restored = _memoryOffDiffers(row(true));
out.missing = _memoryOffDiffers(row(undefined));
out.noRow = _memoryOffDiffers(null);
_sessionsCache = [{ id: "s1", agent_is_default: false, memory_off: false }];
out.otherAgent = _memoryOffDiffers(_sessionsCache[0]);
_sessionsCache = [{ id: "s1", agent_is_default: true, memory_off: false }];
_sessionHasTurns = true;
out.started = _memoryOffDiffers(_sessionsCache[0]);
""",
    )
    assert out["differs"] is True
    assert out["equal"] is False
    assert out["restored"] is True
    assert out["missing"] is False
    assert out["noRow"] is False
    assert out["otherAgent"] is False
    assert out["started"] is False


def test_a_differing_memory_choice_is_ignored_when_the_feature_is_off():
    out = _run(
        """
_pendingMemoryOff = true;
out.differs = _memoryOffDiffers({ id: "s1", agent_is_default: true, memory_off: false });
""",
        flag="0",
    )
    assert out["differs"] is False


def test_the_flag_is_consumed_by_the_new_chat_that_reads_it():
    out = _run(
        """
_pendingMemoryOff = true;
await newChat();
out.body = apiBodies.pop();
out.flag = _pendingMemoryOff;
"""
    )
    assert out["body"]["memory_off"] is True
    assert out["flag"] is False


def test_a_started_conversation_clears_the_flag_and_shows_the_header_label():
    out = _run(
        """
_pendingMemoryOff = true;
await newChat();
currentChatId = "s1";
_adoptSessionMemoryChoice();
out.adopted = state();
_settleMemoryChoice();
_sessionHasTurns = true;
_syncMemoryControl();
out.started = state();
out.flag = _pendingMemoryOff;
_sessionHasTurns = false;
_syncMemoryControl();
out.fresh = state();
"""
    )
    assert out["adopted"]["pressed"] == "true"
    assert out["flag"] is False
    assert out["started"]["header"] is True
    assert out["started"]["toggle"] is False
    assert out["fresh"]["pressed"] == "false"


def test_settling_keeps_the_flag_when_the_empty_session_must_be_swapped():
    out = _run(
        """
currentChatId = "s1"; _sessionsCache = [{ id: "s1", agent_is_default: true, memory_off: false }];
_pendingMemoryOff = true;
_settleMemoryChoice();
out.kept = _pendingMemoryOff;
_sessionsCache = [{ id: "s1", agent_is_default: true, memory_off: true }];
_settleMemoryChoice();
out.cleared = _pendingMemoryOff;
"""
    )
    assert out["kept"] is True
    assert out["cleared"] is False


def test_the_gesture_and_the_start_clear_the_flag_before_creating():
    js = CHAT_JS.read_text(encoding="utf-8")
    gesture = _function(js, "async function startNewChatFromGesture(")
    assert gesture.index("_pendingMemoryOff = false;") < gesture.index("await newChat(")
    started = _function(js, "function _markConversationStarted(")
    assert started.index("_settleMemoryChoice();") < started.index("_sessionHasTurns = true;")


def test_the_flag_follows_an_explicitly_picked_default_agent():
    out = _run(
        """
_pendingMemoryOff = true;
out.default = _memoryOffForNewChat("agnes", null);
out.other = _memoryOffForNewChat("revenue", null);
out.unknown = _memoryOffForNewChat("ghost", null);
out.none = _memoryOffForNewChat(undefined, null);
out.artifact = _memoryOffForNewChat(null, "a1");
await newChat("agnes");
out.body = apiBodies.pop();
"""
    )
    assert out["default"] is True
    assert out["other"] is False
    assert out["unknown"] is False
    assert out["none"] is True
    assert out["artifact"] is False
    assert out["body"]["memory_off"] is True


def test_plainness_follows_a_pending_pick():
    out = _run(
        """
currentChatId = "s1"; _sessionsCache = [{ id: "s1", agent_is_default: false }];
_pendingAgentPicked = true; _pendingAgentId = null;
_syncMemoryControl();
out.defaultPicked = state();
_sessionsCache = [{ id: "s1", agent_is_default: true }];
_pendingAgentId = "r";
_syncMemoryControl();
out.otherPicked = state();
_pendingAgentPicked = false; _pendingAgentId = null;
_syncMemoryControl();
out.noPick = state();
"""
    )
    assert out["defaultPicked"]["toggle"] is True
    assert out["otherPicked"]["toggle"] is False
    assert out["noPick"]["toggle"] is True


def test_adoption_happens_once_per_opened_session():
    out = _run(
        """
currentChatId = "A"; _sessionsCache = [{ id: "A", agent_is_default: true, memory_off: false }, { id: "B", agent_is_default: true, memory_off: true }];
_adoptSessionMemoryChoice();
els["chat-memory-toggle"].click();
_adoptSessionMemoryChoice();
out.sameSession = state();
currentChatId = "B";
_adoptSessionMemoryChoice();
out.otherSession = state();
"""
    )
    assert out["sameSession"]["pressed"] == "true"
    assert out["otherSession"]["pressed"] == "true"
    assert out["otherSession"]["chip"] is True


def test_a_backend_that_ignores_the_flag_is_told_truthfully():
    out = _run(
        """
forcedReply = false;
_pendingMemoryOff = true;
await newChat();
out.row = _sessionsCache[0].memory_off;
currentChatId = "s1";
_adoptSessionMemoryChoice();
out.empty = state();
_sessionHasTurns = true;
_syncMemoryControl();
out.started = state();
"""
    )
    assert out["row"] is False
    assert out["empty"]["pressed"] == "false"
    assert out["empty"]["chip"] is False
    assert out["started"]["header"] is False


def test_the_hint_is_written_only_when_its_text_changes():
    out = _run(
        """
let writes = 0;
let held = "";
Object.defineProperty(els["chat-memory-hint"], "textContent", {
  get: () => held,
  set: (v) => { writes++; held = String(v); },
});
_syncMemoryControl(); _syncMemoryControl(); _syncMemoryControl();
out.writes = writes;
els["chat-memory-toggle"].click();
out.afterClick = writes;
"""
    )
    assert out["writes"] == 1
    assert out["afterClick"] == 2


def test_a_failed_create_keeps_the_without_memory_choice():
    out = _run(
        """
apiImpl = () => Promise.reject(new Error("429"));
_pendingMemoryOff = true;
let failed = false;
try { await newChat(); } catch (err) { failed = true; }
out.failed = failed;
out.flag = _pendingMemoryOff;
apiImpl = null;
await newChat();
out.retry = apiBodies.pop();
out.after = _pendingMemoryOff;
"""
    )
    assert out["failed"] is True
    assert out["flag"] is True
    assert out["retry"]["memory_off"] is True
    assert out["after"] is False


def test_the_cache_row_of_a_new_chat_knows_the_agent_is_the_default_one():
    out = _run(
        """
await newChat();
out.none = _sessionsCache[0].agent_is_default;
_syncMemoryControl();
currentChatId = "s1";
_sessionsCache[0].id = "s1";
_syncMemoryControl();
out.control = state();
await newChat("agnes");
out.defaultSlug = _sessionsCache[0].agent_is_default;
await newChat("revenue");
out.other = _sessionsCache[0].agent_is_default;
"""
    )
    assert out["none"] is True
    assert out["control"]["toggle"] is True
    assert out["defaultSlug"] is True
    assert out["other"] is False


CARRY_SCENARIO = """
const calls = [];
let rejectU2 = REJECT;
const listing = [
  { id: "u1", filename: "a.csv", visible_chat_ids: ["A"] },
  { id: "u2", filename: "b.png", visible_chat_ids: ["A"] },
  { id: "u9", filename: "a.csv", visible_chat_ids: ["other"] },
];
apiImpl = (path, init) => {
  calls.push({ path, init: init || null });
  if (path === "/api/chat/uploads") return Promise.resolve(listing);
  if (rejectU2 && path.includes("/u2/")) return Promise.reject(Object.assign(new Error("409"), { status: 409 }));
  return Promise.resolve({});
};
const item = (name, chat, over = {}) => ({ uploadName: name, uploadChatId: chat, status: "ready", promise: null, ...over });
"""


def _carry(setup: str, *, reject: bool = False) -> dict:
    return _run(CARRY_SCENARIO.replace("REJECT", "true" if reject else "false") + setup + "\nout.calls = calls;\n")


def _paths(calls):
    return [c["path"] for c in calls]


def test_an_upload_from_another_chat_is_attached_once_and_then_belongs_to_the_target():
    out = _carry(
        """
const items = [item("a.csv", "A", { promise: Promise.resolve() }), item("b.png", "A")];
out.first = await _carryUploadsToChat(items, "B");
const firstCalls = calls.length;
out.again = await _carryUploadsToChat(items, "B");
out.extra = calls.length - firstCalls;
out.owners = items.map((i) => i.uploadChatId);
"""
    )
    assert out["first"] is True
    assert _paths(out["calls"]) == [
        "/api/chat/uploads",
        "/api/chat/uploads/u1/attach",
        "/api/chat/uploads/u2/attach",
    ]
    for call in out["calls"][1:]:
        assert call["init"]["method"] == "POST"
        assert json.loads(call["init"]["body"]) == {"chat_id": "B"}
    assert out["again"] is True
    assert out["extra"] == 0
    assert out["owners"] == ["B", "B"]


def test_an_upload_already_in_the_target_chat_makes_no_request():
    out = _carry('out.result = await _carryUploadsToChat([item("a.csv", "B")], "B");')
    assert out["result"] is True
    assert out["calls"] == []


def test_a_failed_attach_fails_the_carry_and_the_retry_tries_again():
    out = _carry(
        """
const items = [item("a.csv", "A"), item("b.png", "A")];
try { await _carryUploadsToChat(items, "B"); out.result = "returned"; } catch (err) { out.result = err.status; }
out.owners = items.map((i) => i.uploadChatId);
const before = calls.length;
rejectU2 = false;
out.retry = await _carryUploadsToChat(items, "B");
out.retried = calls.slice(before).map((c) => c.path);
out.after = items.map((i) => i.uploadChatId);
""",
        reject=True,
    )
    assert out["result"] == 409
    assert out["owners"] == ["B", "A"]
    assert out["retry"] is True
    assert out["retried"] == ["/api/chat/uploads", "/api/chat/uploads/u2/attach"]
    assert out["after"] == ["B", "B"]


def test_only_the_items_that_differ_are_attached():
    out = _carry(
        """
out.result = await _carryUploadsToChat(
  [item("a.csv", "A"), item("c.txt", "B"), item("d.txt", undefined), item("e.txt", "A", { status: "error" })],
  "B",
);
"""
    )
    assert out["result"] is True
    assert _paths(out["calls"]) == ["/api/chat/uploads", "/api/chat/uploads/u1/attach"]


def test_nothing_to_carry_makes_no_request():
    out = _carry("out.result = await _carryUploadsToChat([], 'B');")
    assert out["result"] is True
    assert out["calls"] == []


def test_an_upload_the_server_does_not_list_fails_the_carry():
    out = _carry(
        """
try { await _carryUploadsToChat([item("missing.csv", "A")], "B"); out.result = "returned"; }
catch (err) { out.result = err.message; }
"""
    )
    assert "not found" in out["result"]


def test_a_refused_attach_reaches_the_caller_with_its_status_and_leaves_the_item():
    out = _carry(
        """
for (const status of [401, 409]) {
  apiImpl = (path) => path === "/api/chat/uploads"
    ? Promise.resolve(listing)
    : Promise.reject(Object.assign(new Error("x"), { status, code: "c" + status }));
  const items = [item("a.csv", "A")];
  try { await _carryUploadsToChat(items, "B"); out["r" + status] = "returned"; }
  catch (err) { out["r" + status] = { status: err.status, code: err.code, owner: items[0].uploadChatId }; }
}
"""
    )
    assert out["r401"] == {"status": 401, "code": "c401", "owner": "A"}
    assert out["r409"] == {"status": 409, "code": "c409", "owner": "A"}


def _add_uploaded_source() -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index("  function addUploaded(")
    return js[start : js.index("\n  }\n", start) + 5]


def test_an_item_added_through_add_uploaded_knows_its_chat_and_is_carried():
    script = (
        "const MAX_ITEMS = 8; let _items = []; let _seq = 0; const _render = () => {};"
        " const showToast = () => {}; const _announceUpload = () => {};\n"
        + _add_uploaded_source()
        + """
addUploaded({ uploadName: "a.csv", path: "uploads/a.csv", kind: "data", uploadChatId: "A" });
console.log(JSON.stringify(_items[0]));
"""
    )
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["uploadChatId"] == "A"
    out = _carry(
        """
const made = { uploadName: "a.csv", uploadChatId: "A", status: "ready", promise: null };
out.result = await _carryUploadsToChat([made], "B");
out.owner = made.uploadChatId;
"""
    )
    assert out["result"] is True
    assert out["owner"] == "B"
    assert _paths(out["calls"]) == ["/api/chat/uploads", "/api/chat/uploads/u1/attach"]


def test_every_upload_dialog_hands_its_chat_to_add_uploaded():
    js = CHAT_JS.read_text(encoding="utf-8")
    calls = [m.start() for m in re.finditer(r"ChatAttachments\.addUploaded\(\{", js)]
    assert len(calls) == 3
    for start in calls:
        assert "uploadChatId" in js[start : js.index("});", start)]


def test_the_carry_sits_after_the_held_composer_return_and_before_the_send():
    js = CHAT_JS.read_text(encoding="utf-8")
    submit = _function(js, "async function submitUserMessage(")
    swap = submit.index("await ensureWsReady(swapAgent, releaseLeaving, pendingAttachments);")
    held = submit.index("if (holdComposer && submitChatId !== heldChatId)")
    early_return = submit.index("return;", held)
    carry = submit.index("await _carryUploadsToChat(pendingAttachments, submitChatId)")
    send = submit.index("ws.send(", swap)
    assert swap < held < early_return < carry < send
    assert "swapAgent" not in submit[submit.rindex("\n", 0, carry) : carry]


def test_new_chat_sends_the_uploads_to_attach_only_when_there_are_some():
    out = _run(
        """
await newChat(undefined, undefined, { attachUploadIds: ["u1", "u2"] });
out.withIds = apiBodies.pop();
await newChat();
out.plain = apiBodies.pop();
await newChat(undefined, undefined, { attachUploadIds: [] });
out.empty = apiBodies.pop();
"""
    )
    assert out["withIds"]["attach_upload_ids"] == ["u1", "u2"]
    assert "attach_upload_ids" not in out["plain"]
    assert "attach_upload_ids" not in out["empty"]


def _swap_script(newchat_body: str, items_js: str) -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    return (
        r"""
let ws = { readyState: 3, close() {} };
let currentChatId = "old";
let _pendingAgentSlug = "agnes";
let _pendingUploadChatId = null;
const events = [];
"""
        + items_js
        + r"""
const _releaseSwappedEmptySession = async () => { events.push("release"); };
const newChat = async (slug, artifactId, opts = {}) => {
"""
        + newchat_body
        + r"""
  ws = { readyState: 1, close() {} };
  return "new";
};
const openSession = async () => {};
"""
        + _function(js, "function _readyUploadIds(")
        + _function(js, "async function ensureWsReady(")
        + """
(async () => {
  await ensureWsReady(true, false, items);
  console.log(JSON.stringify({ events, chats: items.map((i) => i.uploadChatId) }));
})();"""
    )


def _run_swap(newchat_body: str, items_js: str) -> dict:
    proc = subprocess.run(["node", "-e", _swap_script(newchat_body, items_js)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


SWAP_ITEMS = r"""
const items = [
  { uploadName: "big.csv", uploadId: "u9", uploadChatId: "old", status: "ready" },
  { uploadName: "busy.csv", uploadId: null, uploadChatId: null, status: "uploading" },
  { uploadName: "old.csv", uploadId: null, uploadChatId: "old", status: "ready" },
];
"""


def test_a_swap_creates_the_session_with_its_ready_uploads_and_waits_for_nothing_first():
    out = _run_swap(
        """
  events.push(["create", opts.attachUploadIds]);
  opts.onAttached("new", ["u9"]);
""",
        SWAP_ITEMS,
    )
    assert out["events"] == ["release", ["create", ["u9"]]]
    assert out["chats"] == ["new", None, "old"]


def test_an_upload_the_server_did_not_attach_is_left_for_the_later_carry():
    out = _run_swap(
        """
  events.push(["create", opts.attachUploadIds]);
  opts.onAttached("new", []);
""",
        SWAP_ITEMS,
    )
    assert out["chats"] == ["old", None, "old"]


def test_ensure_ws_ready_awaits_nothing_before_it_releases_the_session_it_swaps():
    body = _function(CHAT_JS.read_text(encoding="utf-8"), "async function ensureWsReady(")
    swap = body.index("if (swapAgent) {")
    release = body.index("await _releaseSwappedEmptySession(releaseLeaving);", swap)
    assert "await" not in body[swap:release]


def test_new_chat_reports_what_the_server_attached_before_the_session_opens():
    out = _run(
        """
apiImpl = (path, init) => { apiBodies.push(JSON.parse(init.body)); return Promise.resolve({ id: "s1", surface: "web", agent_id: null, attached_upload_ids: ["u1"] }); };
const seen = [];
await newChat(undefined, undefined, { attachUploadIds: ["u1", "u2"], onAttached: (id, ids) => seen.push([id, ids, opened.length]) });
out.seen = seen;
"""
    )
    assert out["seen"] == [["s1", ["u1"], 0]]


def test_a_finished_upload_keeps_the_id_the_server_recorded_it_under():
    js = CHAT_JS.read_text(encoding="utf-8")
    ok = js.index("        item.uploadChatId = chatId;\n        item.path = data.workspace_path")
    assert js.index("item.uploadId = data.upload_id || null;", ok) - ok < 200


def test_add_uploaded_keeps_the_upload_id_it_is_given():
    script = (
        "const MAX_ITEMS = 8; let _items = []; let _seq = 0; const _render = () => {};"
        " const showToast = () => {}; const _announceUpload = () => {};\n"
        + _add_uploaded_source()
        + """
addUploaded({ uploadName: "a.csv", path: "uploads/a.csv", kind: "data", uploadChatId: "A", uploadId: "cup_1" });
addUploaded({ uploadName: "b.csv", path: "uploads/b.csv", kind: "data", uploadChatId: "A" });
console.log(JSON.stringify(_items.map((i) => i.uploadId)));
"""
    )
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout.strip().splitlines()[-1]) == ["cup_1", None]


def test_every_ready_chip_the_composer_gets_carries_its_upload_id():
    js = CHAT_JS.read_text(encoding="utf-8")
    calls = [m.start() for m in re.finditer(r"ChatAttachments\.addUploaded\(", js)]
    assert calls
    for start in calls:
        call = js[start : js.index(")", js.index("}", start)) + 1]
        assert "uploadId" in call, call
    picker = js.index("id: `att-existing-${data.id}`,")
    assert "uploadId: data.id," in js[picker : picker + 200]
    for snapshot in re.finditer(r"\.map\(\(a\) => \(\{ uploadName: a\.uploadName, path: a\.path, kind: a\.kind[^}]*\}\)\)", js):
        assert "uploadId: a.uploadId" in snapshot.group(0), snapshot.group(0)


def test_a_draft_stashed_on_sign_out_keeps_where_its_files_live():
    js = CHAT_JS.read_text(encoding="utf-8")
    stash = js[js.index("// Gap C (TEAG-126)") :]
    rebuild = stash[: stash.index("_recoveredDraftAttachments = [];")]
    assert "uploadId: a.uploadId || null," in rebuild
    assert "uploadChatId: a.uploadChatId || null," in rebuild
    snapshots = re.findall(r"\.map\(\(a\) => \(\{ uploadName: a\.uploadName, path: a\.path, kind: a\.kind[^}]*\}\)\)", js)
    assert snapshots and all("uploadChatId: a.uploadChatId" in s for s in snapshots), snapshots
