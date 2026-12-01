import pytest

from src.sql_gate.parse import ParsedSql, Refusal, all_base_table_names, parse_sql

BIG = 256 * 1024


def _rel(parsed):
    assert isinstance(parsed, ParsedSql), parsed
    return {(r.catalog, r.schema, r.name) for r in parsed.relations}


def _fn(parsed):
    assert isinstance(parsed, ParsedSql), parsed
    return {(f.name, f.kind) for f in parsed.functions}


def test_relations_in_every_part():
    parsed = parse_sql("SELECT * FROM a, main.b, c.s.d WHERE x IN (SELECT y FROM e)", max_bytes=BIG)
    assert _rel(parsed) == {("", "", "a"), ("", "main", "b"), ("c", "s", "d"), ("", "", "e")}


def test_identifiers_are_lower_cased():
    parsed = parse_sql('SELECT * FROM "Orders" JOIN MAIN.Items USING (id)', max_bytes=BIG)
    assert _rel(parsed) == {("", "", "orders"), ("", "main", "items")}


def test_cte_hides_only_where_visible():
    parsed = parse_sql("WITH a AS (SELECT * FROM b), b AS (SELECT 1) SELECT * FROM a, b", max_bytes=BIG)
    assert _rel(parsed) == {("", "", "b")}


def test_cte_name_used_before_definition_is_the_real_table():
    parsed = parse_sql("WITH x AS (SELECT * FROM secret), secret AS (SELECT 1) SELECT * FROM x", max_bytes=BIG)
    assert ("", "", "secret") in _rel(parsed)


def test_non_recursive_self_reference_is_the_real_table():
    parsed = parse_sql("WITH t AS (SELECT * FROM t) SELECT * FROM t", max_bytes=BIG)
    assert _rel(parsed) == {("", "", "t")}


def test_recursive_cte_sees_itself():
    sql = "WITH RECURSIVE r AS (SELECT 1 AS n UNION ALL SELECT n + 1 FROM r WHERE n < 3) SELECT * FROM r"
    assert _rel(parse_sql(sql, max_bytes=BIG)) == set()


def test_recursive_anchor_self_reference_is_the_real_table():
    sql = (
        "WITH RECURSIVE secret_view AS (SELECT * FROM secret_view UNION ALL "
        "SELECT * FROM secret_view WHERE false) SELECT * FROM secret_view"
    )
    assert _rel(parse_sql(sql, max_bytes=BIG)) == {("", "", "secret_view")}


def test_recursive_branch_self_reference_is_the_cte():
    sql = "WITH RECURSIVE r AS (SELECT * FROM t UNION ALL SELECT * FROM r JOIN (SELECT * FROM r) USING (n)) SELECT 1"
    assert _rel(parse_sql(sql, max_bytes=BIG)) == {("", "", "t")}


def test_recursive_left_set_operation_is_all_anchor():
    sql = "WITH RECURSIVE r AS (SELECT * FROM r UNION ALL SELECT * FROM r UNION ALL SELECT * FROM r) SELECT * FROM r"
    assert [rel.name for rel in parse_sql(sql, max_bytes=BIG).relations] == ["r", "r"]


def test_with_recursive_without_union_is_the_real_table():
    sql = "WITH RECURSIVE r AS (SELECT * FROM r) SELECT * FROM r"
    assert _rel(parse_sql(sql, max_bytes=BIG)) == {("", "", "r")}


def test_cte_on_a_set_operation_covers_both_branches():
    sql = "WITH t AS (SELECT 1 AS a) SELECT * FROM t UNION ALL SELECT * FROM t"
    assert _rel(parse_sql(sql, max_bytes=BIG)) == set()


def test_cte_inside_a_set_operation_branch_stays_there():
    sql = "SELECT * FROM t UNION ALL (WITH t AS (SELECT 1 AS a) SELECT * FROM t)"
    assert [rel.name for rel in parse_sql(sql, max_bytes=BIG).relations] == ["t"]


def test_cte_in_an_expression_subquery_stays_there():
    sql = "SELECT (WITH t AS (SELECT 1 AS a) SELECT a FROM t), (SELECT a FROM t)"
    assert [rel.name for rel in parse_sql(sql, max_bytes=BIG).relations] == ["t"]


def test_materialized_cte_body_is_checked():
    sql = "WITH t AS MATERIALIZED (SELECT * FROM t) SELECT * FROM t"
    assert _rel(parse_sql(sql, max_bytes=BIG)) == {("", "", "t")}


