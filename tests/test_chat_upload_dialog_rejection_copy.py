"""The "+" menu's media-upload dialog no longer hardcodes its own 415 copy.

#2492: the dialog's rejection message for an unsupported content type was a
fixed string — "Accepted: images (PNG, JPEG, WebP, SVG, GIF), PDF, plain
text, Markdown." — that was already stale (it never mentioned Word, which
``kind="document"`` has accepted all along) and would have needed a manual
edit for every future addition, exactly the drift that let ``.pptx``/``.rtf``
go unaccepted while the agent-facing prompt told users otherwise.

There is no DOM harness for the upload-dialogs IIFE (unlike the composer
strip's ``ChatAttachments``, covered behaviourally in
``tests/test_chat_paste_attachments_ui.py``) — building one is out of scope
for this fix. This is a source-shape guard instead: the dialog's 415 branch
must delegate to ``requestErrorCopy`` (which reads the server's real detail,
covered by ``tests/test_chat_paste_attachments_ui.py::
test_rejected_content_type_shows_the_servers_real_reason``) rather than
special-casing its own text again.
"""

from __future__ import annotations

from pathlib import Path

CHAT_JS = Path("app/web/static/js/chat.js")


def _media_dialog_submit_handler() -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index("if (mediaSubmitBtn) {")
    end = js.index("// ── Wire menu items", start)
    return js[start:end]


def test_media_dialog_delegates_the_415_message_to_the_server():
    block = _media_dialog_submit_handler()
    assert "requestErrorCopy" in block
    # The old fixed enumeration must not come back — it is what went stale.
    assert "PNG, JPEG, WebP, SVG, GIF), PDF, plain text, Markdown" not in block


def test_media_dialog_still_names_the_real_cap_for_413():
    """413 has no server body worth reading (nginx-style body-size limits
    routinely short-circuit before FastAPI's own detail exists) — this ONE
    case rightly stays a fixed, accurate string."""
    block = _media_dialog_submit_handler()
    assert "20 MB" in block
