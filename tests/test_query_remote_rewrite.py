"""Unit tests for ``_rewrite_user_sql_for_bigquery_query``.

The helper rewrites user SQL referencing query_mode='remote' BigQuery
tables so the entire query ships to BQ via the DuckDB BQ extension's
``bigquery_query(<project>, <sql>)`` UDF — engaging WHERE / SELECT /
LIMIT predicate pushdown instead of falling through to ATTACH-catalog
mode (which opens a Storage Read API session over the whole table).

These tests pin down each conservative-skip rule plus the happy-path
rewrites. Edge cases (CTE shadowing, double-wrap, mixed-source JOIN)
are intentionally explicit so a future refactor doesn't quietly
loosen the guard.
"""

from __future__ import annotations

import pytest
from tests.helpers.analytics_catalog import GateCatalog


# ---------------------------------------------------------------------------
# Test infrastructure: an in-memory DuckDB seeded with table_registry rows
# matching the shapes the production registry produces. Avoids the full app
# bootstrap path; the rewriter only needs ``conn.execute("SELECT * FROM
# table_registry ...")`` to resolve names.
# ---------------------------------------------------------------------------


@pytest.fixture
def seeded_registry(tmp_path, monkeypatch):
    """Build a fresh ``system.duckdb`` in tmp_path with the schema migrated.

    Returns the open connection so tests can pass it to the rewriter.
    Cleanup is automatic via tmp_path teardown — but we close the
    open singleton handle first so a different DATA_DIR in the next
    test doesn't see the previous tmp's lock.
    """
    from src.db import get_system_db, close_system_db

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    close_system_db()
    conn = get_system_db()
    yield conn
    close_system_db()


def _register_bq_remote(conn, *, table_id, name, bucket, source_table):
    from src.repositories.table_registry import TableRegistryRepository

    TableRegistryRepository(conn).register(
        id=table_id,
        name=name,
        source_type="bigquery",
        bucket=bucket,
        source_table=source_table,
        query_mode="remote",
    )


def _register_local(conn, *, table_id, name, source_type="keboola"):
    from src.repositories.table_registry import TableRegistryRepository

    TableRegistryRepository(conn).register(
        id=table_id,
        name=name,
        source_type=source_type,
        bucket="bkt",
        source_table=name,
        query_mode="local",
    )


def _set_bq_project(monkeypatch, project="test-prj", billing=None):
    """Stub get_bq_access so the rewriter sees a real-looking project ID.

    `project` configures the data project (used in backtick paths).
    `billing` (when provided) configures a different billing project so
    cross-project deployments can be exercised; defaults to `project`
    for the single-project case."""
    from connectors.bigquery.access import BqAccess, BqProjects, get_bq_access

    bq = BqAccess(
        BqProjects(billing=billing or project, data=project),
        client_factory=lambda projects: object(),
    )
    monkeypatch.setattr(
        "app.api.query.get_bq_access",
        lambda: bq,
        raising=False,
    )
    get_bq_access.cache_clear()


# ---------------------------------------------------------------------------
# Happy-path rewrites
# ---------------------------------------------------------------------------


def test_simple_select_where_against_one_bq_table_rewrites(seeded_registry, monkeypatch):
    """Single-table SELECT-WHERE against a registered BQ remote row →
    full SQL wrapped in ``bigquery_query('project', '<rewritten>')``.
    The bare-name reference gets translated to BQ-native backtick form."""
    from app.api.query import _rewrite_user_sql_for_bigquery_query

    _register_bq_remote(seeded_registry, table_id="bq.fin.ue", name="ue", bucket="fin", source_table="ue")
    _set_bq_project(monkeypatch, "test-prj")

    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
        "SELECT count(*) FROM ue WHERE event_date = '2026-01-01'",
        seeded_registry,
    )

    assert did_rewrite is True
    # Outer wrap must be a single bigquery_query() FROM-source.
    assert "bigquery_query(" in rewritten
    assert "test-prj" in rewritten
    # Inner SQL: bare name rewritten to backticked BQ-native path.
    assert "`test-prj.fin.ue`" in rewritten
    # Inner SQL is dollar-quoted (`$bqq_inner$ ... $bqq_inner$`), so
    # single quotes inside the WHERE predicate remain literal — no
    # doubling, no backslash escaping. Verifies the safer embedding form
    # introduced after the code review caught naive single-quote-only
    # escape doubling missing DuckDB backslash sequences.
    assert "$bqq_inner$" in rewritten
    assert "event_date = '2026-01-01'" in rewritten


def test_direct_bq_path_rewrites(seeded_registry, monkeypatch):
    """User wrote the direct ``bq."ds"."tbl"`` form. The rewriter must
    still translate to BQ-native backtick form before wrapping."""
    from app.api.query import _rewrite_user_sql_for_bigquery_query

    _register_bq_remote(seeded_registry, table_id="bq.fin.ue", name="ue", bucket="fin", source_table="ue")
    _set_bq_project(monkeypatch, "test-prj")

    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
        'SELECT * FROM bq."fin"."ue" LIMIT 10',
        seeded_registry,
    )

    assert did_rewrite is True
    assert "bigquery_query(" in rewritten
    assert "`test-prj.fin.ue`" in rewritten
    # Original duckdb-flavor path must NOT remain (it'd parse-fail under BQ).
    assert 'bq."fin"."ue"' not in rewritten


def test_cte_referencing_bq_table_rewrites_inside_cte(seeded_registry, monkeypatch):
    """A WITH clause whose body references a BQ table must rewrite that
    inner reference; the wrapping happens at the top level so BQ sees a
    valid BQ-flavor CTE."""
    from app.api.query import _rewrite_user_sql_for_bigquery_query

    _register_bq_remote(seeded_registry, table_id="bq.fin.orders", name="orders", bucket="fin", source_table="orders")
    _set_bq_project(monkeypatch, "test-prj")

    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
        "WITH x AS (SELECT id FROM orders WHERE total > 0) SELECT count(*) FROM x",
        seeded_registry,
    )
    assert did_rewrite is True
    # Inner reference is rewritten.
    assert "`test-prj.fin.orders`" in rewritten
    # The whole thing is wrapped — bigquery_query is the outermost FROM.
    assert rewritten.lower().count("bigquery_query(") == 1


def test_subquery_referencing_bq_table_rewrites(seeded_registry, monkeypatch):
    """Subquery in FROM position — same handling as a CTE: rewrite the
    inner table reference, wrap the whole at the top."""
    from app.api.query import _rewrite_user_sql_for_bigquery_query

    _register_bq_remote(seeded_registry, table_id="bq.fin.ue", name="ue", bucket="fin", source_table="ue")
    _set_bq_project(monkeypatch, "test-prj")

    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
        "SELECT s.cnt FROM (SELECT count(*) AS cnt FROM ue) s",
        seeded_registry,
    )
    assert did_rewrite is True
    assert "`test-prj.fin.ue`" in rewritten
    assert rewritten.lower().count("bigquery_query(") == 1


