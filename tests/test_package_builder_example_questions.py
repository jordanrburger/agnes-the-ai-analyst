"""Writing the questions the chat landing suggests.

The landing offers a data package's `example_questions` under the composer —
four at a time, round-robin across the packages a reader can reach, gated on
the package being readable and the instance having the query tool. Until this
field existed there was nowhere in the product to write one: the only writers
were `POST` / `PUT /api/data-packages`, so an instance that had not scripted
against the API had none, on every package, and the first screen fell through
to questions derived from the metric catalog.

The parsing runs the SHIPPED bytes, sliced out of `package_drawer.js` and
executed — the drawer builds itself through `innerHTML`, which no shim here can
parse, and transcribing the branch into the harness would measure the
transcription. Same approach as `test_package_builder_applies_groups.py`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

DRAWER = Path("app/web/static/js/components/package_drawer.js")


def _slice_indented(src: str, opener: str) -> str:
    """A function declared inside the component's IIFE (two-space indent)."""
    start = src.index(opener)
    end = src.index("\n  }\n", start) + len("\n  }\n")
    return src[start:end]


def _run(textarea: str) -> dict:
    node = shutil.which("node")
    if not node:  # pragma: no cover - environment dependent
        pytest.skip("node is not available")
    src = DRAWER.read_text(encoding="utf-8")
    script = "\n".join(
        [
            "var els = { questions: { value: %s } };" % json.dumps(textarea),
            # The caps live next to the parser and are the server's own.
            src[src.index("  var QUESTIONS_MAX = 12;") : src.index("  function questionLines()")],
            _slice_indented(src, "  function questionLines() {"),
            _slice_indented(src, "  function questionsProblem(list) {"),
            "var list = questionLines();",
            "console.log(JSON.stringify({list: list, problem: questionsProblem(list)}));",
        ]
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(out.stdout)


class TestOnePerLine:
    def test_two_questions_become_two_entries(self):
        got = _run("Which accounts churned last quarter?\nHow did paid search convert?")
        assert got["list"] == [
            "Which accounts churned last quarter?",
            "How did paid search convert?",
        ]
        assert got["problem"] is None

    def test_blank_lines_are_how_people_separate_thoughts(self):
        """Dropped rather than sent: an empty string would reach the landing
        page as a suggestion row with no words in it."""
        got = _run("First?\n\n\nSecond?\n")
        assert got["list"] == ["First?", "Second?"]

    def test_surrounding_whitespace_is_not_part_of_the_question(self):
        got = _run("   Which accounts churned?   ")
        assert got["list"] == ["Which accounts churned?"]

    def test_an_empty_box_sends_an_empty_list_not_a_blank_question(self):
        got = _run("")
        assert got["list"] == []
        assert got["problem"] is None


from app.api.data_packages import (  # noqa: E402
    EXAMPLE_QUESTION_MAX_CHARS as CHARS_MAX,
)
from app.api.data_packages import (  # noqa: E402
    EXAMPLE_QUESTIONS_MAX_COUNT as COUNT_MAX,
)


class TestTheCapsAreTheServersOwn:
    """The browser's caps must be the ENDPOINT's caps, not a copy of them.

    `EXAMPLE_QUESTIONS_MAX_COUNT` / `EXAMPLE_QUESTION_MAX_CHARS` in
    app/api/data_packages.py are the rule; the drawer checks them client-side so
    a long paste comes back as a sentence instead of a 422 the admin has to
    decode, and the builder imports them so a proposal cannot be born invalid.
    Read from Python here rather than written out again — a test that restates
    the number cannot notice the number moving.
    """

    def test_the_limit_is_allowed(self):
        got = _run("\n".join(f"Q{i}?" for i in range(COUNT_MAX)))
        assert got["problem"] is None

    def test_one_over_is_refused_with_the_count(self):
        got = _run("\n".join(f"Q{i}?" for i in range(COUNT_MAX + 1)))
        assert got["problem"] is not None
        assert str(COUNT_MAX) in got["problem"] and str(COUNT_MAX + 1) in got["problem"]

    def test_a_question_over_the_character_cap_is_refused(self):
        got = _run("Q" * (CHARS_MAX + 1))
        assert got["problem"] is not None
        assert str(CHARS_MAX) in got["problem"]

    def test_the_builder_proposes_under_the_same_caps(self):
        """The third copy of this rule, and the one that used to be two loose
        integers in `package_builder.py`."""
        from app.api.package_builder import MAX_QUESTION_CHARS, MAX_QUESTIONS

        assert (MAX_QUESTIONS, MAX_QUESTION_CHARS) == (COUNT_MAX, CHARS_MAX)

    def test_exactly_two_hundred_is_fine(self):
        got = _run("Q" * 200)
        assert got["problem"] is None

    def test_the_message_counts_how_many_are_too_long(self):
        got = _run("Q" * 201 + "\n" + "W" * 201)
        assert got["problem"].startswith("2 questions")


class TestItReachesBothPayloads:
    """A field that renders and parses and is never sent is the failure this
    guards. Asserted inside the submit function's own text rather than over the
    whole file, so a mention in a comment elsewhere cannot satisfy it."""

    def _submit(self) -> str:
        src = DRAWER.read_text(encoding="utf-8")
        # `submit` is the last function in the component's IIFE, so its text
        # runs to the closing `})();`.
        start = src.index("  function submit() {")
        return src[start : src.index("\n})();", start)]

    def test_the_edit_payload_always_sends_the_list(self):
        """`[]` included: the repo writes any non-None value, so an emptied box
        has to send the empty list or a suggestion could never be taken back
        off the landing page once written."""
        body = self._submit()
        assert "example_questions: questions," in body

    def test_the_create_payload_keeps_the_column_null_when_there_are_none(self):
        body = self._submit()
        assert "example_questions: questions.length ? questions : null," in body

    def test_the_validation_runs_before_either_mode_branches(self):
        body = self._submit()
        assert body.index("questionsProblem(questions)") < body.index("st.mode === 'edit'")


class TestTheFieldIsOnThePage:
    def test_the_builder_renders_a_labelled_textarea(self):
        src = DRAWER.read_text(encoding="utf-8")
        assert 'id="pdw-questions"' in src
        assert 'for="pdw-questions"' in src
        # The hint has to say where they show up: a question written here
        # appears to every reader who can reach the package, which is not
        # guessable from the field's own label.
        assert "under the chat" in src and "composer" in src

    def test_editing_a_package_loads_the_questions_it_has(self):
        src = DRAWER.read_text(encoding="utf-8")
        assert "els.questions.value = (pkg.example_questions || []).join" in src

    def test_a_parked_draft_keeps_them(self):
        """Create mode persists the draft when the admin leaves to connect a
        source; a field left out of that comes back empty."""
        src = DRAWER.read_text(encoding="utf-8")
        assert "questions: els.questions.value," in src
        assert "els.questions.value = d.questions || '';" in src
