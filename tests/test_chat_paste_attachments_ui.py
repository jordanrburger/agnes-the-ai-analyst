"""Pasting — and dropping — a file into the chat composer.

The gesture people actually use for a screenshot is Cmd-V; for a file already
on disk it is a drag. Before this, the only route into a chat was the "+"
menu's file dialog, which means saving the image to disk first — so the guards
here are about those two paths existing and about the things that silently
break them. For the paste path:

1. **The filename.** ``app/api/chat_uploads.py`` REJECTS a name it dislikes
   (``_SAFE_FILENAME_RE``) rather than sanitizing it, and a macOS screenshot is
   called "Snímek obrazovky …" on a Czech machine. The client rebuilds the name
   before uploading, or every such paste 400s.
2. **The path in the message.** An upload the agent is never told about is an
   upload that did nothing. Each ready attachment appends one line naming
   ``uploads/<name>``, which resolves because ``WorkdirManager`` symlinks the
   workspace ``uploads`` directory into every session dir
   (``tests/test_chat_uploads.py`` guards the server half).

The drop path adds a third thing, which is why it needs guards of its own: a
file drop has a **default**, and every default here is destructive — dropped on
the page the browser navigates to ``file:///…`` and the conversation is gone.
So the page-level handler must cancel every file drag it sees, including the
ones it then declines to take, while leaving a dragged text selection alone.

The behavioural tests run the SHIPPED module under node against stubs (there is
no DOM harness in CI), same ``_node_run`` pattern as
tests/test_chat_files_drawer_ui.py.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_HTML = Path("app/web/templates/chat.html")
CHAT_CSS = Path("app/web/static/css/chat.css")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _node_run(script: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return out.stdout


def _module_slice() -> str:
    """The shipped ``ChatAttachments`` IIFE, sliced from the source so these
    tests run the real thing rather than a copy that can drift."""
    js = _read(CHAT_JS)
    start = js.index("const ChatAttachments = (() => {")
    end = js.index("})();", start)
    return js[start : end + len("})();")]


#: Just enough browser for the module: an id lookup, element factories that
#: record what was built, a clipboard-event dispatcher, and a fetch that
#: answers like the upload endpoint.
_HARNESS_PREAMBLE = """
const calls = [];        // every /api/chat/uploads request
const toasts = [];
const handlers = {};
let _uploadStatus = 200;
let _uploadDetail = "nope";
let _uploadDeliveryWarning = null;
let _overlayOpen = false;
// The sliced IIFE reads this module-level variable (TEAG-213) to decide
// whether to send chat_id — null here is the "brand-new chat" case.
let currentChatId = null;

// Stand-ins for chat_errors.js's real requestErrorCopy/requestErrorTone
// (covered on their own in tests/test_chat_upstream_rate_limit_copy.py).
// chat.js imports the real ones as an ES module; the sliced IIFE under test
// references them as free identifiers, so these globals are what a browser's
// module resolution would supply. Faithful enough to prove _upload DELEGATES
// to them for a 415 instead of hardcoding its own copy (#2492) — that they
// echo the server's own detail() is the one behavior this test cares about.
async function requestErrorCopy(res, fallback) {
  const body = await res.json();
  const d = body && body.detail;
  return typeof d === "string" && d.includes(" ") ? d : fallback;
}
// Faithful to chat_errors.js's own decision for the branches this suite
// exercises (a 4xx upload refusal is a caution, never the "something is
// broken" red a 5xx gets) without re-importing its whole regex apparatus.
function requestErrorTone(status, code) {
  if (typeof status === "number" && status >= 500) return "error";
  if (typeof status === "number" && status >= 400 && status < 500) return "warn";
  return "error";
}

function _mkEl(tag) {
  const classes = new Set();
  const el = {
    tag, className: "", textContent: "", type: "", src: "", alt: "",
    hidden: false, dataset: {}, kids: [], attrs: {}, listeners: {},
    classList: {
      add(c) { classes.add(c); },
      remove(c) { classes.delete(c); },
      contains(c) { return classes.has(c); },
      toggle(c, on) { if (on) classes.add(c); else classes.delete(c); },
    },
    setAttribute(k, v) { el.attrs[k] = v; },
    addEventListener(name, fn) { el.listeners[name] = fn; },
    appendChild(c) { el.kids.push(c); return c; },
    replaceChildren(...c) { el.kids = c; },
    closest(sel) { return null; },
  };
  return el;
}
const strip = _mkEl("div");
strip.hidden = true;
const input = _mkEl("textarea");
input.id = "chat-input";
input.tagName = "TEXTAREA";
input.value = "";
input.setSelectionRange = () => {};
/** What the composer's own `input` listener does in the page: end history
 *  browsing, resize, re-read the slash menu. Counted here. */