def test_multiple_bq_tables_one_project_combine(seeded_registry, monkeypatch):
    """Two registered BQ tables in the same project → single
    ``bigquery_query()`` wraps the whole SQL with both refs rewritten
    inline. No separate parallel calls."""
    from app.api.query import _rewrite_user_sql_for_bigquery_query

    _register_bq_remote(seeded_registry, table_id="bq.fin.orders", name="orders", bucket="fin", source_table="orders")
    _register_bq_remote(seeded_registry, table_id="bq.fin.users", name="users", bucket="fin", source_table="users")
    _set_bq_project(monkeypatch, "test-prj")

    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
        "SELECT u.id, count(o.id) FROM users u JOIN orders o ON u.id = o.user_id GROUP BY u.id",
        seeded_registry,
    )
    assert did_rewrite is True
    # Both rewritten.
    assert "`test-prj.fin.users`" in rewritten
    assert "`test-prj.fin.orders`" in rewritten
    # Single wrap.
    assert rewritten.lower().count("bigquery_query(") == 1


# ---------------------------------------------------------------------------
# Conservative-skip cases
# ---------------------------------------------------------------------------


def test_join_bq_to_local_skips_rewrite(seeded_registry, monkeypatch):
    """A JOIN between a BQ table and a local-mode (Keboola/Jira) table
    is a cross-source query — wrapping it in bigquery_query() would lose
    the local table. The rewriter must fall through to the ATTACH-catalog
    path (slow but correct).
    """
    from app.api.query import _rewrite_user_sql_for_bigquery_query

    _register_bq_remote(seeded_registry, table_id="bq.fin.ue", name="ue", bucket="fin", source_table="ue")
    _register_local(seeded_registry, table_id="kbc.in.local_orders", name="local_orders")
    _set_bq_project(monkeypatch, "test-prj")

    user_sql = "SELECT u.id, lo.total FROM ue u JOIN local_orders lo ON u.id = lo.user_id"
    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
        user_sql,
        seeded_registry,
    )
    assert did_rewrite is False
    assert rewritten == user_sql  # untouched


def test_local_name_inside_backtick_path_does_not_trip_cross_source(
    seeded_registry,
    monkeypatch,
):
    """Devin Review on PR #208 (issue #201 follow-up): a registered
    LOCAL-mode table name appearing as a segment of a user-supplied full
    backtick BQ path must NOT trip the cross-source guard. Pre-fix the
    bare-name regex at the cross-source check ran against unmasked
    sql_lower, so ``\\`test-prj.dataset.orders\\``` would match registered
    local ``orders`` inside the backticks and force the wrapper to bail
    to the ATTACH-catalog slow path (50-100× slower). Post-fix the
    regex runs against the backtick-masked copy, the cross-source check
    correctly sees only BQ refs, and the wrap proceeds.
    """
    from app.api.query import _rewrite_user_sql_for_bigquery_query

    _register_bq_remote(seeded_registry, table_id="bq.fin.ue", name="ue", bucket="fin", source_table="ue")
    _register_local(seeded_registry, table_id="kbc.in.orders", name="orders")
    _set_bq_project(monkeypatch, "test-prj")

    user_sql = "SELECT u.id FROM ue u JOIN `test-prj.dataset.orders` o ON u.x = o.x WHERE o.value > 0"
    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
        user_sql,
        seeded_registry,
    )
    # Must wrap — both refs are BQ; the local `orders` registration is
    # irrelevant to a query that touches only BQ paths.
    assert did_rewrite is True
    assert "bigquery_query(" in rewritten
    # The user's backtick path is preserved verbatim inside the wrapped
    # inner SQL (Layer 1 split-on-backticks behaviour), so the original
    # `test-prj.dataset.orders` reference survives.
    assert "test-prj.dataset.orders" in rewritten


def test_full_backtick_path_only_wraps_in_bigquery_query(seeded_registry, monkeypatch):
    """Issue #363: user SQL uses only a full backtick BQ path
    (`<proj>.<dataset>.<table>`) — no bare catalog name, no bq.ds.tbl.
    Pre-fix: name_lookups and direct_paths both empty → Skip 1 fires →
    original backtick SQL reaches analytics.execute() → DuckDB parser error
    "syntax error at or near `"".
    Post-fix: has_backtick_paths detects the pattern → Skip 1 does NOT fire
    → SQL is wrapped in bigquery_query() and BQ executes it natively.
    """
    from app.api.query import _rewrite_user_sql_for_bigquery_query

    _register_bq_remote(seeded_registry, table_id="bq.fin.ue", name="ue", bucket="fin", source_table="ue")
    _set_bq_project(monkeypatch, "test-prj")

    user_sql = "SELECT COUNT(*) FROM `test-prj.fin.ue` WHERE event_date = DATE '2026-05-15'"
    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
        user_sql,
        seeded_registry,
    )

    assert did_rewrite is True
    assert "bigquery_query(" in rewritten
    # The backtick path is already BQ-native — preserved verbatim inside the wrap.
    assert "`test-prj.fin.ue`" in rewritten
    # Original backtick SQL must not be sent raw to DuckDB's local parser.
    assert rewritten != user_sql


def test_full_backtick_path_only_unregistered_table_still_wraps(
    seeded_registry,
    monkeypatch,
):
    """Backtick-only SQL whose path happens NOT to be registered still gets
    wrapped — the guardrail upstream (_bq_guardrail_inputs pass 3) is the
    RBAC gate; the rewriter's job is only to avoid sending backtick syntax
    to DuckDB locally. An unregistered-path error from BQ is surfaced cleanly
    rather than a local "syntax error at or near `"".
    """
    from app.api.query import _rewrite_user_sql_for_bigquery_query

    _set_bq_project(monkeypatch, "test-prj")

    user_sql = "SELECT * FROM `test-prj.some_ds.some_tbl` LIMIT 5"
    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
        user_sql,
        seeded_registry,
    )

    assert did_rewrite is True
    assert "bigquery_query(" in rewritten
    assert "test-prj.some_ds.some_tbl" in rewritten


def test_no_bq_tables_passes_through(seeded_registry, monkeypatch):
    """User SQL referencing only local-source tables → no rewrite,
    no log spam, original SQL returned."""
    from app.api.query import _rewrite_user_sql_for_bigquery_query

    _register_local(seeded_registry, table_id="kbc.in.orders", name="orders")
    _set_bq_project(monkeypatch, "test-prj")

    user_sql = "SELECT * FROM orders WHERE id = 1"
    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
        user_sql,
        seeded_registry,
    )
    assert did_rewrite is False
    assert rewritten == user_sql


def test_already_contains_bigquery_query_passes_through(seeded_registry, monkeypatch):
    """User SQL already calls bigquery_query() — never double-wrap.

    Note: the /api/query endpoint blocks ``bigquery_query`` in user SQL
    via the keyword denylist, so this scenario can't reach the rewriter
    in production today. Defensive guard for callers from other paths.
    """
    from app.api.query import _rewrite_user_sql_for_bigquery_query

    _register_bq_remote(seeded_registry, table_id="bq.fin.ue", name="ue", bucket="fin", source_table="ue")
    _set_bq_project(monkeypatch, "test-prj")

    user_sql = "SELECT * FROM bigquery_query('test-prj', 'SELECT * FROM `test-prj.fin.ue`')"
    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
        user_sql,
        seeded_registry,
    )
    assert did_rewrite is False
    assert rewritten == user_sql


