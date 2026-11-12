from __future__ import annotations

from app.chat.kai_engine_provider import TURN_PAUSED_MESSAGE


def test_text_only_surfaces_are_told_what_happened_and_how_to_resume():
    assert "runaway spend" in TURN_PAUSED_MESSAGE
    assert '"continue"' in TURN_PAUSED_MESSAGE
    assert "background" in TURN_PAUSED_MESSAGE
