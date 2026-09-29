"""Frontmatter parser tests — real-YAML support (folded/literal blocks).

The line-based parser read ``description: >`` as the literal ``">"``,
so a perfectly good 500-char folded description failed the guardrail
floor with a misleading ``too_short``. The parser now feeds the block
through ``yaml.safe_load`` first and only falls back to the legacy
line-splitter when the block isn't valid YAML (so pre-existing
"YAML-ish" documents keep parsing exactly as before).
"""

from __future__ import annotations

import random
import re
import time

import pytest

from src.store_guardrails._frontmatter import (
    frontmatter_body_offset,
    parse_frontmatter,
)

_LONG = (
    "Generate a self-contained local documentation website that explains "
    "any git repository in business and technical terms."
)


class TestRealYaml:
    def test_folded_scalar_description(self):
        text = (
            "---\n"
            "name: repo-explainer\n"
            "description: >\n"
            "  Generate a self-contained local documentation website that explains\n"
            "  any git repository in business and technical terms.\n"
            "---\n\nBody.\n"
        )
        fm = parse_frontmatter(text)
        assert fm["name"] == "repo-explainer"
        assert fm["description"] == _LONG

    def test_literal_block_scalar(self):
        text = "---\nname: x\ndescription: |\n  Line one.\n  Line two.\n---\nBody.\n"
        fm = parse_frontmatter(text)
        assert fm["description"] == "Line one.\nLine two."

    def test_quoted_multiline_value(self):
        text = '---\nname: x\ndescription: "Spans\n  two lines with: a colon"\n---\nBody.\n'
        fm = parse_frontmatter(text)
        assert fm["description"] == "Spans two lines with: a colon"

    def test_value_with_colon_space_quoted(self):
        text = '---\ndescription: "Use when: things break badly"\n---\n'
        fm = parse_frontmatter(text)
        assert fm["description"] == "Use when: things break badly"

    def test_scalar_types_coerced_to_str(self):
        text = "---\nname: 123\nenabled: true\nweight: 1.5\n---\n"
        fm = parse_frontmatter(text)
        assert fm["name"] == "123"
        assert fm["enabled"] == "true"
        assert fm["weight"] == "1.5"

    def test_empty_value_is_empty_string(self):
        fm = parse_frontmatter("---\ndescription:\nname: x\n---\n")
        assert fm["description"] == ""


class TestLegacyFallback:
    """Documents that were parseable before must stay parseable."""

    def test_simple_key_values(self):
        fm = parse_frontmatter("---\nname: my-skill\ndescription: Something useful\n---\nBody")
        assert fm == {"name": "my-skill", "description": "Something useful"}

    def test_unquoted_colon_space_falls_back_to_line_parser(self):
        # `key: a: b` is invalid YAML — the legacy splitter's behavior
        # (split on first colon) is preserved via the fallback path.
        fm = parse_frontmatter("---\ndescription: Use when: things break\n---\n")
        assert fm["description"] == "Use when: things break"

    def test_comments_and_blank_lines_ignored(self):
        fm = parse_frontmatter("---\n# a comment\n\nname: x\n---\n")
        assert fm == {"name": "x"}

    def test_no_frontmatter(self):
        assert parse_frontmatter("Just a body, no fences.") == {}

    def test_non_dict_yaml_returns_empty(self):
        assert parse_frontmatter("---\n- a\n- b\n---\n") == {}

    def test_quotes_stripped(self):
        fm = parse_frontmatter("---\nname: 'quoted'\ndescription: \"also quoted\"\n---\n")
        assert fm == {"name": "quoted", "description": "also quoted"}


def test_body_offset_unchanged():
    text = "---\nname: x\n---\nBody starts here"
    assert text[frontmatter_body_offset(text) :].strip() == "Body starts here"


# ── linear time ──────────────────────────────────────────────────────────────

_N = 100_000

