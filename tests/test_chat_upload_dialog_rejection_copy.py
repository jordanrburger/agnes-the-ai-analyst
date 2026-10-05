"""What the "+" menu's upload dialogs do with a file, and with a refusal.

Two reports, one dialog.

**#2492** — the dialog's rejection message for an unsupported content type
was a fixed string ("Accepted: images (PNG, JPEG, WebP, SVG, GIF), PDF, plain
text, Markdown.") that was already stale and would have needed a manual edit
for every future addition. It must read the server's own detail instead.

**#2592** — a `.rtf` was reported as "picked, and then nothing: no toast, no
error, no attachment". The submit handler is not where that happens (these
tests run it and it renders the server's sentence), but the drop was: the
zone is a modest box inside a full-screen overlay, and a file released
anywhere else in the dialog vanished. The page-level drop handler declines
every drop that lands on an open upload overlay — correctly, the dialog owns
it — and had nobody to hand it to, so it cancelled the browser's default and
returned. No request was ever made, which is why no message could be shown.

The tests below drive the SHIPPED dialog code under node against stubs (same
``_node_run`` pattern as tests/test_chat_paste_attachments_ui.py), so they
prove behaviour rather than the shape of the source. The one source-shape
assertion that remains is the negative: the old fixed enumeration must not
come back.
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
    """The shipped upload-dialog code, sliced from ``chat.js`` so these tests
    run the real thing rather than a copy that can drift."""
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index("  // ── generic dialog helpers")
    end = js.index("  // ── Wire menu items", start)
    return js[start:end]


#: Just enough browser for the dialogs: an id lookup over the media dialog's
#: own elements, a parent chain so ``closest('.cloud-chat-upload-panel')``
#: resolves the way it does in chat.html, and a fetch that answers like the
#: upload endpoint. ``requestErrorCopy``/``requestErrorTone`` are the REAL
#: ones, imported from the shipped module — what the server's detail turns
#: into is the whole subject here, so a stand-in would test the stand-in.
_HARNESS_PREAMBLE = """
import { requestErrorCopy, requestErrorTone } from "%(errors_js)s";

const toasts = [];
const requests = [];
let _status = 415;
let _warning = null;
let _uploadId = null;
let _detail = "";
// The sliced dialog code reads this module-level variable (TEAG-213) to
// decide whether to send chat_id — null here is the "brand-new chat" case.
let currentChatId = null;
// TEAG-212 (#2869, round 5): each dialog handler now resolves
// a chat_id (creating one lazily on a fresh landing) before it uploads. This
// suite is about the dialogs' upload/rejection copy, not chat creation, so
// the stub just echoes whatever `currentChatId` a test has set.
async function _ensureUploadChatId() { return currentChatId; }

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
    closest(sel) { let n = el; while (n) { if (n.sel === sel) return n; n = n.parent; } return null; },
    contains(o) { let n = o; while (n) { if (n === el) return true; n = n.parent; } return false; },
    click() { (el.listeners.click || []).forEach((f) => f({ target: el })); },
    focus() {}, remove() {},
  };
  return el;
}

const overlay = _mkEl("div", "chat-upload-media-overlay");
const panel = _mkEl("div", "panel");
panel.sel = ".cloud-chat-upload-panel";
panel.parent = overlay;
const dataOverlay = _mkEl("div", "chat-upload-data-overlay");
const els = { "chat-upload-media-overlay": overlay, "chat-upload-data-overlay": dataOverlay };
for (const id of ["chat-media-drop", "chat-media-file", "chat-media-drop-filename",
                  "chat-media-error", "chat-media-submit"]) {
  els[id] = _mkEl("div", id);
  els[id].parent = panel;
}
els["chat-media-file"].tagName = "INPUT";
for (const id of ["chat-data-drop", "chat-data-file", "chat-data-drop-filename",
                  "chat-data-register", "chat-data-table-name-row", "chat-data-table-name",
                  "chat-data-error", "chat-data-submit"]) {
  els[id] = _mkEl("div", id);
  els[id].parent = dataOverlay;
}
els["chat-data-file"].tagName = "INPUT";