def test_unconfigured_bq_project_skips(seeded_registry, monkeypatch):
    """If get_bq_access() is the not-configured sentinel (data=''),
    don't rewrite — there's no project to fill into bigquery_query()."""
    from app.api.query import _rewrite_user_sql_for_bigquery_query

    _register_bq_remote(seeded_registry, table_id="bq.fin.ue", name="ue", bucket="fin", source_table="ue")

    # Override to sentinel (empty data project).
    from connectors.bigquery.access import BqAccess, BqProjects, get_bq_access

    monkeypatch.setattr(
        "app.api.query.get_bq_access",
        lambda: BqAccess(BqProjects(billing="", data="")),
        raising=False,
    )
    get_bq_access.cache_clear()

    user_sql = "SELECT * FROM ue"
    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
        user_sql,
        seeded_registry,
    )
    assert did_rewrite is False
    assert rewritten == user_sql


# ---------------------------------------------------------------------------
# Backwards-compat: dry-run helper still available + behaves the same
# ---------------------------------------------------------------------------


def test_existing_dry_run_helper_still_callable():
    """The original ``_rewrite_user_sql_for_bq_dry_run`` is now a thin
    wrapper around the shared core rewriter (Pass 1 + Pass 2). Callers
    that pass an explicit ``project`` argument keep working unchanged.
    """
    from app.api.query import _rewrite_user_sql_for_bq_dry_run

    rewritten = _rewrite_user_sql_for_bq_dry_run(
        sql="SELECT * FROM ue",
        name_lookups=[("ue", "fin", "ue")],
        project="some-prj",
    )
    assert "`some-prj.fin.ue`" in rewritten
    # The dry-run helper does NOT add a bigquery_query() wrapper; that's
    # only the new execution-path helper's job.
    assert "bigquery_query(" not in rewritten


# ---------------------------------------------------------------------------
# String literals and comments must not be mistaken for a bare table-name
# reference. The SQL reaching ``rewrite_bare_names`` is ENGINE dialect —
# BigQuery GoogleSQL on this path, not DuckDB — so masking follows BigQuery's
# lexical rules: backslash escapes (also inside ``r'…'``), triple-quoted and
# r/b-prefixed literals, ``"…"`` as a string, and ``--`` / ``#`` /
# non-nesting ``/* */`` comments.
# ---------------------------------------------------------------------------


def _bq_rewrite(sql: str, name_to_target: dict) -> str:
    from src.remote_engines import rewrite_bare_names

    return rewrite_bare_names(sql, name_to_target, dialect="bigquery")


class TestLiteralAndCommentMaskingInBareNameRewrite:
    def test_ticket_repro_literal_preserved_from_rewrite(self):
        """Exact repro: a string literal whose VALUE equals a registered
        table name must stay a literal; only the real `FROM` reference is
        rewritten."""
        out = _bq_rewrite(
            "SELECT 'unit_economics' AS tag FROM unit_economics",
            {"unit_economics": "`p.d.unit_economics`"},
        )
        assert out == "SELECT 'unit_economics' AS tag FROM `p.d.unit_economics`"

    def test_literal_in_where_equality_not_rewritten(self):
        out = _bq_rewrite(
            "SELECT * FROM t WHERE x = 'orders'",
            {"orders": "`p.d.orders`", "t": "`p.d.t`"},
        )
        assert out == "SELECT * FROM `p.d.t` WHERE x = 'orders'"

    def test_literal_in_in_list_not_rewritten(self):
        out = _bq_rewrite(
            "SELECT * FROM t WHERE x IN ('orders','other')",
            {"orders": "`p.d.orders`", "t": "`p.d.t`"},
        )
        assert out == "SELECT * FROM `p.d.t` WHERE x IN ('orders','other')"

    def test_literal_in_like_pattern_not_rewritten(self):
        out = _bq_rewrite(
            "SELECT * FROM t WHERE x LIKE '%orders%'",
            {"orders": "`p.d.orders`", "t": "`p.d.t`"},
        )
        assert out == "SELECT * FROM `p.d.t` WHERE x LIKE '%orders%'"

    def test_backslash_escaped_quotes_do_not_desync_the_scan(self):
        """BigQuery reads ``\\'`` inside ``'…'`` as an escaped quote. A
        DuckDB-rules lexer closes each literal early, blanks the real
        ``FROM orders`` between them, and leaves that reference bare."""
        out = _bq_rewrite(
            r"SELECT * FROM unit_economics WHERE a = 'it\'s' AND b IN (SELECT id FROM orders WHERE n = 'don\'t')",
            {"orders": "`p.d.orders`", "unit_economics": "`p.d.ue`"},
        )
        assert out == (
            r"SELECT * FROM `p.d.ue` WHERE a = 'it\'s' AND b IN (SELECT id FROM `p.d.orders` WHERE n = 'don\'t')"
        )

    def test_backslash_escape_inside_raw_literal_does_not_terminate_it(self):
        """A BigQuery raw string turns off escape PROCESSING, but ``\\'``
        still cannot end it: ``r'orders\\'s tag'`` is one literal."""
        out = _bq_rewrite(r"SELECT r'orders\'s tag' AS tag FROM orders", {"orders": "`p.d.orders`"})
        assert out == r"SELECT r'orders\'s tag' AS tag FROM `p.d.orders`"

    def test_triple_quoted_literal_with_name_and_quote_not_rewritten(self):
        out = _bq_rewrite("SELECT '''orders aren't here''' AS tag FROM orders", {"orders": "`p.d.orders`"})
        assert out == "SELECT '''orders aren't here''' AS tag FROM `p.d.orders`"

    def test_triple_double_quoted_literal_not_rewritten(self):
        out = _bq_rewrite('SELECT """the "orders" table""" AS tag FROM orders', {"orders": "`p.d.orders`"})
        assert out == 'SELECT """the "orders" table""" AS tag FROM `p.d.orders`'

    def test_double_quoted_string_not_rewritten(self):
        """``"…"`` is a string literal in BigQuery, not an identifier."""
        out = _bq_rewrite(
            'SELECT * FROM unit_economics WHERE source = "unit_economics"',
            {"unit_economics": "`p.d.unit_economics`"},
        )
        assert out == 'SELECT * FROM `p.d.unit_economics` WHERE source = "unit_economics"'

    def test_prefixed_literals_not_rewritten_and_prefix_is_not_a_name(self):
        """``b'…'`` / ``RB"…"`` are literals, and the prefix letter itself is
        not a reference to a table that happens to be named ``b``."""
        out = _bq_rewrite(
            "SELECT b'orders' AS x, RB\"orders\" AS y FROM b JOIN orders ON TRUE",
            {"orders": "`p.d.orders`", "b": "`p.d.b`"},
        )
        assert out == "SELECT b'orders' AS x, RB\"orders\" AS y FROM `p.d.b` JOIN `p.d.orders` ON TRUE"

    def test_name_inside_line_comment_not_rewritten(self):
        out = _bq_rewrite(
            "SELECT * FROM t -- references orders somewhere\n",
            {"orders": "`p.d.orders`", "t": "`p.d.t`"},
        )
        assert out == "SELECT * FROM `p.d.t` -- references orders somewhere\n"

    def test_name_inside_hash_comment_not_rewritten(self):
        out = _bq_rewrite(
            "SELECT * FROM t # references orders somewhere\nWHERE 1 = 1",
            {"orders": "`p.d.orders`", "t": "`p.d.t`"},
        )
        assert out == "SELECT * FROM `p.d.t` # references orders somewhere\nWHERE 1 = 1"

    def test_name_inside_block_comment_not_rewritten(self):
        out = _bq_rewrite(
            "SELECT * FROM t /* references orders */",
            {"orders": "`p.d.orders`", "t": "`p.d.t`"},
        )
        assert out == "SELECT * FROM `p.d.t` /* references orders */"

    def test_block_comments_do_not_nest(self):
        """BigQuery closes a block comment at the FIRST ``*/``. A nesting
        scanner would read this statement as one unterminated comment."""
        out = _bq_rewrite(
            "SELECT * /* a /* b */ FROM orders WHERE tag = 'orders'",
            {"orders": "`p.d.orders`"},
        )
        assert out == "SELECT * /* a /* b */ FROM `p.d.orders` WHERE tag = 'orders'"

    def test_comment_marker_inside_literal_does_not_desync_scan(self):
        """A `--`/`/*`/`#` sequence that is DATA (inside a literal) must not
        be read as opening a real comment and swallowing the rest of the
        statement."""
        out = _bq_rewrite(
            "SELECT '-- not a comment /* also not */ # nor this' AS tag FROM orders",
            {"orders": "`p.d.orders`"},
        )
        assert out == "SELECT '-- not a comment /* also not */ # nor this' AS tag FROM `p.d.orders`"

    def test_line_comment_ends_at_carriage_return(self):
        """GoogleSQL's line-comment grammar is ``[^\r\n]*`` -- a bare ``\r``
        ends it too, not just ``\n``. A scanner that only stops at ``\n``
        keeps swallowing and leaves the real ``FROM orders`` commented out."""
        out = _bq_rewrite(
            "SELECT 1 -- c\rFROM orders",
            {"orders": "`p.d.orders`"},
        )
        assert out == "SELECT 1 -- c\rFROM `p.d.orders`"

    def test_hash_comment_ends_at_carriage_return(self):
        out = _bq_rewrite(
            "SELECT 1 # c\rFROM orders",
            {"orders": "`p.d.orders`"},
        )
        assert out == "SELECT 1 # c\rFROM `p.d.orders`"

    def test_unterminated_span_falls_back_to_backtick_only_masking(self):
        """Fail safe: masking an unclosed span "to end of string" would
        silently rewrite LESS. The rewriter falls back to masking backticked
        segments only, so every real reference is still rewritten and a
        user-supplied path stays untouched (#201)."""
        out = _bq_rewrite(
            "SELECT 'oops FROM orders JOIN `p.d.orders` ON TRUE",
            {"orders": "`p.d.orders`"},
        )
        assert out == "SELECT 'oops FROM `p.d.orders` JOIN `p.d.orders` ON TRUE"

    def test_bq_rewriter_masks_with_the_bigquery_dialect(self):
        """`_rewrite_bq_table_refs_to_native` must select the BigQuery rules:
        ``"…"`` and ``#`` are only a string and a comment in that dialect."""
        from app.api.query import _rewrite_bq_table_refs_to_native

        out = _rewrite_bq_table_refs_to_native('SELECT "ue" AS tag FROM ue # ue', [("ue", "fin", "ue_tbl")], "prj")
        assert out == 'SELECT "ue" AS tag FROM `prj.fin.ue_tbl` # ue'

    def test_ticket_repro_through_bq_dry_run_helper(self, seeded_registry, monkeypatch):
        from app.api.query import _rewrite_user_sql_for_bigquery_query

        _register_bq_remote(
            seeded_registry, table_id="bq.fin.unit_economics", name="unit_economics", bucket="fin", source_table="ue"
        )
        _set_bq_project(monkeypatch, "test-prj")

        rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
            "SELECT 'unit_economics' AS tag FROM unit_economics",
            seeded_registry,
        )
        assert did_rewrite is True
        assert "SELECT 'unit_economics' AS tag" in rewritten
        assert "`test-prj.fin.ue`" in rewritten


