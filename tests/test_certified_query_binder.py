from __future__ import annotations

import duckdb
import pytest
import sqlglot

import src.semantic.certified_query as certified_query
from src.semantic.certified_query import (
    CertifiedQueryError,
    bind,
    check_declarations,
    dependency_sql,
    empty_list_reads_all,
    normalize_parameters,
    parse_template,
)
from src.semantic.metric_compiler import INT64_MAX, INT64_MIN
from src.semantic.certified_result import (
    Tabular,
    Tolerance,
    compare,
    normalize_expected,
    parse_tolerance,
    require_order_for_tolerance,
)

STRING_PARAM = [{"name": "c", "type": "string"}]
INT_PARAM = [{"name": "n", "type": "int"}]


def test_a_huge_integer_for_a_float_parameter_is_refused_not_a_crash():
    specs = normalize_parameters([{"name": "x", "type": "float"}])
    assert _code(lambda: bind("SELECT 1 WHERE 1 < $x", specs, {"x": 10**400})) == "invalid_parameter_value"


def _code(call) -> str:
    with pytest.raises(CertifiedQueryError) as info:
        call()
    return info.value.code


@pytest.mark.parametrize(
    ("sql", "code"),
    [
        ("SELECT a FROM $c", "placeholder_position"),
        ("SELECT $c AS x FROM s", "placeholder_position"),
        ("SELECT a FROM s ORDER BY $c", "placeholder_position"),
        ("SELECT a FROM s GROUP BY $c", "placeholder_position"),
        ("SELECT a FROM s LIMIT $c", "placeholder_position"),
        ("SELECT a FROM s WHERE x = $c + 1", "placeholder_position"),
        ("SELECT a FROM s WHERE $c IN (1, 2)", "placeholder_position"),
        ("SELECT a FROM read_csv($c)", "placeholder_position"),
        ("SELECT a FROM s WHERE x = CAST(1 AS $c)", "placeholder_position"),
        ("SELECT a FROM s WHERE x = $c -- tail", "comments_not_allowed"),
        ("SELECT a FROM s /* c */ WHERE x = $c", "comments_not_allowed"),
        ("SELECT a FROM s WHERE x = ?", "invalid_placeholder"),
        ("SELECT a FROM s WHERE x = $1", "invalid_placeholder"),
        ("SELECT a FROM s WHERE x = $$ OR 1=1 $$", "invalid_placeholder"),
        ("SELECT a FROM s WHERE x = $tag$ y $tag$", "invalid_placeholder"),
        ("SELECT a FROM s WHERE x = $Upper", "invalid_placeholder"),
        ("SELECT a FROM s WHERE x = E'\\' OR 1=1 --'", "escape_string_not_allowed"),
        ("SELECT a FROM s WHERE x = $c; DELETE FROM s", "invalid_sql"),
        ("DELETE FROM s WHERE x = $c", "invalid_sql"),
        ("SELECT a FROM s WHERE x = '__cqp_c__'", "invalid_sql"),
    ],
)
def test_template_refusals(sql, code):
    assert _code(lambda: parse_template(sql)) == code


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT a FROM s WHERE x = $c",
        "SELECT a FROM s WHERE x IN ($c, $c)",
        "SELECT a FROM s WHERE lower(x) = lower($c)",
        "SELECT a FROM s WHERE x BETWEEN $c AND $c",
        "SELECT a FROM s WHERE x = '$c' AND y = $c",
    ],
)
def test_value_positions_are_accepted(sql):
    assert parse_template(sql).names == ("c",)


def test_declarations_must_match_use_exactly():
    parsed = parse_template("SELECT a FROM s WHERE x = $c")
    assert _code(lambda: check_declarations(parsed, [])) == "undeclared_parameter"
    both = normalize_parameters([*STRING_PARAM, {"name": "extra", "type": "int"}])
    assert _code(lambda: check_declarations(parsed, both)) == "unused_parameter"