def test_qualified_name_is_never_a_cte():
    parsed = parse_sql("WITH t AS (SELECT 1) SELECT * FROM main.t", max_bytes=BIG)
    assert _rel(parsed) == {("", "main", "t")}


def test_nested_cte_scope_does_not_leak_out():
    sql = "SELECT * FROM (WITH t AS (SELECT 1) SELECT * FROM t) q, t"
    assert _rel(parse_sql(sql, max_bytes=BIG)) == {("", "", "t")}


def test_functions_with_kind():
    parsed = parse_sql(
        "SELECT upper(a), count(*), row_number() OVER () FROM range(3) r, t WHERE a LIKE 'x%'",
        max_bytes=BIG,
    )
    assert {
        ("upper", "scalar"),
        ("count_star", "scalar"),
        ("row_number", "scalar"),
        ("range", "table"),
        ("~~", "scalar"),
    } <= _fn(parsed)


def test_function_qualifier_is_dropped():
    assert ("upper", "scalar") in _fn(parse_sql("SELECT system.main.upper('a')", max_bytes=BIG))


def test_file_string_is_a_relation():
    assert _rel(parse_sql("SELECT * FROM 'data/x.parquet'", max_bytes=BIG)) == {("", "", "data/x.parquet")}


def test_describe_and_summarize_report_their_table():
    assert _rel(parse_sql("DESCRIBE t", max_bytes=BIG)) == {("", "", "t")}
    assert _rel(parse_sql("SUMMARIZE SELECT * FROM u", max_bytes=BIG)) == {("", "", "u")}


@pytest.mark.parametrize(
    "sql",
    [
        "SHOW TABLES",
        "SHOW TABLES FROM jira",
        "SHOW TABLES FROM server.main",
        "SHOW ALL TABLES",
        "SHOW SCHEMAS",
        "SHOW DATABASES",
        "DESCRIBE TABLES",
        "SELECT * FROM (SHOW TABLES FROM jira)",
        "SELECT * FROM t WHERE a IN (SELECT name FROM (SHOW TABLES FROM server))",
    ],
)
def test_show_listings_are_flagged(sql):
    parsed = parse_sql(sql, max_bytes=BIG)
    assert isinstance(parsed, ParsedSql) and parsed.catalog_listing


@pytest.mark.parametrize(
    "sql",
    ["SELECT * FROM (DESCRIBE t)", "SELECT * FROM (SUMMARIZE t)", "SELECT * FROM (DESCRIBE SELECT * FROM t)", "SHOW t"],
)
def test_describe_and_summarize_of_a_relation_are_not_listings(sql):
    parsed = parse_sql(sql, max_bytes=BIG)
    assert isinstance(parsed, ParsedSql) and not parsed.catalog_listing
    assert _rel(parsed) == {("", "", "t")}


@pytest.mark.parametrize(
    ("sql", "code", "status"),
    [
        ("SELEC 1", "sql_not_parseable", 400),
        ("PIVOT t ON b USING sum(a)", "sql_not_inspectable", 400),
        ("  -- note\n pivot t on b using sum(a)", "sql_not_inspectable", 400),
        ("INSERT INTO t VALUES (1)", "sql_not_select", 400),
        ("SELECT 1; SELECT 2", "sql_multi_statement", 400),
    ],
)
def test_refusals(sql, code, status):
    refusal = parse_sql(sql, max_bytes=BIG)
    assert isinstance(refusal, Refusal)
    assert (refusal.code, refusal.status) == (code, status)


def test_length_limit_is_bytes_and_exact():
    head = "SELECT '"
    tail = "'"
    at_limit = head + "x" * (BIG - len(head) - len(tail)) + tail
    assert isinstance(parse_sql(at_limit, max_bytes=BIG), ParsedSql)
    over = head + "x" * (BIG - len(head) - len(tail) + 1) + tail
    refusal = parse_sql(over, max_bytes=BIG)
    assert isinstance(refusal, Refusal) and (refusal.code, refusal.status) == ("sql_too_long_to_inspect", 413)


def test_trailing_semicolon_is_one_statement():
    assert isinstance(parse_sql("SELECT 1;", max_bytes=BIG), ParsedSql)


def test_deep_nesting_does_not_recurse():
    sql = "SELECT " + "(" * 900 + "1" + ")" * 900
    assert isinstance(parse_sql(sql, max_bytes=BIG), ParsedSql)


