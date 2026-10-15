from __future__ import annotations

import logging

import duckdb
import pytest
from fastapi import HTTPException

import src.sql_gate.parse as gate_parse
from app.api.query import _bigquery_name_reading, _enforce_non_admin_sql_rbac, _relation_names_test
from src.sql_gate import Refusal, parse_sql, refusal_to_http

INSPECTION_LIMIT_BYTES = 1 << 20


def gate_relation_names(sql: str, *, max_bytes: int = INSPECTION_LIMIT_BYTES) -> set[str] | Refusal:
    parsed = parse_sql(sql, max_bytes=max_bytes)
    if isinstance(parsed, Refusal):
        return parsed
    return {r.name for r in parsed.relations}


def enforce_with_gate_references(analytics, sql: str, allowed) -> None:
    parsed = parse_sql(sql, max_bytes=INSPECTION_LIMIT_BYTES)
    if isinstance(parsed, Refusal):
        raise refusal_to_http(parsed)
    _enforce_non_admin_sql_rbac(analytics, sql, allowed, _relation_names_test(parsed))


@pytest.mark.parametrize(
    "sql, expected",
    [
        ("select a from agnes_audit order by ts desc limit 2", {"agnes_audit"}),
        ("select a from t group by a limit 3", {"t"}),
        ("select count(*) filter (where a > 1) from issues", {"issues"}),
        ("select year(ts) from issues", {"issues"}),
        ("select cast(ts as date) from issues", {"issues"}),
        ("select list(x) from issues", {"issues"}),
        ("select 'issues' as x from t -- issues\n/* issues */", {"t"}),
        ('select * from "order"', {"order"}),
        ("select * from issues i join other o on 1=1", {"issues", "other"}),
        ("select * from a, b", {"a", "b"}),
    ],
)
def test_gate_reports_exactly_the_referenced_tables(sql, expected):
    assert gate_relation_names(sql) == expected


@pytest.mark.parametrize(
    "sql, expected",
    [
        ("select * from main.orders", "orders"),
        ("select * from memory.main.orders", "orders"),
        ('select * from "a.b"', "a.b"),
    ],
)
def test_gate_reduces_a_qualified_reference_to_its_bare_name(sql, expected):
    assert gate_relation_names(sql) == {expected}


def test_a_multi_statement_string_is_refused_so_a_trailing_reference_cannot_hide():
    refusal = gate_relation_names("select 1 from a; select 2 from secret_view")
    assert isinstance(refusal, Refusal)
    assert refusal.code == "sql_multi_statement"


@pytest.mark.parametrize(
    "sql",
    [
        "select * from (table secret_view) t",
        'select * from (table "secret_view") t',
        "with x as (table secret_view) select * from x",
        "select * from (select * from (table secret_view) a) b",
        "select * from (from secret_view) t",
        "select (select sentinel from secret_view) as v",
        "select * from other, lateral (select sentinel from secret_view) l",
    ],
)
def test_gate_sees_the_constructs_a_third_party_parser_misreads(sql):
    assert "secret_view" in gate_relation_names(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "select * from (",
        "select * from t where a = 'unclosed",
        "select * from (pivot orders on x using sum(y))",
        "select * from `proj.ds.tbl`",
        "select 1; insert into sentinel values (1)",
    ],
)
def test_gate_refuses_what_duckdb_will_not_serialize(sql):
    assert isinstance(gate_relation_names(sql), Refusal)


def test_duckdb_still_reports_parse_failure_the_way_we_detect_it():
    import json as _json

    import duckdb as _duckdb

    conn = _duckdb.connect()
    for sql in ("select * from (", "select 1; insert into t values (1)"):
        document = _json.loads(conn.execute("select json_serialize_sql(?)", [sql]).fetchone()[0])
        assert document.get("error") is True, f"parse-failure shape changed for {sql!r}: {document}"
    ok = _json.loads(conn.execute("select json_serialize_sql(?)", ["select * from t"]).fetchone()[0])
    assert ok.get("error") is False and "statements" in ok, f"success shape changed: {ok}"


def test_a_wrong_shaped_parse_answer_is_refused_not_read_as_no_references(monkeypatch):
    monkeypatch.setattr(gate_parse, "_serialize", lambda sql: {"error": False, "statements": "renamed"})
    assert isinstance(parse_sql("select * from t", max_bytes=INSPECTION_LIMIT_BYTES), Refusal)
    monkeypatch.undo()
    assert gate_relation_names("select * from t") == {"t"}


def test_a_transient_parse_failure_refuses_and_recovers(monkeypatch):
    def broken_connection():
        raise RuntimeError("transient: parse connection unavailable")

    monkeypatch.setattr(gate_parse, "_connection", broken_connection)
    refusal = parse_sql("select * from t", max_bytes=INSPECTION_LIMIT_BYTES)
    assert isinstance(refusal, Refusal) and refusal.code == "sql_not_inspectable"

    monkeypatch.undo()
    assert gate_relation_names("select * from t") == {"t"}, "must recover once the engine does"


