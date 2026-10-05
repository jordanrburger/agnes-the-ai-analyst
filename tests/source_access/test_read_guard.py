from __future__ import annotations

import duckdb
import pytest
from src.source_access.read_guard import PassthroughProtection, PassthroughReadGuard, guard_reader

from src.source_access.refusals import SourceAccessRefusal

PT_ROW = {
    "id": "bq.fin.ue",
    "name": "ue",
    "source_type": "bigquery",
    "bucket": "fin",
    "source_table": "ue_src",
    "query_mode": "remote",
}


@pytest.fixture
def protection():
    return PassthroughProtection.for_rows([PT_ROW])


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM ue",
        'SELECT * FROM "UE"',
        "SELECT * FROM lake.main.ue",
        "SELECT * FROM bigquery.ue",
        'SELECT * FROM bq."fin"."ue_src"',
        "SELECT * FROM bq.fin.ue_src WHERE 1 = 1",
        "SELECT * FROM svc JOIN ue ON true",
        "SELECT (SELECT count(*) FROM ue) AS n",
        "SELECT * FROM bigquery_query('p', 'SELECT * FROM `p.fin.ue_src`')",
        "SELECT * FROM bigquery_query('p', $$SELECT * FROM `p`.`fin`.`ue_src`$$)",
        "SELECT * FROM bigquery_query('p', 'SELECT * FROM ' || 'fin.svc')",
        "SELECT * FROM query_table('ue')",
        "DESCRIBE ue",
        "SELECT * FROM `p.fin.ue_src`",
        "PIVOT ue ON x",
        "SELECT 1; SELECT * FROM ue",
    ],
)
def test_statements_touching_a_passthrough_table(protection, sql):
    assert protection.touches(sql), sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM svc",
        "SELECT 41 + 1",
        "SELECT * FROM bq.fin.svc",
        "SELECT * FROM bigquery_query('p', 'SELECT * FROM `p.fin.svc` WHERE ue = 1')",
        "SELECT * FROM bigquery_query('p', $$SELECT ue_src FROM `p.other.svc`$$)",
        "SELECT ue_history FROM svc",
        "SELECT table_name FROM information_schema.tables WHERE table_type='VIEW'",
    ],
)
def test_statements_not_touching_a_passthrough_table(protection, sql):
    assert not protection.touches(sql), sql


def test_bq_fqn_target_is_protected():
    row = {**PT_ROW, "bq_fqn": "other-prj.raw.events"}
    protection = PassthroughProtection.for_rows([row])
    assert protection.touches("SELECT * FROM bigquery_query('p', 'SELECT * FROM `other-prj.raw.events`')")
    assert protection.touches("SELECT * FROM bigquery_query('p', 'SELECT * FROM other-prj.raw.events')")


def test_empty_protection_is_falsy_and_touches_nothing():
    protection = PassthroughProtection()
    assert not protection
    assert not protection.touches("SELECT * FROM ue")


def _conn():
    conn = duckdb.connect()
    conn.execute("CREATE VIEW ue AS SELECT 'service-row' AS secret")
    conn.execute("CREATE VIEW svc AS SELECT 'svc-row' AS v")
    return conn


def test_guard_refuses_before_execution(protection):
    guarded = PassthroughReadGuard(_conn(), protection)
    for call in (
        lambda c: c.execute("SELECT * FROM ue"),
        lambda c: c.sql("SELECT * FROM ue"),
        lambda c: c.query("SELECT * FROM ue"),
        lambda c: c.from_query("SELECT * FROM ue"),
        lambda c: c.table("ue"),
        lambda c: c.view("ue"),
        lambda c: c.cursor().execute("SELECT * FROM ue"),
        lambda c: c.executemany("SELECT * FROM ue WHERE secret = ?", [["x"]]),
    ):
        with pytest.raises(SourceAccessRefusal) as exc:
            call(guarded)
        assert exc.value.reason == "passthrough_path_unsupported"
        assert exc.value.status_code == 403


def test_guard_serves_other_tables(protection):
    guarded = PassthroughReadGuard(_conn(), protection)
    assert guarded.execute("SELECT v FROM svc").fetchall() == [("svc-row",)]
    assert guarded.execute("SELECT v FROM svc").execute("SELECT 1").fetchall() == [(1,)]
    assert guarded.table("svc").fetchall() == [("svc-row",)]
    with guarded.cursor() as cur:
        assert cur.execute("SELECT 2").fetchall() == [(2,)]
    guarded.close()


def test_guard_chains_back_to_itself(protection):
    guarded = PassthroughReadGuard(_conn(), protection)
    chained = guarded.execute("SELECT 1")
    with pytest.raises(SourceAccessRefusal):
        chained.execute("SELECT * FROM ue")


def test_guard_reader_wraps_only_with_protection(protection):
    conn = _conn()
    assert guard_reader(conn, PassthroughProtection()) is conn
    assert isinstance(guard_reader(conn, protection), PassthroughReadGuard)