class TestEngineDialectMasker:
    @pytest.mark.parametrize("dialect", ["bigquery", "databricks"])
    def test_masking_preserves_length_and_offsets(self, dialect):
        from src.sql_masking import mask_engine_sql

        sql = "SELECT 'a\\'b' AS x, \"y\" AS z FROM `p.d.t` /* c */ -- d\nJOIN orders ON TRUE"
        masked = mask_engine_sql(sql, dialect=dialect)
        assert len(masked) == len(sql)
        assert masked.index("JOIN orders ON TRUE") == sql.index("JOIN orders ON TRUE")
        assert masked.strip().split() == ["SELECT", "AS", "x,", "AS", "z", "FROM", "JOIN", "orders", "ON", "TRUE"]

    @pytest.mark.parametrize("dialect", ["bigquery", "databricks"])
    def test_line_comment_ends_at_bare_carriage_return(self, dialect):
        """Both GoogleSQL and Spark SQL end a ``--`` line comment at the
        first ``\r`` OR ``\n`` (``[^\r\n]*`` / ``~[\r\n]``)."""
        from src.sql_masking import mask_engine_sql

        masked = mask_engine_sql("SELECT 1 -- c\rFROM orders", dialect=dialect)
        assert "FROM orders" in masked

    def test_hash_comment_ends_at_bare_carriage_return_bigquery(self):
        from src.sql_masking import mask_engine_sql

        masked = mask_engine_sql("SELECT 1 # c\rFROM orders", dialect="bigquery")
        assert "FROM orders" in masked

    @pytest.mark.parametrize("sql", ["SELECT 'a", 'SELECT "a', "SELECT `a", "SELECT /* a", "SELECT '''a''"])
    def test_unterminated_span_raises(self, sql):
        from src.sql_masking import UnterminatedSqlLiteralError, mask_engine_sql

        with pytest.raises(UnterminatedSqlLiteralError):
            mask_engine_sql(sql, dialect="bigquery")


# ---------------------------------------------------------------------------
# The keyword-named-table anchor must see literals and backticked paths.
# Only COMMENTS may be blanked on the copy it reads: with ``FROM `p.d.t```
# blanked, ``FROM `p.d.t` LEFT`` reads as ``FROM <spaces> left`` and anchors.
# ---------------------------------------------------------------------------


