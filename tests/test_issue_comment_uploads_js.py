"""The browser half of attaching a file to a comment (`js/issue_pages.js`).

Three things are worth testing here and they are tested three different ways.

**The strip is BEHAVIOURAL**, driven the way `tests/test_issue_markdown_
rendering.py` drives the comment renderer: the shipped source is loaded into
node against a small stand-in for the handful of DOM calls it makes, the strip
is built, and the node tree is serialized to JSON. A grep can tell you the
word `createElement` appears; it cannot tell you a filename never reaches an
`href` as markup.

**The caps are PARITY.** Three numbers and one allowlist exist on both sides
of the wire — the browser has to refuse a file before spending a 3 MB request
on it, and the server has to refuse it whatever the browser did. Each is
asserted against its Python original rather than against a literal, because a
literal here would agree with itself for ever.

**The paste rule is SOURCE-SHAPE**, and that is a deliberate concession. The
question "does a capture-phase listener on `.iss-reply` see a paste into
CodeMirror's contenteditable?" cannot be answered without a real browser and a
real clipboard, and this repo carries no jsdom. It was answered in Chromium
against the real page before any of this was written — the editor mounts
inside `.iss-reply`, not in a shadow root; a file paste arrives on `.cm-line`
with `clipboardData.files.length === 1`; a text paste arrives with `0` and
still reaches the editor; and with the bundle blocked the same one listener
sees both shapes on the plain textarea. What is left for a test is the rule
that measurement makes load-bearing: `preventDefault` fires only when a file
is actually there, and `getData` is never called.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.test_issue_markdown_rendering import (
    DOM_SHIM,
    _code_only,
    _declaration_source,
    _function_source,
    _node_run,
    elements,
    text_of,
    walk,
)

ROOT = Path(__file__).resolve().parents[1]
PAGES_JS = ROOT / "app" / "web" / "static" / "js" / "issue_pages.js"
DRAWER = ROOT / "app" / "web" / "templates" / "_issue_detail_drawer.html"


def _render_uploads(comment: dict) -> dict | None:
    """The strip the SHIPPED `renderUploads` builds for one comment."""
    script = (
        DOM_SHIM
        + _declaration_source("\n  var INLINE_MEDIA_TYPES = {", "\n  };\n")
        + "".join(
            _function_source(name)
            for name in (
                "el",
                "isInlineImage",
                "uploadUrl",
                "removedFileNode",
                "uploadDeleteButton",
                "uploadNode",
                "renderUploads",
            )
        )
        + "\nvar out = renderUploads("
        + json.dumps(comment)
        + ");\nprocess.stdout.write(JSON.stringify(out === null ? null : tree(out)));\n"
    )
    return json.loads(_node_run(script))


def _upload(**over) -> dict:
    return {"id": "9f2c", "filename": "console.png", "media_type": "image/png", "size_bytes": 12, **over}


def _comment(*uploads) -> dict:
    return {"issue_id": "iss_1", "uploads": list(uploads)}


# ── The strip ─────────────────────────────────────────────────────────────


def test_a_comment_with_no_files_gets_no_strip():
    """Not an empty div: an element with nothing in it still takes the
    margin, and most comments in a thread carry no files at all."""
    assert _render_uploads(_comment()) is None
    assert _render_uploads({"issue_id": "iss_1"}) is None


def test_an_allowlisted_image_renders_as_a_picture():
    strip = _render_uploads(_comment(_upload()))
    (img,) = elements(strip, "img")
    assert img["attrs"]["src"] == "/api/issues/iss_1/uploads/9f2c"
    assert img["attrs"]["alt"] == "console.png", "a picture that fails to load must still say what it was"
    assert not elements(strip, "a")


def test_everything_else_renders_as_a_link_that_names_the_file():
    """Measured on the tracker side and true here for the same reason: a
    non-image drawn as a picture is a tile with no filename and no way to
    fetch what it stands for, which occupies the space where the answer
    should be."""
    strip = _render_uploads(_comment(_upload(filename="server.log", media_type="text/plain")))
    (link,) = elements(strip, "a")
    assert link["attrs"]["href"] == "/api/issues/iss_1/uploads/9f2c"
    assert link["attrs"]["download"] == "server.log"
    assert text_of(link) == "server.log"
    assert not elements(strip, "img")


def test_an_svg_is_a_link_and_never_a_picture():
    """`image/svg+xml` is deliberately absent from the allowlist on BOTH
    sides: an SVG is a document that can carry script. The serve route
    already refuses to type it inline; drawing it as an `<img>` here would
    ask the browser to render it anyway."""
    strip = _render_uploads(_comment(_upload(filename="logo.svg", media_type="image/svg+xml")))
    assert not elements(strip, "img")
    assert elements(strip, "a")


def test_a_media_type_in_a_different_case_is_still_an_image():
    strip = _render_uploads(_comment(_upload(media_type="IMAGE/PNG")))
    assert elements(strip, "img")


def test_a_missing_media_type_is_a_link_rather_than_a_broken_picture():
    strip = _render_uploads(_comment(_upload(media_type=None)))
    assert not elements(strip, "img")
    assert elements(strip, "a")


def test_a_file_with_no_name_still_renders_something_clickable():
    strip = _render_uploads(_comment(_upload(filename="", media_type="application/zip")))
    (link,) = elements(strip, "a")
    assert text_of(link) == "attachment"


def test_a_filename_is_TEXT_and_never_markup():
    """The name came off a person's own filesystem. `createElement` +
    `textContent` is what makes that a fact rather than a hope — the shim
    this runs against does not even implement `innerHTML`."""
    hostile = "<img src=x onerror=alert(1)>\"'.png"
    strip = _render_uploads(_comment(_upload(filename=hostile, media_type="application/zip")))
    (link,) = elements(strip, "a")
    assert text_of(link) == hostile
    assert not elements(strip, "img"), "the name must not become an element"


def test_several_files_all_render_in_order():
    strip = _render_uploads(
        _comment(
            _upload(id="a", filename="one.png"),
            _upload(id="b", filename="two.log", media_type="text/plain"),
            _upload(id="c", filename="three.png"),
        )
    )
    assert [n["tag"] for n in walk(strip) if n["tag"] in ("img", "a")] == ["img", "a", "img"]


def test_the_ids_are_url_encoded():
    """Neither value is caller-chosen today — the id is minted server-side and
    the issue id is `iss_<hex>` — and encoding them anyway costs nothing and
    does not depend on that staying true."""
    strip = _render_uploads({"issue_id": "iss/1", "uploads": [_upload(id="a b")]})
    (img,) = elements(strip, "img")
    assert img["attrs"]["src"] == "/api/issues/iss%2F1/uploads/a%20b"


# ── The caps, against their Python originals ──────────────────────────────


def _js_number(name: str) -> int:
    match = re.search(rf"\n  var {name} = (\d+);", PAGES_JS.read_text(encoding="utf-8"))
    assert match, f"{name} is not declared the way this guard reads it"
    return int(match.group(1))


def test_the_browser_and_the_server_agree_on_the_per_file_cap():
    """A cap that drifted LOW refuses files the server accepts; one that
    drifted HIGH spends a 3 MB upload to be told no."""
    from app.api.issues import _MAX_UPLOAD_BYTES

    assert _js_number("MAX_UPLOAD_BYTES") == _MAX_UPLOAD_BYTES


def test_the_browser_and_the_server_agree_on_the_per_comment_cap():
    from app.api.issues import _MAX_UPLOADS_PER_COMMENT

    assert _js_number("MAX_UPLOADS") == _MAX_UPLOADS_PER_COMMENT


def test_the_browser_sends_the_content_type_the_route_requires():
    """The one that is not a convenience: the route refuses anything else,
    and it is refusing it because that is what makes a CSRF token
    unnecessary."""
    from app.api.issues import _UPLOAD_CONTENT_TYPE

    src = PAGES_JS.read_text(encoding="utf-8")
    assert f'var UPLOAD_CONTENT_TYPE = "{_UPLOAD_CONTENT_TYPE}";' in src


def test_the_inline_allowlist_is_the_servers():
    """The strip's image-versus-link split and the serve route's
    inline-versus-download split are the same decision, so a type on one list
    and not the other renders a picture the server hands back as a
    download."""
    from app.api.issues import _INLINE_MEDIA_TYPES

    block = _declaration_source("\n  var INLINE_MEDIA_TYPES = {", "\n  };\n")
    assert set(re.findall(r'"([^"]+)":\s*1', block)) == set(_INLINE_MEDIA_TYPES)


# ── The paste rule ────────────────────────────────────────────────────────


def _paste_handler() -> str:
    src = _code_only(PAGES_JS.read_text(encoding="utf-8"))
    start = src.index('replyBox.addEventListener(\n      "paste"')
    return src[start : src.index('replyBox.addEventListener("dragover"', start)]


def test_the_paste_listener_is_registered_in_capture_phase_on_the_container():
    """Measured in Chromium: `issue_editor.js` mounts CodeMirror NEXT TO the
    textarea and hides it, so a listener on either one is correct in only one
    of the two states — while a capture-phase listener on `.iss-reply`, which
    wraps both, fires in both. That is what lets this feature leave
    `issue_editor.js` untouched."""
    handler = _paste_handler()
    assert handler.rstrip().endswith("true\n    );"), "the listener must be registered in CAPTURE phase"
    assert 'var replyBox = document.querySelector(".iss-reply");' in _code_only(PAGES_JS.read_text(encoding="utf-8"))


def test_preventDefault_fires_only_when_a_file_is_actually_there():
    """Getting this backwards breaks ordinary text pasting, which is the
    commonest thing anybody does in that box — and the box is a markdown
    editor whose whole point is that people type into it."""
    handler = _paste_handler()
    guard = handler.index("if (!data || !data.files || !data.files.length) return;")
    assert guard < handler.index("e.preventDefault();"), "the early return must come BEFORE preventDefault"


def test_the_paste_handler_never_reads_the_clipboard_as_html():
    """The rule `issue_editor.js`'s header argues for, written as a rule: a
    screenshot on the clipboard is a File blob, not markup, so reading
    `files` costs nothing that an HTML document model would. `getData` is
    what would reintroduce one."""
    assert "getData" not in _paste_handler()


def test_no_innerHTML_anywhere_in_the_page_script():
    """Restated here rather than left to the markdown suite, because this
    change adds three new node builders to the file (the strip, the chips and
    the repaint) and each of them handles a name a person chose."""
    assert "innerHTML" not in _code_only(PAGES_JS.read_text(encoding="utf-8"))


# ── The markup the picker needs before any script runs ────────────────────


def test_the_picker_is_in_the_TEMPLATE_not_built_by_javascript():
    """Same promise the plain textarea makes: the reply box works before the
    490 KB editor bundle resolves, and forever if it 404s. A picker built by
    script would be a decoration that can take the feature with it."""
    html = DRAWER.read_text(encoding="utf-8")
    assert 'id="iss-attach-input"' in html
    assert "multiple" in html
    assert 'id="iss-attach-chips"' in html
    # Inside `.iss-reply`, because that is the element the drop and paste
    # listeners are bound to.
    reply = html[html.index('<div class="iss-reply">') :]
    assert reply.index('id="iss-attach-input"') < reply.index("</div>\n      </div>")


# ── Ownership: a file belongs to one comment, and only that one ───────────
#
# All source-shape, for the reason the paste rule is: the state machine only
# exists inside a live drawer with a network behind it, and this repo carries
# no jsdom. Each assertion below pins the exact expression whose absence
# caused a real defect (Devin review, #2730), so a regression reads as the bug
# rather than as a style change.


def _source() -> str:
    return _code_only(PAGES_JS.read_text(encoding="utf-8"))


def test_attachment_count_counts_drafts_and_not_every_chip():
    """`pendingUploads.length` included chips already bound to an EARLIER
    comment and left in an error state. That over-promised the send (the
    server then waits for a file that will never arrive under this id) and,
    past five, pushed the number over `CommentCreate`'s `le=5` — a 422 that
    refuses the whole comment until the reporter clears stale chips by hand."""
    src = _source()
    assert "attachment_count: drafts.length," in src
    assert "attachment_count: pendingUploads.length" not in src


def test_the_per_comment_cap_is_measured_against_drafts():
    """Same reason from the other side: a chip still going up, or stuck, is
    already somebody else's file and must not spend the next comment's
    allowance."""
    assert "if (draftUploads().length >= MAX_UPLOADS)" in _source()


def test_the_files_are_claimed_before_they_are_uploaded():
    """`claimUploads` is what makes an entry stop being a draft. Without it a
    second Post counted the same files again and uploaded them to BOTH
    comments."""
    assert "uploadBatch(claimUploads(drafts, issueId, res.body, card))" in _source()


def test_a_failed_upload_can_be_retried_against_its_own_comment():
    """The design promises a retry on the failed chip alone. It has to go back
    to the comment the file was picked for — posting again would file it under
    different words."""
    src = _source()
    assert 'className: "iss-chip-retry"' in src
    assert "if (entry.commentId) {" in src, "only an entry that owns a comment may be retried"
    assert "uploadBatch([entry]);" in src


def test_the_retry_control_is_styled():
    """It appears in the error state, where it is the one useful control, so
    it must not inherit whatever the browser draws by default inside a themed
    chip."""
    css = (ROOT / "app" / "web" / "static" / "css" / "issue_pages.css").read_text(encoding="utf-8")
    assert ".iss-chip-retry {" in css


def test_removing_a_chip_aborts_a_request_already_in_flight():
    """Splicing alone took the chip off the screen and left the request
    running, so a file the reporter had just declined landed on the comment
    and appeared in the strip a moment later."""
    src = _source()
    assert "entry.controller.abort();" in src
    assert "signal: entry.controller ? entry.controller.signal : undefined," in src


def test_a_landed_file_is_appended_rather_than_re_rendering_the_card():
    """Re-rendering ran the markdown tokenizer over the whole body once per
    file and destroyed every image already in the strip — at the five-file cap
    five parses and ten image re-resolutions to show what one appended node
    shows."""
    src = _source()
    body = src[src.index("function uploadBatch(") : src.index("function submitComment(")]
    assert "appendUpload(entry.card, entry.issueId, res.body);" in body
    assert "renderComment(" not in body, "a landed file appends to the strip; it does not repaint the card"


# ── The ownership state machine, RUN rather than grepped ──────────────────
#
# The seven guards above pin the expressions whose absence caused a real
# defect, and a grep is the wrong tool for that job on its own: it passes as
# long as the string survives somewhere in the file. The state machine is
# pure JS — no clipboard, no DOM events, nothing the paste rule's concession
# was granted for — so it runs here for real, against the same `DOM_SHIM` the
# strip does, with `fetch` scripted and the two DOM-touching helpers stubbed.


def _run_uploads(script_body: str, responses: list[dict]) -> dict:
    """Drive the SHIPPED ownership functions in node and report the result.

    `renderChips` and `appendUpload` are stubbed rather than extracted: they
    are about drawing, they have their own coverage above, and pulling them in
    would drag the whole chip DOM into a test about who owns a file.
    `uploadOne` is scripted, which is the point — the entries' journey through
    `uploadBatch` is what is under test, not the request.
    """
    script = (
        DOM_SHIM
        + "var pendingUploads = [];\n"
        + "var uploadsReportId = 'iss_1';\n"
        + "var APPENDED = [];\n"
        + "function renderChips() {}\n"
        + "function appendUpload(card, issueId, upload) { APPENDED.push([card, issueId, upload.id]); }\n"
        + "function detailMessage(body, fallback) { return (body && body.detail) || fallback; }\n"
        + "var RESPONSES = "
        + json.dumps(responses)
        + ";\n"
        + "var SENT = [];\n"
        + "function uploadOne(entry) {\n"
        + "  SENT.push({ file: entry.file.name, issueId: entry.issueId, commentId: entry.commentId });\n"
        + "  var next = RESPONSES.shift() || { status: 201, body: { id: 'srv_' + SENT.length } };\n"
        + "  return next.reject ? Promise.reject(new Error('network')) : Promise.resolve(next);\n"
        + "}\n"
        + "".join(
            _function_source(name)
            for name in (
                "draftUploads",
                "releasePreview",
                "dropPendingUpload",
                "cancelPendingUpload",
                "claimUploads",
                "uploadBatch",
            )
        )
        + "\n(async function () {\n"
        + script_body
        + "\n})().then(function (out) { process.stdout.write(JSON.stringify(out)); });\n"
    )
    return json.loads(_node_run(script))


_PICK = """
  function pick(name) {
    var entry = { file: { name: name, type: "image/png" }, reportId: "iss_1", state: "queued", error: "", commentId: null };
    pendingUploads.push(entry);
    return entry;
  }
  function shape() {
    return pendingUploads.map(function (e) {
      return { name: e.file.name, state: e.state, commentId: e.commentId };
    });
  }
