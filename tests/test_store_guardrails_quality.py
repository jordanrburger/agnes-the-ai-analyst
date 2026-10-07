"""``quality_check``'s two linear-time-hardened checks: the Jinja-style
``{{var}}`` / ``{{var|value}}`` placeholder counter, and the bare-``TODO``-line
slop check.

**Placeholder counter.** Used to be ``len(_PLACEHOLDER_RE.findall(text))`` with
``_PLACEHOLDER_RE = re.compile(r"\\{\\{\\s*[A-Za-z_][A-Za-z0-9_\\-]*(?:\\s*\\|[^}]*)?\\s*\\}\\}")``,
run against the full text of every ``*.md`` file in an uploaded bundle, and
also every ``*.json`` / ``*.yaml`` / ``*.yml`` / ``*.sh`` / ``*.py`` / ``*.txt``
file. Nothing in this module caps an individual file's size (unlike
``static_scan.py``'s 256 KiB-per-file cap) -- a file up to the ZIP's own
``MAX_ZIP_UNCOMPRESSED`` (200 MB, ``app/api/store.py``) reaches it whole.

The plain identifier path (no ``|``) has no internal overlap:
``[A-Za-z0-9_\\-]*`` is immediately followed by ``\\s*`` (either the pipe
group's lead-in or the pattern's own trailing ``\\s*`` before ``\\}\\}``), and
those two character classes are disjoint (identifier chars vs whitespace),
so giving back characters from the identifier run never lets the following
``\\s*`` reclaim them -- confirmed linear below.

The optional pipe branch is where the overlap actually lives:
``(?:\\s*\\|[^}]*)?`` ends in ``[^}]*``, immediately followed by the pattern's
own trailing ``\\s*`` before ``\\}\\}``. ``\\s*``'s class (whitespace) is a
STRICT SUBSET of ``[^}]*``'s class (anything but ``}``) -- the classic
``(a*)(a*)b`` shape PR #3041 found in ``content_check.py``'s
``_PLACEHOLDER_TOKEN_RE``, reachable here only once a literal ``|`` is seen
and only when the run of characters that follows it and never closes is
itself whitespace (a run of non-whitespace, non-``}`` characters does NOT
trigger it, since the trailing ``\\s*`` cannot reclaim those characters
either). Measured on current `main`: quadrupling per doubling, from ~0.02s
at 5,000 repetitions to ~0.96s at 40,000.

**Todo-floor check.** Used to be one entry in ``_SLOP_PATTERNS``:
``re.compile(r"^\\s*TODO\\s*:?\\s*$", re.MULTILINE)``, searched against the whole
text of every ``*.md`` file in an uploaded bundle -- same no-per-file-cap
exposure. ``^`` / ``$`` under ``MULTILINE`` anchor at, respectively, right
after and right before each ``\n`` -- not any other Unicode line separator
``str.splitlines()`` would split on (confirmed empirically: ``\x0b``,
``\x0c``, ``\x1c``-``\x1e``, ``\x85``, ``\u2028``, ``\u2029`` and bare ``\r``
do NOT start a new MULTILINE anchor). Within one such line, ``\\s*:?\\s*$`` is
a run of whitespace, an optional colon, then another run of whitespace, up
to the line's own end -- and with the colon skipped (the common case: a
bare ``TODO`` line), that is two adjacent whitespace quantifiers with
nothing anchoring between them, the same ``(a*)(a*)$`` shape that makes a
long run of trailing whitespace after ``TODO`` quadratic to reject.

Both replacements were also checked for MEMORY, not just time: a first
draft of each precomputed an O(n) structure regardless of content, which
PR #3041's own review round caught. See ``TestPlaceholderCountUsesConstantMemory``
and ``TestTodoFloorUsesConstantMemory`` below.
"""

from __future__ import annotations

import random
import re
import time

import pytest

# ── linear time: placeholder counter ────────────────────────────────────────

_N = 100_000

