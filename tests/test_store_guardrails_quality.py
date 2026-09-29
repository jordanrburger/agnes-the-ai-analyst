"""``quality_check``'s bare-``TODO``-line slop check runs in linear time.

The check used to be one entry in ``_SLOP_PATTERNS``: ``re.compile(r"^\\s*TODO\\s*:?\\s*$",
re.MULTILINE)``, searched against the whole text of every ``*.md`` file in an uploaded
bundle. Nothing in this module caps an individual file's size (unlike
``static_scan.py``'s 256 KiB-per-file cap), so a file up to the ZIP's own
``MAX_ZIP_UNCOMPRESSED`` (200 MB) reached it whole.

``^`` / ``$`` under ``MULTILINE`` anchor at, respectively, right after and right
before each ``\n`` — not any other Unicode line separator ``str.splitlines()`` would
split on (confirmed empirically: ``\x0b``, ``\x0c``, ``\x1c``-``\x1e``, ``\x85``,
``\u2028``, ``\u2029`` and bare ``\r`` do NOT start a new MULTILINE anchor). Within one
such line, ``\\s*:?\\s*$`` is a run of whitespace, an optional colon, then another run of
whitespace, up to the line's own end — and with the colon skipped (the common case: a
bare ``TODO`` line), that is two adjacent whitespace quantifiers with nothing anchoring
between them, the same ``(a*)(a*)$`` shape that makes a long run of trailing whitespace
after ``TODO`` quadratic to reject.
"""

from __future__ import annotations

import random
import re
import time

import pytest

# ── linear time ──────────────────────────────────────────────────────────────

_N = 100_000

#: One hostile input per unbounded piece of the old ``^\s*TODO\s*:?\s*$`` (MULTILINE)
#: pattern, each paired with the expected verdict.
_HOSTILE_TODO_INPUTS = {
    "todo then a huge whitespace run then a non-matching tail": ("TODO" + " " * _N + "x", False),
    "huge whitespace run before todo": (" " * _N + "TODO", True),
    "todo colon then a huge whitespace run then a non-matching tail": ("TODO:" + " " * _N + "x", False),
    "a huge number of blank-ish lines, none of them todo": ("\n".join([" " * 40] * (_N // 40)), False),
    "todo on the last of many lines": ("\n".join(["x"] * (_N // 40)) + "\nTODO", True),
}


class TestTodoFloorIsLinear:
    """This check runs on the full text of every ``*.md`` file in an uploaded
    bundle, with no per-file size cap of its own. ``re`` holds the GIL for the
    whole match, so a worker thread does not help."""

    @pytest.mark.parametrize("case", sorted(_HOSTILE_TODO_INPUTS))
    def test_a_long_run_in_any_position_stays_linear(self, case):
        from src.store_guardrails.quality_check import _has_bare_todo_line

        text, expected = _HOSTILE_TODO_INPUTS[case]

        started = time.monotonic()
        result = _has_bare_todo_line(text)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{case}: {elapsed:.1f}s"
        assert result is expected, case


# ── the replacement reads a document exactly as the regex did ───────────────

_OLD_TODO_RE = re.compile(r"^\s*TODO\s*:?\s*$", re.MULTILINE)


def _old_has_bare_todo_line(text: str) -> bool:
    """Kept HERE, as the oracle the replacement is compared with — never
    imported from the module under test."""
    return _OLD_TODO_RE.search(text) is not None


_TODO_EDGE_CASES = [
    "",
    "TODO",
    "TODO:",
    "TODO :",
    " TODO",
    "TODO ",
    "\tTODO\t:\t",
    "TODOX",
    "xTODO",
    "TODO::",
    "TODO: :",
    "todo",
    "Todo",
    "TODO\n",
    "a\nTODO\nb",
    "a\nTODO:  \nb",
    "TODO" + " " * 30 + ":" + " " * 30,
    "TODO" + " " * 30 + "x",
    " " * 30 + "TODO",
    "TODO:" + " " * 30 + "x",
    "\r\nTODO\r\n",
    "TODO\r",
    "TODO\x1c",
    "TODO\x85",
    "TODO\u2028",
    "line one\nline two\nTODO\nline four",
    # `str.splitlines()` (unlike regex MULTILINE) DOES treat these as line
    # breaks, so a line-splitter built on it would wrongly see "TODO" as its
    # own line here and match \u2014 pin the correct answer (no match: on one
    # MULTILINE line, "TODO" isn't at the start once whitespace is stripped).
    "x\x1cTODO",
    "x\x85TODO",
    "x\u2028TODO",
    "x\x0bTODO",
]


class TestTodoFloorReadsExactlyAsTheRegexDid:
    """Replacing the regex was a change of algorithm, not of behaviour, so the
    OLD pattern is the oracle: the edge cases above (including confirming that
    only a literal ``\\n`` starts a new MULTILINE line — every other
    Unicode-ish line-separator character does NOT), plus seeded random inputs
    built from lines drawn from a small, targeted alphabet."""

    def test_has_bare_todo_line_agrees_with_the_regex(self):
        from src.store_guardrails.quality_check import _has_bare_todo_line

        rng = random.Random(20260929)
        line_alphabet = [
            "",
            " ",
            "\t",
            "TODO",
            "todo",
            "TODO:",
            "TODOX",
            "xTODO",
            ":",
            "x",
            " TODO ",
            "TODO  :  ",
        ]

        def random_line() -> str:
            return "".join(rng.choice(line_alphabet) for _ in range(rng.randint(0, 4)))

        def random_doc() -> str:
            sep = rng.choice(["\n", "\n", "\r\n", "\r", "\x0b", "\x1c", "\x85"])
            return sep.join(random_line() for _ in range(rng.randint(0, 6)))

        fuzz = [random_doc() for _ in range(20_000)]

        matched = 0
        for case in _TODO_EDGE_CASES + fuzz:
            expected = _old_has_bare_todo_line(case)
            matched += expected
            assert _has_bare_todo_line(case) == expected, repr(case)
        assert matched > 500, "the generator stopped producing matches; the comparison proves little"


class TestTodoFloorUsesConstantMemory:
    """Devin Review on this PR: a first draft was linear in TIME but not in
    SPACE — ``text.split("\\n")`` materializes every line into a list before
    looking at any of them, so a newline-heavy 150 MB file (accepted by the
    ZIP's own 200 MB uncompressed cap; nothing caps an individual file here)
    allocated hundreds of millions of list entries. The replacement walks
    the text with ``str.find`` one line at a time."""

    def test_a_huge_newline_heavy_input_allocates_no_extra_structure(self):
        import tracemalloc

        from src.store_guardrails.quality_check import _has_bare_todo_line

        hostile = "x\n" * 4_000_000  # 8 MB, ~4M lines, none of them TODO

        tracemalloc.start()
        try:
            result = _has_bare_todo_line(hostile)
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert result is False
        # A materialized line list would need tens of MB here. A generous
        # ceiling catches that regression without pinning an exact byte
        # count to Python's own bookkeeping.
        assert peak < 1_000_000, f"peak extra memory was {peak} bytes — looks like split()/splitlines() is back"
