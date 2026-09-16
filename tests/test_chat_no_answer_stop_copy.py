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


class TestNoAnswerStopCopy:
    def test_the_servers_own_sentence_is_what_the_reader_sees(self):
        """One source of truth: the runner authors the words, the client shows
        them. Two copies of a sentence drift, and this one has to keep telling
        the reader how to resume."""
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