def test_injection_text_stays_a_single_literal():
    specs = normalize_parameters(STRING_PARAM)
    payload = "x' OR '1'='1' --"
    bound = bind("SELECT a FROM s WHERE x = $c", specs, {"c": payload})
    assert bound.sql == "SELECT a FROM s WHERE x = 'x'' OR ''1''=''1'' --'"
    dollar = bind("SELECT a FROM s WHERE x = $c", specs, {"c": "$$ x $$ $c"})
    assert dollar.sql.endswith("'$$ x $$ $c'")


def test_negative_number_next_to_a_minus_cannot_open_a_comment():
    specs = normalize_parameters(INT_PARAM)
    bound = bind("SELECT a FROM s WHERE x >$n", specs, {"n": -1})
    assert bound.sql.endswith(">(-1)")


@pytest.mark.parametrize(
    ("spec", "value"),
    [
        ({"name": "n", "type": "int"}, True),
        ({"name": "n", "type": "int"}, 1.5),
        ({"name": "n", "type": "int"}, "3"),
        ({"name": "n", "type": "bool"}, 1),
        ({"name": "n", "type": "string"}, 3),
        ({"name": "n", "type": "date"}, "20260102"),
        ({"name": "n", "type": "date"}, "2026-13-01"),
        ({"name": "n", "type": "float"}, float("inf")),
        ({"name": "n", "type": "int", "min": 0, "max": 5}, 6),
        ({"name": "n", "type": "string", "allowed": ["a", "b"]}, "c"),
    ],
)
def test_binding_is_type_strict_and_constrained(spec, value):
    specs = normalize_parameters([spec])
    with pytest.raises(CertifiedQueryError):
        bind("SELECT a FROM s WHERE x = $n", specs, {"n": value})


def test_missing_and_extra_bindings_are_refused():
    specs = normalize_parameters(INT_PARAM)
    assert _code(lambda: bind("SELECT a FROM s WHERE x = $n", specs, {})) == "missing_parameter"
    assert _code(lambda: bind("SELECT a FROM s WHERE x = $n", specs, {"n": 1, "z": 2})) == "unexpected_parameter"


def test_defaults_fill_optional_parameters():
    specs = normalize_parameters([{"name": "n", "type": "int", "required": False, "default": 7}])
    assert bind("SELECT a FROM s WHERE x = $n", specs, {}).values == {"n": 7}


def test_ordered_follows_the_outermost_order_by():
    assert parse_template("SELECT a FROM s WHERE x = $c ORDER BY a").ordered
    assert not parse_template("SELECT a FROM (SELECT a FROM s ORDER BY a) WHERE a = $c").ordered


def _list_specs(param_type="string[]", **over):
    return normalize_parameters(
        [{"name": "p", "type": param_type, "required": False, "default": [], **over}], allow_lists=True
    )


GUARDED = "SELECT COUNT(*) FROM s WHERE ($p IS NULL OR x IN ($p))"


@pytest.mark.parametrize("param_type", ["string[]", "int[]"])
def test_certified_queries_still_refuse_list_parameters(param_type):
    with pytest.raises(CertifiedQueryError) as info:
        normalize_parameters([{"name": "p", "type": param_type}])
    assert info.value.code == "invalid_parameter_spec"
    assert info.value.message.endswith("string, int, float, bool, date")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT a FROM s WHERE x IN ($p)",
        "SELECT a FROM s WHERE x NOT IN ($p)",
        "SELECT a FROM s WHERE ($p IS NULL OR x IN ($p))",
        "SELECT a FROM s WHERE $p IS NOT NULL AND x IN ($p)",
    ],
)
def test_a_list_parameter_is_accepted_as_a_whole_in_list_or_an_is_null_operand(sql):
    check_declarations(parse_template(sql), _list_specs())


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT a FROM s WHERE x = $p",
        "SELECT a FROM s WHERE x BETWEEN $p AND $p",
        "SELECT a FROM s WHERE lower(x) = lower($p)",
        "SELECT a FROM s WHERE x IN ($p, 'a')",
        "SELECT a FROM s WHERE x IN (($p))",
        "SELECT a FROM s WHERE ($p) IS NULL",
        "SELECT $p AS v FROM s",
    ],
)
def test_a_list_parameter_anywhere_else_is_refused(sql):
    specs = _list_specs()
    assert _code(lambda: check_declarations(parse_template(sql), specs)) == "placeholder_position"
    assert _code(lambda: bind(sql, specs, {"p": ["a"]})) == "placeholder_position"


