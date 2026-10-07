"""``src.query_error_hints`` — mapping a raw DuckDB binder/catalog error
into a message that names the relation involved and points at the next
command that resolves it.

Production finding (2026-09-09): the `query` tool is the most-used and
most error-prone surface on a live instance — 27 failures in one day,
almost all a guessed column name. Two DuckDB error shapes reach the
caller as-is today:

- ``Table "s" does not have a column named "X"`` (DuckDB also phrases
  this ``Values list "s" does not have a column named "X"`` for some
  query shapes) — names only the ALIAS, never the underlying table, so
  neither a human nor an agent can tell which relation is meant.
- ``Referenced column "X" not found in FROM clause!`` — names no
  relation at all.

Neither tells the caller to run ``schema <table>`` before retrying.
These tests pin the hint text `column_not_found_hint`/
`unregistered_table_hint` produce for each shape — the ORIGINAL DuckDB
text is never part of the return value; callers append the hint to it
(see `app/api/query.py`), so a test asserting these functions duplicate
the raw error would be testing the wrong contract.
"""

from __future__ import annotations

import random
import re
import time

from src.query_error_hints import column_not_found_hint, unregistered_table_hint

# ---------------------------------------------------------------------------
# column_not_found_hint — alias/table-qualified column miss
# ---------------------------------------------------------------------------


class TestColumnNotFoundViaAlias:
    def test_resolves_the_alias_to_its_table_and_names_both(self):
        error = (
            'Binder Error: Table "s" does not have a column named "CUSTOMER_SUBTYPE"\n\n'
            'Candidate bindings: : "subtype_name"'
        )
        sql = (
            "SELECT s.CUSTOMER_SUBTYPE AS subtype, COUNT(*) AS current_customers\n"
            "FROM customers c\n"
            "LEFT JOIN ref_customer_subtype s ON c.subtype_id = s.id\n"
            "GROUP BY 1"
        )
        hint = column_not_found_hint(error, sql)
        assert hint is not None
        # Names the real table, not just the alias DuckDB gave.
        assert "ref_customer_subtype" in hint
        assert "schema ref_customer_subtype" in hint
        assert "CUSTOMER_SUBTYPE" in hint
        # Never repeats/replaces the original DuckDB text -- that's the
        # caller's job, so the hint alone must not look like the whole
        # error message.
        assert "Binder Error" not in hint

    def test_also_matches_the_values_list_wording(self):
        """Production quoted DuckDB phrasing this shape as `Values list
        "alias" does not have a column named "X"` for some query shapes
        (not reproduced by a plain JOIN locally, but real on a live
        instance) -- both wordings must resolve the same way."""
        error = 'Binder Error: Values list "s" does not have a column named "CUSTOMER_SUBTYPE"'
        sql = "SELECT s.CUSTOMER_SUBTYPE FROM customers c LEFT JOIN ref_customer_subtype s ON c.id = s.id"
        hint = column_not_found_hint(error, sql)
        assert hint is not None
        assert "ref_customer_subtype" in hint
        assert "schema ref_customer_subtype" in hint

    def test_unaliased_reference_names_the_table_itself(self):
        """`tbl.col` with no alias at all -- DuckDB still calls the
        relation by its own (bare) name in the error, and that name IS
        already the table id, so the hint must not claim it's an alias
        for something else."""
        error = 'Binder Error: Table "customers" does not have a column named "FOO"'
        sql = "SELECT customers.FOO FROM customers"
        hint = column_not_found_hint(error, sql)
        assert hint is not None
        assert "customers" in hint
        assert "schema customers" in hint
        assert "aliased" not in hint

    def test_falls_back_to_listing_every_table_when_the_alias_cannot_be_resolved(self):
        """The best-effort FROM/JOIN scan is not a full parser -- when it
        can't find the alias in `sql` at all, the hint must not suggest
        running `schema <alias>` (the alias is not a real table id)."""
        error = 'Binder Error: Table "zzz" does not have a column named "FOO"'
        sql = "SELECT zzz.FOO FROM customers c JOIN orders o ON c.id = o.customer_id"
        hint = column_not_found_hint(error, sql)
        assert hint is not None
        assert "customers" in hint
        assert "orders" in hint

    def test_returns_none_for_an_unrelated_error(self):
        assert column_not_found_hint('Parser Error: syntax error at or near "selct"', "selct 1") is None


class TestColumnNotFoundInFromClause:
    def test_single_table_names_it_directly(self):
        error = (
            'Binder Error: Referenced column "PROJECT_START_DATE" not found in FROM clause!\n'
            'Candidate bindings: "PROJECT_STATUS_ID", "PROJECT_ID", "PROJECT_NAME", '
            '"LATEST_COMMENT_DATE", "SOURCE"'
        )
        sql = "SELECT PROJECT_START_DATE FROM projects"
        hint = column_not_found_hint(error, sql)
        assert hint is not None
        assert "projects" in hint
        assert "schema projects" in hint
        assert "PROJECT_START_DATE" in hint

    def test_multi_table_lists_every_candidate(self):
        error = 'Binder Error: Referenced column "PROJECT_START_DATE" not found in FROM clause!'
        sql = "SELECT PROJECT_START_DATE FROM projects p JOIN tasks t ON p.id = t.project_id"
        hint = column_not_found_hint(error, sql)
        assert hint is not None
        assert "projects" in hint
        assert "tasks" in hint

    def test_returns_none_for_an_unrelated_error(self):
        assert column_not_found_hint("Catalog Error: Table with name foo does not exist!", "SELECT 1 FROM foo") is None