def test_a_table_named_like_a_passthrough_row_id_is_not_refused():
    protection = PassthroughProtection.for_rows([{**PT_ROW, "id": "orders"}])

    assert not protection.touches("SELECT * FROM orders")
    assert protection.touches("SELECT * FROM ue")


def test_a_relation_cannot_run_a_statement_past_the_guard(protection):
    conn = duckdb.connect(":memory:")
    conn.execute("CREATE TABLE ue AS SELECT 'secret' AS v")
    conn.execute("CREATE TABLE svc AS SELECT 'ok' AS v")
    guard = PassthroughReadGuard(conn, protection)

    rel = guard.sql("SELECT * FROM svc")
    with pytest.raises(SourceAccessRefusal):
        rel.query("x", "SELECT * FROM ue")
    with pytest.raises(SourceAccessRefusal):
        rel.filter("v IN (SELECT v FROM ue)")
    assert rel.filter("v = 'ok'").fetchall() == [("ok",)]
    assert rel.query("x", "SELECT count(*) FROM x").fetchall() == [(1,)]


def test_the_catalog_gate_enumerates_catalogs_through_the_guard(protection, tmp_path):
    from app.api.query import _local_extract_catalogs

    duckdb.connect(str(tmp_path / "src.duckdb")).close()
    conn = _conn()
    conn.execute(f"ATTACH '{tmp_path / 'src.duckdb'}' AS jira (READ_ONLY)")
    guarded = guard_reader(conn, protection)

    assert guarded.execute("SELECT current_database()").fetchone() == ("memory",)
    assert _local_extract_catalogs(guarded) == {"jira"}
    with guarded.cursor() as cur:
        assert _local_extract_catalogs(cur) == {"jira"}


COMMENT_SPLIT_PATHS = [
    "bq.fin/**/.ue_src",
    "bq.fin -- c\n.ue_src",
    '"bq" -- c\n."fin" -- c\n."ue_src"',
    '"bq".fin/**/.ue_src',
    "bq.fin/* /* nested */ */.ue_src",
    "bq/**/.fin -- c\n.ue_src",
]
UNSERIALIZABLE_SHAPES = [
    "WITH p AS (PIVOT {path} ON x USING first(secret)) SELECT * FROM p",
    "SELECT * FROM (PIVOT {path} ON x USING count(*))",
]


@pytest.mark.parametrize("shape", UNSERIALIZABLE_SHAPES)
@pytest.mark.parametrize("path", COMMENT_SPLIT_PATHS)
def test_a_comment_split_path_in_an_unserializable_statement_is_refused(protection, shape, path):
    from src.source_access.read_guard import _serialize

    sql = shape.format(path=path)
    assert _serialize(sql) is None
    assert protection.touches(sql), sql


@pytest.mark.parametrize("shape", UNSERIALIZABLE_SHAPES)
def test_a_comment_split_service_path_in_an_unserializable_statement_is_allowed(protection, shape):
    assert not protection.touches(shape.format(path="bq.ops/**/.svc_src"))


def test_a_comment_split_path_inside_a_bigquery_sql_string_is_refused(protection):
    assert protection.touches("SELECT * FROM bigquery_query('p', 'SELECT * FROM fin/**/.ue_src')")
    assert protection.touches("SELECT * FROM bigquery_query('p', 'SELECT * FROM fin # c\n.ue_src')")
    assert not protection.touches("SELECT * FROM bigquery_query('p', 'SELECT * FROM ops/**/.svc_src')")


def _bigquery_catalog(tmp_path):
    path = tmp_path / "bq.duckdb"
    source = duckdb.connect(str(path))
    try:
        source.execute("CREATE SCHEMA fin")
        source.execute("CREATE SCHEMA ops")
        source.execute("CREATE TABLE fin.ue_src AS SELECT 'SERVICE-SECRET' AS secret, 1 AS x")
        source.execute("CREATE TABLE ops.svc_src AS SELECT 'svc-row' AS secret, 1 AS x")
    finally:
        source.close()
    conn = duckdb.connect(":memory:")
    conn.execute(f"ATTACH '{path}' AS bq (READ_ONLY)")
    return conn


@pytest.mark.parametrize("shape", UNSERIALIZABLE_SHAPES)
@pytest.mark.parametrize("path", COMMENT_SPLIT_PATHS)
def test_the_guard_never_returns_a_passthrough_row_through_a_comment_split_path(protection, tmp_path, shape, path):
    with (
        PassthroughReadGuard(_bigquery_catalog(tmp_path), protection) as guarded,
        pytest.raises(SourceAccessRefusal) as exc,
    ):
        guarded.execute(shape.format(path=path)).fetchall()
    assert exc.value.reason == "passthrough_path_unsupported"


def test_the_guard_serves_a_comment_split_service_path(protection, tmp_path):
    with PassthroughReadGuard(_bigquery_catalog(tmp_path), protection) as guarded:
        rows = guarded.execute("SELECT * FROM (PIVOT bq.ops/**/.svc_src ON x USING first(secret))").fetchall()
    assert rows == [("svc-row",)]
