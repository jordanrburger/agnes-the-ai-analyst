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

from app.chat.runner import TURN_STOPPED_NO_ANSWER

CHAT_ERRORS_JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "chat_errors.js"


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

    def test_an_empty_message_still_says_what_happened(self):
        """A frame that reaches the client without its message must not
        degrade to "Agnes could not finish that answer"."""
        (copy,) = _copy([["human_input_timeout", ""]])
        assert "no answer provided" in copy.lower()
        assert "could not finish" not in copy.lower()

    def test_it_is_a_warning_not_a_fault(self):
        """Nothing broke: a person stepped away and Agnes waited, then stopped.
        The danger palette is for a crashed runner."""
        assert _tone([["human_input_timeout", TURN_STOPPED_NO_ANSWER]]) == ["warn"]


class TestResumingWithoutTyping:
    """Why would we have someone type continue? Why is there not a button to
    send the message for them? — the report behind the Continue control.

    The word is still the mechanism (a turn resumes on an ordinary message),
    so what changes is who types it. Which means the SENTENCE has to change
    too: an instruction to type something, printed beside a button that does
    exactly that, is the busywork being removed.
    """

    def test_the_sentence_beside_the_button_does_not_ask_them_to_type(self):
        (copy,) = _copy_with_action([["human_input_timeout", TURN_STOPPED_NO_ANSWER]])
        assert "type" not in copy.lower()
        assert '"continue"' not in copy
        # It still says what happened and that there is a way on.
        assert "no answer provided" in copy.lower()

    def test_every_other_surface_keeps_the_typed_instruction(self):
        """Slack, Telegram and any client too old to draw the button have the
        word as their ONLY way back, so the server keeps authoring it."""
        assert "continue" in TURN_STOPPED_NO_ANSWER.lower()
        (copy,) = _copy([["human_input_timeout", TURN_STOPPED_NO_ANSWER]])
        assert copy == TURN_STOPPED_NO_ANSWER

    def test_the_option_changes_nothing_for_any_other_kind(self):
        """`canResume` is about one frame kind. A caller that passes it on a
        crashed runner must still read about the crashed runner."""
        (plain,) = _copy([["subprocess_crashed", "boom"]])
        (with_action,) = _copy_with_action([["subprocess_crashed", "boom"]])
        assert plain == with_action


class TestTheButtonIsWired:
    """The copy above is only half of it — a sentence that stops telling the
    reader to type "continue" is a regression unless the control it defers to
    is actually on screen. Read from the SHIPPED chat.js for the same reason
    the copy tests run the shipped module.
    """

    def test_chat_js_renders_a_continue_control_for_a_resumable_stop(self):
        js = (CHAT_ERRORS_JS.parent / "chat.js").read_text()
        assert "canResume" in js
        assert 'label: "Continue"' in js
        assert 'submitUserMessage("continue")' in js

    def test_it_is_offered_only_when_the_stop_actually_landed(self):
        """The same frame kind carries the variant where the stop did NOT land
        and the turn may still be running (TURN_STOP_FAILED_NO_ANSWER). A
        Continue there starts a second turn on top of a live one."""
        js = (CHAT_ERRORS_JS.parent / "chat.js").read_text()
        assert "frame.resumable === true" in js

    def test_the_offer_is_withdrawn_once_anyone_says_anything(self):
        """Pick up from this point is an offer about the conversation's TAIL,
        and a
        user message moves it. Disabling the button in its own click handler
        covers a double-click and nothing else: an offer nobody clicked used to
        stay live in scrollback, so replying by hand and scrolling back later
        fired `continue` into a conversation that had moved on (Devin Review on
        #2605).

        Pinned on the seam rather than on the call site: `renderMessage` is the
        one funnel every user bubble passes through — this client's echo, a
        co-drive peer's message, a history replay — so retiring there is what
        makes "whoever sent it" true."""
        js = (CHAT_ERRORS_JS.parent / "chat.js").read_text()
        assert "function _retireNoteAction()" in js
        body = js[js.index("function renderMessage(m) {") :][:2000]
        assert 'if (m.role === "user") _retireNoteAction();' in body, (
            "a user bubble no longer withdraws the resume offer"
        )
