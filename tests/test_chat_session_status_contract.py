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

import re
from pathlib import Path

MODULE_JS = Path("app/web/static/js/chat_session_status.js")
CHAT_JS = Path("app/web/static/js/chat.js")
RAIL_JS = Path("app/web/static/js/rail_history.js")
ONBOARDING_JS = Path("app/web/static/js/chat_onboarding.js")
RAIL_CSS = Path("app/web/static/css/rail.css")
CHAT_CSS = Path("app/web/static/css/chat.css")
RAIL_HTML = Path("app/web/templates/_app_rail.html")
PROFILE_HTML = Path("app/web/templates/profile.html")

_RENDERERS = (CHAT_JS, RAIL_JS)

PURE_BEGIN = "// ── pure: begin ──"
PURE_END = "// ── pure: end ──"


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


# --- One owner, two renderers ----------------------------------------------


def test_both_renderers_decorate_their_rows_through_the_module():
    """Neither renderer may draw the dot itself: one owner is what keeps a
    conversation's state identical on /chat and off it, and is what lets a
    re-render (every pin/rename/delete re-renders) restore an indicator from
    the module's cache instead of waiting for the next frame."""
    for path in _RENDERERS:
        js = _read(path)
        assert "agnesSessionStatus" in js, f"{path} must reach the status module"
        assert "decorateRow(" in js, f"{path} must delegate the indicator to decorateRow"


def test_the_dot_is_appended_right_after_the_row_label():
    """Order matters: the state of a conversation reads with its name, before
    the surface/paused/pin badges and the row menu. Both renderers append the
    label and then call in."""
    for path in _RENDERERS:
        js = _read(path)
        label_at = js.index('label.className = "cloud-chat-list-label"')
        decorate_at = js.index("decorateRow(", label_at)
        surface_at = js.index('"cloud-chat-surface-badge"', label_at)
        assert label_at < decorate_at < surface_at, f"{path}: decorateRow must sit between the label and the badges"


def test_the_renderers_guard_on_the_module_being_present():
    """The module ships under the `can_chat` gate and can fail to load. A row
    whose renderer assumed it would still open its conversation — that is the
    row's actual job."""
    for path in _RENDERERS:
        js = _read(path)
        assert "if (window.agnesSessionStatus) window.agnesSessionStatus.decorateRow(" in js, (
            f"{path} must guard the decorateRow call"
        )


# --- Loading ----------------------------------------------------------------


def test_rail_partial_loads_the_module_inside_the_chat_gate_and_first():
    """Inside `{% if can_chat %}` (no chat grant, no status stream to open) and
    before chat_row_menu.js/rail_history.js, which call into it."""
    html = _read(RAIL_HTML)
    assert "js/chat_session_status.js" in html, "the rail partial must load the module"
    # The partial has several `can_chat` blocks; take the one the tag is in, by
    # walking back to the nearest opening gate and forward to its close.
    at = html.index("js/chat_session_status.js")
    gate = html.rindex("{% if can_chat %}", 0, at)
    block = html[gate:].split("{% endif %}", 1)[0]
    assert "js/chat_session_status.js" in block, "the module must load inside the can_chat block"
    assert block.index("js/chat_session_status.js") < block.index("js/components/chat_row_menu.js"), (
        "the status module must be loaded before chat_row_menu.js"
    )
    tag = next(line for line in block.splitlines() if "js/chat_session_status.js" in line)
    assert "defer" in tag, "classic script, deferred — the file's header explains why it is not a module"
    assert "type=" not in tag, "not an ES module: rail_history.js and chat_row_menu.js are classic too"


def test_chat_js_publishes_the_open_hook_for_a_clicked_notification():
    """chat.js is an ES module, so a classic script cannot reach `openSession`.
    Without this global a clicked notification falls back to a full
    /chat?session= navigation — correct, but a page reload where an in-place
    switch would do."""
    js = _read(CHAT_JS)
    assert "window.agnesOpenSession = (id) => openSession(id);" in js
    module = _read(MODULE_JS)
    assert "window.agnesOpenSession" in module, "the module must prefer the in-place open when it exists"
    assert '"/chat?session=" + encodeURIComponent(id)' in module, "…and fall back to a navigation when it does not"