const composerInputEvents = [];
input.dispatchEvent = (ev) => { composerInputEvents.push(ev.type); return true; };
class Event {
  constructor(type) { this.type = type; }
}
function autosizeComposer() {}
const form = _mkEl("form");
form.id = "chat-form";
let focused = 0;
input.focus = () => { focused += 1; };
function $(id) {
  if (id === "chat-attachments") return strip;
  if (id === "chat-input") return input;
  if (id === "chat-form") return form;
  return null;
}
const document = {
  activeElement: null,
  body: { nodeType: 1 },
  addEventListener(name, fn) { handlers[name] = fn; },
  createElement(tag) { return _mkEl(tag); },
  querySelector(sel) {
    return _overlayOpen && sel.indexOf("cloud-chat-upload-overlay") !== -1 ? _mkEl("div") : null;
  },
};
function showToast(text, kind) { toasts.push([text, kind]); }
const URL = { createObjectURL: () => "blob:preview", revokeObjectURL() {} };
class FormData {
  constructor() { this.fields = {}; }
  append(k, v, name) { this.fields[k] = name !== undefined ? name : v; }
}
async function fetch(url, opts) {
  calls.push({ url, kind: opts.body.fields.kind, filename: opts.body.fields.file });
  const name = opts.body.fields.file;
  return {
    ok: _uploadStatus === 200,
    status: _uploadStatus,
    json: async () => (_uploadStatus === 200
      ? { workspace_path: "uploads/" + name, filename: name, delivery_warning: _uploadDeliveryWarning }
      : { detail: _uploadDetail }),
  };
}
/** A clipboard payload: files, plus optional plain text. */
function paste(files, text = "", target = document.body) {
  let prevented = false;
  handlers.paste({
    target,
    preventDefault() { prevented = true; },
    clipboardData: {
      items: files.map((f) => ({ kind: "file", getAsFile: () => f })),
      files: [],
      getData: () => text,
    },
  });
  return prevented;
}
/** A drag payload. ``types`` is what the handlers may read before the drop —
 *  the browser hides the items' data until then. */
function _transfer(files, types, data) {
  return {
    types: types || (files.length ? ["Files"] : []),
    items: files.map((f) => ({ kind: "file", getAsFile: () => f })),
    files: [],
    dropEffect: "",
    getData: (type) => (data || {})[type] || "",
  };
}
function drag(name, files, { types, data, target = document.body } = {}) {
  let prevented = false;
  const dataTransfer = _transfer(files || [], types, data);
  handlers[name]({ target, dataTransfer, preventDefault() { prevented = true; } });
  return { prevented, dropEffect: dataTransfer.dropEffect };
}
const png = { name: "image.png", type: "image/png", size: 1024 };
"""


def _run(body: str) -> dict:
    return json.loads(_node_run(_HARNESS_PREAMBLE + _module_slice() + "\n" + body))


# ---------------------------------------------------------------------------
# Filename derivation — the thing that 400s if it drifts
# ---------------------------------------------------------------------------


def test_localized_screenshot_name_survives_the_server_filename_rule():
    """A Czech macOS screenshot ("Snímek obrazovky 2026-09-01 v 10.15.30.png")
    fails ``_SAFE_FILENAME_RE`` outright — non-ASCII and spaces. The client
    must rebuild it, not forward it."""
    out = _run("""
      const { safeUploadName } = ChatAttachments._pure;
      const d = new Date(2026, 8, 1, 10, 15, 30);
      console.log(JSON.stringify({
        czech: safeUploadName("Snímek obrazovky 2026-09-01 v 10.15.30.png", "image/png", d, 1),
        generic: safeUploadName("image.png", "image/png", d, 2),
        nameless: safeUploadName("", "image/png", d, 3),
        no_ext: safeUploadName("scan", "application/pdf", d, 4),
      }));
    """)
    server_re = r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,199}$"
    import re

    for name in out.values():
        assert re.match(server_re, name), f"{name!r} would be rejected by the upload endpoint"
    # The stamp + sequence are what keep two pastes of the browser's generic
    # "image.png" from overwriting each other in the workspace.
    assert out["generic"] == "pasted-20260901-101530-2.png"
    assert out["nameless"].endswith(".png")
    assert out["czech"].startswith("Sn_mek_obrazovky")
    # No extension in the name → taken from the mime type.
    assert out["no_ext"] == "scan-20260901-101530-4.pdf"


def test_two_pastes_in_the_same_second_get_different_names():
    out = _run("""
      const { safeUploadName } = ChatAttachments._pure;
      const d = new Date(2026, 8, 1, 10, 15, 30);
      console.log(JSON.stringify([
        safeUploadName("image.png", "image/png", d, 1),
        safeUploadName("image.png", "image/png", d, 2),
      ]));
    """)
    assert out[0] != out[1]


def test_kind_routes_data_files_away_from_document():
    """A pasted CSV sent as kind=document is a 415 — ``text/csv`` is not in the
    document allowlist. Route by extension first."""
    out = _run("""
      const { kindFor } = ChatAttachments._pure;
      console.log(JSON.stringify({
        png: kindFor("shot.png", "image/png"),
        no_mime: kindFor("shot.PNG", ""),
        pdf: kindFor("spec.pdf", "application/pdf"),
        csv: kindFor("rows.csv", "text/csv"),
        xlsx: kindFor("book.xlsx", "application/vnd.ms-excel"),
      }));
    """)
    assert out == {"png": "image", "no_mime": "image", "pdf": "document", "csv": "data", "xlsx": "data"}


# ---------------------------------------------------------------------------
# What the turn actually sends
# ---------------------------------------------------------------------------


def test_message_names_the_path_and_keeps_the_user_text():
    out = _run("""
      const { composeText } = ChatAttachments._pure;
      console.log(JSON.stringify({
        with_text: composeText("what is this?", [{ kind: "image", path: "uploads/a.png" }]),
        no_text: composeText("", [{ kind: "image", path: "uploads/a.png" }]),
        two: composeText("hi", [
          { kind: "image", path: "uploads/a.png" },
          { kind: "document", path: "uploads/b.pdf" },
        ]),
      }));
    """)
    assert out["with_text"].startswith("what is this?")
    assert "uploads/a.png" in out["with_text"]
    # A screenshot with no words is a complete message.
    assert out["no_text"].strip().startswith("[Attached image:")
    assert out["two"].count("[Attached") == 2
    assert "uploads/b.pdf" in out["two"]


# ---------------------------------------------------------------------------
# The paste gesture end to end
# ---------------------------------------------------------------------------


def test_pasted_image_uploads_and_becomes_a_ready_attachment():
    out = _run("""
      (async () => {
        const prevented = paste([png]);
        const taken = ChatAttachments.take();
        const { ready, failed } = await ChatAttachments.settle(taken);
        console.log(JSON.stringify({
          prevented,
          calls,
          chips: strip.kids.length,
          stripHiddenAfterTake: strip.hidden,
          ready: ready.map((r) => r.path),
          failed: failed.length,
          text: ChatAttachments.composeText("look", ready),
        }));
      })();
    """)
    assert out["prevented"] is True, "a file-only clipboard must not also paste"
    assert len(out["calls"]) == 1
    assert out["calls"][0]["url"] == "/api/chat/uploads"
    assert out["calls"][0]["kind"] == "image"
    assert out["calls"][0]["filename"].startswith("pasted-")
    assert out["failed"] == 0
    assert out["ready"][0].startswith("uploads/pasted-")
    assert out["ready"][0] in out["text"]
    # take() empties the strip in the same tick the composer clears.
    assert out["stripHiddenAfterTake"] is True


# ---------------------------------------------------------------------------
# delivery_warning — a file too big for a running engine sandbox (TEAG-95)
# ---------------------------------------------------------------------------


def test_delivery_warning_from_server_renders_next_to_the_chip():
    """The server (app/api/chat_uploads.py) decided this file cannot reach an
    already-running engine-backed sandbox and said so in the response; the
    client must show it BEFORE the message is sent, not leave the only
    surface to the agent's own after-the-fact note."""
    out = _run("""
      (async () => {
        _uploadDeliveryWarning = "This file is larger than 640 KB. If you're "
          + "adding it to a conversation that's already running, it can't "
          + "reach the sandbox there — start a new conversation to use it.";
        paste([png]);
        const taken = ChatAttachments.take();
        await ChatAttachments.settle(taken);
        ChatAttachments.restore(taken);
        const note = strip.kids.find((k) => k.className === "cloud-chat-attachment-delivery-warning");
        console.log(JSON.stringify({
          chips: strip.kids.length,
          noteText: note ? note.textContent : null,
        }));
      })();
    """)
    assert out["chips"] == 2, "the chip and its warning note are both in the strip"
    assert out["noteText"] == (
        "This file is larger than 640 KB. If you're adding it to a conversation "
        "that's already running, it can't reach the sandbox there — start a "
        "new conversation to use it."
    )