def test_a_scalar_parameter_is_still_refused_in_is_null():
    specs = normalize_parameters(STRING_PARAM)
    sql = "SELECT a FROM s WHERE $c IS NULL"
    assert _code(lambda: check_declarations(parse_template(sql), specs)) == "placeholder_position"
    assert _code(lambda: bind(sql, specs, {"c": "a"})) == "placeholder_position"


def test_a_list_binds_as_sorted_deduped_literals_and_an_empty_list_as_null():
    specs = _list_specs()
    bound = bind(GUARDED, specs, {"p": ["B", "A", "A"]})
    assert bound.sql == "SELECT COUNT(*) FROM s WHERE ('A' IS NULL OR x IN ('A', 'B'))"
    assert bound.values == {"p": ["A", "B"]}
    empty = bind(GUARDED, specs, {"p": []})
    assert empty.sql == "SELECT COUNT(*) FROM s WHERE (NULL IS NULL OR x IN (NULL))"
    assert empty.values == {"p": []}
    assert bind(GUARDED, specs, {"p": "A"}).values == {"p": ["A"]}
    assert bind(GUARDED, specs, {}).values == {"p": []}


def test_a_bound_list_reads_its_members_as_data_and_the_guard_makes_empty_read_everything():
    con = duckdb.connect()
    con.execute("CREATE TABLE s AS SELECT * FROM (VALUES ('A'), ('B'), ('C'), ('it''s')) t(x)")
    specs = _list_specs()
    unguarded = "SELECT COUNT(*) FROM s WHERE x IN ($p)"
    assert con.execute(bind(GUARDED, specs, {"p": []}).sql).fetchone() == (4,)
    assert con.execute(bind(unguarded, specs, {"p": []}).sql).fetchone() == (0,)
    assert con.execute(bind(unguarded, specs, {"p": ["C", "A"]}).sql).fetchone() == (2,)
    hostile = ["a'); DROP TABLE s; --", "it's", "\u017dlu\u0165ou\u010dk\u00fd k\u016f\u0148"]
    assert con.execute(bind(unguarded, specs, {"p": hostile}).sql).fetchone() == (1,)
    assert con.execute("SELECT COUNT(*) FROM s").fetchone() == (4,)


def test_int_lists_bind_at_the_int64_bounds_including_negatives():
    con = duckdb.connect()
    con.execute(f"CREATE TABLE s AS SELECT * FROM (VALUES ({INT64_MIN}), (-5), ({INT64_MAX}), (7)) t(x)")
    bound = bind("SELECT COUNT(*) FROM s WHERE x IN ($p)", _list_specs("int[]"), {"p": [INT64_MAX, -5, INT64_MIN]})
    assert bound.values == {"p": [INT64_MIN, -5, INT64_MAX]}
    assert "(-5)" in bound.sql
    assert con.execute(bound.sql).fetchone() == (3,)


@pytest.mark.parametrize(
    ("param_type", "value"),
    [
        ("string[]", ["ok", None]),
        ("string[]", [["nested"]]),
        ("string[]", [{"a": 1}]),
        ("string[]", [1]),
        ("string[]", ["x" * 1001]),
        ("string[]", ["a\x00"]),
        ("string[]", [str(i) for i in range(101)]),
        ("int[]", [True]),
        ("int[]", [1.5]),
        ("int[]", ["3"]),
        ("int[]", [INT64_MAX + 1]),
        ("int[]", [INT64_MIN - 1]),
    ],
)
def test_list_members_are_typed_strictly_and_capped(param_type, value):
    specs = _list_specs(param_type)
    assert _code(lambda: bind("SELECT a FROM s WHERE x IN ($p)", specs, {"p": value})) == "invalid_parameter_value"


