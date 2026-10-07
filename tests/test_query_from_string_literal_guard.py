"""``app/api/query.py``'s ``_FROM_STRING_LITERAL_RE`` -- the parse-failure fallback in
``_has_file_table_source`` -- finds a quoted-string FROM/JOIN source in linear time.

Security audit F8 (`.claude/skills/agnes-conventions/references/security.md` section 2):
DuckDB resolves a quoted string in FROM/JOIN position as a file to scan, bypassing the
function denylist. The primary defense parses the SQL with sqlglot and inspects table
NAMES precisely; this regex is the fallback used ONLY when sqlglot cannot parse the SQL at
all, so a conservative (over-matching) reject is fine there -- but the pattern itself,
``\\b(?:from|join)\\s*\\(*\\s*'``, is quadratic on a long run of whitespace after "from"/"join"
with no closing quote: the two adjacent ``\\s*`` groups, with a ``\\(*`` between them that
matches nothing when there are no parens, admit O(k) ways to split a k-length whitespace run
between them, and the regex tries all of them before giving up on that occurrence (16,000
characters: ~0.18 s, quadrupling per doubling). This SQL reaches `_has_file_table_source`
unbounded (`QueryRequest.sql` has no length cap -- see the comment at
``app/api/query.py``'s ``_MAX_ORACLE_SQL_CHARS``), and `re` holds the GIL for the whole
match, so a worker thread does not help (security playbook, section 5).
"""

from __future__ import annotations

import random
import re
import time

import pytest
from fastapi import HTTPException

from app.api.query import _assert_select_only, _has_file_table_source

#: The pattern this module used before the fallback stopped backtracking. Kept HERE, as the
#: oracle the replacement is compared with, never imported from the module under test.
_OLD_FROM_STRING_LITERAL_RE = re.compile(r"\b(?:from|join)\s*\(*\s*'")


def _old_fallback(sql: str) -> bool:
    """The regex-only fallback exactly as it was -- what `_has_file_table_source` falls
    back to whenever sqlglot cannot parse `sql`, isolated from the sqlglot-success path
    (which this fix does not touch)."""
    return bool(_OLD_FROM_STRING_LITERAL_RE.search(sql.lower()))


#: Prefixed onto every hostile/fuzz case so sqlglot always fails to parse it and
#: `_has_file_table_source` always reaches the fallback -- confirmed empirically (see the
#: PR description) rather than assumed: an unterminated `(` makes every DuckDB-dialect
#: parse attempt raise.
_UNPARSEABLE_PREFIX = "((( not valid sql "


class TestFromStringLiteralFallbackIsLinear:
    def test_a_long_run_of_whitespace_after_from_with_no_quote_stays_linear(self):
        evil = _UNPARSEABLE_PREFIX + "from" + " " * 100_000

        started = time.monotonic()
        result = _has_file_table_source(evil)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s -- ReDoS not fixed"
        assert result is False

    def test_a_long_run_of_whitespace_after_join_with_no_quote_stays_linear(self):
        evil = _UNPARSEABLE_PREFIX + "join" + " " * 100_000

        started = time.monotonic()
        result = _has_file_table_source(evil)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s -- ReDoS not fixed"
        assert result is False

    def test_many_from_occurrences_each_with_a_long_run_stay_linear(self):
        """A regression the single-occurrence case above cannot catch: a per-occurrence scan
        that itself only fixed the single-`from` shape could still be quadratic across many
        occurrences (each rescanning to the end looking for a quote that never comes)."""
        evil = _UNPARSEABLE_PREFIX + ("from" + " " * 2_000) * 50

        started = time.monotonic()
        result = _has_file_table_source(evil)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s -- ReDoS not fixed"
        assert result is False

    def test_a_long_run_of_open_parens_with_no_quote_stays_linear(self):
        """A run of `(` alone was never the hostile shape (the old pattern's `\\(*`
        backtrack against a run of nothing BUT parens is itself linear -- see the module
        docstring), so this is a plain regression guard rather than a bound distinguishing
        complexity classes; it gets a looser bound accordingly, since it has no "old code
        was already this slow" margin to lean on under incidental scheduling noise."""
        evil = _UNPARSEABLE_PREFIX + "from" + "(" * 100_000

        started = time.monotonic()
        result = _has_file_table_source(evil)
        elapsed = time.monotonic() - started

        assert elapsed < 5.0, f"{elapsed:.1f} s -- ReDoS not fixed"
        assert result is False

    def test_reached_through_assert_select_only_on_unparseable_sql(self):
        """One level up: what `run_catalog_query` actually calls. Confirms the hostile shape
        is reachable through the real guard entry point, not just the private helper."""
        evil = _UNPARSEABLE_PREFIX + "from" + " " * 100_000

        started = time.monotonic()
        with pytest.raises(HTTPException):
            _assert_select_only(evil)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s -- ReDoS not fixed"