def test_a_send_that_beats_the_upload_still_shows_the_delivery_warning():
    """Devin Review on #2697: submit takes the chips synchronously, so a
    warning that lands after take() had no strip to render into and the turn
    went out silently. settle() now says it, once, before the send."""
    out = _run("""
      (async () => {
        _uploadDeliveryWarning = "This file is larger than 640 KB. Start a new conversation to use it.";
        paste([png]);
        const taken = ChatAttachments.take();       // the send beat the upload
        const { ready } = await ChatAttachments.settle(taken);
        console.log(JSON.stringify({ ready: ready.length, toasts }));
      })();
    """)
    assert out["ready"] == 1
    assert [t for t in out["toasts"] if t[1] == "warn"] == [
        ["This file is larger than 640 KB. Start a new conversation to use it.", "warn"]
    ], out["toasts"]


def test_a_warning_already_shown_under_the_chip_is_not_toasted_again():
    """The common order — the upload finished, the note rendered under the
    chip, the reader saw it, then pressed send — must not repeat it."""
    out = _run("""
      (async () => {
        _uploadDeliveryWarning = "This file is larger than 640 KB. Start a new conversation to use it.";
        paste([png]);
        let tries = 0;
        while (!strip.kids.some((k) => k.className === "cloud-chat-attachment-delivery-warning") && tries++ < 50) {
          await new Promise((r) => setTimeout(r, 1));
        }
        const shown = strip.kids.some((k) => k.className === "cloud-chat-attachment-delivery-warning");
        const taken = ChatAttachments.take();
        await ChatAttachments.settle(taken);
        console.log(JSON.stringify({ shown, toasts }));
      })();
    """)
    assert out["shown"] is True, "precondition: the note rendered under the chip before the send"
    assert [t for t in out["toasts"] if t[1] == "warn"] == [], out["toasts"]


def test_no_delivery_warning_note_for_an_ordinary_upload():
    """The common case — a small file, or the docker provider — renders no
    note; `delivery_warning` is additive and absent by default."""
    out = _run("""
      (async () => {
        paste([png]);
        const taken = ChatAttachments.take();
        await ChatAttachments.settle(taken);
        ChatAttachments.restore(taken);
        console.log(JSON.stringify({
          chips: strip.kids.length,
          hasNote: strip.kids.some((k) => k.className === "cloud-chat-attachment-delivery-warning"),
        }));
      })();
    """)
    assert out["chips"] == 1
    assert out["hasNote"] is False