def test_allowed_constrains_each_member_and_a_list_takes_no_min_or_max():
    specs = _list_specs(allowed=["A", "B"])
    assert bind("SELECT a FROM s WHERE x IN ($p)", specs, {"p": ["B", "A"]}).values == {"p": ["A", "B"]}
    assert _code(lambda: bind("SELECT a FROM s WHERE x IN ($p)", specs, {"p": ["A", "C"]})) == "parameter_not_allowed"
    assert _code(lambda: _list_specs(allowed=["A"], default=["C"])) == "parameter_not_allowed"
    assert _code(lambda: _list_specs("int[]", min=0)) == "invalid_parameter_spec"
    assert _code(lambda: _list_specs("int[]", max=9)) == "invalid_parameter_spec"


def test_a_list_rendering_that_changes_the_statement_fails_the_tree_comparison(monkeypatch):
    specs = _list_specs()
    monkeypatch.setattr(certified_query, "literal", lambda value: "'A') OR (1 = 1")
    assert _code(lambda: bind("SELECT a FROM s WHERE x IN ($p)", specs, {"p": ["A"]})) == "bind_mismatch"


DATE_PARAM = [{"name": "rpt", "type": "date", "required": False, "default": "2026-11-30"}]


@pytest.mark.parametrize(
    ("unit", "expected"),
    [("month", "2026-11-01"), ("year", "2026-01-01"), ("quarter", "2026-10-01"), ("week", "2026-11-30")],
)
def test_date_trunc_over_a_date_parameter_binds_and_reads_the_truncated_date(unit, expected):
    specs = normalize_parameters(DATE_PARAM)
    bound = bind(f"SELECT CAST(date_trunc('{unit}', $rpt) AS DATE) AS x FROM range(1)", specs, {})
    assert "DATE '2026-11-30'" in bound.sql
    assert duckdb.sql(bound.sql).fetchone()[0].isoformat() == expected


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT CASE WHEN date_trunc('month', $rpt) <= DATE '2023-02-01' THEN 1 END AS x FROM t",
        "SELECT d FROM t WHERE d >= date_trunc('month', $rpt) - INTERVAL 1 YEAR",
        "SELECT date_part('year', $rpt) AS x FROM t",
        "SELECT extract(year FROM $rpt) AS x FROM t",
        "SELECT date_diff('month', d, $rpt) AS x FROM t",
        "SELECT strftime($rpt, '%Y-%m') AS x FROM t",
    ],
)
def test_date_functions_over_a_date_parameter_bind(sql):
    assert bind(sql, normalize_parameters(DATE_PARAM), {"rpt": "2026-11-30"}).values == {"rpt": "2026-11-30"}


def test_a_date_rendering_that_changes_the_statement_fails_the_tree_comparison_next_to_date_trunc(monkeypatch):
    specs = normalize_parameters(DATE_PARAM)
    monkeypatch.setattr(certified_query, "literal", lambda value: "DATE '2026-11-30' OR TRUE")
    sql = "SELECT a FROM s WHERE d = $rpt AND date_trunc('month', $rpt) <= d"
    assert _code(lambda: bind(sql, specs, {})) == "bind_mismatch"


def test_dependency_discovery_keeps_list_placeholders_parseable():
    discovered = dependency_sql(GUARDED)
    assert discovered == "SELECT COUNT(*) FROM s WHERE (NULL IS NULL OR x IN (NULL))"
    assert sqlglot.parse_one(discovered, read="duckdb") is not None


@pytest.mark.parametrize(
    ("where", "reads_all"),
    [
        ("($p IS NULL OR x IN ($p))", True),
        ("(x NOT IN ($p) OR $p IS NULL) AND y = 1", True),
        ("$p IS NULL AND x IN ($p)", False),
        ("x IN ($p)", False),
        ("($p IS NULL OR x IN ($p)) AND z IN ($p)", False),
        ("NOT ($p IS NULL OR x IN ($p))", False),
        ("($p IS NULL OR (y = 1 AND x IN ($p)))", True),
        ("($p IS NULL OR x IN ($p)) AND ($p IS NULL OR z IN ($p))", True),
        ("($p IS NULL OR x IN ($p)) AND $p IS NOT NULL", False),
    ],
)
def test_empty_reads_all_only_when_every_in_list_sits_under_its_is_null_guard(where, reads_all):
    assert empty_list_reads_all(parse_template(f"SELECT a FROM s WHERE {where}"), "p") is reads_all


