"""/agents keeps the preview and Create-turn rules the Library builder shared
with it while both were Jinja pages."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ROOT / "app" / "web" / "templates" / "agents.html"


def test_every_preview_send_handles_its_rejection():
    """`send()` rejects when the session cannot be opened. The pane already
    shows why, so a render-only caller ignores it — but deliberately, with a
    catch, never as an unhandled rejection in the console on every failure."""
    text = AGENTS.read_text(encoding="utf-8")
    calls = [m.end() for m in re.finditer(r"\bpreview\.send\(", text)]
    assert calls, "agents.html: no preview.send( call — re-point this guard"
    for end in calls:
        rest = text[end : end + 200]
        assert re.match(r"[^;]*?\)\.catch\(function", rest), "agents.html: preview.send( without a .catch"


def test_a_stopped_turn_logs_nothing_and_hands_the_text_back():
    """A Stop on the one-shot Create turn rejects with kind `stopped`
    (BuilderShell.turn). It was logged as "builder turn failed"; the author
    stopped it, so it is not an error — and the message still comes back."""
    text = AGENTS.read_text(encoding="utf-8")
    line = "if (err.kind !== 'stopped') console.error('agents: builder turn failed', err);"
    assert line in text
    catch = text[text.index(line) :][:1600]
    assert "if (err.kind === 'stopped') convErr = null;" in catch
    assert "if (text" in catch, "the message is still handed back after a Stop"