def test_clipboard_carrying_text_too_keeps_the_text():
    """Copying an image WITH its caption must not eat the caption — the files
    attach and the default paste still runs."""
    out = _run("""
      (async () => {
        const prevented = paste([png], "the caption");
        // `_upload` now resolves the chat_id (TEAG-212) before it uploads —
        // an extra microtask hop the synchronous read below would otherwise
        // beat, seeing `calls` still empty (#2869, round 4).
        await ChatAttachments.settle(ChatAttachments.take());
        console.log(JSON.stringify({ prevented, calls: calls.length }));
      })();
    """)
    assert out["prevented"] is False
    assert out["calls"] == 1


def test_paste_into_another_field_or_an_open_dialog_is_left_alone():
    out = _run("""
      const other = _mkEl("input");
      other.tagName = "INPUT";
      const a = paste([png], "", other);
      const inDialog = calls.length;
      _overlayOpen = true;
      const b = paste([png], "", document.body);
      console.log(JSON.stringify({ a, b, afterField: inDialog, afterOverlay: calls.length }));
    """)
    assert out["afterField"] == 0, "a paste into another input is a paste into that input"
    assert out["afterOverlay"] == 0, "the upload dialog has its own drop zone"


def test_failed_upload_is_reported_and_never_silently_named_in_the_message():
    out = _run("""
      (async () => {
        _uploadStatus = 413;
        paste([png]);
        const { ready, failed } = await ChatAttachments.settle(ChatAttachments.take());
        console.log(JSON.stringify({
          ready: ready.length,
          failed: failed.length,
          toasts: toasts.map((t) => t[1]),
          text: ChatAttachments.composeText("look", ready),
        }));
      })();
    """)
    assert out["ready"] == 0
    assert out["failed"] == 1
    # An oversized file is a caution the reader can act on (pick a smaller
    # file), never the "something is broken" red a genuine fault gets.
    assert "warn" in out["toasts"]
    # The agent is never pointed at a file that is not there.
    assert out["text"] == "look"


def test_rejected_content_type_shows_the_servers_real_reason():
    """#2492: a 415 used to render a fixed "that file type can't be
    attached" with no reason and no accepted list — indistinguishable from
    every other refusal. The endpoint's own detail already names the
    rejected content type and lists what IS accepted; the client must show
    THAT, not a hardcoded stand-in that goes stale the moment the allowlist
    changes (as the old one did the moment pptx/rtf were added)."""
    out = _run("""
      (async () => {
        _uploadStatus = 415;
        _uploadDetail = "Content type 'application/x-msdownload' is not allowed for "
          + "kind='document'. Accepted for kind='document': doc, docx, md, pdf, pptx, "
          + "rtf, txt. Rename the file or choose the correct kind.";
        paste([png]);
        const { ready, failed } = await ChatAttachments.settle(ChatAttachments.take());
        console.log(JSON.stringify({
          ready: ready.length,
          failed: failed.length,
          toasts: toasts.map((t) => t[0]),
        }));
      })();
    """)
    assert out["ready"] == 0
    assert out["failed"] == 1
    assert len(out["toasts"]) == 1
    shown = out["toasts"][0]
    assert "application/x-msdownload" in shown, f"reason missing from: {shown!r}"
    assert "pptx" in shown, f"accepted list missing from: {shown!r}"
    assert "can't be attached to a chat" not in shown, "stale hardcoded copy is back"


def test_restore_puts_the_attachments_back_when_the_send_never_started():
    """The composer hands the text back when the chat backend is down; what was
    attached belongs to the same retry."""
    out = _run("""
      paste([png]);
      const taken = ChatAttachments.take();
      const empty = ChatAttachments.count();
      ChatAttachments.restore(taken);
      console.log(JSON.stringify({ empty, back: ChatAttachments.count(), chips: strip.kids.length }));
    """)
    assert out["empty"] == 0
    assert out["back"] == 1
    assert out["chips"] == 1


# ---------------------------------------------------------------------------
# addUploaded — the "+" menu dialogs register a chip for a file they already
# uploaded themselves (TEAG-211)
# ---------------------------------------------------------------------------


def test_add_uploaded_pins_a_chip_and_feeds_the_next_send():
    """The Data/Image/Document dialogs build their own FormData (extra fields
    the paste path never sends) and POST it themselves — `addUploaded` is the
    strip-side half of `add()` without a re-upload: it pins a ready chip for a
    file that already made it to the server, so the dialog's success is not
    just a toast that vanishes."""
    out = _run("""
      (async () => {
        const ok = ChatAttachments.addUploaded({
          uploadName: "deck-20260924-0.pptx",
          path: "uploads/deck-20260924-0.pptx",
          kind: "document",
        });
        const taken = ChatAttachments.take();
        const { ready, failed } = await ChatAttachments.settle(taken);
        console.log(JSON.stringify({
          ok,
          chipsBeforeTake: 1,
          ready: ready.map((r) => r.path),
          failed: failed.length,
          text: ChatAttachments.composeText("summarize this", ready),
        }));
      })();
    """)
    assert out["ok"] is True
    assert out["ready"] == ["uploads/deck-20260924-0.pptx"]
    assert out["failed"] == 0
    assert "uploads/deck-20260924-0.pptx" in out["text"]


def test_add_uploaded_renders_a_chip_immediately_no_upload_in_flight():
    out = _run("""
      ChatAttachments.addUploaded({ uploadName: "q1.csv", path: "uploads/q1.csv", kind: "data" });
      console.log(JSON.stringify({ chips: strip.kids.length, stripHidden: strip.hidden, calls }));
    """)
    assert out["chips"] == 1
    assert out["stripHidden"] is False
    assert out["calls"] == [], "addUploaded must not re-upload — the file is already on the server"