# ---------------------------------------------------------------------------
# unregistered_table_hint — Catalog Error: table does not exist at all
# ---------------------------------------------------------------------------


class TestUnregisteredTableHint:
    def test_plain_typo_points_at_catalog(self):
        error = 'Catalog Error: Table with name totally_unknown_table does not exist!\nDid you mean "orders"?'
        hint = unregistered_table_hint(error)
        assert hint is not None
        assert "totally_unknown_table" in hint
        assert "catalog" in hint
        assert "source-system" not in hint

    def test_source_system_bucket_path_says_so(self):
        """The real 2026-09-09 finding: an agent used the Keboola bucket
        path from the semantic layer (`in.c-MODEL_02.BI_FINANCE_REVENUE`)
        as if it were a registered table id. DuckDB's unrelated "Did you
        mean" suggestion doesn't help -- the hint must name what actually
        went wrong."""
        error = (
            "Catalog Error: Table with name in.c-MODEL_02.BI_FINANCE_REVENUE does not exist!\n"
            'Did you mean "bi_employee_rates"?'
        )
        hint = unregistered_table_hint(error)
        assert hint is not None
        assert "in.c-MODEL_02.BI_FINANCE_REVENUE" in hint
        assert "source-system" in hint
        assert "catalog" in hint

    def test_returns_none_for_an_unrelated_error(self):
        assert unregistered_table_hint('Binder Error: Referenced column "X" not found in FROM clause!') is None


def test_a_relation_quoted_per_segment_resolves_to_the_relation_not_the_schema():
    """SQL lets every segment of a qualified name carry its own quotes, so
    `"main"."orders" o` is one reference — not a table called `main` with no
    alias. Getting that wrong pointed the reader at `schema main`, a table
    that does not exist, which is the failure this whole helper exists to
    prevent."""
    hint = column_not_found_hint(
        'Binder Error: Table "o" does not have a column named "bad"',
        'SELECT o.bad FROM "main"."orders" o',
    )
    assert hint is not None
    assert "`orders`" in hint
    assert "`main`" not in hint


def test_a_bare_qualified_relation_also_reports_the_relation():
    """Same rule when the qualification is written without quotes — a
    catalogue or schema prefix is never a valid argument to `schema`."""
    hint = column_not_found_hint(
        'Binder Error: Table "t" does not have a column named "bad"',
        "SELECT t.bad FROM analytics.public.orders t",
    )
    assert hint is not None
    assert "`orders`" in hint


def test_an_unqualified_relation_is_unchanged():
    """The ordinary case must not move."""
    hint = column_not_found_hint(
        'Binder Error: Table "p" does not have a column named "bad"',
        "SELECT p.bad FROM refh_project p",
    )
    assert hint is not None
    assert "`refh_project`" in hint


# ---------------------------------------------------------------------------
# unregistered_table_hint / _TABLE_NOT_EXIST_RE -- linear time (ReDoS, security
# playbook section 5). `unregistered_table_hint` runs on `str(e)` of ANY failing
# query (`app/api/query.py`'s `except Exception` handler), and DuckDB echoes the
# caller's own quoted identifier back into the message verbatim -- an attacker
# controls this text, and `QueryRequest.sql` has no length cap.
# ---------------------------------------------------------------------------

#: The pattern this module used before `unregistered_table_hint` stopped backtracking. Kept
#: HERE, as the oracle the replacement is compared with, never imported from the module under
#: test.
_OLD_TABLE_NOT_EXIST_RE = re.compile(r"Table with name (.+?) does not exist")


def _old_table_not_exist_name(error_text: str) -> str | None:
    m = _OLD_TABLE_NOT_EXIST_RE.search(error_text)
    return m.group(1) if m else None


def _old_unregistered_table_hint(error_text: str) -> str | None:
    """`unregistered_table_hint` as it was while `_TABLE_NOT_EXIST_RE` still backtracked.
    Kept HERE, as the oracle the replacement is compared with; only the regex is the old
    part -- `_looks_like_source_system_path` is the module's own, unchanged."""
    from src.query_error_hints import _looks_like_source_system_path

    name = _old_table_not_exist_name(error_text)
    if name is None:
        return None
    name = name.strip()
    if _looks_like_source_system_path(name):
        return (
            f"Hint: `{name}` looks like a source-system path (e.g. a Keboola "
            "bucket.table id or a BigQuery dataset.table), not a registered "
            "Agnes table id. Run `catalog` to find the table's registered "
            "id, then query that instead."
        )
    return (
        f"Hint: `{name}` is not a registered table. Run `catalog` to see "
        "what's available (or `catalog --json` for machine-readable output)."
    )