"""


def test_claiming_a_batch_takes_it_out_of_the_draft_set():
    """The defect this exists for: a second Post counted and re-sent files the
    first one was still uploading. Once claimed, `draftUploads()` — which is
    what the next comment counts and sends — must not see them."""
    out = _run_uploads(
        _PICK
        + """
  pick("a.png");
  pick("b.png");
  var before = draftUploads().length;
  claimUploads(draftUploads(), "iss_1", { id: "isc_1", uploads: [] }, "CARD-A");
  var after = draftUploads().length;
  pick("c.png");
  return { before: before, after: after, nextComment: draftUploads().map(function (e) { return e.file.name; }) };
""",
        [],
    )
    assert out["before"] == 2
    assert out["after"] == 0, "a claimed file is nobody else's to count"
    assert out["nextComment"] == ["c.png"], "a file picked afterwards belongs to the NEXT comment"


def test_a_landed_file_leaves_the_list_and_lands_on_its_own_card():
    out = _run_uploads(
        _PICK
        + """
  pick("a.png");
  pick("b.png");
  var comment = { id: "isc_1", uploads: [] };
  await uploadBatch(claimUploads(draftUploads(), "iss_1", comment, "CARD-A"));
  return { left: shape(), sent: SENT, appended: APPENDED, onComment: comment.uploads.length };
