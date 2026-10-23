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

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.chat.runner import turn_stopped_no_answer_message

# Default-brand copy, matched against the node-driven JS below where no
# instance brand override is in play — see the dedicated white-label test
# further down for the configurable case.
TURN_STOPPED_NO_ANSWER = turn_stopped_no_answer_message()

CHAT_ERRORS_JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "chat_errors.js"
CHAT_JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "chat.js"


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available — the client-copy test needs a runtime")
    return node


def _run_js(body: str):
    script = f"import * as M from {json.dumps(CHAT_ERRORS_JS.as_uri())};\n{body}\n"
    out = subprocess.run([_node(), "--input-type=module", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    return json.loads(out.stdout)


def _copy(cases):
    return _run_js(f"process.stdout.write(JSON.stringify({json.dumps(cases)}.map(([k, m]) => M.chatErrorCopy(m, k))));")


def _tone(cases):
    return _run_js(f"process.stdout.write(JSON.stringify({json.dumps(cases)}.map(([k, m]) => M.chatErrorTone(m, k))));")


def _run_js_with_brand(brand: str, body: str):
    """Like ``_run_js``, but with ``window.AGNES_BRAND_SHORT`` set before the
    module loads — chat_errors.js reads it once, at module-scope, exactly
    like a real page load with chat.html's inline global set before the
    module script tag. A dynamic ``import()`` (rather than the static one
    ``_run_js`` uses) is what lets the global land before the module body
    runs."""
    script = (
        f"globalThis.window = {{ AGNES_BRAND_SHORT: {json.dumps(brand)} }};\n"
        f"const M = await import({json.dumps(CHAT_ERRORS_JS.as_uri())});\n{body}\n"
    )
    out = subprocess.run([_node(), "--input-type=module", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    return json.loads(out.stdout)


def _copy_with_action(cases):
    return _run_js(
        "process.stdout.write(JSON.stringify("
        f"{json.dumps(cases)}.map(([k, m]) => M.chatErrorCopy(m, k, {{ canResume: true }}))));"
    )


class TestNoAnswerStopCopy:
    def test_the_servers_own_sentence_is_what_the_reader_sees(self):
        """The runner authors the words, the client shows them. Two copies of a
        sentence drift, and this one has to keep telling the reader how to
        resume. (The one surface that rewords it — the browser, which puts a
        Continue button where the typed word was — is pinned separately in
        TestResumingWithoutTyping.)"""
        (copy,) = _copy([["human_input_timeout", TURN_STOPPED_NO_ANSWER]])
        assert copy == TURN_STOPPED_NO_ANSWER
        assert "no answer provided" in copy.lower()
        assert "continue" in copy.lower()

    def test_it_never_falls_into_the_generic_took_too_long_branch(self):
        """The kind carries the word "timeout", so without its own branch it
        lands in the family that tells the reader to narrow their question."""
        for copy in _copy(
            [
                ["human_input_timeout", TURN_STOPPED_NO_ANSWER],
                ["human_input_timeout", ""],
            ]
        ):
            assert "took too long" not in copy.lower()
            assert "narrower question" not in copy.lower()


class TestNoAnswerStopCopyIsWhiteLabelSafe:
    """A white-labeled instance's OWN product name belongs in its own users'
    transcripts, never the literal "Agnes" — the bug this ticket fixes.
    chat.html sets `window.AGNES_BRAND_SHORT` before this module loads (see
    the matching Python-side test in ``TestNoAnswerMessageIsWhiteLabelSafe``
    below for the server-authored half of the same sentence)."""

    def test_the_fallback_sentence_uses_the_configured_brand(self):
        (copy,) = _run_js_with_brand(
            "Acme",
            'process.stdout.write(JSON.stringify([M.chatErrorCopy("", "human_input_timeout")]));',
        )
        assert "no answer provided, so acme stopped here" in copy.lower()
        assert "agnes" not in copy.lower()

    def test_the_with_action_sentence_uses_the_configured_brand(self):
        (copy,) = _run_js_with_brand(
            "Acme",
            "process.stdout.write(JSON.stringify([M.chatErrorCopy('', 'human_input_timeout', { canResume: true })]));",
        )
        assert "no answer provided, so acme stopped here" in copy.lower()
        assert "agnes" not in copy.lower()


class TestResumingWithoutTyping:
    """Why would we have someone type continue? Why is there not a button to
    send the message for them? — the report behind the Continue control.

    The word is still the mechanism (a turn resumes on an ordinary message),
    so what changes is who types it. Which means the SENTENCE has to change
    too: an instruction to type something, printed beside a button that does
    exactly that, is the busywork being removed.
    """

    def test_every_other_surface_keeps_the_typed_instruction(self):
        """Slack, Telegram and any client too old to draw the button have the
        word as their ONLY way back, so the server keeps authoring it."""
        assert "continue" in TURN_STOPPED_NO_ANSWER.lower()
        (copy,) = _copy([["human_input_timeout", TURN_STOPPED_NO_ANSWER]])
        assert copy == TURN_STOPPED_NO_ANSWER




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
