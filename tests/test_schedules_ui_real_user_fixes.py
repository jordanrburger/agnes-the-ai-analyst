"""UI bugs found by walking the Schedules tab as a person would (2026-09-29).

Source-level pins, in the style of test_agents_schedules_panel.py: each names
the bug it guards so a regression reads as the bug, not as a string diff.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLBAR = (ROOT / "app/web/static/js/filter_toolbar.js").read_text(encoding="utf-8")


class TestFilterSubmenus:
    def test_a_mouse_click_on_a_hover_opened_category_keeps_it_open(self):
        """Hover opened the submenu and the click that followed toggled it shut
        under the cursor — the "jumping" dropdown."""
        click = TOOLBAR[TOOLBAR.index("on(btn, 'click', function (e) {") :]
        click = click[: click.index("var willOpen")]
        assert "e.detail > 0 && byMouse && pop && !pop.hidden" in click
        assert "e.pointerType === 'mouse'" in click, "touch must still fold an open category"

    def test_only_keyboard_focus_holds_a_category_open(self):
        """A mouse click focuses the category button; treating that as keyboard
        focus left the submenu open after the pointer moved away."""
        close = TOOLBAR[TOOLBAR.index("function scheduleClose(cat)") :]
        close = close[: close.index("}, 140);")]
        assert "isKeyboardFocus(a)" in close
        assert "if (cat.contains(document.activeElement)) return;" not in close
        assert ":focus-visible" in TOOLBAR




class TestDevinRound3:
    def test_a_listing_s_fix_is_built_from_the_full_run(self):
        """`_run` narrows the wire shape but builds `fix` from the row it was
        given, so the builder link keeps its agent and refused tool."""
        from app.services.agent_activity import _run

        out = _run({"id": "r1", "status": "needs_attention", "agent_id": "a1", "attention_tool": "write_file",
                    "trigger_kind": "schedule", "acknowledged_at": None})
        assert out["fix"]["href"] == "/agents?open=a1&section=approvals&tool=write_file"
        assert "attention_tool" not in out and "agent_id" not in out