""",
        [{"status": 201, "body": {"id": "up_a"}}, {"status": 201, "body": {"id": "up_b"}}],
    )
    assert out["left"] == [], "a file that landed is no longer pending anything"
    assert [s["commentId"] for s in out["sent"]] == ["isc_1", "isc_1"]
    assert [a[0] for a in out["appended"]] == ["CARD-A", "CARD-A"], "each file paints into its OWN comment's card"
    assert out["onComment"] == 2


def test_a_failed_file_keeps_its_comment_so_the_retry_goes_to_the_right_one():
    """The chip stays, in an error state, still bound to the comment it was
    picked for — which is what makes Retry mean "this comment" rather than
    "whatever I post next"."""
    out = _run_uploads(
        _PICK
        + """
  pick("a.png");
  pick("b.png");
  await uploadBatch(claimUploads(draftUploads(), "iss_1", { id: "isc_1", uploads: [] }, "CARD-A"));
  return { left: shape(), drafts: draftUploads().length, sent: SENT.length };
""",
        [{"status": 500, "body": {"detail": "boom"}}, {"status": 201, "body": {"id": "up_b"}}],
    )
    assert out["left"] == [{"name": "a.png", "state": "error", "commentId": "isc_1"}]
    assert out["drafts"] == 0, "a failed file is still not a draft — the next comment must not adopt it"
    assert out["sent"] == 2, "one file failing does not abandon the rest of the batch"


def test_a_rejected_request_is_the_same_as_a_refused_one():
    out = _run_uploads(
        _PICK
        + """
  pick("a.png");
  await uploadBatch(claimUploads(draftUploads(), "iss_1", { id: "isc_1", uploads: [] }, "CARD-A"));
  return { left: shape() };