def test_add_uploaded_respects_the_attachment_cap():
    out = _run("""
      let last = true;
      for (let i = 0; i < 9; i++) {
        last = ChatAttachments.addUploaded({ uploadName: `f${i}.csv`, path: `uploads/f${i}.csv`, kind: "data" });
      }
      console.log(JSON.stringify({ last, count: ChatAttachments.count(), toasts }));
    """)
    assert out["last"] is False
    assert out["count"] == 8
    assert out["toasts"], "the reader should learn why the 9th chip never appeared"


def test_add_uploaded_delivery_warning_renders_but_does_not_double_toast():
    """The dialog already showed the delivery_warning as its own toast before
    calling addUploaded — settle()'s "late warning" toast must not repeat it."""
    out = _run("""
      (async () => {
        ChatAttachments.addUploaded({
          uploadName: "big.pdf", path: "uploads/big.pdf", kind: "document",
          deliveryWarning: "Too large to reach the running sandbox mid-conversation.",
        });
        const chipsRightAfter = strip.kids.length;
        const taken = ChatAttachments.take();
        await ChatAttachments.settle(taken);
        console.log(JSON.stringify({ chipsRightAfter, toasts }));
      })();
    """)
    assert out["chipsRightAfter"] == 2, "the chip plus its delivery-warning note under it"
    assert out["toasts"] == [], "no duplicate toast — the dialog already showed this one"


def test_refuse_if_co_drive_mirrors_the_paste_refusal():
    """The "+" menu dialogs call this before uploading — a co-drive sandbox
    never mounts the personal workspace `/api/chat/uploads` writes to, so an
    upload that proceeded anyway would leave the outgoing message pointing
    the agent at a path it cannot open. The paste/drop path already refused
    this; the dialogs had no copy of the guard."""
    out = _run("""
      ChatAttachments.setCoDrive(true);
      const duringRefused = ChatAttachments.refuseIfCoDrive();
      const saidDuring = toasts.map((t) => t[0]).join(" ");
      ChatAttachments.setCoDrive(false);
      const afterRefused = ChatAttachments.refuseIfCoDrive();
      console.log(JSON.stringify({ duringRefused, saidDuring, afterRefused }));
    """)
    assert out["duringRefused"] is True
    assert "co-drive" in out["saidDuring"]
    assert out["afterRefused"] is False


def test_refuse_if_full_checks_capacity_before_a_dialog_uploads():
    """The "+" menu dialogs call this BEFORE posting a file, not just relying
    on `addUploaded`'s own cap check — by the time that runs the file is
    already saved server-side and the dialog has already closed on a success
    toast, so a refusal at that point reads as "it worked" while the chip
    silently never lands."""
    out = _run("""
      for (let i = 0; i < 8; i++) {
        ChatAttachments.addUploaded({ uploadName: `f${i}.csv`, path: `uploads/f${i}.csv`, kind: "data" });
      }
      const full = ChatAttachments.refuseIfFull();
      const said = toasts.map((t) => t[0]).join(" ");
      console.log(JSON.stringify({ full, said, count: ChatAttachments.count() }));
    """)
    assert out["full"] is True
    assert out["count"] == 8, "refuseIfFull must not itself add or remove a chip"
    assert "8 attachments" in out["said"]


def test_refuse_if_full_is_false_with_room_to_spare():
    out = _run("""
      console.log(JSON.stringify({ full: ChatAttachments.refuseIfFull(), toasts }));
    """)
    assert out["full"] is False
    assert out["toasts"] == []


def test_oversized_paste_never_reaches_the_wire():
    """The substantive claim is `calls == 0` — nothing is uploaded.

    The toast is a `warn`, not an `error`: a file over the limit is a stated
    cap with an obvious next step, not a fault. Every such message used to be
    red, which is what taught readers to distrust the product over things it
    handled correctly (see tests/test_notice_component_contract.py)."""
    out = _run("""
      paste([{ name: "huge.png", type: "image/png", size: 21 * 1024 * 1024 }]);
      console.log(JSON.stringify({ calls: calls.length, toasts: toasts.map((t) => t[1]) }));
    """)
    assert out["calls"] == 0
    assert out["toasts"] == ["warn"], "the reader must still be told, just not alarmed"


def test_a_co_drive_session_refuses_the_paste_instead_of_half_doing_it():
    """A co-session runs in an ephemeral sandbox with NO link to any personal
    workspace (SR-6). The upload would succeed and the path would then be
    unopenable — so the paste is refused with a reason, not accepted."""
    out = _run("""
      (async () => {
        ChatAttachments.setCoDrive(true);
        paste([png]);
        const during = calls.length;
        ChatAttachments.setCoDrive(false);
        paste([png]);
        // `_upload` now resolves the chat_id (TEAG-212) before it uploads —
        // an extra microtask hop the synchronous read below would otherwise
        // beat, seeing `calls` still empty (#2869, round 4).
        await ChatAttachments.settle(ChatAttachments.take());
        console.log(JSON.stringify({
          during,
          after: calls.length,
          said: toasts.map((t) => t[0]).join(" "),
        }));
      })();
    """)
    assert out["during"] == 0
    assert out["after"] == 1, "leaving co-drive must restore the paste path"
    assert "co-drive" in out["said"]


