"""What a clicked suggestion does — executed, not grepped.

`_runAction` is the whole of "click = send", and it has four ways out. Three
of them used to be a bare `return`: a button that does nothing when pressed,
on the page's most-looked-at block. The rule this file pins is that **no path
out of a click is silent** — every one either starts a turn, fills the
composer, or says why it could not.

Run through node like `test_chat_starter_placeholders.py`: the function is
sliced from the module with its one real dependency, and the three module
bindings it reaches for (`_submitPrompt`, `_fillComposer`,
`showSuggestionFailure`) are recording stubs. Grepping the source for
"showSuggestionFailure" would pass with the call sitting behind an `if
(false)`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

DASH = Path("app/web/static/js/chat_dashboard.js")


def _slice(src: str, opener: str) -> str:
    start = src.index(opener)
    end = src.index("\n}\n", start) + 3
    return src[start:end].replace("export function", "function", 1)


def _click(action: dict, *, submit=True, fill=True) -> dict:
    """Run `_runAction(action)` and report which affordance answered.

    `submit`/`fill` say which handlers chat.js has wired — both are absent
    until it finishes booting, which is a real state a reader can click in.
    """
    node = shutil.which("node")
    if not node:  # pragma: no cover - environment dependent
        pytest.skip("node is not available")
    src = DASH.read_text(encoding="utf-8")
    script = "\n".join(
        [
            _slice(src, "export function resolvePlaceholders(raw) {"),
            _slice(src, "function _runAction(action) {"),
            "const calls = {submitted: [], filled: [], failed: []};",
            "const _submitPrompt = %s;" % ("(t) => calls.submitted.push(t)" if submit else "null"),
            "const _fillComposer = %s;"
            % ("(t, o) => calls.filled.push([t, (o || {}).select || null])" if fill else "null"),
            "function showSuggestionFailure(msg, retry) { calls.failed.push([msg, typeof retry === 'function']); }",
            "_runAction(%s);" % json.dumps(action),
            "console.log(JSON.stringify(calls));",
        ]
    )
    out = subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(out.stdout)


def _starter(**over) -> dict:
    action = {
        "id": "agent-starter-0",
        "kind": "prompt",
        "title": "Which accounts churned last quarter?",
        "prompt": "Which accounts churned last quarter?",
        "available": True,
    }
    action.update(over)
    return action


class TestTheClickThatWorks:
    def test_a_plain_question_sends_as_typed(self):
        calls = _click(_starter())
        assert calls["submitted"] == ["Which accounts churned last quarter?"]
        assert calls["filled"] == []
        assert calls["failed"] == []

    def test_a_question_with_a_blank_prefills_with_the_blank_selected(self):
        """The one exception to click = send, declared in the content rather
        than inferred here: sending would ask a question nobody wrote."""
        calls = _click(
            _starter(
                title="Sessions from paid search in {{period}}?",
                prompt="Sessions from paid search in {{period}}?",
            )
        )
        assert calls["submitted"] == []
        (text, span) = calls["filled"][0]
        assert text == "Sessions from paid search in period?"
        assert text[span[0] : span[1]] == "period"
        assert calls["failed"] == []

    def test_what_the_row_says_and_what_gets_sent_can_differ(self):
        """The instance-access starters ("Who has access to which data?") are a
        short question over a long instruction, so the row and the message are
        not the same string. Pinned here because the send path reads `prompt`
        and the row reads `title`, and a handler that sent the title would look
        right on every data question — where the two are equal — and quietly
        ask the governance ones as three-word riddles."""
        calls = _click(
            _starter(
                title="Who has access to which data?",
                prompt=(
                    "Give me an access picture of this instance: which data packages exist, "
                    "which groups are granted each one, and roughly how many people are in "
                    "those groups. Check the real state rather than guessing."
                ),
            )
        )
        assert calls["submitted"] == [
            "Give me an access picture of this instance: which data packages exist, "
            "which groups are granted each one, and roughly how many people are in "
            "those groups. Check the real state rather than guessing."
        ]
        assert calls["filled"] == []

    def test_a_zero_data_task_sends_its_own_opener(self):
        calls = _click(
            {
                "id": "zero-how-to-connect",
                "kind": "task",
                "title": "How do I connect our data?",
                "available": True,
                "task": {"opener": "How do I connect our data, and what happens after that?"},
            }
        )
        assert calls["submitted"] == ["How do I connect our data, and what happens after that?"]

    def test_a_task_with_braces_in_its_opener_still_sends(self):
        """The prefill exception is for PROMPTS — an authored question — not
        for a guided task, whose opener is ours and is never a template."""
        calls = _click(
            {
                "id": "zero",
                "kind": "task",
                "title": "t",
                "available": True,
                "task": {"opener": "What is {{this}}?"},
            }
        )
        assert calls["submitted"] == ["What is {{this}}?"]
        assert calls["filled"] == []


class TestNoPathOutIsSilent:
    def test_a_starter_with_no_question_behind_it_says_so(self):
        """Unreachable from the server's own blocks (a blank question never
        reaches one) and reachable from a malformed embed. It used to be a bare
        `return`: a button that does nothing when pressed."""
        calls = _click(_starter(prompt="", title=""))
        assert calls["submitted"] == []
        assert calls["filled"] == []
        assert len(calls["failed"]) == 1
        assert "missing its question" in calls["failed"][0][0]

    def test_a_click_before_chat_js_has_wired_anything_says_so(self):
        calls = _click(_starter(), submit=False, fill=False)
        assert calls["submitted"] == []
        assert len(calls["failed"]) == 1
        assert "isn't ready" in calls["failed"][0][0]

    def test_a_blank_question_with_no_composer_wired_says_so(self):
        calls = _click(
            _starter(title="Sessions in {{period}}?", prompt="Sessions in {{period}}?"),
            submit=False,
            fill=False,
        )
        assert len(calls["failed"]) == 1
        assert "isn't ready" in calls["failed"][0][0]

    def test_a_blank_question_falls_back_to_sending_when_only_submit_is_wired(self):
        """Degrades to the plain behaviour rather than to a dead button — the
        blank goes out as the author wrote it, which is worse copy and a real
        answer."""
        calls = _click(
            _starter(title="Sessions in {{period}}?", prompt="Sessions in {{period}}?"),
            fill=False,
        )
        assert calls["submitted"] == ["Sessions in period?"]
        assert calls["failed"] == []

    def test_an_unavailable_action_does_nothing_at_all(self):
        """The one silent path that stays silent, and the renderer makes it
        unreachable: an unavailable card is `disabled` and carries no click
        listener, so this is belt over braces rather than a live state."""
        calls = _click(_starter(available=False))
        assert calls == {"submitted": [], "filled": [], "failed": []}


# What the failure LOOKS like — that it un-hides the row, reuses one box, and
# that its retry calls back — is in `tests/test_chat_reach_line.py`, which runs
# `showSuggestionFailure` against a fake document. It was three
# `assert "…" in source` greps here, which is exactly what this file's own
# docstring says would pass with the call sitting behind an `if (false)`.