function $(id) { return els[id] || null; }
const document = { addEventListener() {}, removeEventListener() {}, createElement: (t) => _mkEl(t) };
const window = {};
function showToast(text, kind) { toasts.push([text, kind]); }
function escHtml(s) { return String(s); }
function fmtSize(n) { return n + " B"; }
function closePlusMenu() {}
const plusMenu = null;
const SAY = {};
const addUploadedCalls = [];
let _coDriveRefused = false;
let _stripFull = false;
const ChatAttachments = {
  uploadName: (f) => f.name,
  addUploaded: (details) => { addUploadedCalls.push(details); return true; },
  refuseIfCoDrive: () => {
    if (_coDriveRefused) toasts.push(["Attachments aren't available in a co-drive session — the shared sandbox can't reach your workspace.", "error"]);
    return _coDriveRefused;
  },
  refuseIfFull: () => {
    if (_stripFull) toasts.push(["Up to 8 attachments per message.", "warn"]);
    return _stripFull;
  },
};
class FormData {
  constructor() { this.fields = {}; }
  append(k, v, name) { this.fields[k] = name !== undefined ? name : v; }
}
async function fetch(url, opts) {
  requests.push({ url, kind: opts.body.fields.kind, filename: opts.body.fields.file });
  const body = JSON.stringify(
    _status === 200 ? { hint: "uploaded", delivery_warning: _warning, upload_id: _uploadId } : { detail: _detail }
  );
  return new Response(body, { status: _status, headers: { "content-type": "application/json" } });
}

/** A file released on the dialog PANEL — inside the dialog, outside the
 *  zone's own box. This is the gesture that used to vanish. */