""",
        [{"reject": True}],
    )
    assert out["left"] == [{"name": "a.png", "state": "error", "commentId": "isc_1"}]


def test_cancelling_a_queued_file_stops_it_being_sent_at_all():
    """The × on a file still waiting its turn. Nothing has been sent, so the
    only correct outcome is that nothing ever is."""
    out = _run_uploads(
        _PICK
        + """
  var a = pick("a.png");
  var b = pick("b.png");
  var batch = claimUploads(draftUploads(), "iss_1", { id: "isc_1", uploads: [] }, "CARD-A");
  cancelPendingUpload(b);
  await uploadBatch(batch);
  return { sent: SENT.map(function (s) { return s.file; }), left: shape(), cancelled: b.cancelled === true };
""",
        [{"status": 201, "body": {"id": "up_a"}}],
    )
    assert out["sent"] == ["a.png"], "a cancelled file is never uploaded"
    assert out["left"] == []
    assert out["cancelled"] is True


def test_cancelling_an_in_flight_file_discards_its_answer():
    """The abort is what stops the request; this is the other half — a
    response that arrives anyway must not put the file on the comment the
    reporter just declined it for."""
    out = _run_uploads(
        _PICK
        + """
  var a = pick("a.png");
  var comment = { id: "isc_1", uploads: [] };
  var batch = claimUploads(draftUploads(), "iss_1", comment, "CARD-A");
  // Cancel while the request is in the air: `uploadOne` has already been
  // called and its promise has not settled yet.
  var running = uploadBatch(batch);
  cancelPendingUpload(a);
  await running;
  return { appended: APPENDED.length, onComment: comment.uploads.length, left: shape() };
