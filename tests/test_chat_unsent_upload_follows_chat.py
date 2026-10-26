from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _function(js: str, signature: str) -> str:
    start = js.index(signature)
    return js[start : js.index("\n}\n", start) + 3]


def _module_function(js: str, signature: str) -> str:
    start = js.index(signature)
    return js[start : js.index("\n  }\n", start) + 5]


SERVER = r"""
const uploads = {
  u1: { id: "u1", filename: "a.csv", visible: ["c1"] },
  u2: { id: "u2", filename: "b.csv", visible: ["c1"] },
};
const archived = [];
const created = [];
let createFails = null;
const stale = new Set();
let createdSeq = 0;
const apiLog = [];
const api = async (path, init = {}) => {
  const body = init.body ? JSON.parse(init.body) : null;
  apiLog.push([path, body]);
  if (/\/archived$/.test(path)) {
    archived.push(path.split("/")[4]);
    return {};
  }
  if (path === "/api/chat/uploads") {
    return Object.values(uploads).filter((u) => !stale.has(u.id)).map((u) => ({ id: u.id }));
  }
  if (path === "/api/chat/sessions") {
    const wanted = body.attach_upload_ids || [];
    if (wanted.some((uid) => stale.has(uid))) {
      const err = new Error("404 upload not found");
      err.status = 404;
      throw err;
    }
    if (createFails && wanted.length) {
      const err = new Error(createFails + " refused");
      err.status = createFails;
      throw err;
    }
    createdSeq += 1;
    const id = "s" + createdSeq;
    for (const uid of wanted) uploads[uid].visible.push(id);
    created.push({ id, wanted });
    return { id, surface: "web", agent_id: null, memory_off: false, attached_upload_ids: wanted };
  }
  throw new Error("unexpected " + path);
};
"""

NEW_CHAT_SHIMS = r"""
let currentChatId = "c1";
let _sessionHasTurns = false;
let _sessionEmptyConfirmed = true;
let _pendingMemoryOff = false;
let _pendingAgentSlug = null;
let _sessionsCache = [];
const _unsentChats = new Set();
let _openGeneration = 0;
const _agentsLoaded = Promise.resolve();
const _flushUserNoteDismissals = () => {};
const _memoryOffForNewChat = () => false;
const _isDefaultAgentSlug = () => true;
const setThreadTitle = () => {};
const _journeyTag = () => {};
const _agentById = () => null;
const showCapabilities = () => {};
const _journeyEndAfterPaint = () => {};
const loadSidebar = async () => {};
const _syncMemoryControl = () => {};
const openedWith = [];
let ws = { readyState: 3, close() {} };
const openSession = (id) => {
  openedWith.push(items.map((i) => i.uploadChatId));
  currentChatId = id;
  ws = { readyState: 1, close() {} };
};
let items = [];
const ChatAttachments = {
  readyUploads: () => items.filter((i) => i.status === "ready" && i.uploadId && i.uploadChatId),
};
"""


SWAP_SHIMS = r"""
let _pendingUploadChatId = null;
const _releaseSwappedEmptySession = async () => {};
"""


def _node(script: str) -> dict:
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60, check=False)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _run(scenario: str, *, swap: bool = False) -> dict:
    js = CHAT_JS.read_text(encoding="utf-8")
    functions = [
        _function(js, "async function _releaseEmptyCurrentSession("),
        _function(js, "function _chipsThatFollowANewChat("),
        _function(js, "async function _followersStillUploaded("),
        _function(js, "async function newChat("),
    ]
    if swap:
        functions += [
            "const _sessionReadOnlyNotices = new Map();",
            _function(js, "function _sessionReadOnlyNotice("),
            _function(js, "function _requireResumableSession("),
            _function(js, "function _readyUploadIds("),
            _function(js, "async function ensureWsReady("),
        ]
    return _node(
        SERVER
        + NEW_CHAT_SHIMS
        + (SWAP_SHIMS if swap else "")
        + "\n".join(functions)
        + "\n(async () => {\nconst out = {};\n"
        + scenario
        + "\nconsole.log(JSON.stringify(out));\n})();"
    )


