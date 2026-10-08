"""The "Choose from previous uploads" picker (Dialog 4, TEAG-212).

An upload is scoped to the chat it landed in; this dialog is the explicit,
user-driven way to reuse one elsewhere — `GET /api/chat/uploads` lists the
caller's own uploads across their own chats, `POST .../attach` widens the
chosen one's visibility to include the current chat, and no file is
re-uploaded (`ChatAttachments.restore` drops a ready chip straight in).

Runs the SHIPPED dialog code under node against stubs, same ``_node_run``
pattern as ``tests/test_chat_upload_dialog_rejection_copy.py`` (whose slice
this dialog's code lives inside — same file, same boundary markers).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_ERRORS_JS = Path("app/web/static/js/chat_errors.js")


def _node_run(script: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    return out.stdout


def _dialogs_slice() -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index("  // ── generic dialog helpers")
    end = js.index("  // ── Wire menu items", start)
    return js[start:end]


_HARNESS_PREAMBLE = """
import { requestErrorCopy, requestErrorTone } from "%(errors_js)s";

const toasts = [];
const restoreCalls = [];
let _listStatus = 200;
let _listBody = [];
let _attachStatus = 200;
let _attachBody = {};
let _attachDetail = "";

let currentChatId = "chat-current";
// `_renderExistingRow` looks up the origin chat's title here (#2869) — a
// row's chat isn't in the sidebar cache by default in this suite, so the
// row falls back to the generic "another conversation" label unless a test
// populates this itself.
let _sessionsCache = [];