class TestKeywordAnchorSeesLiteralsAndBackticks:
    @pytest.mark.parametrize(
        "name,sql",
        [
            ("left", "SELECT * FROM `p.d.t` LEFT JOIN `p.d.u` USING(id)"),
            ("limit", "SELECT * FROM `p.d.t` LIMIT 10"),
            ("sample", "SELECT id, 'n/a' sample FROM t"),
        ],
    )
    def test_keyword_after_backtick_path_or_literal_is_not_anchored(self, name, sql):
        from app.api.query import _rewrite_bq_table_refs_to_native

        assert _rewrite_bq_table_refs_to_native(sql, [(name, "sales", f"{name}_tbl")], "proj") == sql

    def test_keyword_named_tables_still_anchor_across_comments(self):
        from app.api.query import _rewrite_bq_table_refs_to_native

        out = _rewrite_bq_table_refs_to_native(
            "SELECT * FROM # note\norder JOIN /* c */ limit ON TRUE ORDER BY 1 LIMIT 5",
            [("order", "s", "order_t"), ("limit", "s", "limit_t")],
            "proj",
        )
        assert out == "SELECT * FROM # note\n`proj.s.order_t` JOIN /* c */ `proj.s.limit_t` ON TRUE ORDER BY 1 LIMIT 5"


# ---------------------------------------------------------------------------
# Only a parsed table reference is substituted. A registered table named after
# a keyword (`case`) used to be rewritten wherever the keyword followed a
# comma — `SELECT id, CASE WHEN …` read as an old-style comma join — which
# handed BigQuery `` `p.general_salesforce.case` WHEN … `` and pushed every such
# query onto the slow ATTACH-catalog fallback.
# ---------------------------------------------------------------------------


class TestOnlyParsedTableReferencesAreRewritten:
    def test_case_keyword_after_comma_is_not_a_table_reference(self, seeded_registry, monkeypatch):
        from app.api.query import _rewrite_user_sql_for_bigquery_query

        _register_bq_remote(
            seeded_registry,
            table_id="bq.general_salesforce.case",
            name="case",
            bucket="general_salesforce",
            source_table="case",
        )
        _register_bq_remote(
            seeded_registry,
            table_id="bq.general_salesforce.account",
            name="account",
            bucket="general_salesforce",
            source_table="account",
        )
        _set_bq_project(monkeypatch, "test-prj")

        rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
            "SELECT id, CASE WHEN amount > 0 THEN 'pos' ELSE 'neg' END AS sign FROM account",
            seeded_registry,
        )

        assert did_rewrite is True
        assert "`test-prj.general_salesforce.case`" not in rewritten
        assert "SELECT id, CASE WHEN amount > 0" in rewritten
        assert "FROM `test-prj.general_salesforce.account`" in rewritten

    def test_case_keyword_and_case_table_in_one_statement(self):
        out = _bq_rewrite(
            "SELECT a, CASE WHEN b THEN 1 END AS c FROM case, orders WHERE x IN (SELECT y FROM case)",
            {"case": "`p.d.case`", "orders": "`p.d.orders`"},
        )
        assert out == (
            "SELECT a, CASE WHEN b THEN 1 END AS c FROM `p.d.case`, `p.d.orders` WHERE x IN (SELECT y FROM `p.d.case`)"
        )

    def test_comma_join_to_keyword_named_table_still_rewrites(self):
        out = _bq_rewrite("SELECT * FROM t, case", {"case": "`p.d.case`", "t": "`p.d.t`"})
        assert out == "SELECT * FROM `p.d.t`, `p.d.case`"

    def test_column_named_like_a_registered_table_is_not_rewritten(self):
        out = _bq_rewrite(
            "SELECT revenue, SUM(revenue) FROM revenue GROUP BY revenue",
            {"revenue": "`p.d.revenue`"},
        )
        assert out == "SELECT revenue, SUM(revenue) FROM `p.d.revenue` GROUP BY revenue"

    def test_qualified_reference_is_not_a_bare_name(self):
        """``ds.orders`` names a table in dataset ``ds``, not the registered
        bare ``orders``; substituting the tail produced ``ds.`p.d.orders```."""
        out = _bq_rewrite("SELECT * FROM ds.orders JOIN orders ON TRUE", {"orders": "`p.d.orders`"})
        assert out == "SELECT * FROM ds.orders JOIN `p.d.orders` ON TRUE"

    def test_parse_miss_after_join_keeps_case_keyword_after_select_comma(self):
        """sqlglot drops ``JOIN select`` from its parse, so the lexical rules
        decide the whole statement — and those must not read the select-list
        comma before ``CASE`` as a comma join either (Devin review, #2913)."""
        out = _bq_rewrite(
            "SELECT id, CASE WHEN x THEN 1 END FROM account JOIN select ON TRUE",
            {"account": "`p.d.account`", "case": "`p.d.case`", "select": "`p.d.select`"},
        )
        assert out == "SELECT id, CASE WHEN x THEN 1 END FROM `p.d.account` JOIN `p.d.select` ON TRUE"

    def test_lexical_fallback_tells_a_table_list_comma_from_a_select_list_comma(self):
        out = _bq_rewrite(
            "SELECT id, CASE WHEN x THEN 1 END, f(a, b) FROM UNNEST(arr), case WHERE ((",
            {"case": "`p.d.case`"},
        )
        assert out == "SELECT id, CASE WHEN x THEN 1 END, f(a, b) FROM UNNEST(arr), `p.d.case` WHERE (("

    def test_unparseable_sql_falls_back_to_the_lexical_rewrite(self):
        """When sqlglot cannot parse the statement the old position rules
        still apply, so a real reference is never left bare."""
        out = _bq_rewrite("SELECT * FROM orders WHERE ((", {"orders": "`p.d.orders`"})
        assert out == "SELECT * FROM `p.d.orders` WHERE (("

    def test_databricks_rewriter_gets_the_same_guarantee(self):
        from src.remote_engines import rewrite_bare_names

        out = rewrite_bare_names(
            "SELECT id, CASE WHEN x THEN 1 END FROM case",
            {"case": "`c`.`s`.`case`"},
            dialect="databricks",
        )
        assert out == "SELECT id, CASE WHEN x THEN 1 END FROM `c`.`s`.`case`"


# ---------------------------------------------------------------------------
# Regression pins that must keep passing after the masking change.
# ---------------------------------------------------------------------------


class TestExistingHazardsStillGuardedAfterMaskingChange:
    def test_backtick_full_path_segment_not_rewritten(self):
        """Issue #201: a bare name equal to the final segment of a
        user-supplied backtick-quoted path must not be rewritten."""
        sql = "SELECT * FROM `my-project.dataset.unit_economics`"
        out = _bq_rewrite(sql, {"unit_economics": "`p.d.unit_economics`"})
        assert out == sql

    def test_keyword_named_table_with_order_by_still_works(self):
        """Issue #1322."""
        out = _bq_rewrite(
            "SELECT x FROM order ORDER BY x",
            {"order": "`p.d.orders_raw`"},
        )
        assert out == "SELECT x FROM `p.d.orders_raw` ORDER BY x"

    def test_project_id_contains_registered_name_no_cross_contamination(self):
        """Repro: project `my-ue-project`, registered names `orders` + `ue` —
        rewriting `orders` must not let the next match fire INSIDE the
        freshly-inserted backticked text."""
        out = _bq_rewrite(
            "SELECT * FROM orders JOIN ue ON TRUE",
            {"orders": "`my-ue-project.fin.orders`", "ue": "`my-ue-project.fin.ue`"},
        )
        assert out == "SELECT * FROM `my-ue-project.fin.orders` JOIN `my-ue-project.fin.ue` ON TRUE"

    def test_bare_names_are_case_insensitive(self):
        out = _bq_rewrite("SELECT * FROM ORDERS", {"orders": "`p.d.orders`"})
        assert out == "SELECT * FROM `p.d.orders`"


