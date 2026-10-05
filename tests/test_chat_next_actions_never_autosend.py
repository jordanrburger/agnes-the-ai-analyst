"""A `next_actions` chip pre-fills the composer. It never sends.

Two live incidents in two days, both from the same one-click submit in
`renderNextActions`:

1. (2026-09-09) The model wrote a suggestion with fill-in-the-blank brackets
   left in — `Client is [name], [industry], <engagement type> ...` — and the
   chip sent that template back to the model verbatim. Three lost round-trips
   in one session, in front of a customer.
2. (2026-09-10) A reader clicked a chip under an answer they had left open for
   two hours. The suggestion went out as THEIR message — persisted as a plain
   `user` row under their address, indistinguishable in the transcript from a
   sentence they typed — and started an eight-minute agentic turn they had to
   stop twice. The report: "Agnes made up a query from me. This was not my
   query."

The first was patched by detecting placeholders and pre-filling only those.
The second says the distinction was never the point: the reader is not owed a
better guess at which suggestions are safe to send, but the chance to SEE the
sentence in the composer before it becomes theirs. So the guarded branch is
now the only branch — hence this file's rename from
`test_chat_next_actions_placeholder_guard.py`, and the deletion of the
placeholder regex it used to exercise.

`renderNextActions` builds DOM and this repo carries no jsdom dependency, so
its click-handler wiring is pinned structurally — the same trade-off
`tests/test_chat_graph_rendering_ui.py` documents for other DOM-building
functions.
"""

from __future__ import annotations

import re
from pathlib import Path

CHAT_JS = Path("app/web/static/js/chat.js")

#: Every way a click handler could hand the text to the send path.
_SUBMIT_CALLS = ("SubmitEvent", "requestSubmit", "submitUserMessage", ".submit()")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _render_next_actions_body(js: str) -> str:
    return js[js.index("function renderNextActions") : js.index("function _clearNextActions")]


def _code_only(js_body: str) -> str:
    """``js_body`` with its whole-line ``//`` comments dropped.

    The comment above `btn.disabled` explains what the click handler no longer
    does, and names the function it used to call — so a guard that greps raw
    source flags the explanation of the fix as the bug. Whole-line only: it
    needs no JS parser and cannot mistake a `//` inside a string or a URL for
    the start of a comment.
    """
    return re.sub(r"(?m)^[ \t]*//.*$", "", js_body)


def test_the_chip_click_handler_cannot_send():
    """The one assertion this file exists for. A chip may put text in front of
    the reader; only the reader may send it."""
    body = _code_only(_render_next_actions_body(_read(CHAT_JS)))
    for call in _SUBMIT_CALLS:
        assert call not in body, (
            f"`{call}` is back in renderNextActions — a chip must pre-fill the composer and stop. "
            "Sending from here attributes the model's own sentence to the reader as a message "
            "they never wrote (see this module's docstring)."
        )


def test_the_chip_still_pre_fills_focuses_and_syncs_the_composer():
    """Not sending must not mean not helping: one click still leaves the
    suggestion in the composer with the cursor in it, one Enter from going.

    The `input` event is dispatched because the assignment is programmatic and
    would otherwise skip the textarea's own listener — the one that owns
    autosizing, prompt-history reset and slash-menu sync. Reproduced live: open
    the slash menu with `/`, click a chip, and without this the text is
    replaced while the menu stays open and the box keeps its old height.
    """
    body = _render_next_actions_body(_read(CHAT_JS))
    fill = body.index("ta.value = action")
    focus = body.index("ta.focus()")
    sync = body.index('ta.dispatchEvent(new Event("input"')
    assert fill < focus < sync, "pre-fill, then focus, then let the composer's own listener catch up"


def test_the_placeholder_send_guard_is_gone_rather_than_narrowed():
    """The placeholder regex existed only to choose send-vs-pre-fill, and with
    the send gone it guards nothing. Pinned as absent because a half-restored
    version is worse than none: it re-opens one-click sending for every
    suggestion the pattern does not happen to match, which is exactly how the
    second incident above reached a customer."""
    js = _read(CHAT_JS)
    for name in ("_PLACEHOLDER_RE", "_hasUnfilledPlaceholder"):
        assert name not in js, (
            f"`{name}` is back. If a chip needs to distinguish suggestions again, it is deciding "
            "how to PRE-FILL, not whether to send — say so at the call site."
        )


def test_extract_next_actions_does_not_filter_suggestions():
    """The offer is never silently dropped — every suggestion the model wrote
    still renders as a chip. Dropping one would remove a genuinely useful
    follow-up, and there is no longer any send to protect the reader from."""
    js = _read(CHAT_JS)
    body = js[js.index("function extractNextActions") : js.index("/** True while the stream sits")]
    assert not re.search(r"\bif\b.*\b(test|match|includes)\(", body), (
        "extraction must not filter on the suggestion's text — it lifts the trailer, nothing more"
    )