def test_the_participants_frame_is_what_sets_co_drive():
    """``participant_emails`` is empty for a solo session, so a non-empty
    roster IS the co-drive signal — the same test renderCoPresence makes."""
    js = _read(CHAT_JS)
    block = js[js.index('case "session_participants":') : js.index('case "full_refresh":')]
    assert "ChatAttachments.setCoDrive((frame.participants || []).length > 0)" in block


# ---------------------------------------------------------------------------
# Wiring that has no runtime test (the page has to carry the strip)
# ---------------------------------------------------------------------------


def test_composer_carries_the_attachment_strip_and_its_styles():
    html = _read(CHAT_HTML)
    assert 'id="chat-attachments"' in html
    # ABOVE the pill: .cloud-chat-composer is a fixed-height flex row whose
    # geometry the send button is aligned against.
    assert html.index('id="chat-attachments"') < html.index('<div class="cloud-chat-composer">')
    css = _read(CHAT_CSS)
    assert ".cloud-chat-attachments {" in css
    assert ".cloud-chat-attachment-remove:focus-visible {" in css, "chips must keep a visible focus ring"


def test_submit_takes_settles_and_restores_attachments():
    """The three seams in ``submitUserMessage``: taken with the text, settled
    before the bubble renders, handed back when the turn never starts."""
    js = _read(CHAT_JS)
    body = js[js.index("async function submitUserMessage(") : js.index("/** Resize the composer textarea")]
    assert "ChatAttachments.take()" in body
    assert "ChatAttachments.settle(pendingAttachments)" in body
    # Handed back to the reader NOT into the strip (the next message's) but on
    # the not-sent row the failed submit becomes, whose Resend hands them in
    # again (#3028).
    assert "ChatAttachments.restore(pendingAttachments)" not in body
    assert "attachments: pendingAttachments" in body
    assert "_resendAttachments.get(submitId)" in body
    # The composed text is what renders and what is sent — not a hidden
    # instruction the reader cannot see.
    assert body.index("ChatAttachments.settle") < body.index('renderMessage({ role: "user"')


# ---------------------------------------------------------------------------
# The "+" menu dialogs share the paste path's filename derivation (#2184)
# ---------------------------------------------------------------------------


def test_dialog_upload_name_survives_the_server_filename_rule():
    """The reported file: a 2.8 MB PDF called "AI Value Backlog_Report_v1.pdf".

    Pasting it worked; picking it in *Add Image/Document* was refused with
    "contains disallowed characters", because the dialog forwarded the OS's
    name while the paste path rebuilt it. ``uploadName`` is that derivation,
    made reachable from outside the paste path.
    """
    out = _run("""
      const f = { name: "AI Value Backlog_Report_v1.pdf", type: "application/pdf" };
      const d = new Date(2026, 8, 1, 10, 15, 30);
      console.log(JSON.stringify({
        reported: ChatAttachments.uploadName(f, d),
        czech_doc: ChatAttachments.uploadName(
          { name: "Výroční zpráva 2026.pdf", type: "application/pdf" }, d),
        again: ChatAttachments.uploadName(f, d),
      }));
    """)
    import re

    server_re = r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,199}$"
    for label, name in out.items():
        assert re.match(server_re, name), f"{label}={name!r} would be rejected by the endpoint"
    assert out["reported"].startswith("AI_Value_Backlog_Report_v1-")
    assert out["reported"].endswith(".pdf")
    # Same file picked twice in one second must not overwrite itself, and the
    # counter is shared with the paste path rather than a second one.
    assert out["reported"] != out["again"]


def test_chat_upload_dialogs_bind_the_sanitized_name():
    """A static guard, because the failure mode is a silent omission.

    ``fd.append("file", f)`` and ``fd.append("file", f, name)`` are both valid
    JavaScript; the first one sends the OS's filename and re-opens #2184. Only
    the two dialogs that POST to /api/chat/uploads are covered — the store
    dialog posts to /api/store/entities, which takes ``Path(filename).name``
    without an ASCII rule and re-sends the same original name for its preview
    and create steps (app/api/store.py), so renaming there would break a
    pairing for no gain.

    The bound name is a variable (``uploadName``), not the inline
    ``ChatAttachments.uploadName(...)`` call, because TEAG-211 also needs it
    to register the composer chip (``ChatAttachments.addUploaded``) — so the
    guard traces the third argument back to its own assignment instead of
    requiring it inline.
    """
    import re

    js = _read(CHAT_JS)
    appends = re.findall(r'\.append\("file", (_\w+), (\w+)\)', js)
    bound = dict(appends)
    assert "_dataFile" in bound and "_mediaFile" in bound, f"upload call sites moved: {bound}"
    # Variable names can repeat across the two dialogs' own scopes (both are
    # called ``uploadName``), so this checks the ASSIGNMENT exists for each
    # file variable rather than building one global name -> file map.
    for var in ("_dataFile", "_mediaFile"):
        third_arg = bound[var]
        assignment = f"const {third_arg} = ChatAttachments.uploadName({var})"
        assert assignment in js, (
            f'fd.append("file", {var}, {third_arg}) must bind a name sanitized by '
            f"ChatAttachments.uploadName({var}) — a space in the OS name is a 400 (#2184)"
        )


# ---------------------------------------------------------------------------
# The drop gesture — the same destination, for a file that is on disk
# ---------------------------------------------------------------------------