# ---------------------------------------------------------------------------
# End-to-end: the /api/query handler must invoke the rewriter and execute
# the rewritten SQL (not the original) when there's a BQ-remote table.
# ---------------------------------------------------------------------------


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _register_bq_remote_row(name: str, bucket: str, source_table: str) -> None:
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    sys_conn = get_system_db()
    try:
        TableRegistryRepository(sys_conn).register(
            id=f"bq.{bucket}.{source_table}",
            name=name,
            source_type="bigquery",
            bucket=bucket,
            source_table=source_table,
            query_mode="remote",
        )
    finally:
        sys_conn.close()


@pytest.fixture
def stub_bq_for_endpoint(monkeypatch):
    """Stub _bq_dry_run_bytes + get_bq_access at the endpoint level so the
    cap-guard sees a real-looking BQ project but doesn't issue real RPCs.
    """
    monkeypatch.setattr(
        "app.api.query._bq_dry_run_bytes",
        lambda *a, **k: 1024,  # tiny — pass cap
        raising=False,
    )

    class _FakeProjects:
        data = "test-data-prj"
        billing = "test-billing-prj"

    class _FakeBqAccess:
        projects = _FakeProjects()

    monkeypatch.setattr(
        "app.api.query.get_bq_access",
        lambda: _FakeBqAccess(),
        raising=False,
    )


