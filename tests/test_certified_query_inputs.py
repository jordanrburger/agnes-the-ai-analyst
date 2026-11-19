from __future__ import annotations

import pytest

from src.semantic import certified_query as binder
from src.semantic import certified_query_inputs as inputs
from src.semantic.certified_query import CertifiedQueryError


def _spec(**overrides) -> dict:
    spec = {
        "name": "crm_mrr",
        "source": "crm",
        "tool": "get_mrr",
        "arguments": {"view": "series", "date_from": "$date_from"},
        "rows_path": "series.total",
        "columns": [{"name": "month", "path": "month", "type": "VARCHAR"}],
    }
    spec.update(overrides)
    return spec


def test_a_definition_without_inputs_hashes_exactly_as_before():
    specs = binder.normalize_parameters([{"name": "n", "type": "int"}])
    parsed = binder.parse_template("SELECT x FROM t WHERE x > $n")
    before = {
        "canon": binder.CANON_VERSION,
        "sql": parsed.canonical_sql(),
        "parameters": [s.as_dict() for s in specs],
        "metric_id": None,
    }
    for empty in (None, []):
        snapshot = binder.definition_snapshot(parsed.canonical_sql(), specs, None, empty)
        assert snapshot == before
        assert binder.hash_snapshot(snapshot) == binder.hash_snapshot(before)


def test_inputs_join_the_hash_sorted_by_name_with_symbolic_arguments():
    specs = binder.normalize_parameters([{"name": "date_from", "type": "date"}])
    stored = inputs.stored(inputs.normalize_inputs([_spec(name="zeta"), _spec(name="alpha")]))
    snapshot = binder.definition_snapshot("SELECT 1", specs, None, stored)
    assert [i["name"] for i in snapshot["inputs"]] == ["alpha", "zeta"]
    assert snapshot["inputs"][0]["arguments"]["date_from"] == "$date_from"
    reordered = binder.definition_snapshot("SELECT 1", specs, None, list(reversed(stored)))
    assert binder.hash_snapshot(reordered) == binder.hash_snapshot(snapshot)
    assert binder.hash_snapshot(snapshot) != binder.hash_snapshot(binder.definition_snapshot("SELECT 1", specs, None))


def test_bindings_are_whole_string_values_outside_markers():
    arguments = {
        "a": "$date_from",
        "b": {"c": ["$n", "literal $n"]},
        "d": {"$concat": ["$n", {"$relative_date": "today"}]},
        "e": "$Upper",
        "f": "$n\n",
    }
    assert inputs.bindings(arguments) == [(("a",), "date_from"), (("b", "c", 0), "n")]


def test_check_bindings_returns_used_parameters_and_refuses_unknown_ones():
    specs = binder.normalize_parameters([{"name": "date_from", "type": "date"}, {"name": "n", "type": "int"}])
    fetches = inputs.normalize_inputs([_spec()])
    assert inputs.check_bindings(fetches, specs) == frozenset({"date_from"})
    unknown = inputs.normalize_inputs([_spec(arguments={"view": "$nope"})])
    with pytest.raises(CertifiedQueryError) as refused:
        inputs.check_bindings(unknown, specs)
    assert refused.value.code == "input_parameter_unknown"


def test_a_parameter_bound_only_by_an_input_counts_as_used():
    specs = binder.normalize_parameters([{"name": "date_from", "type": "date"}, {"name": "n", "type": "int"}])
    parsed = binder.parse_template("SELECT x FROM crm_mrr WHERE x > $n")
    binder.check_declarations(parsed, specs, frozenset({"date_from"}))
    with pytest.raises(CertifiedQueryError) as refused:
        binder.check_declarations(parsed, specs)
    assert refused.value.code == "unused_parameter"


def test_input_specs_are_validated_by_the_shared_fetch_validator():
    with pytest.raises(CertifiedQueryError) as refused:
        inputs.normalize_inputs([_spec(rows_path=None)])
    assert refused.value.code == "input_spec_invalid"
    assert "rows_path is required" in refused.value.message
    with pytest.raises(CertifiedQueryError) as twice:
        inputs.normalize_inputs([_spec(), _spec()])
    assert twice.value.code == "input_spec_invalid"


def test_an_input_named_like_a_registered_table_is_refused_ignoring_case():
    fetches = inputs.normalize_inputs([_spec(name="orders")])
    inputs.check_names(fetches, [{"id": "t1", "name": "customers"}])
    for row in ({"id": "ORDERS", "name": "x"}, {"id": "t2", "name": "Orders"}):
        with pytest.raises(CertifiedQueryError) as refused:
            inputs.check_names(fetches, [row])
        assert refused.value.code == "input_name_collision"


def test_admission_arguments_take_defaults_and_report_bindings_without_one():
    specs = binder.normalize_parameters(
        [
            {"name": "date_from", "type": "date"},
            {"name": "since", "type": "date", "required": False, "default": "2026-01-01"},
        ]
    )
    arguments = {"date_from": "$date_from", "nested": {"since": "$since"}, "keep": {"$concat": ["$since"]}}
    resolved, unbound = inputs.admission_arguments(arguments, specs)
    assert resolved == {"date_from": "$date_from", "nested": {"since": "2026-01-01"}, "keep": {"$concat": ["$since"]}}
    assert unbound == [("date_from",)]


ONE_OF_N = {
    "anyOf": [
        {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"], "additionalProperties": False},
        {"type": "object", "properties": {"n": {"type": "null"}}, "required": ["n"], "additionalProperties": False},
    ]
}


@pytest.mark.parametrize(
    ("arguments", "refused"),
    [
        pytest.param({"n": "$n"}, False, id="unresolved_binding_alone"),
        pytest.param({"n": "$n", "extra": 1}, True, id="fixed_argument_still_checked"),
    ],
)
def test_an_unresolved_binding_never_refuses_an_alternative_schema_by_itself(arguments, refused):
    from dataclasses import replace

    from src.artifacts.mcp_fetch_admission import _schema_refusal

    specs = binder.normalize_parameters([{"name": "n", "type": "int"}])
    fetch = inputs.normalize_inputs([_spec(arguments=arguments)])[0]
    resolved, unbound = inputs.admission_arguments(fetch.arguments, specs)
    code, _message = _schema_refusal(replace(fetch, arguments=resolved), ONE_OF_N, ignored_paths=unbound)
    assert (code is not None) is refused