class TestUnregisteredTableHintIsLinear:
    """`_TABLE_NOT_EXIST_RE` ended in `(.+?) does not exist`, so a long run of the prefix
    with no closer was quadratic: every occurrence of "Table with name " rescans to the end
    of the text looking for a closer that never comes (96,000 chars: ~2 s, and it quadruples
    per doubling)."""

    def test_a_long_run_of_the_prefix_with_no_closer_stays_linear(self):
        evil = "Table with name " * 12_000

        started = time.monotonic()
        hint = unregistered_table_hint(evil)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0, f"{elapsed:.1f} s -- ReDoS not fixed"
        assert hint is None


#: One hostile/edge shape per boundary the pattern's pieces have: the fixed prefix and
#: suffix, their substrings and near-misses, an empty or one-character body (`(.+?)` needs
#: >=1 char), adjacent/overlapping/nested-looking occurrences, and a real newline in every
#: position (`.` excludes only "\n" -- not DOTALL, but also no MULTILINE).
_TABLE_NOT_EXIST_EDGE_CASES = [
    "",
    "Table with name",
    "Table with name ",
    "Table with name x",
    "Table with name x does not exist",
    "Table with namex does not exist",
    "xTable with name x does not exist",
    "Table with name  does not exist",
    " Table with name  does not exist",
    "Table with name does not exist",
    "Table with name  does not existx",
    "Table with name x does not existy",
    "Table with name x\ndoes not exist",
    "Table with name x does\nnot exist",
    "Table with name \ndoes not exist",
    "Table with name x does not exist\nTable with name y does not exist",
    "prefix Table with name x does not exist suffix",
    "Table with name Table with name x does not exist",
    "Table with name x does not exist does not exist",
    "Table with name a does not existTable with name b does not exist",
    "Table with name  \r does not exist",
    "Table with name \x1c does not exist",
    "Table with name   does not exist",
    "Table with name \r\n does not exist",
    "does not exist",
    "Table with name" * 50,
    "does not exist" * 50,
    "table with name x does not exist",  # no IGNORECASE on this pattern
    "TABLE WITH NAME X DOES NOT EXIST",
    "Table With Name X Does Not Exist",
]

_TABLE_NOT_EXIST_ALPHABET = [
    "Table with name ",
    "does not exist",
    " does not exist",
    "Table with name",
    "Table",
    "with",
    "name",
    "does",
    "not",
    "exist",
    "T",
    "a",
    "b",
    "l",
    "e",
    "w",
    "i",
    "t",
    "h",
    "n",
    "m",
    "d",
    "o",
    "s",
    "x",
    "c",
    "y",
    " ",
    "\n",
    "\r",
    "\v",
    "\f",
    "\t",
    "\x1c",
    "\x1d",
    "\x1e",
    "\x85",
    " ",
    " ",
]


class TestUnregisteredTableHintReadsExactlyAsTheRegexDid:
    """Replacing the backtracking `.search()` with two `str.find` calls per line was a
    change of algorithm, not of behaviour, so the OLD pattern is the oracle: the edge cases
    above, and thousands of seeded strings over the characters that matter (the prefix/suffix
    text and their substrings, and every whitespace character a non-DOTALL, non-MULTILINE `.`
    treats differently from `str.splitlines()` -- `\\r`/`\\v`/`\\f`/etc. are not `\\n`, so `.`
    still matches them, and splitting on `str.splitlines()` instead of a plain `\\n` would
    disagree with the regex on exactly these characters)."""

    def test_the_extracted_name_matches_the_regex_exactly(self):
        from src import query_error_hints

        rng = random.Random(20260929)
        fuzz = [
            "".join(rng.choice(_TABLE_NOT_EXIST_ALPHABET) for _ in range(rng.randint(0, 24))) for _ in range(20_000)
        ]
        matched = 0
        for text in _TABLE_NOT_EXIST_EDGE_CASES + fuzz:
            expected = _old_table_not_exist_name(text)
            matched += expected is not None
            assert query_error_hints._table_not_exist_name(text) == expected, repr(text)
        assert matched > 500, "the fuzz alphabet no longer produces matches; the comparison proves little"

    def test_unregistered_table_hint_gives_the_answers_the_regex_did(self):
        rng = random.Random(20260930)
        fuzz = ["".join(rng.choice(_TABLE_NOT_EXIST_ALPHABET) for _ in range(rng.randint(0, 24))) for _ in range(5_000)]
        matched = 0
        for text in _TABLE_NOT_EXIST_EDGE_CASES + fuzz:
            expected = _old_unregistered_table_hint(text)
            matched += expected is not None
            assert unregistered_table_hint(text) == expected, repr(text)
        assert matched > 100, "the fuzz alphabet no longer produces hints; the comparison proves little"
