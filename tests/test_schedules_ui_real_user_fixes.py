"""UI bugs found by walking the Schedules tab as a person would (2026-09-29).

Source-level pins, in the style of test_agents_schedules_panel.py: each names
the bug it guards so a regression reads as the bug, not as a string diff.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestDevinRound3:
    def test_a_listing_s_fix_is_built_from_the_full_run(self):
        """`_run` narrows the wire shape but builds `fix` from the row it was
        given, so the builder link keeps its agent and refused tool."""
        from app.services.agent_activity import _run

        out = _run({"id": "r1", "status": "needs_attention", "agent_id": "a1", "attention_tool": "write_file",
                    "trigger_kind": "schedule", "acknowledged_at": None})
        assert out["fix"]["href"].startswith("/agents?open=a1&section=approvals&tool=write_file&ask=")
        assert "attention_tool" not in out and "agent_id" not in out