def test_new_chat_from_an_empty_chat_takes_the_unsent_upload_along():
    out = _run(
        """
items = [{ status: "ready", uploadId: "u1", uploadChatId: "c1", uploadName: "a.csv" }];
await newChat();
out.archived = archived;
out.created = created;
out.visible = uploads.u1.visible;
out.chip = items[0].uploadChatId;
"""
    )
    assert out["archived"] == ["c1"]
    assert out["created"] == [{"id": "s1", "wanted": ["u1"]}]
    assert "s1" in out["visible"]
    assert out["chip"] == "s1"


def test_every_unsent_upload_of_the_empty_chat_follows_not_only_one():
    out = _run(
        """
items = [
  { status: "ready", uploadId: "u1", uploadChatId: "c1" },
  { status: "ready", uploadId: "u2", uploadChatId: "c1" },
];
await newChat();
out.wanted = created[0].wanted;
out.chips = items.map((i) => i.uploadChatId);
"""
    )
    assert out["wanted"] == ["u1", "u2"]
    assert out["chips"] == ["s1", "s1"]


def test_a_chat_that_has_turns_keeps_its_uploads_and_carries_nothing():
    out = _run(
        """
_sessionHasTurns = true;
_sessionEmptyConfirmed = false;
items = [{ status: "ready", uploadId: "u1", uploadChatId: "c1" }];
await newChat();
out.archived = archived;
out.body = apiLog[apiLog.length - 1][1];
out.chip = items[0].uploadChatId;
"""
    )
    assert out["archived"] == []
    assert "attach_upload_ids" not in out["body"]
    assert out["chip"] == "c1"


def test_only_ready_chips_of_the_leaving_chat_with_an_id_follow():
    out = _run(
        """
items = [
  { status: "uploading", uploadId: null, uploadChatId: null },
  { status: "ready", uploadId: null, uploadChatId: "c1" },
  { status: "ready", uploadId: "u2", uploadChatId: "elsewhere" },
  { status: "ready", uploadId: "u1", uploadChatId: "c1" },
];
await newChat();
out.wanted = created[0].wanted;
out.chips = items.map((i) => i.uploadChatId);
"""
    )
    assert out["wanted"] == ["u1"]
    assert out["chips"] == [None, "c1", "elsewhere", "s1"]


def test_a_caller_supplied_id_and_a_following_chip_are_sent_once():
    out = _run(
        """
items = [{ status: "ready", uploadId: "u1", uploadChatId: "c1" }];
await newChat(undefined, undefined, { attachUploadIds: ["u1", "u2"] });
out.wanted = created[0].wanted;
"""
    )
    assert out["wanted"] == ["u1", "u2"]


def test_a_stale_upload_never_blocks_the_new_chat():
    out = _run(
        """
stale.add("u2");
items = [
  { status: "ready", uploadId: "u1", uploadChatId: "c1" },
  { status: "ready", uploadId: "u2", uploadChatId: "c1" },
];
const id = await newChat();
out.id = id;
out.attempts = apiLog.filter(([p]) => p === "/api/chat/sessions").map(([, b]) => b.attach_upload_ids || null);
out.chips = items.map((i) => i.uploadChatId);
out.visible = uploads.u1.visible;
"""
    )
    assert out["id"] == "s1"
    assert out["attempts"] == [["u1"]]
    assert out["chips"] == ["s1", "c1"]
    assert "s1" in out["visible"]


def test_an_unconfirmed_chat_carries_nothing_to_the_new_chat():
    out = _run(
        """
_sessionEmptyConfirmed = false;
items = [{ status: "ready", uploadId: "u1", uploadChatId: "c1" }];
await newChat();
out.body = apiLog.filter(([p]) => p === "/api/chat/sessions")[0][1];
out.chip = items[0].uploadChatId;
"""
    )
    assert "attach_upload_ids" not in out["body"]
    assert out["chip"] == "c1"