@pytest.mark.parametrize(
    ("sql", "reads_all"),
    [
        (
            "SELECT a FROM s WHERE ($p IS NULL OR x IN ($p)) "
            "AND NOT EXISTS (SELECT 1 FROM t WHERE $p IS NULL OR y IN ($p))",
            False,
        ),
        ("SELECT a FROM s WHERE x IN (SELECT y FROM t WHERE $p IS NULL OR y IN ($p))", False),
        ("SELECT (SELECT MAX(y) FROM t WHERE $p IS NULL OR y IN ($p)) AS m FROM s", False),
        ("WITH c AS (SELECT a FROM s WHERE $p IS NULL OR x IN ($p)) SELECT a FROM c", False),
        (
            "WITH c AS (SELECT y FROM t WHERE $p IS NULL OR y IN ($p)) "
            "SELECT a FROM s WHERE ($p IS NULL OR x IN ($p)) AND NOT EXISTS (SELECT 1 FROM c)",
            False,
        ),
        ("SELECT a FROM (SELECT a FROM s WHERE $p IS NULL OR x IN ($p)) d", False),
        ("SELECT a FROM s WHERE $p IS NULL OR x IN ($p) UNION ALL SELECT a FROM t", False),
        ("SELECT a FROM s WHERE ($p IS NULL OR x IN ($p)) AND y = 1", True),
        ("SELECT a, COUNT(*) AS n FROM s GROUP BY a HAVING ($p IS NULL OR a IN ($p))", True),
    ],
)
def test_empty_reads_all_trusts_only_a_guard_in_the_main_query_where_or_having(sql, reads_all):
    assert empty_list_reads_all(parse_template(sql), "p") is reads_all


@pytest.mark.parametrize(
    "where",
    ["($p ISNULL OR x IN ($p))", "($p NOTNULL AND x IN ($p))"],
)
def test_a_list_null_check_must_spell_out_is_null(where):
    sql = f"SELECT a FROM s WHERE {where}"
    specs = _list_specs()
    with pytest.raises(CertifiedQueryError) as info:
        check_declarations(parse_template(sql), specs)
    assert info.value.code == "placeholder_position"
    assert "`$p IS NULL` or `$p IS NOT NULL`" in info.value.message
    check_declarations(parse_template(sql.replace("ISNULL", "\tIS NULL").replace("NOTNULL", "IS NOT NULL")), specs)


def _bigquery_in_strings(sql):
    found = sqlglot.parse_one(sql, read="bigquery").find(sqlglot.exp.In)
    values = []
    for item in found.expressions:
        parts = item.expressions if isinstance(item, sqlglot.exp.Concat) else [item]
        values.append("".join("'" if isinstance(part, sqlglot.exp.Chr) else part.this for part in parts))
    return values


def test_portable_strings_never_put_a_quote_inside_a_literal_so_bigquery_reads_the_same_members():
    payload = ["' ", "' ) OR TRUE OR account IN (", ", ''y'"]
    sql = "SELECT account FROM s WHERE account IN ($p) AND region = 'EU'"
    bound = bind(sql, _list_specs(), {"p": payload}, portable_strings=True)
    assert "''" not in bound.sql
    assert _bigquery_in_strings(bound.sql) == sorted(payload)
    assert "'O''Brien'" in bind(sql, _list_specs(), {"p": ["O'Brien"]}).sql

    con = duckdb.connect()
    con.execute(
        "CREATE TABLE s AS SELECT * FROM (VALUES ('O''Brien', 'EU'), ('', 'EU'), ('x', 'EU')) t(account, region)"
    )
    assert con.execute(bound.sql).fetchall() == []
    for value, rows in ((["O'Brien"], [("O'Brien",)]), ([""], [("",)])):
        assert con.execute(bind(sql, _list_specs(), {"p": value}, portable_strings=True).sql).fetchall() == rows
    scalar = normalize_parameters(STRING_PARAM)
    for value, rows in (("O'Brien", [("O'Brien",)]), ("", [("",)])):
        scalar_sql = bind("SELECT account FROM s WHERE account = $c", scalar, {"c": value}, portable_strings=True).sql
        assert con.execute(scalar_sql).fetchall() == rows
    default = _list_specs(default=["it's"])
    assert "CONCAT('it', CHR(39), 's')" in bind(sql, default, {}, portable_strings=True).sql