def test_endpoint_executes_rewritten_sql_against_analytics(
    seeded_app,
    stub_bq_for_endpoint,
    monkeypatch,
):
    """The /api/query handler must call ``analytics.execute(rewritten_sql)``
    — NOT the user's original SQL — when a BQ-remote table is referenced.
    Capture what reaches DuckDB and assert the bigquery_query() wrap is
    present.
    """
    _register_bq_remote_row("ue", "fin", "ue")

    # Capture analytics.execute calls. The handler does
    # `analytics = get_analytics_db_readonly(); analytics.execute(sql)`,
    # so we patch the connection factory to return a stub.
    captured = {"sql": None}

    class _StubAnalytics:
        description = [("c0",)]

        def execute(self, sql, *args, **kwargs):
            captured["sql"] = sql

            class _R:
                def fetchmany(self, _n):
                    return []

            return _R()

        def close(self):
            pass

    monkeypatch.setattr(
        "app.api.query.get_analytics_db_readonly",
        lambda: GateCatalog(_StubAnalytics()),
        raising=False,
    )

    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post(
        "/api/query",
        json={"sql": "SELECT count(*) FROM ue WHERE country = 'CZ'"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.json()
    sent = captured["sql"]
    assert sent is not None, "analytics.execute was never called"
    assert "bigquery_query(" in sent, f"endpoint did not wrap user SQL in bigquery_query(); sent: {sent!r}"
    assert "test-data-prj" in sent
    assert "`test-data-prj.fin.ue`" in sent


def test_endpoint_passes_original_sql_when_no_bq_table(
    seeded_app,
    stub_bq_for_endpoint,
    monkeypatch,
):
    """For queries that don't touch any BQ-remote registered name, the
    handler must pass the original SQL through unchanged — the
    ATTACH-catalog path handles local-source tables natively and any
    rewrite would be wasted work."""
    captured = {"sql": None}

    class _StubAnalytics:
        description = [("c0",)]

        def execute(self, sql, *args, **kwargs):
            captured["sql"] = sql

            class _R:
                def fetchmany(self, _n):
                    return []

            return _R()

        def close(self):
            pass

    monkeypatch.setattr(
        "app.api.query.get_analytics_db_readonly",
        lambda: GateCatalog(_StubAnalytics()),
        raising=False,
    )

    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    user_sql = "SELECT 1 AS x"
    r = c.post("/api/query", json={"sql": user_sql}, headers=_auth(token))
    assert r.status_code == 200, r.json()
    assert captured["sql"] == user_sql
    assert "bigquery_query(" not in captured["sql"]


def test_endpoint_wraps_rewritten_sql_with_outer_limit(
    seeded_app,
    stub_bq_for_endpoint,
    monkeypatch,
):
    """Memory-safety regression — when the rewriter fires, the handler
    MUST wrap the bigquery_query() call in an outer ``LIMIT N+1`` so a
    `SELECT *` against a billion-row remote table doesn't materialise the
    full result into the worker before fetchmany applies the cap.
    Code-review #2a fix.
    """
    _register_bq_remote_row("ue", "fin", "ue")

    captured = {"sql": None}

    class _StubAnalytics:
        description = [("c0",)]

        def execute(self, sql, *args, **kwargs):
            captured["sql"] = sql

            class _R:
                def fetchmany(self, _n):
                    return []

            return _R()

        def close(self):
            pass

    monkeypatch.setattr(
        "app.api.query.get_analytics_db_readonly",
        lambda: GateCatalog(_StubAnalytics()),
        raising=False,
    )

    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post(
        "/api/query",
        json={"sql": "SELECT * FROM ue", "limit": 100},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.json()
    sent = captured["sql"]
    # The bigquery_query() wrap is present, AND the whole thing is wrapped
    # again with an outer LIMIT that includes the user-requested cap +1
    # (the +1 is the existing truncation-detection pattern).
    assert "bigquery_query(" in sent
    assert "_bqq_outer" in sent
    assert "LIMIT 101" in sent  # request.limit (100) + 1


def test_endpoint_falls_back_to_original_sql_on_bq_parse_error(
    seeded_app,
    stub_bq_for_endpoint,
    monkeypatch,
):
    """When the rewritten ``bigquery_query()`` path fails with a parse-
    level error (e.g. user SQL contained DuckDB-only syntax that BQ
    can't parse), the handler MUST retry with the original SQL via the
    ATTACH-catalog path so the user request still succeeds. Code-review
    #4 fix.
    """
    _register_bq_remote_row("ue", "fin", "ue")

    calls = {"sqls": []}

    class _StubAnalytics:
        description = [("c0",)]

        def execute(self, sql, *args, **kwargs):
            calls["sqls"].append(sql)
            # First call (rewritten) raises a BQ-style parse error;
            # second call (original SQL fallback) returns rows.
            if "bigquery_query(" in sql:
                raise RuntimeError("BinderException: Query execution failed: Syntax error: Unexpected token at [1:42]")

            class _R:
                def fetchmany(self, _n):
                    return [(1,)]

            return _R()

        def close(self):
            pass

    monkeypatch.setattr(
        "app.api.query.get_analytics_db_readonly",
        lambda: GateCatalog(_StubAnalytics()),
        raising=False,
    )

    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post(
        "/api/query",
        # DuckDB-only ::INT cast — survives identifier rewrite, BQ refuses.
        json={"sql": "SELECT (count(*))::INT FROM ue"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.json()
    # Two execute calls: 1) rewritten (raised) 2) fallback to original.
    assert len(calls["sqls"]) == 2
    assert "bigquery_query(" in calls["sqls"][0]
    assert calls["sqls"][1] == "SELECT (count(*))::INT FROM ue"


def test_rewriter_uses_billing_project_for_bigquery_query_first_arg(
    seeded_registry,
    monkeypatch,
):
    """Devin-review BUG #1: `bigquery_query()` first arg is the
    **billing** project (where BQ jobs are billed + executed), backtick
    paths use the **data** project. In cross-project deploys the SA
    has `serviceusage.services.use` only on the billing project, so
    using the data project as billing → 403 USER_PROJECT_DENIED.

    Match the existing convention in v2_scan / v2_sample / v2_schema /
    extractor.
    """
    from app.api.query import _rewrite_user_sql_for_bigquery_query

    _register_bq_remote(
        seeded_registry,
        table_id="bq.fin.ue",
        name="ue",
        bucket="fin",
        source_table="ue",
    )
    _set_bq_project(monkeypatch, project="data-prj", billing="billing-prj")

    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
        "SELECT count(*) FROM ue",
        seeded_registry,
    )
    assert did_rewrite is True
    # First arg of bigquery_query must be the billing project.
    assert "bigquery_query('billing-prj'" in rewritten
    # Backtick path must use the data project.
    assert "`data-prj.fin.ue`" in rewritten
    # And the data project must NOT appear as the first arg.
    assert "bigquery_query('data-prj'" not in rewritten


@pytest.mark.parametrize(
    "body",
    [
        "SELECT 1",
        "SELECT '$bqq_inner$'",
        "SELECT 1 --$bqq_inner",
        "SELECT '$bqq_inner$' || '$bqq_inner_1$'",
        r"SELECT 'O''Brien\\name'",
    ],
)
def test_dollar_quote_round_trips_through_duckdb(body):
    import duckdb

    from app.api.query import _dollar_quote

    result = duckdb.connect().execute("SELECT " + _dollar_quote(body)).fetchone()[0]

    assert result == body


def test_bq_remote_plan_uses_collision_free_dollar_tag(
    seeded_registry,
    monkeypatch,
):
    from app.api.query import _bq_remote_execution_plan

    _register_bq_remote(
        seeded_registry,
        table_id="bq.fin.ue",
        name="ue",
        bucket="fin",
        source_table="ue",
    )
    _set_bq_project(monkeypatch, "test-prj")

    rewritten, did_rewrite, _, inner_sql = _bq_remote_execution_plan(
        "SELECT * FROM ue WHERE note = '$bqq_inner$'",
        seeded_registry,
    )

    assert did_rewrite is True
    assert "$bqq_inner_1$" in rewritten
    assert "note = '$bqq_inner$'" in rewritten
    assert "note = ''$bqq_inner$''" not in rewritten
    assert inner_sql == "SELECT * FROM `test-prj.fin.ue` WHERE note = '$bqq_inner$'"


def test_bq_remote_plan_avoids_tag_straddling_trailing_comment(
    seeded_registry,
    monkeypatch,
):
    from app.api.query import _bq_remote_execution_plan

    _register_bq_remote(
        seeded_registry,
        table_id="bq.fin.ue",
        name="ue",
        bucket="fin",
        source_table="ue",
    )
    _set_bq_project(monkeypatch, "test-prj")
    inner_sql_input = "SELECT * FROM ue --$bqq_inner"

    rewritten, did_rewrite, _, inner_sql = _bq_remote_execution_plan(
        inner_sql_input,
        seeded_registry,
    )

    assert did_rewrite is True
    assert "$bqq_inner_1$" in rewritten
    assert inner_sql == "SELECT * FROM `test-prj.fin.ue` --$bqq_inner"


def test_bq_remote_plan_escapes_billing_project_literal(
    seeded_registry,
    monkeypatch,
):
    from app.api.query import _bq_remote_execution_plan

    _register_bq_remote(
        seeded_registry,
        table_id="bq.fin.ue",
        name="ue",
        bucket="fin",
        source_table="ue",
    )
    _set_bq_project(monkeypatch, project="data-prj", billing="billing'prj")

    rewritten, did_rewrite, billing_project, _ = _bq_remote_execution_plan(
        "SELECT count(*) FROM ue",
        seeded_registry,
    )

    assert did_rewrite is True
    assert billing_project == "billing'prj"
    assert "bigquery_query('billing''prj'" in rewritten
    assert "bigquery_query('billing'prj'" not in rewritten


def test_rewriter_skips_when_bq_row_bucket_contains_dot(
    seeded_registry,
    monkeypatch,
):
    """Devil's-advocate R1 finding #5: a BQ row whose `bucket` contains
    `.` suggests the operator encoded a project prefix in the bucket
    name. Wrapping under our single-project assumption could silently
    target the wrong project. Rewriter must skip in that case (fall
    through to ATTACH-catalog path which respects the operator's
    `_remote_attach` configuration).
    """
    from app.api.query import _rewrite_user_sql_for_bigquery_query

    _register_bq_remote(
        seeded_registry,
        table_id="bq.other-prj.dataset.ue",
        name="ue",
        # Project-qualified bucket — the multi-project red flag.
        bucket="other-prj.dataset",
        source_table="ue",
    )
    _set_bq_project(monkeypatch, "test-prj")

    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(
        "SELECT count(*) FROM ue",
        seeded_registry,
    )
    # Skip — original SQL returned, no rewrite.
    assert did_rewrite is False
    assert rewritten == "SELECT count(*) FROM ue"


def test_fallback_does_not_trigger_on_user_column_typo(
    seeded_app,
    stub_bq_for_endpoint,
    monkeypatch,
):
    """Devil's-advocate R1 finding #2: previously the fallback
    heuristic matched `Unrecognized name`, which BQ surfaces for both
    DuckDB-only-name AND user-column-typo cases. The user-typo case
    triggered re-running the original SQL through the slow ATTACH-
    catalog path (90+ s) → 2× latency tax on every typo.

    Post-fix: heuristic only matches `Syntax error`. A BQ-side
    `Unrecognized name: bad_col` should propagate as-is, NOT trigger
    a fallback retry.
    """
    _register_bq_remote_row("ue", "fin", "ue")

    calls = {"sqls": []}

    class _StubAnalytics:
        description = [("c0",)]

        def execute(self, sql, *args, **kwargs):
            calls["sqls"].append(sql)
            raise RuntimeError("BinderException: Query execution failed: Unrecognized name: bad_col at [1:8]")

        def close(self):
            pass

    monkeypatch.setattr(
        "app.api.query.get_analytics_db_readonly",
        lambda: GateCatalog(_StubAnalytics()),
        raising=False,
    )

    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post(
        "/api/query",
        json={"sql": "SELECT bad_col FROM ue"},
        headers=_auth(token),
    )
    # Error propagates; fallback NOT triggered (only one execute call).
    assert r.status_code in (400, 500, 502)
    assert len(calls["sqls"]) == 1, "user column typo must NOT trigger fallback retry"
    assert "bigquery_query(" in calls["sqls"][0]


def test_endpoint_does_not_fall_back_on_non_parse_errors(
    seeded_app,
    stub_bq_for_endpoint,
    monkeypatch,
):
    """Non-parse-error exceptions from the rewritten path (network,
    quota, forbidden, generic runtime) must propagate, NOT silently
    retry against the legacy path. Otherwise the legacy path would
    just fail again and the user sees a slow + double-failure.
    """
    _register_bq_remote_row("ue", "fin", "ue")

    calls = {"sqls": []}

    class _StubAnalytics:
        description = [("c0",)]

        def execute(self, sql, *args, **kwargs):
            calls["sqls"].append(sql)
            raise RuntimeError("Network unreachable: BQ endpoint timed out")

        def close(self):
            pass

    monkeypatch.setattr(
        "app.api.query.get_analytics_db_readonly",
        lambda: GateCatalog(_StubAnalytics()),
        raising=False,
    )

    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post(
        "/api/query",
        json={"sql": "SELECT count(*) FROM ue"},
        headers=_auth(token),
    )
    # Generic 400 from the handler's outer except — body will surface
    # the runtime error message; we just need to confirm no fallback.
    assert r.status_code in (400, 500, 502)
    assert len(calls["sqls"]) == 1, "must not retry on non-parse error"


def test_endpoint_backtick_only_path_wraps_not_local_parse(
    seeded_app,
    stub_bq_for_endpoint,
    monkeypatch,
):
    """Issue #363 regression: SQL using only a full backtick BQ path must
    be wrapped in bigquery_query() before reaching analytics.execute() —
    NOT passed raw to the local DuckDB instance that would reject the
    backtick syntax with "syntax error at or near `"".
    """
    _register_bq_remote_row("ue", "fin", "ue")

    captured = {"sql": None}

    class _StubAnalytics:
        description = [("cnt",)]

        def execute(self, sql, *args, **kwargs):
            captured["sql"] = sql

            class _R:
                def fetchmany(self, _n):
                    return [(42,)]

            return _R()

        def close(self):
            pass

    monkeypatch.setattr(
        "app.api.query.get_analytics_db_readonly",
        lambda: GateCatalog(_StubAnalytics()),
        raising=False,
    )

    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post(
        "/api/query",
        json={"sql": "SELECT COUNT(*) FROM `test-data-prj.fin.ue` WHERE x = 1"},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.json()
    sent = captured["sql"]
    assert sent is not None
    assert "bigquery_query(" in sent, f"backtick-path SQL must be wrapped in bigquery_query(); got: {sent!r}"
    # The backtick path survives verbatim inside the wrapper.
    assert "test-data-prj.fin.ue" in sent


# ---------------------------------------------------------------------------
# Leading-comment guard fix: a `-- header` comment before a SELECT over a
# BQ-remote table must pass the SELECT-only guard AND still rewrite to a valid
# bigquery_query() wrap (the comment lands inside the dollar-quoted inner
# literal, so the outer `SELECT * FROM (…) LIMIT N` wrap stays valid). Locks
# the BQ path that was previously verified only by reading the code.
# ---------------------------------------------------------------------------


def test_endpoint_accepts_leading_comment_and_wraps_bq_remote(
    seeded_app,
    stub_bq_for_endpoint,
    monkeypatch,
):
    """`agnes query --remote` posts to /api/query. A stored metric whose SQL
    opens with a `-- header` comment used to 400 (`Query must start with SELECT
    or WITH`). It must now (1) pass the guard and (2) rewrite to a single
    bigquery_query() call whose outer LIMIT wrap is valid — the comment sits
    INSIDE the dollar-quoted inner literal, never at the front where it would
    comment out the wrap's closing paren."""
    _register_bq_remote_row("ue", "fin", "ue")

    captured = {"sql": None}

    class _StubAnalytics:
        description = [("c0",)]

        def execute(self, sql, *args, **kwargs):
            captured["sql"] = sql

            class _R:
                def fetchmany(self, _n):
                    return []

            return _R()

        def close(self):
            pass

    monkeypatch.setattr(
        "app.api.query.get_analytics_db_readonly",
        lambda: GateCatalog(_StubAnalytics()),
        raising=False,
    )

    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post(
        "/api/query",
        json={"sql": "-- Usage metric header\nSELECT count(*) FROM ue WHERE country = 'CZ'"},
        headers=_auth(token),
    )
    # Guard accepted the leading comment (previously HTTP 400).
    assert r.status_code == 200, r.json()
    sent = captured["sql"]
    assert sent is not None, "analytics.execute was never called"
    # Rewritten to a single bigquery_query() wrap with the BQ-native path...
    assert "bigquery_query(" in sent
    assert "`test-data-prj.fin.ue`" in sent
    # ...and the leading comment sits INSIDE the dollar-quoted inner literal,
    # so the outer wrap the handler applies stays valid: the final SQL starts
    # with SELECT (not the comment), and the comment appears only after the
    # `$bqq_inner$` opener.
    assert sent.lstrip().lower().startswith("select")
    assert "$bqq_inner$" in sent
    assert sent.index("$bqq_inner$") < sent.index("-- Usage metric header")


def test_server_only_materialized_table_is_not_rewritten(seeded_registry, monkeypatch):
    """A server_only table is materialized/local on the server (query_mode !=
    'remote'), so the BQ rewrite must SKIP it — no bigquery_query() full path
    is constructed. `agnes query --remote` still works because /api/query runs
    server-side against the table's local parquet view. Confirms the catalog
    change (which now points server_only tables at --remote) did not alter how
    a server-resident table is actually read; a leading comment passes through
    untouched too."""
    from app.api.query import _rewrite_user_sql_for_bigquery_query
    from src.repositories.table_registry import TableRegistryRepository

    TableRegistryRepository(seeded_registry).register(
        id="server_metric",
        name="server_metric",
        source_type="bigquery",
        bucket="ds",
        source_table="server_metric",
        query_mode="materialized",
        server_only=True,
    )
    _set_bq_project(monkeypatch, "test-prj")

    sql = "-- server-only metric\nSELECT count(*) FROM server_metric"
    rewritten, did_rewrite = _rewrite_user_sql_for_bigquery_query(sql, seeded_registry)

    assert did_rewrite is False
    assert rewritten == sql  # untouched — no BQ full path constructed


def test_dollar_quote_stays_linear_on_many_colliding_tags():
    import time

    from app.api.query import _dollar_quote

    body = "".join(f"$bqq_inner_{index}$" for index in range(1, 200000)) + "$bqq_inner$"
    started = time.perf_counter()
    quoted = _dollar_quote(body)
    elapsed = time.perf_counter() - started
    assert quoted == "$bqq_inner_200000$" + body + "$bqq_inner_200000$"
    assert elapsed < 5.0


def test_dollar_quote_accepts_tag_shaped_literal_with_huge_suffix():
    from app.api.query import _dollar_quote

    body = "SELECT '$bqq_inner_" + "9" * 5000 + "$' AS x"
    assert _dollar_quote(body) == "$bqq_inner$" + body + "$bqq_inner$"


def test_dollar_quote_treats_leading_zero_suffix_as_a_distinct_tag():
    from app.api.query import _dollar_quote

    body = "SELECT '$bqq_inner$ $bqq_inner_01$' AS x"
    assert _dollar_quote(body) == "$bqq_inner_1$" + body + "$bqq_inner_1$"
