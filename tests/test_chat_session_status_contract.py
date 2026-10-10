"""Static-source guards for the conversation-row status dot and its
browser-notification opt-in.

The feature spans six files that have to agree with each other and are edited
by different people at different times — so, as with
tests/test_chat_pin_conversations.py, what is asserted here are the SEAMS, not
the behaviour (the behaviour lives in tests/test_chat_session_status_ui.py,
which runs the real rules under node):

  - both history renderers delegate to the one module (chat.js on /chat,
    rail_history.js everywhere else) — a dot drawn by only one of them would
    mean a conversation reads differently depending on which page you are on;
  - the rail partial loads the module BEFORE its consumers, inside the same
    `can_chat` gate;
  - chat.js publishes `window.agnesOpenSession` (a classic script cannot reach
    into an ES module, so without it a clicked notification navigates instead
    of opening in place) and tells the module which conversation is open;
  - every notification path is guarded on `"Notification" in window`, so Safari
    without permission — and any browser without the API — degrades to the rail
    exactly as it was;
  - the visual block is tokens-only with a reduced-motion escape, per
    .claude/skills/agnes-conventions/references/design-system.md;
  - the profile row is gated on the same two conditions and calls the module
    rather than re-implementing the preference.

No headless browser in CI — these are source assertions, the same contract
style as test_chat_surface_badge.py.
"""
from pathlib import Path

MODULE_JS = Path("app/web/static/js/chat_session_status.js")
CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_CSS = Path("app/web/static/css/chat.css")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


# --- One owner, two renderers ----------------------------------------------


# --- Loading ----------------------------------------------------------------


def test_every_place_that_clears_the_current_chat_tells_the_module():
    """A deleted, inaccessible or never-created conversation leaves the page
    with nothing open — the module must not go on treating the last one as the
    conversation on screen, or a notification about it would be suppressed."""
    js = _read(CHAT_JS)
    # The `let currentChatId = null;` DECLARATION is not a clear — nothing is
    # open at parse time, and the module has not loaded its own state yet.
    clears = [
        i
        for i in range(len(js))
        if js.startswith("currentChatId = null;", i) and not js[max(0, i - 4) : i].endswith("let ")
    ]
    assert clears, "chat.js must still have somewhere it clears the open conversation"
    for at in clears:
        following = js[at : at + 400]
        assert "setCurrent(null)" in following, (
            f"a `currentChatId = null` at offset {at} does not tell the status module"
        )


# --- The module's own invariants -------------------------------------------


def test_the_module_never_writes_untrusted_text_as_markup():
    """Conversation titles are user content and they reach this module. There
    is no innerHTML here at all — the dot carries no text, and the notification
    copy goes to the browser's own API, never to the DOM."""
    js = _read(MODULE_JS)
    assert "innerHTML" not in js, "the status module must not build markup out of titles"
    assert "insertAdjacentHTML" not in js


def test_every_apply_announces_itself():
    """The `agnes:session-status` event is the seam anything else would hook
    (a future count badge, a page that wants to react) without importing this
    module."""
    js = _read(MODULE_JS)
    assert 'new CustomEvent("agnes:session-status"' in js


# --- Visual -----------------------------------------------------------------


# --- Profile row ------------------------------------------------------------


# --- The long-run nudge -----------------------------------------------------


# --- The indicator's class is its own ---------------------------------------


def test_indicator_class_is_not_redefined_by_chat_css():
    """Regression guard: the indicator first shipped as `.cloud-chat-status`,
    which chat.css ALREADY owns for the composer's status line — with a
    `:empty { display: none }` rule that hid the (deliberately empty) dot on
    /chat and nowhere else. The dot's class must stay out of chat.css entirely,
    so /chat and every other rail page render the same span the same way."""
    chat_css = _read(CHAT_CSS)
    assert "cloud-chat-list-status" not in chat_css, (
        "chat.css must not style .cloud-chat-list-status — the dot is owned by rail.css and must render "
        "identically on /chat (chat.css loaded) and on every other rail page (chat.css absent)"
    )
    module = _read(MODULE_JS)
    assert 'className = "cloud-chat-list-status"' in module
    assert ".cloud-chat-status:empty" in chat_css, "the collision this guard exists for is gone — update or drop the test"