function dropOnPanel(file) {
  let prevented = false;
  (panel.listeners.drop || []).forEach((f) =>
    f({ target: panel, dataTransfer: { files: [file] }, preventDefault() { prevented = true; } })
  );
  return prevented;
}
/** A file released on the zone itself. */
function dropOnZone(file) {
  (els["chat-media-drop"].listeners.drop || []).forEach((f) =>
    f({ target: els["chat-media-drop"], dataTransfer: { files: [file] }, preventDefault() {} })
  );
}
async function pressUpload() {
  await Promise.all((els["chat-media-submit"].listeners.click || []).map((f) => f()));
  await new Promise((r) => setTimeout(r, 0));
}
/** A file released on the Data dialog's own zone. */
function dropOnDataZone(file) {
  (els["chat-data-drop"].listeners.drop || []).forEach((f) =>
    f({ target: els["chat-data-drop"], dataTransfer: { files: [file] }, preventDefault() {} })
  );
}
async function pressDataUpload() {
  await Promise.all((els["chat-data-submit"].listeners.click || []).map((f) => f()));
  await new Promise((r) => setTimeout(r, 0));
}
const rtf = { name: "notes.rtf", type: "", size: 1234 };
const q1 = { name: "q1.csv", type: "text/csv", size: 512 };
"""


def _run(body: str) -> dict:
    preamble = _HARNESS_PREAMBLE % {"errors_js": CHAT_ERRORS_JS.resolve().as_uri()}
    return json.loads(_node_run(preamble + _dialogs_slice() + "\n" + body))


# ---------------------------------------------------------------------------
# A refusal reaches the reader (#2492)
# ---------------------------------------------------------------------------


def test_the_dialog_shows_the_servers_own_reason_for_a_415():
    """The endpoint already names the rejected type and lists what IS
    accepted. The dialog must show that sentence, not a copy of its own."""
    out = _run("""
      (async () => {
        _status = 415;
        _detail = "Content type 'application/x-msdownload' is not allowed for kind='document'. " +
                  "Accepted for kind='document': doc, docx, markdown, md, pdf, pptx, rtf, txt. " +
                  "Rename the file or choose the correct kind.";
        dropOnZone({ name: "prog.exe", type: "", size: 10 });
        await pressUpload();
        console.log(JSON.stringify({
          shown: els["chat-media-error"].textContent,
          errorHidden: els["chat-media-error"].hidden,
          overlayHidden: overlay.hidden,
          requests,
        }));
      })();
    """)
    assert "application/x-msdownload" in out["shown"]
    assert "rtf" in out["shown"], "the accepted list must survive to the reader"
    assert out["errorHidden"] is False
    # A failed upload leaves the dialog open — closing it would take the
    # message with it, which is the silent failure this issue is about.
    assert out["overlayHidden"] is False
    assert len(out["requests"]) == 1


def test_the_dialog_keeps_its_own_words_for_a_413():
    """413 has no server body worth reading (nginx-style body-size limits
    routinely short-circuit before FastAPI's own detail exists) — this ONE
    case rightly stays a fixed, accurate string."""
    out = _run("""
      (async () => {
        _status = 413;
        _detail = "";
        dropOnZone({ name: "huge.pdf", type: "application/pdf", size: 10 });
        await pressUpload();
        console.log(JSON.stringify({ shown: els["chat-media-error"].textContent }));
      })();
    """)
    assert "20 MB" in out["shown"]


def test_the_old_hardcoded_accepted_list_stays_gone():
    """The enumeration that went stale must not come back — it is what made
    the dialog's answer drift from the server's."""
    assert "PNG, JPEG, WebP, SVG, GIF), PDF, plain text, Markdown" not in _dialogs_slice()


# ---------------------------------------------------------------------------
# A dropped file is never swallowed (#2592)
# ---------------------------------------------------------------------------


def test_a_file_dropped_anywhere_in_the_dialog_lands_in_the_zone():
    """The zone is a small box in a full-screen overlay. A file released a few
    pixels outside it used to disappear without a trace — no chip, no toast,
    no error, no request — because the page-level handler declines drops on an
    open dialog and had nowhere to pass them."""
    out = _run("""
      const prevented = dropOnPanel(rtf);
      console.log(JSON.stringify({
        prevented,
        zoneShows: els["chat-media-drop-filename"].textContent,
        zoneHidden: els["chat-media-drop-filename"].hidden,
        submitDisabled: els["chat-media-submit"].disabled,
      }));
    """)
    assert out["prevented"] is True, "an unclaimed file drop navigates the tab away"
    assert "notes.rtf" in out["zoneShows"], "the file must show where the reader is looking"
    assert out["zoneHidden"] is False
    assert out["submitDisabled"] is False, "…and Upload must be pressable"


def test_a_file_dropped_in_the_dialog_uploads_like_one_picked_in_the_zone():
    """Same code path, not a parallel one: the panel drop hands the file to
    the zone's own handler, so what follows is the ordinary upload."""
    out = _run("""
      (async () => {
        _status = 200;
        dropOnPanel(rtf);
        await pressUpload();
        console.log(JSON.stringify({ requests, toasts, overlayHidden: overlay.hidden }));
      })();
    """)
    assert out["requests"] == [{"url": "/api/chat/uploads", "kind": "document", "filename": "notes.rtf"}]
    assert out["overlayHidden"] is True, "a successful upload closes the dialog"
    assert out["toasts"], "…and says so"


def test_a_delivery_warning_on_success_reaches_the_reader_as_a_second_toast():
    """The picker dialogs close on 200 and say "uploaded" — which on an
    engine-backed instance read as "delivered" even for a file the running
    conversation can never receive. The server's delivery_warning must show
    up here too, not only on the composer chip (paste / drop path)."""
    out = _run("""
      (async () => {
        _status = 200;
        _warning = "This file is larger than 640 KB. Start a new conversation to use it.";
        dropOnPanel(rtf);
        await pressUpload();
        console.log(JSON.stringify({ toasts, overlayHidden: overlay.hidden }));
      })();
    """)
    assert out["overlayHidden"] is True, "the upload itself still succeeds and closes the dialog"
    kinds = [k for _, k in out["toasts"]]
    assert "ok" in kinds, out["toasts"]
    assert [t for t, k in out["toasts"] if k == "warn"] == [
        "This file is larger than 640 KB. Start a new conversation to use it."
    ], out["toasts"]


def test_no_delivery_warning_means_no_second_toast():
    out = _run("""
      (async () => {
        _status = 200;
        _warning = null;
        dropOnPanel(rtf);
        await pressUpload();
        console.log(JSON.stringify({ toasts }));
      })();
    """)
    assert [k for _, k in out["toasts"]] == ["ok"], out["toasts"]


def test_a_drop_the_zone_already_took_is_not_taken_twice():
    """The panel listener exists for the REST of the panel. A drop on the zone
    is the zone's, or the file would be handed over twice."""
    out = _run("""
      let handled = 0;
      const dropEl = els["chat-media-drop"];
      // Count every path into the zone's callback by watching the one visible
      // side effect it has.
      dropOnZone(rtf);
      const afterZone = els["chat-media-drop-filename"].textContent;
      // The panel's listener sees the same event (it bubbles) and must decline.
      let panelTook = false;
      (panel.listeners.drop || []).forEach((f) =>
        f({ target: dropEl, dataTransfer: { files: [rtf] }, preventDefault() { panelTook = true; } })
      );
      console.log(JSON.stringify({ afterZone, panelTook }));
    """)
    assert "notes.rtf" in out["afterZone"]
    assert out["panelTook"] is False


# ---------------------------------------------------------------------------
# A successful upload registers a chip, not just a toast (TEAG-211)
# ---------------------------------------------------------------------------


def test_a_successful_media_upload_registers_an_attachment_chip():
    """Before this, the media dialog's success handler only showed a toast —
    the upload really happened (the agent could find it by listing
    ``uploads/`` itself) but the composer never gained a chip and the next
    message went out with no attachment at all."""
    out = _run("""
      (async () => {
        _status = 200;
        _warning = null;
        dropOnZone(rtf);
        await pressUpload();
        console.log(JSON.stringify({ addUploadedCalls }));
      })();
    """)
    assert out["addUploadedCalls"] == [
        {"uploadName": "notes.rtf", "path": "uploads/notes.rtf", "kind": "document", "deliveryWarning": None, "uploadChatId": None, "uploadId": None}
    ]


def test_a_failed_media_upload_never_registers_a_chip():
    out = _run("""
      (async () => {
        _status = 415;
        _detail = "nope";
        dropOnZone(rtf);
        await pressUpload();
        console.log(JSON.stringify({ addUploadedCalls }));
      })();
    """)
    assert out["addUploadedCalls"] == []


def test_a_media_uploads_delivery_warning_reaches_the_chip_too():
    out = _run("""
      (async () => {
        _status = 200;
        _warning = "Too large to reach the running sandbox mid-conversation.";
        dropOnZone(rtf);
        await pressUpload();
        console.log(JSON.stringify({ addUploadedCalls }));
      })();
    """)
    assert out["addUploadedCalls"][0]["deliveryWarning"] == "Too large to reach the running sandbox mid-conversation."


def test_a_successful_data_upload_registers_an_attachment_chip_too():
    """The Data dialog (CSV/Parquet/Excel, optionally registered as a table)
    is a separate success handler from the media dialog's — same bug,
    same fix, needs its own proof."""
    out = _run("""
      (async () => {
        _status = 200;
        _warning = null;
        dropOnDataZone(q1);
        await pressDataUpload();
        console.log(JSON.stringify({ addUploadedCalls }));
      })();
    """)
    assert out["addUploadedCalls"] == [
        {"uploadName": "q1.csv", "path": "uploads/q1.csv", "kind": "data", "deliveryWarning": None, "uploadChatId": None, "uploadId": None}
    ]


# ---------------------------------------------------------------------------
# A co-drive session refuses the dialog upload outright (TEAG-211, Devin
# Review): the paste/drop path already refused this — the dialogs had no
# copy of the guard, so an upload still succeeded server-side and the next
# message told the agent to read a path its ephemeral sandbox cannot reach.
# ---------------------------------------------------------------------------


def test_a_co_drive_media_dialog_never_uploads():
    out = _run("""
      (async () => {
        _coDriveRefused = true;
        dropOnZone(rtf);
        await pressUpload();
        console.log(JSON.stringify({ requests, addUploadedCalls, toasts }));
      })();
    """)
    assert out["requests"] == []
    assert out["addUploadedCalls"] == []
    assert any("co-drive" in t for t, _ in out["toasts"])


def test_a_co_drive_data_dialog_never_uploads():
    out = _run("""
      (async () => {
        _coDriveRefused = true;
        dropOnDataZone(q1);
        await pressDataUpload();
        console.log(JSON.stringify({ requests, addUploadedCalls, toasts }));
      })();
    """)
    assert out["requests"] == []
    assert out["addUploadedCalls"] == []
    assert any("co-drive" in t for t, _ in out["toasts"])


# ---------------------------------------------------------------------------
# A full attachment strip is refused BEFORE uploading, not after (Devin
# Review): checking only inside addUploaded() meant the file was already
# saved server-side and the dialog had already closed on a success toast by
# the time the cap refused the chip — the sender saw success, the next
# message quietly omitted the file.
# ---------------------------------------------------------------------------


def test_a_full_strip_media_dialog_never_uploads():
    out = _run("""
      (async () => {
        _stripFull = true;
        dropOnZone(rtf);
        await pressUpload();
        console.log(JSON.stringify({ requests, addUploadedCalls, toasts }));
      })();
    """)
    assert out["requests"] == []
    assert out["addUploadedCalls"] == []
    assert any("8 attachments" in t for t, _ in out["toasts"])


def test_a_full_strip_data_dialog_never_uploads():
    out = _run("""
      (async () => {
        _stripFull = true;
        dropOnDataZone(q1);
        await pressDataUpload();
        console.log(JSON.stringify({ requests, addUploadedCalls, toasts }));
      })();
    """)
    assert out["requests"] == []
    assert out["addUploadedCalls"] == []
    assert any("8 attachments" in t for t, _ in out["toasts"])


def test_both_dialogs_hand_the_server_upload_id_to_their_chip():
    out = _run("""
      (async () => {
        _status = 200;
        _warning = null;
        _uploadId = "cup_media";
        dropOnZone(rtf);
        await pressUpload();
        _uploadId = "cup_data";
        dropOnDataZone(q1);
        await pressDataUpload();
        console.log(JSON.stringify({ addUploadedCalls }));
      })();
    """)
    assert [call["uploadId"] for call in out["addUploadedCalls"]] == ["cup_media", "cup_data"]
