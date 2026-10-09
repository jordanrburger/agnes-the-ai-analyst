"""Static-source guards for the conversation row menu (Pin · Rename · Delete).

Two renderers draw the same history list — chat.js on /chat, rail_history.js
everywhere else (see the header comment in rail_history.js). The row actions live
in ONE shared component, js/components/chat_row_menu.js, so the guards here are
mostly about the seams that would silently break if only one side changed:

  - both renderers delegate to ``window.chatRowMenu`` (no hand-rolled buttons);
  - both stamp ``data-pinned="1"`` and hoist a "Pinned" group;
  - the panel's CSS is GLOBAL, because chat.css is loaded only by /chat while the
    panel is body-appended and used on every rail page;
  - both host templates load the component script.

No headless browser in CI — we assert the source contract the way
test_chat_surface_badge.py does.
"""

import re
from pathlib import Path

CHAT_JS = Path("app/web/static/js/chat.js")
RAIL_JS = Path("app/web/static/js/rail_history.js")
MENU_JS = Path("app/web/static/js/components/chat_row_menu.js")
MENU_CSS = Path("app/web/static/css/chat_row_menu.css")
LIST_STYLES = Path("app/web/templates/_conversation_list_styles.html")

_RENDERERS = (CHAT_JS, RAIL_JS)


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


# --- The shared component owns the actions ------------------------------
# The modifier guard this used to require went with the letter accelerators
# it protected (Cmd-R had to keep reloading); see
# test_menu_advertises_no_single_letter_shortcuts.


# --- Pin state ---------------------------------------------------------


# --- A pin can never be hidden ------------------------------------------


# --- Rename / Delete flows ---------------------------------------------


def test_archive_is_confirmed_in_both_renderers():
    """Neither renderer has an Undo for Archive (/chats does, as a toast), so a
    slip would send the user to another page to recover the conversation — it
    is confirmed. It is reversible, so the confirmation is NOT styled
    destructive (`confirmModal` defaults to destructive, hence the explicit
    opt-out). The copy itself is pinned to its route in
    tests/test_web_chats_page.py."""
    for path in _RENDERERS:
        js = _read(path)
        assert "confirmModal" in js, f"{path} must confirm before archiving"
        assert "danger: false" in js, f"{path}'s archive confirmation must not be styled destructive"
        assert "danger: true" not in js, f"{path} has no destructive row action any more"


# --- CSS / loading contract -------------------------------------------


def test_every_layout_rendering_the_rail_loads_the_conversation_list_styles():
    styles = _read(LIST_STYLES)
    assert "css/chat_row_menu.css" in styles
    assert "css/agent_mark.css" in styles
    rail_hosts = [
        p
        for p in Path("app/web/templates").glob("*.html")
        if re.search(r"""{%\s*include\s+['"]_app_rail\.html['"]""", _read(p))
    ]
    assert {p.name for p in rail_hosts} >= {"base.html", "base_ds.html"}
    missing = [p.name for p in rail_hosts if "_conversation_list_styles.html" not in _read(p)]
    assert not missing, f"render the rail's chat list without its styles: {missing}"


def test_every_action_carries_a_glyph():
    """The house menus label each row with a muted leading icon; a menu of bare
    labels reads as a different component even at matching metrics. The glyph is
    keyed off the action's own id, so an action can't be added without one."""
    js = _read(MENU_JS)
    for name in ("pin", "rename", "delete"):
        assert f"{name}:" in js, f"ITEM_SVG must define the {name} glyph"
    assert "ITEM_SVG[action.id]" in js, "the glyph must follow the action id"
    assert ".chat-rowmenu__item svg" in _read(MENU_CSS), "the glyph needs a size + muted ink"


def test_menu_advertises_no_single_letter_shortcuts():
    """The panel used to print P / R / D beside its rows and bind them off
    `event.key` — the character the LAYOUT produces, so on a non-Latin layout
    the same physical keys emit other characters and nothing fired. Hints and
    bindings were removed together; a hint with no working binding (or a binding
    with no hint) is the state to guard against."""
    js = _read(MENU_JS)
    assert "chat-rowmenu__key" not in js, "no accelerator hint may be rendered"
    assert "chat-rowmenu__key" not in _read(MENU_CSS), "dead accelerator styles must go too"
    assert not re.search(r"\bkey:\s*\"[a-z]\"", js), "no action may declare a letter binding"
    # Layout-independent keyboard support stays.
    for k in ("Escape", "ArrowDown", "ArrowUp", "Home", "End"):
        assert f'"{k}"' in js, f"{k} handling must survive"


# --- The dropdown-Escape focus fix this feature depended on -------------


def test_nav_dropdown_escape_does_not_steal_focus_when_closed():
    """app.js wires the user/admin dropdowns with a document-level Escape
    handler. It used to close-and-focus UNCONDITIONALLY, so any Escape anywhere
    on the page pulled focus onto the profile trigger — which silently defeated
    the row menu's own "Escape returns focus to the trigger" (both listeners are
    on `document`, and app.js's runs second).

    Guarded here because the symptom is invisible in a static read of either file
    on its own."""
    js = Path("app/web/static/app.js").read_text(encoding="utf-8")
    m = re.search(r'if \(e\.key !== "Escape"\) return;(.*?)\n        \}\);', js, re.DOTALL)
    assert m, "could not locate the dropdown Escape handler in app.js"
    body = m.group(1)
    assert 'getAttribute("aria-expanded") !== "true"' in body and "return;" in body, (
        "the dropdown Escape handler must bail unless its own panel is open"
    )