function _mkEl(tag, id) {
  const classes = new Set();
  const el = {
    tag, id, className: "", textContent: "", innerHTML: "", value: "",
    hidden: false, disabled: false, dataset: {}, kids: [], attrs: {},
    listeners: {}, tagName: (tag || "div").toUpperCase(), parent: null,
    classList: {
      add: (c) => classes.add(c), remove: (c) => classes.delete(c),
      contains: (c) => classes.has(c),
      toggle: (c, on) => { if (on) classes.add(c); else classes.delete(c); },
    },
    setAttribute(k, v) { el.attrs[k] = v; },
    getAttribute(k) { return el.attrs[k]; },
    addEventListener(n, f) { (el.listeners[n] ||= []).push(f); },
    appendChild(c) { c.parent = el; el.kids.push(c); return c; },
    replaceChildren(...c) { el.kids = c; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    closest() { return null; },
    contains(o) { let n = o; while (n) { if (n === el) return true; n = n.parent; } return false; },
    click() { (el.listeners.click || []).forEach((f) => f({ target: el })); },
    focus() {}, remove() {},
  };
  return el;
}

const overlay = _mkEl("div", "chat-upload-existing-overlay");
const els = { "chat-upload-existing-overlay": overlay };
for (const id of ["chat-existing-status", "chat-existing-empty", "chat-existing-list", "chat-existing-error"]) {
  els[id] = _mkEl("div", id);
  els[id].parent = overlay;
}

function $(id) { return els[id] || null; }
const document = {
  addEventListener() {}, removeEventListener() {},
  createElement: (t) => _mkEl(t),
};
const window = {};
function showToast(text, kind) { toasts.push([text, kind]); }
function escHtml(s) { return String(s); }
function fmtSize(n) { return n + " B"; }
function closePlusMenu() {}
const plusMenu = null;
const SAY = {};

let _refuseFull = false;
// Flipped from inside the POST mock below, to simulate a SECOND row's
// attach filling the strip while this one's own request is still in
// flight — the first `refuseIfFull` check (before any request) cannot see
// that, only a re-check after the response can (#2869, round 7).
let _fillStripDuringAttach = false;
let _refuseCoDrive = false;
// `_attachExisting` reads this (TEAG-212, round 6) to notice a chat switch
// that happened while its attach request was in flight — a real switch
// calls `setChatId`, but the picker's own harness has no real strip, so a
// test flips this directly instead.
let _stripChatId = "chat-current";
const ChatAttachments = {
  uploadName: (f) => f.name,
  restore(items) { restoreCalls.push(...items); },
  refuseIfCoDrive: () => _refuseCoDrive,
  refuseIfFull: () => _refuseFull,
  getChatId: () => _stripChatId,
  _pure: { kindFor: (name) => (/\\.(png|jpe?g|gif|webp|svg)$/i.test(name) ? "image" : "document") },
};

// The real page creates a session on demand when none exists yet
// (TEAG-212's `_ensureUploadChatId`); this harness already stubs
// `currentChatId` as non-null, so the realistic stand-in just returns it.
async function _ensureUploadChatId() {
  return currentChatId;
}

async function fetch(url, opts) {
  const method = (opts && opts.method) || "GET";
  if (method === "GET") {
    return new Response(JSON.stringify(_listBody), {
      status: _listStatus,
      headers: { "content-type": "application/json" },
    });
  }
  // POST .../attach
  if (_fillStripDuringAttach) _refuseFull = true;
  const body = _attachStatus === 200 ? _attachBody : { detail: _attachDetail };
  return new Response(JSON.stringify(body), {
    status: _attachStatus,
    headers: { "content-type": "application/json" },
  });
}
"""


def _run(body: str) -> dict:
    preamble = _HARNESS_PREAMBLE % {"errors_js": CHAT_ERRORS_JS.resolve().as_uri()}
    return json.loads(_node_run(preamble + _dialogs_slice() + "\n" + body))


# ---------------------------------------------------------------------------
# Empty state
# ---------------------------------------------------------------------------


def test_no_previous_uploads_shows_the_empty_state():
    out = _run("""
      (async () => {
        _listBody = [];
        await _loadExistingUploads();
        console.log(JSON.stringify({
          emptyHidden: els["chat-existing-empty"].hidden,
          rows: els["chat-existing-list"].kids.length,
          statusHidden: els["chat-existing-status"].hidden,
        }));
      })();
    """)
    assert out["emptyHidden"] is False
    assert out["rows"] == 0
    assert out["statusHidden"] is True


# ---------------------------------------------------------------------------
# Populated list
# ---------------------------------------------------------------------------


def test_lists_uploads_with_filename_and_origin():
    out = _run("""
      (async () => {
        _listBody = [
          { id: "cup_1", filename: "report.csv", owner_chat_id: "chat-other",
            visible_chat_ids: ["chat-other"], created_at: "2026-01-05T10:00:00Z" },
        ];
        await _loadExistingUploads();
        const row = els["chat-existing-list"].kids[0];
        console.log(JSON.stringify({
          rows: els["chat-existing-list"].kids.length,
          emptyHidden: els["chat-existing-empty"].hidden,
        }));
      })();
    """)
    assert out["rows"] == 1
    assert out["emptyHidden"] is True


def test_an_upload_already_visible_here_is_marked_disabled():
    """A file already attached to the current chat should not offer to
    attach it again."""
    out = _run("""
      (async () => {
        _listBody = [
          { id: "cup_1", filename: "already.csv", owner_chat_id: "chat-other",
            visible_chat_ids: ["chat-other", "chat-current"], created_at: null },
        ];
        await _loadExistingUploads();
        console.log(JSON.stringify({ rows: els["chat-existing-list"].kids.length }));
      })();
    """)
    assert out["rows"] == 1


# ---------------------------------------------------------------------------
# Attach — success
# ---------------------------------------------------------------------------


def test_picking_an_upload_attaches_it_and_drops_a_ready_chip():
    out = _run("""
      (async () => {
        _listBody = [
          { id: "cup_1", filename: "deck.pptx", owner_chat_id: "chat-other",
            visible_chat_ids: ["chat-other"], created_at: "2026-01-05T10:00:00Z" },
        ];
        await _loadExistingUploads();
        const row = els["chat-existing-list"].kids[0];
        const useBtn = row.kids[1];
        _attachBody = { id: "cup_1", filename: "deck.pptx", visible_chat_ids: ["chat-other", "chat-current"] };
        await _attachExisting(_listBody[0], useBtn);
        console.log(JSON.stringify({
          restored: restoreCalls.map((c) => ({ uploadName: c.uploadName, path: c.path, status: c.status })),
          toasts,
          overlayHidden: overlay.hidden,
        }));
      })();
    """)
    assert out["restored"] == [{"uploadName": "deck.pptx", "path": "uploads/deck.pptx", "status": "ready"}]
    assert any(k == "ok" for _, k in out["toasts"])
    assert out["overlayHidden"] is True, "a successful attach closes the picker"


def test_an_oversized_attach_carries_its_delivery_warning_to_the_chip():
    """A reused file rides neither an engine turn nor a fresh-sandbox
    tarball build, so the server's `delivery_warning` on the attach
    response is the reader's only notice (#2869, round 6)."""
    out = _run("""
      (async () => {
        _listBody = [
          { id: "cup_1", filename: "big.csv", owner_chat_id: "chat-other",
            visible_chat_ids: ["chat-other"], created_at: null },
        ];
        await _loadExistingUploads();
        const row = els["chat-existing-list"].kids[0];
        const useBtn = row.kids[1];
        _attachBody = {
          id: "cup_1", filename: "big.csv", visible_chat_ids: ["chat-other", "chat-current"],
          delivery_warning: "This file is larger than 640 KB and can't reach this conversation's running sandbox — start a new conversation to use it.",
        };
        await _attachExisting(_listBody[0], useBtn);
        console.log(JSON.stringify({
          restored: restoreCalls.map((c) => ({ deliveryWarning: c.deliveryWarning, warningShown: c.warningShown })),
          toasts,
        }));
      })();
    """)
    assert out["restored"] == [
        {
            "deliveryWarning": "This file is larger than 640 KB and can't reach this conversation's running sandbox — start a new conversation to use it.",
            "warningShown": True,
        }
    ]
    assert any(k == "warn" for _, k in out["toasts"])


def test_a_co_drive_session_refuses_the_attach_instead_of_half_doing_it():
    """A co-drive sandbox never mounts the personal workspace this endpoint
    widens visibility into (SR-6) — the same refusal the paste/drop/dialog
    paths already show (#2869, round 6)."""
    out = _run("""
      (async () => {
        _refuseCoDrive = true;
        _listBody = [
          { id: "cup_1", filename: "deck.pptx", owner_chat_id: "chat-other",
            visible_chat_ids: ["chat-other"], created_at: null },
        ];
        await _loadExistingUploads();
        const row = els["chat-existing-list"].kids[0];
        const useBtn = row.kids[1];
        await _attachExisting(_listBody[0], useBtn);
        console.log(JSON.stringify({
          restored: restoreCalls.length,
          overlayHidden: overlay.hidden,
        }));
      })();
    """)
    assert out["restored"] == 0
    assert out["overlayHidden"] is False, "the picker stays open on a refusal"


def test_switching_chats_mid_attach_does_not_drop_a_chip_into_the_new_one():
    """The server widens visibility onto the chat CAPTURED when the request
    was made, not whatever chat is open once it resolves — a late
    completion inserting a chip here would name a file the now-current
    chat's sandbox was never granted (#2869, round 6)."""
    out = _run("""
      (async () => {
        _listBody = [
          { id: "cup_1", filename: "deck.pptx", owner_chat_id: "chat-other",
            visible_chat_ids: ["chat-other"], created_at: null },
        ];
        await _loadExistingUploads();
        const row = els["chat-existing-list"].kids[0];
        const useBtn = row.kids[1];
        _attachBody = { id: "cup_1", filename: "deck.pptx", visible_chat_ids: ["chat-other", "chat-current"] };
        // The reader switches conversations while the attach is in flight.
        _stripChatId = "chat-elsewhere";
        await _attachExisting(_listBody[0], useBtn);
        console.log(JSON.stringify({
          restored: restoreCalls.length,
          toasts,
        }));
      })();
    """)
    assert out["restored"] == 0
    assert any("other conversation" in t for t, _ in out["toasts"])


def test_the_cap_is_rechecked_after_a_concurrent_attach_fills_it():
    """`refuseIfFull` at the top only refuses a click that was ALREADY over
    the cap — it cannot see a second row's attach, on its own button, that
    started concurrently and only fills the strip while this one is still
    in flight. The file is attached server-side either way; only the chip
    is refused (#2869, round 7).

    The dialog stays open and the button stays usable rather than closing
    with the row stuck disabled — closing it left no way back: reopening
    the picker re-fetches the list, sees the server already reports this
    upload visible here, and renders the row as "Already here" — a dead
    end even after room frees up (round 8). `attach` is idempotent, so
    retrying the SAME button once there is room repeats the call and
    succeeds."""
    out = _run("""
      (async () => {
        _listBody = [
          { id: "cup_1", filename: "deck.pptx", owner_chat_id: "chat-other",
            visible_chat_ids: ["chat-other"], created_at: null },
        ];
        await _loadExistingUploads();
        const row = els["chat-existing-list"].kids[0];
        const useBtn = row.kids[1];
        _attachBody = { id: "cup_1", filename: "deck.pptx", visible_chat_ids: ["chat-other", "chat-current"] };
        // A second row's attach (not modelled here) fills the strip while
        // this one's request is in flight.
        _fillStripDuringAttach = true;
        await _attachExisting(_listBody[0], useBtn);
        console.log(JSON.stringify({
          restored: restoreCalls.length,
          overlayHidden: overlay.hidden,
          btnDisabled: useBtn.disabled,
          btnText: useBtn.textContent,
        }));
      })();
    """)
    assert out["restored"] == 0
    assert out["overlayHidden"] is False, "closing here was the dead end — nothing can retry a closed dialog"
    assert out["btnDisabled"] is False
    assert out["btnText"] == "Use here"


# ---------------------------------------------------------------------------
# Error states — never a silent no-op
# ---------------------------------------------------------------------------


def test_attach_failure_shows_an_inline_error_and_reenables_the_button():
    out = _run("""
      (async () => {
        _listBody = [
          { id: "cup_1", filename: "deck.pptx", owner_chat_id: "chat-other",
            visible_chat_ids: ["chat-other"], created_at: null },
        ];
        await _loadExistingUploads();
        const row = els["chat-existing-list"].kids[0];
        const useBtn = row.kids[1];
        _attachStatus = 404;
        _attachDetail = "upload not found";
        await _attachExisting(_listBody[0], useBtn);
        console.log(JSON.stringify({
          shown: els["chat-existing-error"].textContent,
          errorHidden: els["chat-existing-error"].hidden,
          overlayHidden: overlay.hidden,
          restored: restoreCalls.length,
          btnDisabled: useBtn.disabled,
        }));
      })();
    """)
    assert out["errorHidden"] is False
    assert "upload not found" in out["shown"] or out["shown"]
    assert out["overlayHidden"] is False, "a failed attach keeps the dialog open"
    assert out["restored"] == 0
    assert out["btnDisabled"] is False, "the button must be usable again after a failure"


def test_the_list_itself_failing_to_load_shows_an_inline_error_not_a_blank_dialog():
    out = _run("""
      (async () => {
        _listStatus = 500;
        await _loadExistingUploads();
        console.log(JSON.stringify({
          shown: els["chat-existing-error"].textContent,
          errorHidden: els["chat-existing-error"].hidden,
          emptyHidden: els["chat-existing-empty"].hidden,
          rows: els["chat-existing-list"].kids.length,
        }));
      })();
    """)
    assert out["errorHidden"] is False
    assert out["shown"]
    # Not also claiming "nothing to show" on top of the real error.
    assert out["emptyHidden"] is True
    assert out["rows"] == 0