def test_a_permanent_parse_failure_refuses_every_request_without_flooding_the_log(monkeypatch, caplog):
    def broken_connection():
        raise RuntimeError("permanent: parse connection unavailable")

    monkeypatch.setattr(gate_parse, "_connection", broken_connection)
    monkeypatch.setattr(gate_parse, "_last_serialize_warning", None)
    with caplog.at_level(logging.WARNING, logger=gate_parse.__name__):
        for _ in range(25):
            assert isinstance(parse_sql("select * from t", max_bytes=INSPECTION_LIMIT_BYTES), Refusal)
    records = [r for r in caplog.records if r.name == gate_parse.__name__]
    assert len(records) == 1, caplog.text
    assert records[0].levelno == logging.WARNING


def test_a_raised_serialization_refuses_and_does_not_latch(monkeypatch):
    def boom(sql):
        raise RuntimeError("transient")

    monkeypatch.setattr(gate_parse, "_serialize", boom)
    assert isinstance(parse_sql("select * from t", max_bytes=INSPECTION_LIMIT_BYTES), Refusal)
    monkeypatch.undo()
    assert gate_relation_names("select * from t") == {"t"}


def test_a_walk_exception_on_a_real_query_refuses_rather_than_erroring(monkeypatch):
    def boom(document):
        raise RuntimeError("unexpected serialized shape")

    monkeypatch.setattr(gate_parse, "_walk", boom)
    refusal = parse_sql("select * from t", max_bytes=INSPECTION_LIMIT_BYTES)
    assert isinstance(refusal, Refusal) and refusal.code == "sql_not_inspectable"


def test_gate_declines_oversized_sql():
    assert gate_relation_names("select * from t", max_bytes=100) == {"t"}
    refusal = gate_relation_names("select * from t where x in (" + "1," * 100 + "1)", max_bytes=100)
    assert isinstance(refusal, Refusal) and refusal.code == "sql_too_long_to_inspect"