""",
        [{"status": 201, "body": {"id": "up_a"}}],
    )
    assert out["onComment"] == 0, "a declined file must not reach the comment"
    assert out["appended"] == 0, "nor the card"
    assert out["left"] == []


# ── The composer: what the reporter sees before they post ─────────────────
#
# Reported on a live instance: the picked files showed only as a list of
# names under the box, and it was not obvious an image was attached. Each
# picked file now shows as it will once sent, directly under the words.


_URL_STUB = """
var MINTED = [];
var REVOKED = [];
globalThis.window = {
  URL: {
    createObjectURL: function (file) { MINTED.push(file.name); return "blob:local/" + file.name; },
    revokeObjectURL: function (url) { REVOKED.push(url); },
  },
};
"""


def _run_chips(script_body: str) -> dict:
    """Drive the SHIPPED chip builder and its preview helpers in node."""
    script = (
        DOM_SHIM
        + _URL_STUB
        + _declaration_source("\n  var INLINE_MEDIA_TYPES = {", "\n  };\n")
        + "var pendingUploads = [];\n"
        + "var uploadsReportId = 'iss_1';\n"
        + "function uploadBatch() {}\n"
        + "function renderChips() {}\n"
        + "".join(
            _function_source(name)
            for name in (
                "el",
                "isInlineImage",
                "previewImage",
                "releasePreview",
                "dropPendingUpload",
                "cancelPendingUpload",
                "chipNode",
            )
        )
        + "\nvar out = (function () {\n"
        + script_body
        + "\n})();\nprocess.stdout.write(JSON.stringify(out));\n"
    )
    return json.loads(_node_run(script))


def _entry(name: str, media: str, **over) -> str:
    fields = {"file": {"name": name, "type": media}, "state": "queued", "error": "", "commentId": None, **over}
    return json.dumps(fields)


def test_a_picked_image_previews_as_the_picture_it_will_be():
    out = _run_chips(f"return tree(chipNode({_entry('console.png', 'image/png')}));")
    (img,) = elements(out, "img")
    assert img["attrs"]["src"] == "blob:local/console.png", "drawn from the file itself, before any upload"
    assert img["attrs"]["alt"] == "console.png"
    assert img["attrs"]["class"] == "iss-upload-img", "the sent strip's own picture, so the two look alike"
    assert "iss-chip--image" in out["attrs"]["class"]
    assert "console.png" in text_of(out), "the name stays readable beside the picture"


def test_a_picked_non_image_is_a_chip_naming_it_and_never_a_picture():
    """The same split the strip and the ticket make: what previews as a
    picture here is what is drawn as one after sending."""
    for name, media in (("invoice.pdf", "application/pdf"), ("logo.svg", "image/svg+xml"), ("x.bin", "")):
        out = _run_chips(f"return {{ chip: tree(chipNode({_entry(name, media)})), minted: MINTED }};")
        assert not elements(out["chip"], "img"), name
        assert out["minted"] == [], "no blob is made for a file that will not be drawn"
        assert text_of(out["chip"]).startswith(name)


def test_the_preview_follows_the_strips_allowlist():
    """Parity by construction: both call `isInlineImage`, so a type added to
    the table previews and renders alike."""
    from app.api.issues import _INLINE_MEDIA_TYPES

    for media in sorted(_INLINE_MEDIA_TYPES):
        out = _run_chips(f"return tree(chipNode({_entry('f', media)}));")
        assert elements(out, "img"), media


def test_a_preview_is_made_once_and_released_when_the_file_leaves():
    """A `blob:` URL pins the whole file in memory until it is revoked.
    A cancelled file and a landed one both leave through
    `dropPendingUpload`, which is what releases it."""
    out = _run_chips(
        f"""
  var entry = {_entry("shot.png", "image/png")};
  pendingUploads.push(entry);
  var first = chipNode(entry);
  var second = chipNode(entry);
  var mintedBefore = MINTED.length;
  var same = first.childNodes[0] === second.childNodes[0];
  cancelPendingUpload(entry);
  return {{ minted: mintedBefore, same: same, revoked: REVOKED, left: pendingUploads.length }};
