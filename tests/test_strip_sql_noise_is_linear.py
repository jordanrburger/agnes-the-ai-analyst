"""``connectors/internal/access.py``'s ``_strip_sql_noise`` -- the sanitizer that decides
whether a non-admin's SQL references a privileged internal state table -- runs in linear
time.

Security audit F5 (``.claude/skills/agnes-conventions/references/security.md`` section 5):
this is ACCESS-CONTROL code. ``find_internal_refs`` is reached from ``run_catalog_query``
(``POST /api/query``, the MCP ``query`` tool, the CLI proxy) on any logged-in user's SQL. `re` holds the GIL for the whole match, so a slow
match stalls every request on this single uvicorn process, and a worker thread does not help.
"""

from __future__ import annotations

import time

from connectors.internal.access import _strip_sql_noise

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


def _best_of(runs: int, work) -> float:
    best = float("inf")
    for _ in range(runs):
        started = time.perf_counter()
        work()
        best = min(best, time.perf_counter() - started)
    return best


def _fresh_scanner():
    from src.duckdb_sql_lexer import _duckdb_parser_view, duckdb_lex

    _duckdb_parser_view.cache_clear()
    duckdb_lex.cache_clear()


def _scan_everything(sql: str) -> None:
    from app.api.query import _scan_and_mask_sql

    _fresh_scanner()
    _scan_and_mask_sql(sql, mask_comments=True, strict=False)
    _scan_and_mask_sql(sql, mask_comments=True, strict=False, mask_literals=False)
    _strip_sql_noise(sql)


def _long_dollar_tag(n: int) -> str:
    return "SELECT 1 /* \u200b$" + "a" * n + "$" + "$" * (2 * n) + " */"


class TestUnicodePrePassIsLinear:
    def test_a_long_dollar_tag_scales_linearly(self):
        small = _best_of(3, lambda: _scan_everything(_long_dollar_tag(40_000)))
        large = _best_of(3, lambda: _scan_everything(_long_dollar_tag(160_000)))

        assert large < max(small, 0.005) * 8, f"{small:.3f} s -> {large:.3f} s for 4x the input"

    def test_a_megabyte_of_zero_width_spaces_scales_linearly(self):
        def evil(n: int) -> str:
            return "SELECT 1" + "\u200b" * n

        small = _best_of(3, lambda: _scan_everything(evil(250_000)))
        large = _best_of(3, lambda: _scan_everything(evil(1_000_000)))

        assert large < max(small, 0.005) * 8, f"{small:.3f} s -> {large:.3f} s for 4x the input"

    def test_a_megabyte_of_ordinary_sql_scales_linearly(self):
        unit = "SELECT a, 'lit', \"q\" FROM t WHERE x = 1 /* c */ AND y = $$z$$ AND w = E'\\\\n' -- c\n"

        small = _best_of(3, lambda: _scan_everything(unit * 3_000))
        large = _best_of(3, lambda: _scan_everything(unit * 12_000))

        assert large < max(small, 0.005) * 8, f"{small:.3f} s -> {large:.3f} s for 4x the input"
