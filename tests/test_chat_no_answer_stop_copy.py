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
import re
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

    def test_no_global_at_all_still_falls_back_to_agnes(self):
        """The default page load, and every other node context in this file
        (``_run_js``), never sets the global — must not blow up or go blank."""
        (copy,) = _copy([["human_input_timeout", ""]])
        assert "no answer provided, so agnes stopped here" in copy.lower()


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


class TestReloadInterruptedRowReadsTheReason:
    """`_interruptedReason` is the pure lookup the reload note (below) keys
    its copy on — extracted and run without a DOM, same precedent as
    test_chat_facts_rendering_ui.py."""

    def test_reads_the_reason_off_the_interrupted_marker(self):
        script = (
            _interrupted_reason_fn()
            + """
            process.stdout.write(JSON.stringify([
              _interruptedReason({tool_calls: [{interrupted: true, reason: "human_input_timeout"}]}),
              _interruptedReason({tool_calls: [{interrupted: true, reason: "idle_ttl"}]}),
              _interruptedReason({tool_calls: [{tool: "Bash"}]}),
              _interruptedReason({tool_calls: null}),
              _interruptedReason({}),
            ].map(v => v === undefined ? null : v)));
            """
        )
        assert json.loads(_run_chat_js_snippet(script)) == ["human_input_timeout", "idle_ttl", None, None, None]


class TestReloadRendersTheSameNoAnswerCopy:
    """The bug (#2834 / TEAG-215): a question/approval nobody answered ends
    the turn on the server's own `TURN_STOPPED_NO_ANSWER` sentence live, but
    a RELOAD used to show the generic "this answer was interrupted" note
    instead — the reload path never looked at *why* the row was interrupted,
    only whether it was. Pinned structurally (the branch builds a DOM node,
    which this repo has no jsdom to execute) — same trade-off
    test_chat_facts_rendering_ui.py documents for DOM-building helpers.
    """

    def test_the_interrupted_note_branches_on_the_timeout_reason(self):
        js = CHAT_JS.read_text()
        start = js.index('if (m.role === "assistant" && _isInterruptedRow(m)) {')
        body = js[start : js.index("nodes.push(note);", start) + len("nodes.push(note);")]
        assert re.search(r"_NOTICE_REASONS = new Set\(\[[^\]]*\"human_input_timeout\"", js)
        assert "_NOTICE_REASONS.has(_interruptedReason(m))" in body
        assert "chatErrorCopy(m.content, _interruptedReason(m))" in body, (
            "the reload note must reuse the server's own centralized copy, not author a third version of it"
        )
        # The generic note is still the fallback for every OTHER interrupted
        # reason (idle_ttl, ws_disconnect, a server restart, ...).
        assert "This answer was interrupted before it finished." in body


class TestReloadDoesNotDoubleRenderTheInterruptedNotice:
    """A tool-first turn (a question raised with no preceding prose) has NO
    text part, so ``m.parts`` is all-tool — the "degenerate row" branch below
    used to push ``m.content`` into its own bubble via ``pushTextBubble``
    unconditionally, and ``m.content`` IS the interrupted-turn notice for a
    row ``_isInterruptedRow`` flags. The SEPARATE branch above then renders
    the SAME text again (via ``chatErrorCopy``) in the warning note under it
    — a reload showed the identical sentence twice.

    Pinned structurally like ``TestReloadRendersTheSameNoAnswerCopy`` above
    (the branch builds a DOM node; this repo has no jsdom to execute it),
    node-executed where the logic is a pure ternary that does not need one.
    """

    def _degenerate_row_branch(self) -> str:
        js = CHAT_JS.read_text()
        start = js.index("// Degenerate row: tools but no text at all.")
        end = js.index("\n", js.index("if (primary === null) pushTextBubble("))
        return js[start:end]

    def test_the_degenerate_branch_suppresses_content_for_an_interrupted_row(self):
        body = self._degenerate_row_branch()
        assert 'if (primary === null) pushTextBubble(_isInterruptedRow(m) ? "" : m.content);' in body, (
            "an interrupted degenerate row must not re-push m.content — the warning note below already renders it"
        )

    def test_pushtextbubble_still_runs_for_an_interrupted_row(self):
        """`primary` is dereferenced unconditionally right after this whole
        `if/else` block (`const bubble = primary.querySelector(...)`), so
        skipping the call outright for an interrupted row would crash on a
        null `primary` — only the CONTENT is suppressed, never the call."""
        body = self._degenerate_row_branch()
        assert "pushTextBubble(" in body
        assert "if (_isInterruptedRow(m)) return;" not in body, (
            "the fix must still call pushTextBubble, just with empty content"
        )

    def test_the_ternary_evaluates_correctly_under_node(self):
        script = """
            function _isInterruptedRow(m) {
              return Array.isArray(m.tool_calls) && m.tool_calls.some(tc => tc && tc.interrupted === true);
            }
            const calls = [];
            const pushTextBubble = (text) => { calls.push(text); };
            function degenerateRowPush(m) {
              if (true) pushTextBubble(_isInterruptedRow(m) ? "" : m.content);
            }
            const interrupted = {
              content: "This answer was interrupted before it finished.",
              tool_calls: [{ interrupted: true, reason: "human_input_timeout" }],
            };
            const ordinary = { content: "ran a tool, said nothing else", tool_calls: [{ tool: "Bash" }] };
            degenerateRowPush(interrupted);
            degenerateRowPush(ordinary);
            process.stdout.write(JSON.stringify(calls));
            """
        assert json.loads(_run_chat_js_snippet(script)) == ["", "ran a tool, said nothing else"]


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

    def test_default_local_config_still_says_agnes(self):
        """No env/YAML override configured (this repo's own local test
        config) resolves to the literal default — this is the case every
        OTHER test in this file (and test_chat_manager.py,
        test_chat_question_gate.py, test_kai_engine_provider.py) compares
        against."""
        from app.chat import runner

        assert "Agnes stopped here" in runner.turn_stopped_no_answer_message()