#: One hostile input per unbounded piece of the old ``^---\s*\n(.*?)\n---``
#: (DOTALL) pattern, each paired with the body the fix must still produce (or
#: ``None`` when nothing should match). ``\s*`` immediately followed by a
#: literal ``\n`` overlaps on every ``\n`` inside a run of whitespace — the
#: run is itself ``\s`` — so a run with no closing ``---`` forces the engine
#: to retry the lazy body from every position in the run.
_HOSTILE_FRONTMATTER_INPUTS = {
    "no newline anywhere after the opener": ("---" + " " * _N, None),
    "newlines after the opener, no closing --- anywhere": ("---" + "\n" * _N, None),
    "one real newline, then an unclosed body": ("---\n" + "x" * _N, None),
    "whitespace-heavy opener before a real block": (
        "---" + " \n" * (_N // 2) + "name: x\n---",
        "name: x",
    ),
    "long real body then a real closer": (
        "---\n" + ("a" * _N) + "\n---",
        "a" * _N,
    ),
}


class TestFrontmatterMatchIsLinear:
    """``_FRONTMATTER_RE`` was ``^---\\s*\\n(.*?)\\n---`` (DOTALL), matched
    against text a user uploads — a ``.skill`` file up to 1 MB, or any
    ``*.md`` inside a bundle up to 200 MB uncompressed. ``\\s*`` immediately
    followed by a literal ``\\n`` overlaps on every ``\\n`` INSIDE a run of
    whitespace (the run is itself ``\\s``), so a run with no closing ``---``
    forced the engine to retry the lazy body from every position in the run:
    100,000 newlines took over 20 seconds on this repo's own measurement, and
    the cost roughly quadruples per doubling. ``re`` holds the GIL for the
    whole match, so a worker thread does not help.
    """

    @pytest.mark.parametrize("case", sorted(_HOSTILE_FRONTMATTER_INPUTS))
    def test_a_long_run_in_any_position_stays_linear(self, case):
        from src.store_guardrails._frontmatter import match_frontmatter

        text, expected_body = _HOSTILE_FRONTMATTER_INPUTS[case]

        started = time.monotonic()
        m = match_frontmatter(text)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{case}: {elapsed:.1f}s"
        if expected_body is None:
            assert m is None, case
        else:
            body_start, body_end, _match_end = m
            assert text[body_start:body_end] == expected_body, case


# ── the replacement reads a document exactly as the regex did ───────────────

_OLD_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---", re.DOTALL)


def _old_match_frontmatter(text: str):
    """``(body_start, body_end, match_end)`` per the OLD regex, or ``None``.

    Kept HERE, as the oracle the replacement is compared with — never
    imported from the module under test."""
    m = _OLD_FRONTMATTER_RE.match(text)
    if not m:
        return None
    return (m.start(1), m.end(1), m.end())


#: Edge cases proven by hand against the old regex's own backtracking order,
#: including the exact traps the ``\s*`` / DOTALL-body overlap creates: an
#: EMPTY body when the whitespace run's last ``\n`` is itself immediately
#: followed by ``---`` (that ``\n`` can only be the closer's, not the
#: opener's), a run with no ``\n`` at all never matching however long it is,
#: a document that only starts matching AFTER position 0 (the pattern is
#: anchored — no leading content, however brief, may precede the opener), and
#: — found by fuzzing this very fix — a chain of several ``---``-delimited
#: blocks, where the nearest closer to an opener candidate is not necessarily
#: the one that candidate gets to use (an earlier opener may still reach it).
_FRONTMATTER_EDGE_CASES = [
    "",
    "-",
    "--",
    "---",
    "---\n",
    "x---\nname: y\n---",
    "x\n---\nname: y\n---",
    " ---\nname: x\n---",
    "---\n---",
    "---\n\n---",
    "---\n\n\n---",
    "--- \n---",
    "----\nname: x\n---",
    "---\r\nname: x\r\n---",
    "---  \n  \nname: x\n---",
    "---\nname: x\n---",
    "---\nname: x\n---\nbody",
    "---\n\n---\n\n---",
    "---\n---\n---",
    "---\n\n\n\n\n---",
    "---\n     \n---",
    "---     \n---",
    "---\t\n\t\n---",
    "---\nname: x\n---\n---\nname: y\n---",
    "---\n---x",
    "---\nx\n---x",
    "---\nx\n----",
    "---\n---\n---\n---",
    "---\n\n---\n---",
    "---\n---\n\n---",
    "---\n\n---\n\n---\n\n---",
    "---" + "\n" * 5 + "---",
    "---" + " " * 5 + "\n---",
    "---\n" + "\xa0" * 3 + "\n---",
]


class TestFrontmatterMatchReadsExactlyAsTheRegexDid:
    """Replacing the regex was a change of algorithm, not of behaviour, so the
    OLD pattern is the oracle: the edge cases above plus seeded random strings
    over the characters that matter — ``-``, ``\\n``, ``\\r``, space, tab,
    another Unicode whitespace character, and ordinary letters — including a
    corpus biased toward several ``---``-delimited blocks in a row, which is
    the shape that actually distinguishes "the nearest closer" from "the
    RIGHT one for this candidate to use".
    """

    def test_match_frontmatter_gives_the_span_the_regex_did(self):
        from src.store_guardrails._frontmatter import match_frontmatter

        rng = random.Random(20260929)
        alphabet = ["-", "\n", "\r", " ", "\t", "\xa0", "\x1c", "a", "n", ":", "x"]
        fuzz = ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40))) for _ in range(20_000)]
        biased = ["---" + "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 60))) for _ in range(20_000)]
        block_alphabet = ["-", "\n", "-", "\n", " ", "\t", "a"]
        multi_block = [
            "---" + "".join(rng.choice(block_alphabet) for _ in range(rng.randint(0, 30))) for _ in range(20_000)
        ]

        with_match = 0
        for case in _FRONTMATTER_EDGE_CASES + fuzz + biased + multi_block:
            expected = _old_match_frontmatter(case)
            with_match += expected is not None
            assert match_frontmatter(case) == expected, repr(case)
        assert with_match > 500, "the generator stopped producing matches; the comparison proves little"
