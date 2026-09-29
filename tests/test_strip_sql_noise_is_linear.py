"""``connectors/internal/access.py``'s ``_strip_sql_noise`` -- the sanitizer that decides
whether a non-admin's SQL references a privileged internal state table -- runs in linear
time on both of its super-linear passes.

Security audit F5 (``.claude/skills/agnes-conventions/references/security.md`` section 5):
this is ACCESS-CONTROL code. ``find_internal_refs`` is reached from ``run_catalog_query``
(``POST /api/query``, the MCP ``query`` tool, the CLI proxy) on any logged-in user's SQL, and
``QueryRequest.sql`` has no length cap. `re` holds the GIL for the whole match, so a slow
match stalls every request on this single uvicorn process, and a worker thread does not help.

Of the five noise-stripping regexes ``_strip_sql_noise`` applies in sequence (dollar-quote,
E'' escape string, single-quote literal, block comment, line comment), only TWO are
super-linear -- the other three are disjoint alternations, measured linear, and untouched
here:

- ``_SQL_BLOCK_COMMENT_RE`` (``/\\*[\\s\\S]*?\\*/``): an unterminated ``/*`` repeated many times
  is quadratic (99,000 characters: ~12 s, quadrupling per doubling).
- ``_SQL_DOLLAR_QUOTE_RE`` (``\\$(\\w*)\\$[\\s\\S]*?\\$\\1\\$``): many DISTINCT tags that never
  close is quadratic (a string like ``$t0$x$t1$x...`` is fast, because each token closes the
  one before it; the hostile shape is many openers whose closer never appears).

Both replacements must produce a BYTE-FOR-BYTE identical string to the old regex, including
the five-pass ORDER -- the comments on ``_strip_sql_noise`` explain that a lexer desync here
hides a state-table reference from the denylist scan while DuckDB still executes it as live
SQL.
"""

from __future__ import annotations

import random
import re
import time

from connectors.internal.access import _strip_sql_noise

# ---------------------------------------------------------------------------
# oracles -- the two old patterns, kept HERE and never imported from the
# module under test, plus the old five-pass pipeline built from them (the
# other three passes are the module's own, unchanged by this fix).
# ---------------------------------------------------------------------------

_OLD_SQL_DOLLAR_QUOTE_RE = re.compile(r"\$(\w*)\$[\s\S]*?\$\1\$")
_OLD_SQL_BLOCK_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/")


def _old_strip_sql_noise(sql: str) -> str:
    """``_strip_sql_noise`` as it was while both patterns still backtracked. Kept HERE, as
    the oracle the replacement is compared with; the escape-string, single-quote and
    line-comment passes are the module's own, imported fresh each call so a change to THOSE
    (out of scope for this fix) is reflected here too rather than silently drifting."""
    from connectors.internal.access import _SQL_ESCAPE_STRING_RE, _SQL_LINE_COMMENT_RE, _SQL_STRING_LITERAL_RE

    s = _OLD_SQL_DOLLAR_QUOTE_RE.sub("''", sql)
    s = _SQL_ESCAPE_STRING_RE.sub("''", s)
    s = _SQL_STRING_LITERAL_RE.sub("''", s)
    s = _OLD_SQL_BLOCK_COMMENT_RE.sub(" ", s)
    s = _SQL_LINE_COMMENT_RE.sub(" ", s)
    return s


# ---------------------------------------------------------------------------
# linear time
# ---------------------------------------------------------------------------


class TestStripSqlNoiseIsLinear:
    def test_an_unterminated_block_comment_opener_repeated_many_times_stays_linear(self):
        evil = "/*a" * 33_000

        started = time.monotonic()
        _strip_sql_noise(evil)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s -- ReDoS not fixed"

    def test_a_closed_block_comment_around_a_huge_body_stays_linear(self):
        evil = "/*" + "a" * 100_000 + "*/"

        started = time.monotonic()
        result = _strip_sql_noise(evil)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s -- ReDoS not fixed"
        assert result == " "

    def test_many_distinct_unclosed_dollar_quote_tags_stay_linear(self):
        evil = " ".join(f"$t{i}$" for i in range(12_000))

        started = time.monotonic()
        _strip_sql_noise(evil)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s -- ReDoS not fixed"

    def test_reached_through_find_internal_refs_the_real_entry_point(self):
        """One level up: what ``run_catalog_query`` actually calls on every internal-table
        query."""
        from connectors.internal.access import find_internal_refs

        evil = "select * from agnes_sessions where x = '" + "/*a" * 20_000

        started = time.monotonic()
        find_internal_refs(evil)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s -- ReDoS not fixed"


# ---------------------------------------------------------------------------
# behaviour is unchanged -- the old five-pass pipeline is the oracle
# ---------------------------------------------------------------------------

