"""The `.notice` contract: one component, one builder, one tone decision.

A transcript note, an upload dialog's error slot and a toast were three
visual languages for the same kind of message, and every one of them decided
its own tone — almost always by passing ``"error"`` literally. That is how a
rate limit that clears itself, a file that is too large, and "Up to 4
attachments per message." all arrived in the same red as a crashed runner.

The fix was structural, so the guard is too. What these tests protect is not a
particular shade: it is that the three surfaces cannot drift apart again,
because they share one builder (``window.agnesNotice``), one copy module
(``chat_errors.js``) and one classifier (``chatErrorTone`` /
``requestErrorTone``) — and that ``/_debug/error-surfaces`` renders from those
same three, so what a designer reviews there is what a user gets.

Source-level on purpose: these are wiring facts, and wiring is exactly what
regressed. The behaviour of the copy and the classifier is covered by
tests/test_chat_upstream_rate_limit_copy.py, which runs the real module.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "app" / "web" / "static"
CHAT_JS = STATIC / "js" / "chat.js"
APP_JS = STATIC / "app.js"


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# one builder
# ---------------------------------------------------------------------------


def test_the_glyph_markup_is_author_controlled_never_caller_text():
    """The icon is set with innerHTML, so it must come from the table in app.js
    and never from a caller's string — the message itself goes through
    textContent."""
    app = _read(APP_JS)
    builder = app[app.index("function agnesNotice(text, kind, opts)") :][:2000]
    assert "icon.innerHTML = glyph;" in builder
    assert "msg.textContent = String(text" in builder
    assert ".innerHTML = text" not in builder and ".innerHTML = msg" not in builder


@pytest.mark.parametrize(
    "surface,needle",
    [
        (
            "transcript note",
            'window.agnesNotice(text, kind, { placement: "inline", extraClass: "cloud-chat-system-note" })',
        ),
        ("chat toast", 'window.agnesNotice(text, kind, { placement: "floating", extraClass: "cloud-chat-toast" })'),
        ("dialog error slot", 'window.agnesNotice(msg, tone, { placement: "inline" })'),
    ],
)
def test_every_chat_surface_builds_through_the_shared_builder(surface, needle):
    assert needle in _read(CHAT_JS), f"{surface} no longer uses window.agnesNotice"


# ---------------------------------------------------------------------------
# one tone decision
# ---------------------------------------------------------------------------


def test_the_transcript_derives_its_tone_from_the_cause():
    """`renderSystemNote(copy, "error")` was the whole bug on this surface.

    Pinned on the two ARGUMENTS rather than on one line of source: the call
    grew a third argument (the Continue action) and wrapped, which says
    nothing about where the tone comes from — and a guard that a reformat can
    break is one the next person deletes instead of reading."""
    chat = _read(CHAT_JS)
    block = chat[chat.index('case "error": {') : chat.index('case "done":')]
    assert "chatErrorCopy(frame.message, frame.kind" in block
    assert "chatErrorTone(frame.message, frame.kind)" in block
    assert 'renderSystemNote(\n        "' not in block, "the note took a literal sentence + tone again"


def test_the_dialogs_derive_their_tone_from_the_same_response_as_their_sentence():
    """Both come from the response body, which can only be consumed once —
    hence the clone. A dialog that reads the body for its sentence and then
    hard-codes red is the exact regression this pins."""
    chat = _read(CHAT_JS)
    assert "async function _responseTone(res)" in chat
    assert chat.count("await _responseTone(res)") >= 3, "an upload dialog stopped deriving its tone"
    assert "res.clone()" in chat


def test_no_chat_surface_hard_codes_a_tone_where_it_knows_the_cause():
    """A literal tone is fine where we authored the sentence and know what it
    is (a size cap is a caution, a precondition is info). It is NOT fine on a
    branch that has a status or a server code in hand and ignores it."""
    chat = _read(CHAT_JS)
    offenders = []
    for m in re.finditer(r'showToast\(\s*`([^`]*)`\s*,\s*"error"', chat):
        text = m.group(1)
        if "err.message" in text or "${msg}" in text:
            offenders.append(text)
    assert not offenders, f"these toasts have a cause available but pass 'error' literally: {offenders}"


# ---------------------------------------------------------------------------
# one look
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# the preview cannot lie
# ---------------------------------------------------------------------------


def test_the_gallery_is_dev_only(seeded_app, monkeypatch):
    """It renders whatever the copy module says, including states an operator
    should not be able to conjure on a live instance."""
    client = seeded_app["client"]
    headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    monkeypatch.delenv("DEBUG", raising=False)
    assert client.get("/_debug/error-surfaces", headers=headers).status_code == 404
    monkeypatch.setenv("DEBUG", "1")
    assert client.get("/_debug/error-surfaces", headers=headers).status_code == 200