def test_walk_failure_is_a_refusal(monkeypatch):
    import src.sql_gate.parse as parse_module

    monkeypatch.setattr(parse_module, "_walk", lambda document: (_ for _ in ()).throw(RuntimeError("boom")))
    refusal = parse_sql("SELECT 1", max_bytes=BIG)
    assert isinstance(refusal, Refusal) and refusal.code == "sql_not_inspectable"


def test_all_base_table_names_ignores_cte_scoping():
    sql = "WITH secret AS (SELECT * FROM a) SELECT * FROM secret JOIN main.b USING (id), (SELECT 1) WHERE x IN (TABLE c)"
    assert all_base_table_names(sql, max_bytes=BIG) == {"secret", "a", "b", "c"}
    assert _rel(parse_sql(sql, max_bytes=BIG)) == {("", "", "a"), ("", "main", "b"), ("", "", "c")}


@pytest.mark.parametrize("sql", ["SELEC 1", "PIVOT t ON b USING sum(a)", "INSERT INTO t VALUES (1)"])
def test_all_base_table_names_is_none_when_the_statement_does_not_serialize(sql):
    assert all_base_table_names(sql, max_bytes=BIG) is None


def test_all_base_table_names_is_none_over_the_limit():
    assert all_base_table_names("SELECT * FROM t", max_bytes=8) is None


def test_an_invalidated_parse_connection_is_replaced(monkeypatch, caplog):
    import logging

    import duckdb

    import src.sql_gate.parse as parse_module

    class _Invalidated:
        closed = False

        def cursor(self):
            raise duckdb.FatalException("database has been invalidated because of a previous fatal error")

        def close(self):
            self.closed = True

    broken = _Invalidated()
    monkeypatch.setattr(parse_module, "_CONN", broken)
    monkeypatch.setattr(parse_module, "_last_serialize_warning", None)
    with caplog.at_level(logging.WARNING, logger="src.sql_gate.parse"):
        parsed = parse_sql("SELECT * FROM t", max_bytes=BIG)
    assert _rel(parsed) == {("", "", "t")}
    assert broken.closed and parse_module._CONN is not broken
    assert any("sql gate" in r.getMessage() for r in caplog.records)
    assert _rel(parse_sql("SELECT * FROM u", max_bytes=BIG)) == {("", "", "u")}


def test_a_connection_that_stays_broken_is_refused_not_raised(monkeypatch):
    import duckdb

    import src.sql_gate.parse as parse_module

    class _Invalidated:
        def cursor(self):
            raise duckdb.FatalException("invalidated")

        def close(self):
            pass

    monkeypatch.setattr(parse_module, "_CONN", _Invalidated())
    monkeypatch.setattr(parse_module, "_open_duckdb", lambda path: _Invalidated())
    refusal = parse_sql("SELECT 1", max_bytes=BIG)
    assert isinstance(refusal, Refusal) and refusal.code == "sql_not_inspectable"
    assert all_base_table_names("SELECT 1", max_bytes=BIG) is None


@pytest.mark.parametrize("sql", ["", "   ", ";;;", "-- only a comment", "/* x */ ; ;"])
def test_empty_statement_is_refused_as_empty(sql):
    refusal = parse_sql(sql, max_bytes=BIG)
    assert isinstance(refusal, Refusal) and (refusal.code, refusal.status) == ("sql_empty", 400)


def test_a_repeated_statement_is_parsed_once_and_refusals_are_parsed_again(monkeypatch):
    from src.sql_gate import parse as gate_parse

    seen: list[str] = []
    real = gate_parse._serialize
    monkeypatch.setattr(gate_parse, "_serialize", lambda sql: seen.append(sql) or real(sql))

    first = parse_sql("SELECT a FROM cached_t", max_bytes=BIG)
    again = parse_sql("SELECT a FROM cached_t", max_bytes=BIG)
    assert isinstance(first, ParsedSql) and again == first
    assert all_base_table_names("SELECT a FROM cached_t", max_bytes=BIG) == {"cached_t"}
    assert seen.count("SELECT a FROM cached_t") == 1
    too_long = parse_sql("SELECT a FROM cached_t", max_bytes=8)
    assert isinstance(too_long, Refusal) and too_long.code == "sql_too_long_to_inspect"

    assert isinstance(parse_sql("SELECT * FROM (", max_bytes=BIG), Refusal)
    once = seen.count("SELECT * FROM (")
    assert isinstance(parse_sql("SELECT * FROM (", max_bytes=BIG), Refusal)
    assert seen.count("SELECT * FROM (") == 2 * once