#: One hostile/edge shape per boundary the pattern's pieces have: a quote immediately after
#: the keyword, after whitespace, after parens, after whitespace-then-parens-then-whitespace;
#: parens with no quote; a keyword with no `\b` before it (preceded by a word character);
#: case variation (no IGNORECASE on this pattern, but the caller lower()s first); "from"/
#: "join" appearing inside a longer word; two separate paren groups (the shape the ORIGINAL
#: pattern's `\(*` cannot span, since it only matches ONE contiguous run).
_EDGE_CASES = [
    "",
    "from",
    "join",
    "from ",
    "from'",
    "from  '",
    "from(",
    "from('",
    "from((('",
    "from ( '",
    "from( ('",
    "from ( ( '",  # two separate paren groups -- must NOT match
    "xfrom '",  # no \b -- preceded by a word char
    "1from '",
    "_from '",
    " from'",
    "\tfrom'",
    "\nfrom'",
    "(from'",
    "FROM '",
    "From'",
    "JOIN'",
    "fromage'",  # "from" is a real prefix here, continuation still applies
    "xfromjoin '",
    "from join '",
    "select * from '",
    "select * from(",
    "a from b from '",  # second occurrence has the real match
    "a from ''' from '",
    "from" + "\xa0" * 5 + "'",  # non-breaking space is still `\s`
    "from" * 20,
    "join" * 20,
    "from(((((((((('",
    "from     (     (     '",
]

_ALPHABET = [
    "from",
    "join",
    "FROM",
    "JOIN",
    "From",
    "Join",
    "f",
    "r",
    "o",
    "m",
    "j",
    "i",
    "n",
    "a",
    "x",
    "1",
    "_",
    "(",
    ")",
    "'",
    '"',
    " ",
    "\t",
    "\n",
    "\r",
    "\xa0",
    " ",
    ".",
    ",",
]


class TestFromStringLiteralFallbackReadsExactlyAsTheRegexDid:
    """Replacing the backtracking `.search()` with a `finditer` over the (ambiguity-free)
    `\\b(?:from|join)` part, plus a manual skip-whitespace/skip-parens/skip-whitespace scan for
    the rest, was a change of algorithm, not of behaviour, so the OLD pattern is the oracle:
    the edge cases above, and thousands of seeded strings over the characters that matter
    (the keywords and their case variants, parens, quotes, word/non-word boundary characters,
    and whitespace `\\s`/`str.isspace()` agree on -- checked over all 1,114,112 code points)."""

    def test_the_fallback_matches_the_regex_exactly(self):
        from app.api import query as query_module

        rng = random.Random(20260929)
        fuzz = ["".join(rng.choice(_ALPHABET) for _ in range(rng.randint(0, 20))) for _ in range(20_000)]
        matched = 0
        for text in _EDGE_CASES + fuzz:
            expected = _old_fallback(text)
            matched += expected
            assert query_module._has_from_string_literal(text) == expected, repr(text)
        assert matched > 500, "the fuzz alphabet no longer produces matches; the comparison proves little"

    def test_has_file_table_source_gives_the_answers_the_regex_did_on_unparseable_sql(self):
        """One level up, restricted to inputs sqlglot cannot parse (mixing in valid SQL would
        also exercise the sqlglot-success path, which this fix does not touch and which has
        its own coverage elsewhere)."""
        rng = random.Random(20260930)
        fuzz = [
            _UNPARSEABLE_PREFIX + "".join(rng.choice(_ALPHABET) for _ in range(rng.randint(0, 20)))
            for _ in range(3_000)
        ]
        matched = 0
        for text in fuzz:
            expected = _old_fallback(text)
            matched += expected
            assert _has_file_table_source(text) == expected, repr(text)
        assert matched > 50, "the fuzz alphabet no longer produces matches; the comparison proves little"