def test_dropped_file_uploads_and_becomes_a_ready_attachment():
    """Dragging a screenshot onto the conversation is the other half of the
    gesture Cmd-V answers. It lands in the same strip, by the same upload."""
    out = _run("""
      (async () => {
        const { prevented } = drag("drop", [png]);
        const { ready } = await ChatAttachments.settle(ChatAttachments.take());
        console.log(JSON.stringify({
          prevented,
          calls,
          chips: ready.length,
          path: ready.length ? ready[0].path : null,
        }));
      })();
    """)
    assert out["prevented"] is True, "an un-prevented drop navigates away from the conversation"
    assert len(out["calls"]) == 1
    assert out["calls"][0]["url"] == "/api/chat/uploads"
    assert out["calls"][0]["kind"] == "image"
    assert out["path"].startswith("uploads/pasted-")


def test_dragover_permits_the_drop_and_marks_the_composer():
    """Two claims in one gesture: without ``preventDefault`` on dragover the
    drop event never fires at all, and the reader needs to see that the
    composer is the thing about to receive the file."""
    out = _run("""
      const enter = drag("dragenter", [png]);
      const over = drag("dragover", [png]);
      console.log(JSON.stringify({
        overPrevented: over.prevented,
        dropEffect: over.dropEffect,
        markedWhileOver: form.classList.contains("is-dragover"),
        markedAfterLeave: (drag("dragleave", [png]), form.classList.contains("is-dragover")),
        markedAfterDrop: (drag("dragenter", [png]), drag("drop", [png]),
                          form.classList.contains("is-dragover")),
      }));
    """)
    assert out["overPrevented"] is True
    assert out["dropEffect"] == "copy", "without it the cursor says 'move', and some sources refuse"
    assert out["markedWhileOver"] is True
    assert out["markedAfterLeave"] is False
    assert out["markedAfterDrop"] is False, "the highlight must not outlive the drop"


def test_dragging_text_is_left_to_the_browser():
    """Dragging a selection into the composer is a real editing gesture. Only
    a drag that carries FILES is an attachment."""
    out = _run("""
      const over = drag("dragover", [], { types: ["text/plain"] });
      const dropped = drag("drop", [], { types: ["text/plain"] });
      console.log(JSON.stringify({
        over: over.prevented,
        drop: dropped.prevented,
        calls: calls.length,
        marked: form.classList.contains("is-dragover"),
      }));
    """)
    assert out["over"] is False
    assert out["drop"] is False, "preventing it would break dropping text into the textarea"
    assert out["calls"] == 0
    assert out["marked"] is False


def test_a_drop_the_composer_will_not_take_still_never_navigates():
    """While an upload dialog is open the drop belongs to its own zone. The
    page-level handler still cancels the browser's default, because the
    default is 'leave this conversation and open the file'."""
    out = _run("""
      _overlayOpen = true;
      const { prevented } = drag("drop", [png]);
      console.log(JSON.stringify({ prevented, calls: calls.length }));
    """)
    assert out["prevented"] is True
    assert out["calls"] == 0, "the dialog's own drop zone owns that drop"


def test_a_promised_file_that_never_arrives_lands_as_a_url_not_a_navigation():
    """An image dragged out of another PAGE announces ``Files`` next to
    ``text/uri-list``, and the file behind it is a promise the browser may
    decline to keep. What happens then depends on WHERE it was dropped, because
    the browser's own default does two different things: a text field inserts
    the URL, everything else NAVIGATES to it and the conversation is gone.

    So the default is left to run only over a text field. Over the transcript
    or the page background the drop is cancelled and the URL is placed in the
    composer by hand — which is what dropping it on the conversation meant."""
    out = _run("""
      const uri = {
        "text/uri-list": ["# a comment line", "https://example.com/pic.png"].join("\\n"),
        "text/plain": "https://example.com/pic.png",
      };
      const types = ["Files", "text/uri-list", "text/html"];
      const onTextarea = drag("drop", [], { types, data: uri, target: input });
      const handedBack = { prevented: onTextarea.prevented, value: input.value };
      const onPage = drag("drop", [], { types, data: uri, target: document.body });
      console.log(JSON.stringify({
        handedBack,
        onPage: onPage.prevented,
        value: input.value,
        calls: calls.length,
        marked: form.classList.contains("is-dragover"),
      }));
    """)
    assert out["handedBack"]["prevented"] is False, "over a text field the browser's own insert is the useful default"
    assert out["handedBack"]["value"] == "", "and it must not be done twice"
    assert out["onPage"] is True, "elsewhere the default navigates away from the conversation"
    # The comment line in a text/uri-list is not the URL (RFC 2483).
    assert out["value"] == "https://example.com/pic.png"
    assert out["calls"] == 0
    assert out["marked"] is False


def test_a_url_drop_while_an_upload_dialog_is_open_is_only_cancelled():
    """The dialog owns every drop inside it. Cancelling still matters — the
    default is a navigation, or a URL typed into the dialog's own table-name
    field — but nothing is inserted into the composer behind it.

    The dialog's question is asked FIRST, before "is the browser's default safe
    on this target": the dialog's fields ARE text inputs, so the safe-target
    answer would hand the browser exactly the drop the dialog flow excludes."""
    out = _run("""
      _overlayOpen = true;
      const dialogField = _mkEl("input");
      dialogField.tagName = "INPUT";
      const uri = { "text/uri-list": "https://example.com/pic.png" };
      const onBackdrop = drag("drop", [], { types: ["Files", "text/uri-list"], data: uri });
      const onDialogInput = drag("drop", [], {
        types: ["Files", "text/uri-list"], data: uri, target: dialogField,
      });
      console.log(JSON.stringify({
        onBackdrop: onBackdrop.prevented,
        onDialogInput: onDialogInput.prevented,
        value: input.value,
        calls: calls.length,
      }));
    """)
    assert out["onBackdrop"] is True
    assert out["onDialogInput"] is True, "a text field inside the dialog is still the dialog's"
    assert out["value"] == ""
    assert out["calls"] == 0