"""
    )
    assert out["minted"] == 1, "a repaint reuses the preview rather than minting another"
    assert out["same"] is True, "and the same element, so the picture is not decoded again"
    assert out["revoked"] == ["blob:local/shot.png"]
    assert out["left"] == 0


def test_without_blob_urls_the_chip_still_names_the_file():
    out = _run_chips(f"window.URL = undefined;\nreturn tree(chipNode({_entry('shot.png', 'image/png')}));")
    assert not elements(out, "img")
    assert text_of(out).startswith("shot.png")


def test_a_failed_image_keeps_its_retry_beside_the_preview():
    out = _run_chips(
        f"return tree(chipNode({_entry('shot.png', 'image/png', state='error', error='boom', commentId='isc_1')}));"
    )
    assert "iss-chip--error" in out["attrs"]["class"]
    assert [b["attrs"]["class"] for b in elements(out, "button")] == ["iss-chip-retry", "iss-chip-drop"]
    assert "boom" in text_of(out)


def test_a_hostile_filename_in_the_composer_is_text():
    hostile = "<img src=x onerror=alert(1)>.pdf"
    out = _run_chips(f"return tree(chipNode({_entry(hostile, 'application/pdf')}));")
    assert not elements(out, "img")
    assert text_of(out).startswith(hostile)


def test_the_files_sit_between_the_words_and_the_post_button():
    """Where the thread and the ticket put a comment's files, so the preview
    shows the reporter the order support gets."""
    html = DRAWER.read_text(encoding="utf-8")
    reply = html[html.index('<div class="iss-reply">') :]
    assert reply.index('id="iss-comment-body"') < reply.index('id="iss-attach-chips"')
    assert reply.index('id="iss-attach-chips"') < reply.index("iss-comment-submit")


def test_an_empty_file_box_takes_no_space():
    css = (ROOT / "app" / "web" / "static" / "css" / "issue_pages.css").read_text(encoding="utf-8")
    assert ".iss-chips:empty {\n  display: none;\n}" in css


# ── Posting only a file ───────────────────────────────────────────────────


def _run_submit(text: str, drafts: int) -> dict:
    """Drive the SHIPPED `submitComment` up to the request it sends."""
    script = (
        DOM_SHIM
        + "var currentDetailId = 'iss_1';\n"
        + "var detailGeneration = 1;\n"
        + "var SENT = [];\n"
        + "var FOCUSED = 0;\n"
        + "var BUTTON = { disabled: false };\n"
        + "document.getElementById = function (id) { return id === 'iss-comment-submit' ? BUTTON : {}; };\n"
        + f"function commentValue() {{ return {json.dumps(text)}; }}\n"
        + "function focusCommentBox() { FOCUSED += 1; }\n"
        + "function renderChips() {}\n"
        + "function postJson(url, payload) { SENT.push({ url: url, payload: payload }); return new Promise(function () {}); }\n"
        + "var pendingUploads = [];\n"
        + "var uploadsReportId = 'iss_1';\n"
        + f"for (var i = 0; i < {drafts}; i++) pendingUploads.push({{ file: {{ name: 'f' + i }}, reportId: 'iss_1', commentId: null }});\n"
        + _function_source("draftUploads")
        + _function_source("submitComment")
        + "\nsubmitComment();\n"
        + "process.stdout.write(JSON.stringify({ sent: SENT, focused: FOCUSED, disabled: BUTTON.disabled }));\n"
    )
    return json.loads(_node_run(script))


def test_a_file_with_no_words_is_posted():
    """A reply that is only a PDF. The server accepts a blank body when
    `attachment_count` announces a file, and the sender holds it for that
    file, so the number is what makes an empty body a message."""
    out = _run_submit("   ", drafts=1)
    assert [s["payload"] for s in out["sent"]] == [{"body": "", "attachment_count": 1}]
    assert out["disabled"] is True, "the button holds until the answer, as for any post"


def test_neither_words_nor_a_file_posts_nothing():
    out = _run_submit("", drafts=0)
    assert out["sent"] == []
    assert out["focused"] == 1, "the box is focused instead, as before"


def test_words_without_a_file_post_as_before():
    out = _run_submit("more detail", drafts=0)
    assert [s["payload"] for s in out["sent"]] == [{"body": "more detail", "attachment_count": 0}]


def test_an_empty_file_is_refused_when_picked():
    """The route answers ``400 empty_upload``, so a comment posted for it
    would wait for a file that can never land, and with no words it would be
    an empty card."""
    script = (
        DOM_SHIM
        + "var pendingUploads = [];\n"
        + "var uploadsReportId = 'iss_1';\n"
        + "var TOASTS = [];\n"
        + "function toast(kind, msg) { TOASTS.push(msg); }\n"
        + "function renderChips() {}\n"
        + "var MAX_UPLOADS = 5;\nvar MAX_UPLOAD_BYTES = 3500000;\n"
        + _function_source("draftUploads")
        + _function_source("addPendingFiles")
        + "\naddPendingFiles([{ name: 'empty.txt', size: 0 }, { name: 'shot.png', size: 10 }]);\n"
        + "process.stdout.write(JSON.stringify({ picked: pendingUploads.map(function (e) { return e.file.name; }), toasts: TOASTS }));\n"
    )
    out = json.loads(_node_run(script))
    assert out["picked"] == ["shot.png"]
    assert out["toasts"] == ['"empty.txt" is empty']


def _run_submit_answered(*, text: str, drafts: int, moved_on: bool, status: int = 201) -> dict:
    """`submitComment` through to its answer, the drawer changing meanwhile
    when ``moved_on``: the reporter opened another report before the 201."""
    script = (
        DOM_SHIM
        + "var currentDetailId = 'iss_1';\n"
        + "var detailGeneration = 1;\n"
        + "var CALLS = { cleared: 0, appended: 0, listed: 0, toasts: 0, batch: null };\n"
        + "var BUTTON = { disabled: false };\n"
        + "document.getElementById = function (id) { return id === 'iss-comment-submit' ? BUTTON : {}; };\n"
        + f"function commentValue() {{ return {json.dumps(text)}; }}\n"
        + "function focusCommentBox() {}\n"
        + "function setCommentValue() { CALLS.cleared += 1; }\n"
        + "function appendComments() { CALLS.appended += 1; return 'CARD'; }\n"
        + "function commentCard() { return 'CARD'; }\n"
        + "function loadList() { CALLS.listed += 1; }\n"
        + "function toast() { CALLS.toasts += 1; }\n"
        + "function detailMessage(b, f) { return f; }\n"
        + "function uploadBatch(entries) { CALLS.batch = entries.map(function (e) {"
        + " return { name: e.file.name, issueId: e.issueId, commentId: e.commentId, card: e.card }; }); }\n"
        + "var ANSWER;\n"
        + "function postJson() { return new Promise(function (resolve) { ANSWER = resolve; }); }\n"
        + "var pendingUploads = [];\n"
        + "var uploadsReportId = 'iss_1';\n"
        + f"for (var i = 0; i < {drafts}; i++) pendingUploads.push({{ file: {{ name: 'f' + i }}, reportId: 'iss_1', commentId: null }});\n"
        + "function renderChips() {}\n"
        + "function releasePreview() {}\n"
        + _function_source("draftUploads")
        + _function_source("clearPendingUploads")
        + _function_source("claimUploads")
        + _function_source("submitComment")
        + "\nsubmitComment();\n"
        + (
            "detailGeneration += 1; currentDetailId = 'iss_2'; uploadsReportId = 'iss_2'; clearPendingUploads();\n"
            if moved_on
            else ""
        )
        + f"ANSWER({{ status: {status}, body: {{ id: 'isc_9', uploads: [] }} }});\n"
        + "setTimeout(function () { process.stdout.write(JSON.stringify(Object.assign(CALLS, {"
        + " disabled: BUTTON.disabled,"
        + " kept: pendingUploads.map(function (e) { return { name: e.file.name, reportId: e.reportId,"
        + " commentId: e.commentId || null, posting: !!e.posting }; }) }))); }, 0);\n"
    )
    return json.loads(_node_run(script))


def test_a_file_only_reply_still_uploads_when_the_drawer_moved_on():
    """The 201 arrived after the reporter opened another report, the
    generation guard returned first, and the stored comment's file was never
    sent. The view waits on the drawer; the upload does not."""
    out = _run_submit_answered(text="", drafts=1, moved_on=True)
    assert out["batch"] == [{"name": "f0", "issueId": "iss_1", "commentId": "isc_9", "card": None}]
    # Still on the list, owned by its comment, so a failure keeps a Retry
    # chip for when report A is opened again.
    assert out["kept"] == [{"name": "f0", "reportId": "iss_1", "commentId": "isc_9", "posting": False}]
    assert out["cleared"] == 0, "the other report's reply box is not wiped"
    assert out["appended"] == 0, "and its thread is not given this comment"
    assert out["disabled"] is False


def test_on_the_same_drawer_the_files_go_into_the_new_card():
    out = _run_submit_answered(text="see this", drafts=2, moved_on=False)
    assert [b["card"] for b in out["batch"]] == ["CARD", "CARD"]
    assert out["cleared"] == 1 and out["appended"] == 1 and out["listed"] == 1


def test_a_refusal_after_the_drawer_moved_on_says_nothing_and_sends_nothing():
    out = _run_submit_answered(text="", drafts=1, moved_on=True, status=422)
    assert out["batch"] is None
    assert out["toasts"] == 0, "a toast about another report's reply would read as this one's"
    # A draft of report A again, waiting there to be posted once more.
    assert out["kept"] == [{"name": "f0", "reportId": "iss_1", "commentId": None, "posting": False}]


def _run_switch(script_body: str) -> dict:
    """The shipped list helpers, the drawer showing report ``iss_1``."""
    script = (
        DOM_SHIM
        + _URL_STUB
        + _declaration_source("\n  var INLINE_MEDIA_TYPES = {", "\n  };\n")
        + "var pendingUploads = [];\n"
        + "var uploadsReportId = 'iss_1';\n"
        + "var BOX = document.createElement('div');\n"
        + "document.getElementById = function (id) { return id === 'iss-attach-chips' ? BOX : {}; };\n"
        + "function uploadBatch() {}\n"
        + "".join(
            _function_source(name)
            for name in (
                "el",
                "isInlineImage",
                "previewImage",
                "releasePreview",
                "dropPendingUpload",
                "cancelPendingUpload",
                "chipNode",
                "renderChips",
                "draftUploads",
                "clearPendingUploads",
            )
        )
        + "\nvar out = (function () {\n"
        + script_body
        + "\n})();\nprocess.stdout.write(JSON.stringify(out));\n"
    )
    return json.loads(_node_run(script))


_THREE = """
  function add(name, over) {
    var e = { file: { name: name, type: "image/png" }, reportId: "iss_1", state: "queued", error: "", commentId: null };
    Object.keys(over || {}).forEach(function (k) { e[k] = over[k]; });
    pendingUploads.push(e);
    chipNode(e);
    return e;
  }
  add("draft.png");
  add("posting.png", { posting: true });
  add("failed.png", { commentId: "isc_1", issueId: "iss_1", state: "error", error: "boom" });
  function names() { return pendingUploads.map(function (e) { return e.file.name; }); }
