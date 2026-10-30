"""A turn stopped because nobody answered a question is not "too long".

The complaint behind the whole change was that looking away for a few minutes
let Agnes "run wild on its own assumptions". Stopping the turn instead is the
fix — but only if the reader is told what actually happened. The generic
timeout copy ("That took too long and was stopped. Try a narrower question")
blames their question for being too broad, when the question was fine and they
were simply away, and it points at the one next step that does not help.

Runs the SHIPPED module under node, like the copy tests beside it: a guard
that re-extracted the function body would keep passing after this module
stopped being the one the app loads.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from app.chat.runner import turn_stopped_no_answer_message

# Default-brand copy, matched against the node-driven JS below where no
# instance brand override is in play — see the dedicated white-label test
# further down for the configurable case.
TURN_STOPPED_NO_ANSWER = turn_stopped_no_answer_message()

CHAT_JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "chat.js"


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available — the client-copy test needs a runtime")
    return node


def _run_chat_js_snippet(script: str):
    """Execute a plain (non-module) script against `node`. Used for pure
    helpers sliced out of chat.js — the whole module cannot be imported
    outside a browser DOM (test_chat_facts_rendering_ui.py's precedent)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available — the client-copy test needs a runtime")
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    return out.stdout


def _interrupted_reason_fn() -> str:
    js = CHAT_JS.read_text()
    start = js.index("function _isInterruptedRow(m) {")
    end = js.index("/** A message from history.")
    return js[start:end]


class TestNoAnswerMessageIsWhiteLabelSafe:
    """The server-authored half of the same bug: both sentences hardcoded
    the literal "Agnes" instead of the instance's configurable product
    brand, which leaks into a white-labeled deployment's own users' chat
    transcripts. The matching client-side half is
    ``TestNoAnswerStopCopyIsWhiteLabelSafe`` above."""

    def test_turn_stopped_message_uses_the_configured_brand(self, monkeypatch):
        monkeypatch.setenv("AGNES_INSTANCE_BRAND_SHORT", "Acme IQ")
        from app.chat import runner

        message = runner.turn_stopped_no_answer_message()
        assert "Acme IQ stopped here" in message
        assert "Agnes" not in message

    def test_turn_stop_failed_message_uses_the_configured_brand(self, monkeypatch):
        monkeypatch.setenv("AGNES_INSTANCE_BRAND_SHORT", "Acme IQ")
        from app.chat import runner

        message = runner.turn_stop_failed_no_answer_message()
        assert "Acme IQ tried to stop this turn" in message
        assert "Agnes" not in message