def test_open_session_hands_the_module_the_current_conversation():
    """Two things follow from "this one is open": it must stop notifying about
    it, and its terminal marker is read the moment you look at it.

    Scoped to the whole of `openSession` — which is the only assigner of a
    non-null `currentChatId` (see test_chat_files_drawer_ui.py) — rather than
    to a byte window after that assignment, so this guard and the
    `agnes:session-open` one next door cannot fight over the same few lines.
    """
    js = _read(CHAT_JS)
    body = js[js.index("async function openSession") : js.index("function handleFrame(frame)")]
    assert "setCurrent(chatId)" in body, "openSession must tell the module which conversation is open"
    assert "markSeen(chatId)" in body, "opening a conversation clears its done/failed marker"
    # After the assignment it describes, not before it: `setCurrent` on a
    # conversation that is not current yet would suppress a notification the
    # reader is still owed.
    assert body.index("  currentChatId = chatId;") < body.index("setCurrent(chatId)")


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


def test_notification_use_is_guarded_on_api_support():
    """Safari without permission, an embedded webview, an older browser: every
    read of the API goes through one support check, so the rail degrades to
    what it was rather than throwing on boot."""
    js = _read(MODULE_JS)
    assert 'return "Notification" in window;' in js
    # Every direct touch of the global sits behind that helper (or behind the
    # permission read it guards) — never a bare `new Notification(...)`.
    assert "new window.Notification(" in js
    for fn in ("function isBrowserNotifyEnabled()", "function enableBrowserNotifications()", "function notify("):
        body = js.split(fn, 1)[1].split("\n  }", 1)[0]
        assert "notificationsSupported()" in body, f"{fn} must check for the Notification API first"


def test_notifications_are_tagged_and_deduplicated_per_conversation():
    """One tag per conversation, so a second change REPLACES the first instead
    of stacking a column of them; one `lastNotified` key per (state, instant),
    so the reconnect snapshot cannot re-fire what the live stream already
    fired."""
    js = _read(MODULE_JS)
    assert 'tag: "agnes-session-" + chatId' in js
    assert "lastNotified" in js
    assert 'const key = String(status.state) + "|" + String(status.at || "");' in js


def test_the_module_never_writes_untrusted_text_as_markup():
    """Conversation titles are user content and they reach this module. There
    is no innerHTML here at all — the dot carries no text, and the notification
    copy goes to the browser's own API, never to the DOM."""
    js = _read(MODULE_JS)
    assert "innerHTML" not in js, "the status module must not build markup out of titles"
    assert "insertAdjacentHTML" not in js


def test_the_transport_degrades_and_gives_up_rather_than_hammering():
    """No endpoint (older server), no grant, or a server that keeps refusing:
    each of those STOPS the client, quietly. Everything else backs off."""
    js = _read(MODULE_JS)
    assert '"/api/chat/status/ticket"' in js
    assert "4403" in js and "4503" in js, "a refusal is not a transport hiccup"
    assert "MAX_HARD_REJECTS = 3" in js
    assert "BACKOFF_MAX_MS = 30000" in js
    assert "console.debug" in js, "a missing status stream is logged once, never thrown"
    stop_body = js.split("function stop(reason) {", 1)[1].split("\n  }", 1)[0]
    # Comments stripped: the body's own prose says "never thrown", which is not
    # a throw.
    code = "\n".join(line.split("//", 1)[0] for line in stop_body.splitlines())
    assert "throw" not in code


def test_the_seen_marker_lives_under_the_agreed_storage_key():
    """Named in the design so the backend task and this one cannot disagree,
    and try/caught because private mode throws on every access."""
    js = _read(MODULE_JS)
    assert 'SEEN_KEY = "agnes.sessionStatus.seen"' in js
    assert 'NOTIFY_PREF_KEY = "agnes.notify.browser"' in js
    for fn in ("function loadSeen()", "function persistSeen()", "function disableBrowserNotifications()"):
        body = js.split(fn, 1)[1].split("\n  }", 1)[0]
        assert "try {" in body and "catch" in body, f"{fn} must survive disabled storage"