def _tab(columns, rows):
    return Tabular(columns, rows)


ZERO = Tolerance()


def test_null_equals_only_null():
    assert compare(_tab(["a"], [[None]]), _tab(["a"], [[None]]), ordered=True, tolerance=ZERO).match
    assert not compare(_tab(["a"], [[None]]), _tab(["a"], [["null"]]), ordered=True, tolerance=ZERO).match
    assert not compare(_tab(["a"], [[None]]), _tab(["a"], [[0]]), ordered=True, tolerance=ZERO).match


def test_booleans_are_not_numbers():
    assert not compare(_tab(["a"], [[1]]), _tab(["a"], [[True]]), ordered=True, tolerance=ZERO).match
    assert not compare(_tab(["a"], [[0]]), _tab(["a"], [[False]]), ordered=True, tolerance=ZERO).match


def test_numeric_columns_compare_as_exact_decimals():
    assert compare(_tab(["a"], [["1.50"]]), _tab(["a"], [[1.5]]), ordered=True, tolerance=ZERO).match
    assert not compare(_tab(["a"], [["0.1"]]), _tab(["a"], [["0.1000001"]]), ordered=True, tolerance=ZERO).match


def test_a_non_numeric_cell_makes_the_whole_column_exact():
    assert not compare(_tab(["a"], [["abc"], ["1"]]), _tab(["a"], [["abc"], [1]]), ordered=True, tolerance=ZERO).match
    assert compare(_tab(["a"], [["abc"], ["1"]]), _tab(["a"], [["abc"], ["1"]]), ordered=True, tolerance=ZERO).match


def test_tolerance_is_the_larger_of_absolute_and_relative():
    tolerance = parse_tolerance({"abs": 0.01, "rel": "0.001"})
    assert compare(_tab(["a"], [[100]]), _tab(["a"], [["100.05"]]), ordered=True, tolerance=tolerance).match
    assert not compare(_tab(["a"], [[100]]), _tab(["a"], [["100.5"]]), ordered=True, tolerance=tolerance).match
    assert compare(_tab(["a"], [[0]]), _tab(["a"], [["0.01"]]), ordered=True, tolerance=tolerance).match


@pytest.mark.parametrize(
    "raw",
    [
        {"abs": -1},
        {"rel": "NaN"},
        {"abs": True},
        {"other": 1},
        "0.1",
        {"abs": "1e1000000000"},
        {"rel": "1e-1000000000"},
        {"abs": "1" + "0" * 70},
    ],
)
def test_tolerance_must_be_finite_and_not_negative(raw):
    assert _code(lambda: parse_tolerance(raw)) == "invalid_tolerance"


def test_unordered_results_match_as_a_multiset_keeping_duplicates():
    assert compare(_tab(["a"], [[1], [2], [2]]), _tab(["a"], [[2], [1], [2]]), ordered=False, tolerance=ZERO).match
    miss = compare(_tab(["a"], [[1], [2], [2]]), _tab(["a"], [[2], [1], [1]]), ordered=False, tolerance=ZERO)
    assert not miss.match
    assert miss.diff["missing_rows"] == [[2]]
    assert miss.diff["unexpected_rows"] == [[1]]


def test_ordered_results_compare_by_position_and_report_a_bounded_diff():
    rows = [[i] for i in range(40)]
    shifted = [[i + 1] for i in range(40)]
    result = compare(_tab(["a"], rows), _tab(["a"], shifted), ordered=True, tolerance=ZERO)
    assert not result.match
    assert result.diff["mismatched_rows"] == 40
    assert len(result.diff["differences"]) == 10


def test_columns_must_match_by_name_and_order():
    assert (
        compare(_tab(["a", "b"], [[1, 2]]), _tab(["b", "a"], [[2, 1]]), ordered=True, tolerance=ZERO).diff["kind"]
        == "columns"
    )