def test_a_refusal_of_a_caller_supplied_upload_is_not_swallowed():
    out = _run(
        """
createFails = 409;
let failed = null;
try {
  await newChat(undefined, undefined, { attachUploadIds: ["u2"] });
} catch (err) {
  failed = err.status;
}
out.failed = failed;
out.sessions = apiLog.filter(([p]) => p === "/api/chat/sessions").length;
"""
    )
    assert out["failed"] == 409
    assert out["sessions"] == 1


def test_the_chips_are_re_scoped_before_the_new_session_opens():
    out = _run(
        """
items = [{ status: "ready", uploadId: "u1", uploadChatId: "c1" }];
await newChat();
out.openedWith = openedWith;
"""
    )
    assert out["openedWith"] == [["s1"]]


def _set_chat_id_script(scenario: str) -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    return (
        """
let _chatId = null;
let _items = [];
const toasts = [];
const showToast = (message) => toasts.push(message);
const _render = () => {};
"""
        + _module_function(js, "  function setChatId(")
        + "\n"
        + _module_function(js, "  function readyUploads(")
        + "\n(() => {\nconst out = {};\n"
        + scenario
        + "\nconsole.log(JSON.stringify(out));\n})();"
    )


def _run_set_chat_id(scenario: str) -> dict:
    return _node(_set_chat_id_script(scenario))


def test_a_chip_scoped_to_the_chat_being_opened_survives_the_switch_silently():
    out = _run_set_chat_id(
        """
setChatId("c1");
_items = [{ id: 1, status: "ready", uploadId: "u1", uploadChatId: "s1" }];
setChatId("s1");
out.kept = _items.map((i) => i.id);
out.toasts = toasts;
"""
    )
    assert out["kept"] == [1]
    assert out["toasts"] == []


def test_a_chip_scoped_to_another_chat_is_still_dropped_with_the_notice():
    out = _run_set_chat_id(
        """
setChatId("c1");
_items = [
  { id: 1, status: "ready", uploadId: "u1", uploadChatId: "s1" },
  { id: 2, status: "ready", uploadId: "u2", uploadChatId: "c1" },
  { id: 3, status: "uploading", uploadId: null, uploadChatId: null },
];
setChatId("s1");
out.kept = _items.map((i) => i.id);
out.toasts = toasts.length;
"""
    )
    assert out["kept"] == [1]
    assert out["toasts"] == 1


def test_leaving_for_no_chat_drops_every_chip():
    out = _run_set_chat_id(
        """
setChatId("c1");
_items = [{ id: 1, status: "ready", uploadId: "u1", uploadChatId: "c1" }];
setChatId(null);
out.kept = _items.length;
"""
    )
    assert out["kept"] == 0


def test_ready_uploads_lists_only_chips_the_server_can_attach():
    out = _run_set_chat_id(
        """
_items = [
  { id: 1, status: "ready", uploadId: "u1", uploadChatId: "c1" },
  { id: 2, status: "ready", uploadId: null, uploadChatId: "c1" },
  { id: 3, status: "uploading", uploadId: "u3", uploadChatId: "c1" },
  { id: 4, status: "ready", uploadId: "u4", uploadChatId: null },
];
out.ids = readyUploads().map((i) => i.id);
"""
    )
    assert out["ids"] == [1]


def test_a_swap_hands_the_unsent_upload_to_the_replacement_chat_end_to_end():
    out = _run(
        """
_pendingAgentSlug = "revenue";
const taken = [{ status: "ready", uploadId: "u1", uploadChatId: "c1", uploadName: "a.csv" }];
await ensureWsReady(true, false, taken);
out.visible = uploads.u1.visible;
out.chip = taken[0].uploadChatId;
out.current = currentChatId;
""",
        swap=True,
    )
    assert out["current"] == "s1"
    assert out["chip"] == "s1"
    assert out["visible"] == ["c1", "s1"]