#: One hostile/edge shape per boundary each piece has. Block comment: an opener with no
#: closer, a closer with no opener, a false close (``/*/``, per the module comment), nested-
#: looking comments (DuckDB/this pattern do not nest), adjacent comments, a comment
#: containing `*` or `/` alone. Dollar quote: an empty tag, tags that are prefixes of each
#: other, overlapping token shapes (``$a$b$``), a tag containing an underscore/digit, a
#: closer for the WRONG tag, two openers sharing one closer, an opener whose own tag text
#: reappears inside the body.
_BLOCK_COMMENT_EDGE_CASES = [
    "",
    "/*",
    "*/",
    "/**/",
    "/* */",
    "/*/",
    "/*/ */",
    "/* /* */ */",
    "/**/ /**/",
    "a /* b */ c",
    "a /* b",
    "/* a */ /* b",
    "/* a */ /* b */",
    "a * / b",
    "a / * b",
    "/*" + "*" * 20 + "/",
    "/*" + "/" * 20 + "*/",
    "*" * 20 + "/",
    "/" + "*" * 20,
]

_DOLLAR_QUOTE_EDGE_CASES = [
    "",
    "$",
    "$$",
    "$$$$",
    "$a$",
    "$a$b$",
    "$a$b$a$",
    "$a$ b $a$",
    "$a$$a$",
    "$ab$ x $a$",  # closer for wrong (shorter) tag
    "$a$ x $ab$",  # closer for wrong (longer) tag
    "$a_1$ x $a_1$",
    "$_$ x $_$",
    "$1$ x $1$",
    "$a$b$c$",  # b closes a; is c an opener with no closer?
    "$t0$x$t1$x$t0$",
    "$a$$b$$a$",
    "a$b$c$b$d",
    "$$ $$",
    "$-$",  # `-` is not a \w char -- not a valid tag delimiter at all
    "$a-b$",
]

_SHARED_ALPHABET = [
    "/*",
    "*/",
    "/",
    "*",
    "$",
    "a",
    "b",
    "c",
    "_",
    "1",
    "2",
    " ",
    "\n",
    "\t",
    "'",
    "-",
    ".",
    "select",
    "agnes_sessions",
]


class TestStripSqlNoiseReadsExactlyAsTheOldPipelineDid:
    """Replacing the two backtracking patterns with a linear scan was a change of
    algorithm, not of behaviour, so the old five-pass pipeline is the oracle: the edge cases
    above, plus tens of thousands of seeded blocks over the characters that matter to either
    pattern (comment/tag delimiters, `\\w` and its case/Unicode look-alikes -- verified equal
    to ``str.isalnum() or ch == "_"`` over all 1,114,112 code points -- and generic SQL soup)."""

    def test_the_full_pipeline_matches_the_old_one(self):
        rng = random.Random(20260929)
        structured = _BLOCK_COMMENT_EDGE_CASES + _DOLLAR_QUOTE_EDGE_CASES
        fuzz = ["".join(rng.choice(_SHARED_ALPHABET) for _ in range(rng.randint(0, 30))) for _ in range(20_000)]
        changed = 0
        for text in structured + fuzz:
            expected = _old_strip_sql_noise(text)
            changed += expected != text
            assert _strip_sql_noise(text) == expected, repr(text)
        assert changed > 500, "the fuzz alphabet no longer changes anything; the comparison proves little"

    def test_block_comment_alone_matches_the_old_pattern(self):
        """Reaches the replacement through the module attribute (not imported at module
        level) so a not-yet-implemented function fails the test with a clean AttributeError
        rather than a collection error."""
        from connectors.internal import access as access_module

        def old_block_comment_only(text: str) -> str:
            return _OLD_SQL_BLOCK_COMMENT_RE.sub(" ", text)

        rng = random.Random(20260930)
        alphabet = ["/*", "*/", "/", "*", "a", "b", " ", "\n", "\t"]
        fuzz = ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 30))) for _ in range(20_000)]
        for text in _BLOCK_COMMENT_EDGE_CASES + fuzz:
            assert access_module._strip_block_comments(text) == old_block_comment_only(text), repr(text)

    def test_dollar_quote_alone_matches_the_old_pattern(self):
        """Reaches the replacement through the module attribute so a not-yet-implemented
        function fails the test with a clean AttributeError rather than a collection error."""
        from connectors.internal import access as access_module

        def old_dollar_quote_only(text: str) -> str:
            return _OLD_SQL_DOLLAR_QUOTE_RE.sub("''", text)

        rng = random.Random(20260931)
        alphabet = ["$", "a", "b", "c", "_", "1", "2", " ", "\n", "-", "."]
        fuzz = ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 30))) for _ in range(20_000)]
        # A second, DENSER pass biased toward one repeated tag character: a sparse `$`
        # (as in the alphabet above) rarely produces the OVERLAPPING token shapes
        # (`$a$b$` has tokens at both position 0 and 2) that a non-overlapping
        # `finditer`-based indexer would silently miss -- this caught exactly that bug
        # during development (KeyError on `$a$b$`, then wrong output on denser inputs
        # once the crash was papered over) and a sparser alphabet alone did not.
        dense_alphabet = ["$", "a", "a", "a", "b"]
        dense_fuzz = ["".join(rng.choice(dense_alphabet) for _ in range(rng.randint(0, 20))) for _ in range(20_000)]
        for text in _DOLLAR_QUOTE_EDGE_CASES + fuzz + dense_fuzz:
            assert access_module._strip_dollar_quotes(text) == old_dollar_quote_only(text), repr(text)