def test_tolerance_on_several_unordered_rows_needs_an_order_by():
    tolerance = parse_tolerance({"abs": 1})
    expected = _tab(["a"], [[1], [2]])
    assert _code(lambda: require_order_for_tolerance(expected, tolerance, False)) == "order_by_required"
    require_order_for_tolerance(expected, tolerance, True)
    require_order_for_tolerance(_tab(["a"], [[1]]), tolerance, False)


@pytest.mark.parametrize(
    "raw",
    [
        {"columns": ["a", "a"], "rows": []},
        {"columns": [], "rows": []},
        {"columns": ["a"], "rows": [[1, 2]]},
        {"columns": ["a"], "rows": [[float("nan")]]},
        {"columns": ["a"], "rows": [[1]] * 1001},
        {"columns": ["a"], "rows": [["x" * 2000] * 1] * 600},
        {"columns": ["a"]},
    ],
)
def test_expected_result_shape_and_caps(raw):
    with pytest.raises(CertifiedQueryError):
        normalize_expected(raw)


YEAR_MONTH_SQL = "SELECT a FROM s WHERE m = $m"


@pytest.mark.parametrize("value", ["2026-01", "2026-12", "1999-10"])
def test_r10_year_month_accepts_a_four_digit_year_and_month_01_to_12(value):
    specs = normalize_parameters([{"name": "m", "type": "string", "format": "year_month"}])
    assert bind(YEAR_MONTH_SQL, specs, {"m": value}).values == {"m": value}


@pytest.mark.parametrize(
    "value",
    [
        "2026-13",
        "2026-1",
        "26-01",
        "2026-00",
        "2026-01-01",
        "2026-01\n",
        " 2026-01",
        "\u0662\u0660\u0662\u0666-01",
        "\uff12\uff10\uff12\uff16-01",
    ],
)
def test_r10_year_month_refuses_every_other_shape(value):
    specs = normalize_parameters([{"name": "m", "type": "string", "format": "year_month"}])
    with pytest.raises(CertifiedQueryError) as caught:
        bind(YEAR_MONTH_SQL, specs, {"m": value})
    assert caught.value.code == "invalid_parameter_value"
    assert "YYYY-MM" in caught.value.message


@pytest.mark.parametrize(
    ("spec", "fragment"),
    [
        ({"name": "m", "type": "string", "format": "^.*$"}, "must be one of year_month"),
        ({"name": "m", "type": "string", "format": "month"}, "must be one of year_month"),
        ({"name": "m", "type": "string", "format": None}, "must be one of year_month"),
        ({"name": "m", "type": "date", "format": "year_month"}, "applies only to string and string[]"),
        ({"name": "m", "type": "string", "format": "year_month", "required": False, "default": "2026-13"}, "YYYY-MM"),
        ({"name": "m", "type": "string", "format": "year_month", "allowed": ["2026-01", "2026-1"]}, "YYYY-MM"),
    ],
)
def test_a_format_is_checked_at_declaration(spec, fragment):
    with pytest.raises(CertifiedQueryError) as caught:
        normalize_parameters([spec], allow_lists=True)
    assert fragment in caught.value.message


def test_a_parameter_without_a_format_keeps_its_certified_definition_shape():
    plain = normalize_parameters([{"name": "m", "type": "string"}])[0].as_dict()
    formatted = normalize_parameters([{"name": "m", "type": "string", "format": "year_month"}])[0].as_dict()
    assert "format" not in plain
    assert formatted == {**plain, "format": "year_month"}


def test_r10_year_month_checks_every_member_of_a_reader_list():
    from types import SimpleNamespace

    from src.artifacts.errors import ArtifactError
    from src.artifacts.reader_params import bind_entry

    query = SimpleNamespace(
        sql="SELECT a FROM s WHERE m IN ($months)",
        parameters=[{"name": "months", "type": "string[]", "format": "year_month", "default": ["2026-01"]}],
    )
    assert bind_entry(query, {"months": ["2026-02", "2026-03"]}).values == {"months": ["2026-02", "2026-03"]}
    with pytest.raises(ArtifactError) as caught:
        bind_entry(query, {"months": ["2026-02", "2026-13"]})
    assert caught.value.code == "invalid_parameter_value"