def test_the_pure_region_is_marked_exactly_once():
    """tests/test_chat_session_status_ui.py slices on these two markers; a
    second copy of either would slice the wrong region and silently test less
    than it claims to."""
    js = _read(MODULE_JS)
    assert js.count(PURE_BEGIN) == 1
    assert js.count(PURE_END) == 1
    assert js.index(PURE_BEGIN) < js.index(PURE_END)


def test_every_apply_announces_itself():
    """The `agnes:session-status` event is the seam anything else would hook
    (a future count badge, a page that wants to react) without importing this
    module."""
    js = _read(MODULE_JS)
    assert 'new CustomEvent("agnes:session-status"' in js


# --- Visual -----------------------------------------------------------------


def _status_css_block() -> str:
    css = _read(RAIL_CSS)
    start = css.index("/* ── Live session status dot")
    end = css.index("/* Origin pill (Slack)", start)
    return css[start:end]


def test_rail_css_defines_all_four_states():
    block = _status_css_block()
    for state in ("running", "attention", "done", "error"):
        assert f'.cloud-chat-list-status[data-state="{state}"]' in block, f"no rule for data-state={state}"


def test_the_status_dot_is_scoped_to_the_rail_history_region():
    """Same scoping rule as every other row part — the sheet must stay inert
    for anything that is not the rail's conversation list."""
    block = _status_css_block()
    for line in block.splitlines():
        if ".cloud-chat-list-status" not in line or "/*" in line or "*" == line.strip()[:1]:
            continue
        assert 'html[data-ui-layout="rail"] .rail-history' in line, f"unscoped status rule: {line.strip()}"


def test_motion_is_animated_and_can_be_turned_off():
    """A dot breathing in the corner of the eye is exactly what the reduced-
    motion preference is about; the colours still carry the meaning."""
    block = _status_css_block()
    assert "@keyframes cloud-chat-status-pulse" in block
    assert "animation: cloud-chat-status-pulse" in block
    assert "@media (prefers-reduced-motion: reduce)" in block
    reduced = block.split("@media (prefers-reduced-motion: reduce)", 1)[1]
    assert "animation: none" in reduced


def test_the_status_block_uses_tokens_and_no_raw_hex():
    """Design-system contract: `--ds-*` only, and never the legacy
    `var(--primary)` family."""
    block = _status_css_block()
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", block), "raw hex in the status-dot CSS — use --ds-* tokens"
    assert "var(--primary" not in block, "legacy token — use var(--ds-primary)"
    for token in (
        "var(--ds-primary)",
        "var(--ds-accent-warn-ink)",
        "var(--ds-accent-warn-bg)",
        "var(--ds-accent-success-ink)",
        "var(--ds-accent-danger-ink)",
    ):
        assert token in block, f"{token} is the token this state is specified in"


def test_the_indicator_is_not_colour_only():
    """WCAG 1.4.1: the one state that demands an action wears a ring the others
    do not, and every dot carries its own label for AT."""
    block = _status_css_block()
    attention = block.split('[data-state="attention"]', 1)[1].split("}", 1)[0]
    assert "box-shadow" in attention
    js = _read(MODULE_JS)
    assert 'dot.setAttribute("role", "img")' in js
    assert 'dot.setAttribute("aria-label"' in js
    for label in ("Running", "Needs your input", "Finished", "Failed"):
        assert f'"{label}"' in js, f"missing the {label!r} indicator label"


# --- Profile row ------------------------------------------------------------


def test_profile_offers_this_browser_as_a_channel():
    html = _read(PROFILE_HTML)
    assert 'id="pf-browser-notif"' in html
    assert "This browser" in html
    # The row's own <li …> tag, then everything up to its close.
    opening = html.split('id="pf-browser-notif"', 1)[0].rsplit("<li", 1)[1]
    assert 'class="pf-notif-row"' in opening, "the row must wear the list's own row class"
    row = html.split('id="pf-browser-notif"', 1)[1].split("</li>", 1)[0]
    assert 'id="pf-browser-notif-state"' in row
    assert 'id="pf-browser-notif-btn"' in row
    assert "style=" not in row, "no inline styles — classes and tokens only"


