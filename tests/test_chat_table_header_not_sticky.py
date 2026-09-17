"""A chat table's header must not float over the conversation.

`enhanceTables()` (js/chat.js) tags every markdown table in a message with
`.ds-table`, which buys the canonical table look — and, with it, a header
pinned at `top: var(--app-header-height)`. That rule assumes the table sits in
a scroll container of its own. In chat it does not: `.cloud-chat-table-wrap`
scrolls horizontally and sets no height, so the header's nearest scrolling
ancestor is the transcript, and scrolling the conversation tore the header off
its table and parked it over a row — observed on a live instance, where it hid
the first row of a five-row answer.

Asserted against the stylesheet because that is where the behaviour lives;
there is no DOM in this suite to measure a sticky offset against.
"""

from __future__ import annotations

import re
from pathlib import Path

CSS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "css" / "chat.css"


def _block(selector: str) -> str:
    """The declaration block for an exact selector in chat.css."""
    src = CSS.read_text(encoding="utf-8")
    m = re.search(re.escape(selector) + r"\s*\{(.*?)\}", src, re.S)
    assert m, f"{selector} not found in chat.css"
    # Strip comments so a word inside prose cannot satisfy an assertion.
    return re.sub(r"/\*.*?\*/", "", m.group(1), flags=re.S)


def test_chat_table_header_is_not_sticky():
    decls = _block(".cloud-chat-table thead th")
    assert "position: static" in decls, (
        "chat tables inherit .ds-table's sticky header; without an explicit "
        "override it sticks to the transcript and covers a row"
    )


def test_the_wrap_still_has_no_vertical_scroll_to_stick_inside():
    """The premise of the override — if this ever changes, revisit it."""
    decls = _block(".cloud-chat-table-wrap")
    assert "overflow-x: auto" in decls
    assert "overflow-y" not in decls and "max-height" not in decls, (
        "the wrap became a vertical scroller — a sticky header may now be "
        "correct here, so re-decide rather than leaving the override in place"
    )
