from __future__ import annotations

import pytest

from src.semantic.certified_query import (
    CertifiedQueryError,
    bind,
    check_declarations,
    normalize_parameters,
    parse_template,
)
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
