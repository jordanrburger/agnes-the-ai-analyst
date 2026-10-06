from __future__ import annotations

import re
from pathlib import Path

CSS = Path("app/web/static/css/chat.css").read_text(encoding="utf-8")
JS = Path("app/web/static/js/chat.js").read_text(encoding="utf-8")

_THREAD = 'html[data-ui-layout="rail"] .cloud-chat-shell.has-thread'


def _rule(selector: str) -> str:
    start = CSS.index(selector)
    return CSS[start : CSS.index("}", start)]


def test_the_in_flow_rows_start_below_the_floating_header_and_paint_over_the_band():
    assert f"{_THREAD} .cloud-chat-main {{ padding-top: 68px; }}" in CSS
    rule = _rule(f"{_THREAD} .cloud-chat-main > .cloud-chat-subject,")
    for row in ("cloud-chat-subject", "cloud-chat-artifacts", "cloud-chat-artifact-questions"):
        assert f"{_THREAD} .cloud-chat-main > .{row}" in CSS
    assert "position: relative" in rule and "z-index: 3" in rule
    assert "background: var(--ds-surface)" in rule


def test_the_messages_padding_and_the_band_grow_with_the_published_height():
    messages = _rule(f"{_THREAD} .cloud-chat-messages {{")
    assert "calc(88px + var(--chat-thread-top-h, 0px))" in messages
    band = _rule(f"{_THREAD} .cloud-chat-main::before {{")
    assert "calc(min(104px, 15vh) + var(--chat-thread-top-h, 0px))" in band


def test_chat_js_publishes_the_stacked_row_height():
    body = JS[JS.index("function _syncThreadTopHeightVar(") :]
    body = body[: body.index("\n}\n")]
    assert '"--chat-thread-top-h"' in body and "offsetHeight" in body and "row.hidden" in body
    assert "new ResizeObserver(_syncThreadTopHeightVar)" in JS


def test_the_narrow_rail_makes_the_body_the_flex_column_so_the_composer_stays_in_view():
    match = re.search(
        r"@media \(max-width: 1024px\) \{\s*html\[data-ui-layout=\"rail\"\] body\.chat-page-body \{(.*?)\}\s*"
        r"html\[data-ui-layout=\"rail\"\] body\.chat-page-body \.container \{(.*?)\}",
        CSS,
        re.DOTALL,
    )
    assert match, "the chat page's narrow-window rule is missing"
    body, container = match.groups()
    assert "display: flex" in body and "flex-direction: column" in body and "height: 100dvh" in body
    assert "flex: 1 1 auto" in container and "min-height: 0" in container and "height: auto" in container


def test_the_narrow_rail_container_fills_the_width_instead_of_shrinking_to_its_content():
    match = re.search(
        r"@media \(max-width: 1024px\) \{.*?html\[data-ui-layout=\"rail\"\] body\.chat-page-body \.container \{(.*?)\}",
        CSS,
        re.DOTALL,
    )
    assert match, "the chat page's narrow-window container rule is missing"
    assert "width: 100%" in match.group(1)


def test_the_narrow_rail_pins_a_live_thread_shell_to_the_container_height():
    rule = _rule(
        'html[data-ui-layout="rail"] body.chat-page-body .cloud-chat-shell.has-thread:not(.has-preview-pane) {'
    )
    assert "height: 100%" in rule
    assert "min-height: 0" in rule
    assert "grid-template-rows: minmax(0, 1fr)" in rule


def test_the_narrow_live_thread_rule_leaves_the_preview_pane_two_row_layout_alone():
    assert "body.chat-page-body .cloud-chat-shell.has-thread {" not in CSS
    preview = _rule(
        'html[data-ui-layout="rail"] .cloud-chat-shell.has-preview-pane {\n    grid-template-columns: minmax(0, 1fr);'
    )
    assert "grid-template-rows: minmax(0, 1fr) 45dvh" in preview


def test_the_legacy_companion_row_is_measured_with_the_subject_rows():
    html = Path("app/web/templates/chat.html").read_text(encoding="utf-8")
    assert re.search(r'<p id="chat-legacy-companion" class="cloud-chat-subject"', html)
    assert ".cloud-chat-main > .cloud-chat-subject" in JS[JS.index("_THREAD_TOP_ROW_SELECTOR =") :][:200]