def test_gate_parses_under_a_cold_start_burst(monkeypatch):
    import threading

    monkeypatch.setattr(gate_parse, "_CONN", None)
    results: list = []
    threads = [
        threading.Thread(target=lambda i=i: results.append((i, gate_relation_names(f"select * from t{i}"))))
        for i in range(16)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "deadlock: concurrent parses share a lock"
    assert sorted(results) == [(i, {f"t{i}"}) for i in range(16)]


def test_gate_parses_without_executing():
    conn = gate_parse._connection()
    conn.execute("CREATE TABLE IF NOT EXISTS parse_canary (x INTEGER)")
    try:
        for hostile in (
            "insert into parse_canary values (1)",
            "select 1; insert into parse_canary values (2)",
            "drop table parse_canary",
            "update parse_canary set x = 9",
        ):
            assert isinstance(parse_sql(hostile, max_bytes=INSPECTION_LIMIT_BYTES), Refusal), hostile
        assert conn.execute("select count(*) from parse_canary").fetchone()[0] == 0, "a parsed statement wrote rows"
        still_there = conn.execute("select count(*) from duckdb_tables() where table_name = 'parse_canary'").fetchone()[
            0
        ]
        assert still_there == 1, "a parsed statement dropped the table"
    finally:
        conn.execute("DROP TABLE IF EXISTS parse_canary")


def test_gate_survives_deeply_nested_sql():
    sql = "select * from t" + " union all select * from t" * 400
    assert gate_relation_names(sql) == {"t"}


def test_the_clause_keyword_position_is_not_a_reference():
    assert "order" not in gate_relation_names("select a from t order by ts desc")
    assert "group" not in gate_relation_names("select a from t group by a")
    assert not _bigquery_name_reading("select a from t order by ts desc")("order")
    assert not _bigquery_name_reading("select a from t group by a")("group")


def test_real_references_spelled_like_keywords_still_match():
    assert "order" in gate_relation_names('select * from "order" order by c')
    assert "values" in gate_relation_names("select * from (table values) t")
    assert _bigquery_name_reading('select * from "order" order by c')("order")
    assert _bigquery_name_reading("select * from (table values) t")("values")


@pytest.mark.parametrize(
    "sql",
    [
        "select country_code, sum(orders) as total from juno group by 1",
        "select country_code, count(*) as orders from juno group by 1",
        "select t.orders from juno as t",
        "select sum(orders) from juno where x in unnest(@arr)",
        "with orders as (select 1 as n) select n from orders",
        "with orders as (select n from juno where x in unnest(@arr)) select n from orders",
        "with a as (select orders from juno where x in unnest(@arr)), orders as (select 1 as n) select n from orders",
        "with recursive orders as (select 1 as n union all select n + 1 from orders where n < 3 and x in unnest(@arr)) select n from orders",
        "select * from (with orders as (select 1 as n) select n from orders) c where x in unnest(@arr)",
        "with orders as (select `x(y` from juno where x in unnest(@arr)) select * from orders",
        "select * from `my-prj.sales.orders` where x in unnest(@arr)",
        "select orders from `my-prj.sales.orders` where x in unnest(@arr)",
    ],
)
def test_a_column_alias_or_cte_named_like_a_table_is_not_a_reference(sql):
    assert not _bigquery_name_reading(sql)("orders")
    assert _bigquery_name_reading(sql)("juno") == ("from juno" in sql)


@pytest.mark.parametrize(
    "sql",
    [
        "select 1 from orders",
        "select * from juno j join orders o on j.id = o.id",
        "select * from juno where id in (select id from orders)",
        "select * from orders where x in unnest(@arr)",
        "with a as (select * from orders where x in unnest(@arr)), orders as (select 1 as n) select n from orders join a on 1 = 1",
        "with orders as (select * from orders where x in unnest(@arr)) select * from orders",
        "select * from (with orders as (select 1 as n) select n from orders) c join orders o on true where x in unnest(@arr)",
        "select * from sales.orders",
        "select * from `my-prj`.sales.orders where x in unnest(@arr)",
        "select * from `orders`.sales.orders where x in unnest(@arr)",
        'select * from bq."sales"."orders"',
    ],
)
def test_a_real_table_reference_still_matches(sql):
    assert _bigquery_name_reading(sql)("orders")


def test_a_statement_neither_parser_reads_falls_back_to_the_text_reading():
    assert _bigquery_name_reading("select sum(orders from juno")("orders")


def test_thousands_of_googlesql_ctes_are_scoped_in_one_pass():
    ctes = ", ".join(f"c{i} as (select {i} as n from juno where x in unnest(@arr))" for i in range(4000))
    sql = f"with {ctes}, orders as (select 1 as n) select n from orders join c0 on true"
    reading = _bigquery_name_reading(sql)
    assert reading("juno") and not reading("orders") and not reading("c0")


@pytest.fixture
def registry_env(tmp_path, monkeypatch):
    """Fresh system.duckdb so ``table_registry_repo()`` resolves per-test."""
    data_dir = tmp_path / "agnes_data"
    (data_dir / "state").mkdir(parents=True)
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.delenv("STATE_DIR", raising=False)

    from src.db import _ensure_schema, close_system_db, get_system_db

    close_system_db()
    conn = get_system_db()
    _ensure_schema(conn)
    yield conn
    close_system_db()


@pytest.fixture
def analytics_with_denied_views(registry_env):
    """Caller is granted `issues` only; `order` and `values` exist as views
    but are not in their stack."""
    from src.repositories import table_registry_repo

    for name in ("order", "values", "issues"):
        table_registry_repo().register(id=name, name=name, source_type="keboola", query_mode="local")
    analytics = duckdb.connect()
    analytics.execute('CREATE VIEW "order" AS SELECT 1 AS id')
    analytics.execute('CREATE VIEW "values" AS SELECT 1 AS id')
    analytics.execute("CREATE VIEW issues AS SELECT 1 AS issue_key")
    yield analytics
    analytics.close()


@pytest.mark.parametrize(
    "sql",
    [
        "select issue_key from issues order by issue_key desc limit 1",
        "select issue_key from issues limit 5",
        "select count(*) filter (where issue_key > 1) from issues",
        "select cast(issue_key as date) from issues",
    ],
)
def test_ordinary_syntax_is_not_a_reference_to_a_keyword_named_view(analytics_with_denied_views, sql):
    enforce_with_gate_references(analytics_with_denied_views, sql, ["issues"])

    with pytest.raises(HTTPException) as exc:
        enforce_with_gate_references(analytics_with_denied_views, sql, [])
    assert exc.value.status_code == 403
    detail = str(exc.value.detail)
    assert "'issues'" in detail
    assert "'order'" not in detail
    assert "'values'" not in detail


def test_referencing_a_denied_keyword_named_view_still_403(analytics_with_denied_views):
    with pytest.raises(HTTPException) as exc:
        enforce_with_gate_references(analytics_with_denied_views, 'select * from "order"', ["issues"])
    assert exc.value.status_code == 403
    assert "order" in str(exc.value.detail)


@pytest.mark.parametrize(
    "sql, status",
    [
        ("select * from (table values) t", 403),
        ('select * from (table "values") t', 403),
        ("with x as (table values) select * from x", 403),
        ("select * from (from values) t", 403),
        ("select * from values", 403),
        ("select issue_key from issues; select * from (table values) t", 400),
    ],
)
def test_shorthand_constructs_cannot_bypass_the_denylist(analytics_with_denied_views, sql, status):
    with pytest.raises(HTTPException) as exc:
        enforce_with_gate_references(analytics_with_denied_views, sql, ["issues"])
    assert exc.value.status_code == status


def test_unparseable_sql_is_refused_before_the_denylist(analytics_with_denied_views):
    with pytest.raises(HTTPException) as exc:
        enforce_with_gate_references(analytics_with_denied_views, "select * from ( values", ["issues"])
    assert exc.value.status_code == 400


def test_admin_bypasses_the_denylist_entirely(analytics_with_denied_views):
    enforce_with_gate_references(analytics_with_denied_views, 'select * from "order"', None)

    with pytest.raises(HTTPException) as exc:
        enforce_with_gate_references(analytics_with_denied_views, 'select * from "order"', ["issues"])
    assert exc.value.status_code == 403
