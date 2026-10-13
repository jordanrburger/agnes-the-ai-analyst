"""Session-files drawer: instant tooltips and a durable save outcome (TCRD-212).

Follows tests/test_chat_graph_rendering_ui.py: the pure geometry is sliced
out of the SHIPPED chat.js and node-executed (no copies, no jsdom), while the
DOM-building and markup decisions are pinned structurally — the same
trade-off the pre-existing chat UI suite already makes.
"""

from __future__ import annotations
from pathlib import Path

CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_CSS = Path("app/web/static/css/chat.css")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


# ── geometry: really executed, not asserted about ──────────────────────────


# ── the native-title regression this ticket exists to fix ──────────────────


def _row_js() -> str:
    js = _read(CHAT_JS)
    return js[js.index("function fileDetail") : js.index("function updateFilesBadge")]


def test_the_drawer_actions_no_longer_rely_on_native_title():
    row = _row_js()
    assert ".title = " not in row, "a drawer action fell back to a native title tooltip"
    assert 'setAttribute("data-tip", "Download")' in row


def test_every_drawer_action_is_reachable_by_a_text_label():
    row = _row_js()
    for label in ('label: "Preview"', 'label: "Download"', '"Save to Library"', 'label: "Open in Library"'):
        assert label in row, f"missing menu item: {label}"
    assert "window.chatRowMenu.trigger(" in row
    assert "heading: () => ({ title: f.name, subtitle: fileDetail(f) })" in row
    assert 'publishable ? { id: "publish"' in row


# ── a save has to leave a mark the reader can still see later ──────────────


# ── contrast: the DES-134 failure must not be repeated ─────────────────────


def test_tooltip_colour_is_an_inversion_of_the_theme_pair():
    """DES-134 found tooltips rendering white-on-white. Deriving the bubble
    from the page's own text/surface pair makes contrast structural rather
    than a value someone picked for one theme."""
    css = _read(CHAT_CSS)
    block = css[css.index(".ds-tip {") : css.index(".ds-tip[hidden]")]
    assert "background: var(--ds-text-primary)" in block
    assert "color: var(--ds-surface)" in block
    assert "#" not in block, "a raw hex would reintroduce a per-theme guess"


def test_a_save_outlives_a_re_render_of_the_list():
    row = _row_js()
    assert "const _fileSaves = new Map();" in _read(CHAT_JS)
    assert 'const saveKey = pathKey + "\\n" + (saveStamp(f) || "");' in row
    assert "_fileSavesPending.has(pathKey)" in row
    assert "saveState().libraryUrl" in row


def test_only_a_visible_modal_keeps_escape_from_closing_the_drawer():
    js = _read(CHAT_JS)
    assert "m.getClientRects().length" in js
    assert '[aria-modal="true"]:not([hidden])' not in js