"""


def test_a_report_switch_drops_only_files_nothing_has_taken():
    out = _run_switch(
        _THREE
        + """
  uploadsReportId = "iss_2";
  clearPendingUploads();
  return { kept: names(), revoked: REVOKED };
"""
    )
    assert out["kept"] == ["posting.png", "failed.png"], "a file with somewhere to go survives the switch"
    assert out["revoked"] == ["blob:local/draft.png"], "only a dropped file lets go of its picture"


def test_a_drawer_shows_only_its_own_reports_files():
    """Back on report A, its failed file is there with its Retry. On report B
    it is not, and B's next comment neither counts nor sends it."""
    out = _run_switch(
        _THREE
        + """
  uploadsReportId = "iss_2";
  clearPendingUploads();
  var onB = { chips: tree(BOX), drafts: draftUploads().length };
  uploadsReportId = "iss_1";
  clearPendingUploads();
  return { onB: onB, onA: tree(BOX), draftsOnA: draftUploads().length };
"""
    )
    assert out["onB"]["chips"]["children"] == []
    assert out["onB"]["drafts"] == 0
    retries = [b for b in elements(out["onA"], "button") if b["attrs"]["class"] == "iss-chip-retry"]
    assert len(retries) == 1, "the failed file's Retry is back on its own report"
    assert "failed.png" in text_of(out["onA"])
    assert out["draftsOnA"] == 0, "a file mid-post or owned by a comment is nobody's draft"


def test_a_file_cannot_be_removed_while_its_comment_is_being_posted():
    """The comment has announced the file and is on its way. Removing the
    file then left a reply naming a file that never came, and for a reply
    with no text, an empty one."""
    out = _run_chips(f"return tree(chipNode({_entry('answer.pdf', 'application/pdf', posting=True)}));")
    assert [b["attrs"]["class"] for b in elements(out, "button")] == []
    assert "sending…" in text_of(out)


def test_the_remove_control_comes_back_when_the_post_is_refused():
    """A refused post makes the files drafts again, and a draft can be
    removed."""
    out = _run_submit_answered(text="", drafts=1, moved_on=False, status=422)
    assert out["kept"] == [{"name": "f0", "reportId": "iss_1", "commentId": None, "posting": False}]
    chip = _run_chips(f"return tree(chipNode({_entry('f0', 'application/pdf')}));")
    assert [b["attrs"]["class"] for b in elements(chip, "button")] == ["iss-chip-drop"]