def test_a_dropped_url_tells_the_composer_it_changed():
    """Assigning ``value`` fires nothing, and the composer's ``input`` listener
    is what ends prompt-history browsing, resizes the box and re-reads the
    slash menu. Without the event a URL dropped while "/" was open leaves the
    menu on screen and the next ArrowUp overwrites the URL."""
    out = _run("""
      drag("drop", [], {
        types: ["Files", "text/uri-list"],
        data: { "text/uri-list": "https://example.com/pic.png" },
      });
      console.log(JSON.stringify({ value: input.value, events: composerInputEvents }));
    """)
    assert out["value"] == "https://example.com/pic.png"
    assert out["events"] == ["input"]


def test_a_web_image_that_does_deliver_bytes_is_attached():
    """The same mixed transfer WITH a file behind it: an attached image is what
    the gesture means, and the agent can open a file where it cannot open a
    URL."""
    out = _run("""
      (async () => {
        const { prevented } = drag("drop", [png], { types: ["Files", "text/uri-list", "text/html"] });
        const { ready } = await ChatAttachments.settle(ChatAttachments.take());
        console.log(JSON.stringify({ prevented, calls: calls.length, ready: ready.length }));
      })();
    """)
    assert out["prevented"] is True
    assert out["calls"] == 1
    assert out["ready"] == 1


def test_drop_in_a_co_drive_session_is_refused_with_the_same_reason_as_paste():
    out = _run("""
      (async () => {
        ChatAttachments.setCoDrive(true);
        drag("drop", [png]);
        const during = calls.length;
        ChatAttachments.setCoDrive(false);
        drag("drop", [png]);
        // `_upload` now resolves the chat_id (TEAG-212) before it uploads —
        // an extra microtask hop the synchronous read below would otherwise
        // beat, seeing `calls` still empty (#2869, round 4).
        await ChatAttachments.settle(ChatAttachments.take());
        console.log(JSON.stringify({
          during,
          after: calls.length,
          said: toasts.map((t) => t[0]).join(" "),
        }));
      })();
    """)
    assert out["during"] == 0
    assert out["after"] == 1
    assert "co-drive" in out["said"]


def test_the_composer_shows_a_drop_target():
    css = _read(CHAT_CSS)
    assert ".cloud-chat-form.is-dragover .cloud-chat-composer {" in css


def test_switching_to_a_different_live_chat_drops_the_strip():
    """A chip parked in chat A is scoped, server-side, to A's chat_id — if it
    is still in the shared composer strip after switching to a DIFFERENT
    live chat B, sending it there names a path B's sandbox can never open
    (#2869, round 2)."""
    out = _run("""
      ChatAttachments.setChatId("chat-a");
      drag("drop", [png]);
      const before = ChatAttachments.count();
      ChatAttachments.setChatId("chat-b");
      console.log(JSON.stringify({
        before,
        after: ChatAttachments.count(),
        said: toasts.map((t) => t[0]).join(" "),
      }));
    """)
    assert out["before"] == 1
    assert out["after"] == 0
    assert "left behind" in out["said"]


def test_the_first_ever_chat_id_assignment_keeps_the_strip():
    """`_ensureUploadChatId` creates the FIRST session out of the very
    upload already sitting in the strip — `_chatId` going from null to a
    real id is that assignment, not a switch, and must never clear the item
    that triggered it."""
    out = _run("""
      drag("drop", [png]);
      const before = ChatAttachments.count();
      ChatAttachments.setChatId("chat-new");
      console.log(JSON.stringify({ before, after: ChatAttachments.count() }));
    """)
    assert out["before"] == 1
    assert out["after"] == 1


def test_clearing_the_chat_drops_the_strip_too():
    """A delete or a failed chat creation calls `setChatId(null)` — the next
    chat then goes from `null` to a real id, which the first-ever-assignment
    exemption would otherwise treat as exempt and let the old chip survive
    into a conversation it was never scoped to (#2869, round 4)."""
    out = _run("""
      ChatAttachments.setChatId("chat-a");
      drag("drop", [png]);
      const before = ChatAttachments.count();
      ChatAttachments.setChatId(null);
      const afterClear = ChatAttachments.count();
      ChatAttachments.setChatId("chat-b");
      console.log(JSON.stringify({ before, afterClear, after: ChatAttachments.count() }));
    """)
    assert out["before"] == 1
    assert out["afterClear"] == 0
    assert out["after"] == 0


def test_reconnecting_to_the_same_chat_keeps_the_strip():
    """`openSession` re-enters on every socket reconnect for the CURRENT
    chat, not only on an actual switch — `setChatId` called again with the
    SAME id must be a no-op."""
    out = _run("""
      ChatAttachments.setChatId("chat-a");
      drag("drop", [png]);
      const before = ChatAttachments.count();
      ChatAttachments.setChatId("chat-a");
      console.log(JSON.stringify({ before, after: ChatAttachments.count() }));
    """)
    assert out["before"] == 1
    assert out["after"] == 1