def test_the_browser_row_is_hidden_until_the_api_and_the_module_are_both_there():
    """Server-rendered hidden: a browser with no Notification API, or a caller
    with no chat grant (where the module never loads), must see no row rather
    than a button that cannot do anything."""
    html = _read(PROFILE_HTML)
    row_tag = html.split('id="pf-browser-notif"', 1)[1].split(">", 1)[0]
    assert "hidden" in row_tag, "the row must render hidden and be revealed by script"
    script = html.split('const row = document.getElementById("pf-browser-notif");', 1)[1].split(
        "async function unlinkChannel", 1
    )[0]
    assert '!("Notification" in window)' in script
    assert "!mod" in script
    assert "row.hidden = false" in script


def test_the_browser_row_reads_and_writes_only_through_the_module():
    """One owner for the preference. A second copy of "is this on?" here is how
    the profile and the rail would come to disagree."""
    html = _read(PROFILE_HTML)
    script = html.split('// ── "This browser" row', 1)[1].split("async function unlinkChannel", 1)[0]
    assert "mod.isBrowserNotifyEnabled()" in script
    assert "mod.enableBrowserNotifications()" in script
    assert "mod.disableBrowserNotifications()" in script
    assert "Blocked in browser settings" in script, "a denied permission has to say so — the prompt never returns"
    assert "Enabled" in script and "Off" in script


# --- The long-run nudge -----------------------------------------------------


def test_the_nudge_offers_whichever_channel_is_offerable():
    """It used to arm only when Telegram was configured, so an instance without
    a bot — the common case — never offered anything at all, even though the
    browser channel needs no operator setup."""
    js = _read(ONBOARDING_JS)
    started = js.split("export function noteTurnStarted() {", 1)[1].split("\n}", 1)[0]
    assert "if (!telegramOfferable() && !browserNotifyOfferable()) return;" in started
    show = js.split("async function showNotifyNudge() {", 1)[1].split("\n}", 1)[0]
    assert "const telegram = telegramOfferable();" in show
    assert "const browser = browserNotifyOfferable();" in show
    assert "if (!telegram && !browser) return;" in show


def test_the_browser_offer_is_dropped_once_it_cannot_help():
    """A `denied` permission is final — the browser will never show the prompt
    again — so offering the button would be the dead end the Telegram gate
    exists to prevent."""
    js = _read(ONBOARDING_JS)
    body = js.split("function browserNotifyOfferable() {", 1)[1].split("\n}", 1)[0]
    assert '!("Notification" in window)' in body
    assert 'window.Notification.permission === "denied"' in body
    assert "mod.isBrowserNotifyEnabled()" in body


def test_the_nudge_card_wires_the_browser_button_and_confirms_a_grant():
    js = _read(ONBOARDING_JS)
    assert "data-notify-browser" in js
    assert "Notify me in this browser" in js
    body = js.split('const browserBtn = card.querySelector("[data-notify-browser]");', 1)[1].split("\n  }", 1)[0]
    assert "enableBrowserNotifications()" in body
    assert '"Done — I\'ll notify you here."' in body
    assert "foot.remove()" in body, "a settled question must not leave its buttons up"


def test_the_nudge_intro_no_longer_names_one_channel():
    """The card names the channels it actually renders; with Telegram
    unconfigured, an intro that says "Telegram" advertises a button that isn't
    there."""
    js = _read(ONBOARDING_JS)
    show = js.split("async function showNotifyNudge() {", 1)[1].split("\n}", 1)[0]
    intro = show.split("hooks.renderAssistant(", 1)[1].split(");", 1)[0]
    assert "Telegram" not in intro, "the intro copy must stay channel-neutral"
    assert "I can notify you the moment it's done" in intro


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
    assert ".cloud-chat-status:empty" in chat_css, (
        "the collision this guard exists for is gone — update or drop the test"
    )
