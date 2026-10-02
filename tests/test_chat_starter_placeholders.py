"""The starter placeholder parser, executed — not grepped.

`resolvePlaceholders` decides the one thing that stops a suggestion sending:
whether its author left a blank in it. The guard over it used to be a text
scan of the source, and a scan cannot notice either of the defects this file
was written after finding.

The first was a hang. The pattern was ``\\s*([^}]+?)\\s*`` between braces —
two quantifiers competing for the same whitespace — so a question containing
``{{`` with no closing braces backtracked catastrophically: 1.2s at 2,000
trailing spaces, 76s at 8,000, on the main thread, twice per card. An admin
pasting a multi-line draft into ``example_questions`` would have frozen the
landing page for every reader of that instance.

The second was a leak: only the first blank was resolved, so
"Compare {{metric}} in {{period}}" put the literal second placeholder on the
face of the card — the exact authoring syntax the marking exists to hide.

Both were invisible to a scan of the file, and both are one call away.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

DASH = Path("app/web/static/js/chat_dashboard.js")


def _fn() -> str:
    """The function's own source, sliced from the module.

    It has no dependencies beyond the language, so it runs standalone; taking
    it from the file rather than restating it here is what keeps this test
    honest when the implementation changes.
    """
    src = DASH.read_text(encoding="utf-8")
    start = src.index("export function resolvePlaceholders(raw) {")
    end = src.index("\n}\n", start) + 3
    return src[start:end].replace("export function", "function", 1)


def _run(inputs: list[str]) -> list[dict | None]:
    node = shutil.which("node")
    if not node:  # pragma: no cover - environment dependent
        pytest.skip("node is not available")
    script = _fn() + "\nconsole.log(JSON.stringify(%s.map(resolvePlaceholders)));" % json.dumps(inputs)
    out = subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(out.stdout)


def test_a_plain_question_has_no_blanks_and_so_will_send():
    assert _run(["Which accounts churned last quarter?"]) == [None]


def test_one_blank_is_stripped_and_its_span_returned():
    (got,) = _run(["What was net revenue retention in {{quarter}}?"])
    assert got["text"] == "What was net revenue retention in quarter?"
    (from_, to) = got["spans"][0]
    assert got["text"][from_:to] == "quarter"


def test_every_blank_is_resolved_not_just_the_first():
    (got,) = _run(["Compare {{metric}} in {{period}}"])
    assert got["text"] == "Compare metric in period"
    assert [got["text"][a:b] for a, b in got["spans"]] == ["metric", "period"]
    assert "{{" not in got["text"], "authoring syntax reached the reader"


def test_a_blank_at_the_very_start_is_handled():
    (got,) = _run(["{{period}} revenue by region"])
    assert got["text"] == "period revenue by region"
    assert got["spans"][0] == [0, len("period")]


def test_an_empty_blank_names_nothing_and_is_left_alone():
    assert _run(["Revenue in {{   }} by region"]) == [None]


@pytest.mark.parametrize("bad", ["Cost of {{a{b}}", "Cost of {{", "}}{{", "{{}}"])
def test_malformed_braces_never_produce_a_phantom_blank(bad):
    got = _run([bad])[0]
    if got is not None:
        # Whatever it found, it must not have invented an empty selection.
        for a, b in got["spans"]:
            assert b > a


def test_an_unterminated_blank_returns_immediately():
    """The hang, pinned. 20,000 characters is far past what killed the old
    pattern; a linear parser does not notice the difference."""
    started = time.monotonic()
    assert _run(["What was {{" + " " * 20000]) == [None]
    elapsed = time.monotonic() - started
    assert elapsed < 5, f"resolvePlaceholders backtracks: {elapsed:.1f}s"


def test_the_pattern_cannot_backtrack():
    """A structural guard beside the timing one: the timing test only fails
    once the input is long enough, and the next person to touch this should
    not have to rediscover why the braces exclude `{`."""
    body = _fn()
    pattern = re.search(r"const re = (/.+?/g);", body)
    assert pattern, "the placeholder pattern moved — re-check it for backtracking"
    assert pattern.group(1) == r"/\{\{([^{}]+)\}\}/g", (
        "a nested or lazy quantifier between the braces reintroduces the hang"
    )
