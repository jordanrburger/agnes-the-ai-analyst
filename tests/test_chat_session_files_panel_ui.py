"""Session-files drawer: instant tooltips and a durable save outcome (TCRD-212).

Follows tests/test_chat_graph_rendering_ui.py: the pure geometry is sliced
out of the SHIPPED chat.js and node-executed (no copies, no jsdom), while the
DOM-building and markup decisions are pinned structurally — the same
trade-off the pre-existing chat UI suite already makes.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_CSS = Path("app/web/static/css/chat.css")
CHAT_HTML = Path("app/web/templates/chat.html")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _node_run(script: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout


def _tip_position_fn() -> str:
    js = _read(CHAT_JS)
    return js[js.index("function _tipPosition") : js.index("const Tip = (() => {")]


def _positions(cases: list) -> list:
    script = _tip_position_fn() + (
        f"\nprocess.stdout.write(JSON.stringify({json.dumps(cases)}"
        ".map(([r, t, v]) => _tipPosition(r, t, v))));\n"
    )
    return json.loads(_node_run(script))


# ── geometry: really executed, not asserted about ──────────────────────────


def test_tooltip_sits_above_when_there_is_room():
    view = {"width": 1200, "height": 800}
    (pos,) = _positions([[{"top": 400, "bottom": 430, "left": 500, "width": 30}, {"width": 120, "height": 24}, view]])
    assert pos["below"] is False
    assert pos["top"] == 400 - 24 - 8


def test_tooltip_flips_below_when_the_trigger_is_near_the_top():
    """The drawer's own header buttons sit within ~50px of the viewport top,
    so this is the common case for Refresh/Close, not an edge case."""
    view = {"width": 1200, "height": 800}
    (pos,) = _positions([[{"top": 12, "bottom": 42, "left": 500, "width": 30}, {"width": 120, "height": 24}, view]])
    assert pos["below"] is True
    assert pos["top"] == 42 + 8


def test_tooltip_is_clamped_inside_the_right_edge():
    """The drawer docks to the trailing edge, so its action buttons are
    always near the viewport's right — an unclamped bubble would overflow."""
    view = {"width": 1200, "height": 800}
    (pos,) = _positions([[{"top": 400, "bottom": 430, "left": 1180, "width": 30}, {"width": 200, "height": 24}, view]])
    assert pos["left"] == 1200 - 200 - 8
    assert pos["left"] + 200 <= view["width"]


def test_tooltip_is_clamped_inside_the_left_edge():
    view = {"width": 1200, "height": 800}
    (pos,) = _positions([[{"top": 400, "bottom": 430, "left": 0, "width": 30}, {"width": 200, "height": 24}, view]])
    assert pos["left"] == 8


def test_tooltip_is_centred_on_the_trigger_when_unclamped():
    view = {"width": 1200, "height": 800}
    (pos,) = _positions([[{"top": 400, "bottom": 430, "left": 500, "width": 30}, {"width": 100, "height": 24}, view]])
    assert pos["left"] == 500 + 15 - 50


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


def _file_detail(files: list) -> list:
    js = _read(CHAT_JS)
    size = js[js.index("function fmtSize") : js.index("// ── \"+\" button")]
    detail = js[js.index("function fileDetail") : js.index("function sessionFileUrl")]
    script = size + detail + f"\nprocess.stdout.write(JSON.stringify({json.dumps(files)}.map(fileDetail)));\n"
    return json.loads(_node_run(script))


def test_the_detail_line_drops_a_path_that_only_repeats_the_name():
    out = _file_detail(
        [
            {"name": "SOW brief.docx", "path": "outputs/SOW brief.docx", "size_bytes": 48200, "modified_at": None},
            {"name": "clean.py", "path": "work/scratch/clean.py", "size_bytes": 2100, "modified_at": None},
            {"name": "notes.md", "path": "notes.md", "size_bytes": 10, "modified_at": None},
        ]
    )
    assert out == ["47.1\u00a0KB", "work/scratch/ · 2.1\u00a0KB", "10\u00a0B"]


def test_an_older_file_shows_its_date_without_a_time():
    out = _file_detail([{"name": "a.csv", "path": "outputs/a.csv", "size_bytes": 1, "modified_at": "2020-03-04T10:05:00Z"}])
    assert out == ["1\u00a0B · Mar\u00a04,\u00a02020"]


def test_a_file_from_today_shows_its_time():
    script_files = [{"name": "a.csv", "path": "outputs/a.csv", "size_bytes": 1, "modified_at": "__NOW__"}]
    js = _read(CHAT_JS)
    size = js[js.index("function fmtSize") : js.index("// ── \"+\" button")]
    detail = js[js.index("function fileDetail") : js.index("function sessionFileUrl")]
    script = (
        size
        + detail
        + f"\nconst files = {json.dumps(script_files)}.map((f) => ({{...f, modified_at: new Date().toISOString()}}));"
        + "\nprocess.stdout.write(JSON.stringify(files.map(fileDetail)));\n"
    )
    out = json.loads(_node_run(script))
    assert out[0].startswith("1\u00a0B · Today,\u00a0")


def test_focus_shows_a_tooltip_only_when_focus_is_keyboard_visible():
    js = _read(CHAT_JS)
    tip = js[js.index("const Tip = (() => {") : js.index("Tip.bind();")]
    assert 'e.target.matches(":focus-visible")' in tip
    shared = Path("app/web/static/js/components/tooltip.js").read_text(encoding="utf-8")
    assert "matches(':focus-visible')" in shared


def test_file_names_wrap_to_two_lines_instead_of_one_truncated_line():
    css = _read(CHAT_CSS)
    block = css[css.index(".cloud-chat-files-name {") :]
    block = block[: block.index("}")]
    assert "-webkit-line-clamp: 2" in block
    assert "white-space: nowrap" not in block


def test_the_row_menu_trigger_stays_visible_without_hover():
    css = _read(CHAT_CSS)
    block = css[css.index(".cloud-chat-files-actions .cloud-chat-files-more {") :]
    assert "opacity: 1" in block[: block.index("}")]


def test_drawer_header_buttons_carry_tips_and_keep_their_labels():
    html = _read(CHAT_HTML)
    head = html[html.index('id="chat-files-drawer"') : html.index('id="chat-files-status"')]
    assert 'data-tip="Refresh this list"' in head
    assert 'data-tip="Close"' in head
    assert 'title="Refresh"' not in head
    # The tooltip is an addition, never a replacement for the accessible name.
    assert 'aria-label="Refresh session files"' in head
    assert 'aria-label="Close session files"' in head


# ── a save has to leave a mark the reader can still see later ──────────────


def test_saving_records_the_outcome_in_the_row_not_only_in_a_toast():
    row = _row_js()
    assert "cloud-chat-files-saved" in row
    assert "Saved to Library" in row
    assert 'li.classList.add("is-saved")' in row
    assert 'showToast("Saved to your Library"' in row


def test_tooltip_is_shown_on_focus_not_only_hover():
    js = _read(CHAT_JS)
    tip = js[js.index("const Tip = (() => {") : js.index("/** Set the title strip")]
    assert '"focusin"' in tip, "keyboard users must get the same affordance as mouse users"
    assert "aria-describedby" in tip


def test_tooltip_retires_rather_than_following_a_moved_anchor():
    """The drawer's list scrolls; a bubble left behind at a stale rect is
    worse than no bubble."""
    js = _read(CHAT_JS)
    tip = js[js.index("const Tip = (() => {") : js.index("/** Set the title strip")]
    assert '"scroll"' in tip
    assert '"resize"' in tip
    assert "Escape" in tip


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