#: One hostile input per unbounded piece of the old pattern, each paired with
#: the expected count. All the "never closed" cases are 0 matches -- verified
#: directly against the OLD regex (not re-run here; see module docstring and
#: PR description for the timings) before being hardcoded, per this repo's
#: convention of never running the old pattern on a hostile input in a test.
_HOSTILE_PLACEHOLDER_COUNT_INPUTS = {
    "no pipe, long identifier run, never closed": ("{{" + "a" * _N, 0),
    "leading whitespace before identifier, never closed": ("{{" + " " * _N + "a", 0),
    "many anchors, brace-dense, never closed": ("{{" * _N, 0),
    "pipe branch, long NON-whitespace value, never closed": ("{{a|" + "x" * _N, 0),
    "pipe branch, long WHITESPACE value, never closed": ("{{a|" + " " * _N, 0),
    "pipe branch, long whitespace value, then a real close": ("{{a|" + " " * _N + "}}", 1),
}


class TestPlaceholderCountIsLinear:
    """This check runs on the full text of every ``*.md`` / ``*.json`` /
    ``*.yaml`` / ``*.yml`` / ``*.sh`` / ``*.py`` / ``*.txt`` file in an
    uploaded bundle, with no per-file size cap of its own. ``re`` holds the
    GIL for the whole match, so a worker thread does not help."""

    @pytest.mark.parametrize("case", sorted(_HOSTILE_PLACEHOLDER_COUNT_INPUTS))
    def test_a_long_run_in_any_position_stays_linear(self, case):
        from src.store_guardrails.quality_check import _count_placeholder_tokens

        text, expected = _HOSTILE_PLACEHOLDER_COUNT_INPUTS[case]

        started = time.monotonic()
        result = _count_placeholder_tokens(text)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{case}: {elapsed:.1f}s"
        assert result == expected, case

    def test_many_separate_valid_tokens_count_correctly_and_stay_fast(self):
        # The old check used len(.findall(...)) -- a COUNT, not a boolean.
        # Linear time alone isn't enough; the replacement must still count
        # every non-overlapping match correctly under load.
        from src.store_guardrails.quality_check import _count_placeholder_tokens

        text = "{{a}} " * 20_000

        started = time.monotonic()
        result = _count_placeholder_tokens(text)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == 20_000

    def test_many_separate_pipe_tokens_count_correctly_and_stay_fast(self):
        # Specifically exercises the cursor-caching path (close_pos reuse)
        # across many independent pipe-branch matches in one string, not
        # just one: a caching bug would either miscount or degrade toward
        # quadratic as the cached position falls further behind each new
        # candidate's own search-start.
        from src.store_guardrails.quality_check import _count_placeholder_tokens

        text = "{{a|b}} " * 20_000

        started = time.monotonic()
        result = _count_placeholder_tokens(text)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == 20_000


# ── linear time: todo-floor check ────────────────────────────────────────────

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


# ── the replacement reads a document exactly as the regex did: placeholders ─

_OLD_PLACEHOLDER_RE = re.compile(r"\{\{\s*[A-Za-z_][A-Za-z0-9_\-]*(?:\s*\|[^}]*)?\s*\}\}")


def _old_count_placeholder_tokens(text: str) -> int:
    """Kept HERE, as the oracle the replacement is compared with -- never
    imported from the module under test."""
    return len(_OLD_PLACEHOLDER_RE.findall(text))


#: A stray, un-paired ``}`` blocks the match outright -- ``[^}]*`` cannot
#: step over it, so there is no backtrack that lets a LATER ``}}`` count
#: instead. The pipe-value alphabet includes ``|`` itself (a value may
#: legally contain further ``|`` characters -- only ``}`` is excluded).
_PLACEHOLDER_COUNT_EDGE_CASES = [
    "",
    "{",
    "{{",
    "{{}}",
    "{{ }}",
    "{{x}}",
    "{{x }}",
    "{{ x}}",
    "{{_x}}",
    "{{9x}}",
    "{{-x}}",
    "{{x|y}}",
    "{{x |y}}",
    "{{x| y}}",
    "{{x | y}}",
    "{{x|}}",
    "{{x| }}",
    "{{x||y}}",
    "{{x|y|z}}",
    "{{x|y}z}}",
    "{{x}y|z}}",
    "{{x} }}",
    "{{x}}}",
    "{{{x}}",
    "{{{{x}}",
    "{{x}}{{y}}",
    "{{x-y_z}}",
    "{{x\ty}}",
    "{{x\ny}}",
    "text {{x}} more",
    "{{x}}{{",
    "{{{{}}",
    "{{}{{x}}",
    "{{x}{{y}}",
    "a{b{{c}}d}",
    "{{a" + " " * 10 + "}}",
    "{{" + " " * 10 + "a}}",
    "{{" + " " * 10 + "9}}",
    "{{a|" + " " * 10 + "}}",
    "{{a|" + " " * 10 + "b}}",
    "{{a |" + " " * 10 + "}}",
    "{{a}} {{b}}",
    "{{a}}{{b}}",
    "{{a}} {{b|c}} {{d}}",
    "{{a|b|c|d|e}}",
]


class TestPlaceholderCountReadsExactlyAsTheRegexDid:
    """Replacing the regex was a change of algorithm, not of behaviour, so
    the OLD pattern is the oracle: the edge cases above plus seeded random
    strings over the characters that matter -- ``{``, ``}``, a letter,
    ``_``, a digit, a hyphen, ``|``, whitespace, and a non-ASCII letter
    (``re.IGNORECASE`` is not set here, so no look-alike folding applies --
    only plain ASCII ``[A-Za-z_]`` counts as a qualifying first character).
    """

    def test_count_placeholder_tokens_agrees_with_the_regex(self):
        from src.store_guardrails.quality_check import _count_placeholder_tokens

        rng = random.Random(20260929)
        alphabet = ["{", "}", "a", "_", "9", "-", "|", " ", "\t", "\n", "É"]
        fuzz = ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 30))) for _ in range(20_000)]
        brace_heavy = [
            "".join(rng.choice(["{", "}", "a", "|", " "]) for _ in range(rng.randint(0, 40))) for _ in range(20_000)
        ]
        # A pure random alphabet rarely stumbles into this pattern's fuller
        # shape ({{ + letter + optional |value + }}), so bias a third batch
        # toward well-formed-looking tokens (mixed with noise) to keep the
        # non-vacuousness check below meaningful.
        token_pieces = ["{{a}}", "{{a|b}}", "{{ a }}", "{{a| }}", "{{a-b_c}}", "{{9}}", "x", " ", "{", "}", "|"]
        token_biased = ["".join(rng.choice(token_pieces) for _ in range(rng.randint(0, 8))) for _ in range(10_000)]

        matched = 0
        for case in _PLACEHOLDER_COUNT_EDGE_CASES + fuzz + brace_heavy + token_biased:
            expected = _old_count_placeholder_tokens(case)
            matched += expected
            assert _count_placeholder_tokens(case) == expected, repr(case)
        assert matched > 500, "the generator stopped producing matches; the comparison proves little"


class TestPlaceholderCountUsesConstantMemory:
    """A first draft was linear in TIME but not in SPACE -- it precomputed
    one ``next '}'`` array entry per character of ``text``, so a 190 MB
    brace-free bundle file (well within the ZIP's own 200 MB uncompressed
    cap; nothing caps an individual file's size in this module) allocated
    roughly 1.5 GB before returning 0 -- the same regression PR #3041's
    review round found in ``content_check._has_placeholder_token``'s first
    draft. The replacement tracks a single forward-only cursor instead."""

    def test_a_huge_brace_free_input_allocates_no_extra_structure(self):
        import tracemalloc

        from src.store_guardrails.quality_check import _count_placeholder_tokens

        hostile = "{{a|" + "x" * 5_000_000  # 5 MB pipe value, no closing brace anywhere

        tracemalloc.start()
        try:
            result = _count_placeholder_tokens(hostile)
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert result == 0
        # A per-character array would need ~40 MB here (8 bytes/entry). A
        # generous ceiling catches that regression without pinning an exact
        # byte count to Python's own bookkeeping.
        assert peak < 1_000_000, f"peak extra memory was {peak} bytes -- looks like an O(n) structure is back"


# ── the replacement reads a document exactly as the regex did: todo lines ───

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
    """A first draft was linear in TIME but not in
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
