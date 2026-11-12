from __future__ import annotations

import pytest

from src.semantic import certified_result as results
from src.semantic import metric_reference as reference


def _actual(*cells):
    return results.Tabular(["value"], [[c] for c in cells])


def _expected(*cells):
    return {"columns": ["value"], "rows": [[c] for c in cells]}


def test_scalar_values_match_within_the_certification_tolerance():
    assert reference.compare_scalar(_expected(100), {"abs": "0", "rel": "0"}, _actual(100)).match
    assert reference.compare_scalar(_expected("100.50"), None, _actual(100.5)).match
    assert not reference.compare_scalar(_expected(100), None, _actual(101)).match
    assert reference.compare_scalar(_expected(100), {"abs": "2"}, _actual(101)).match
    assert reference.compare_scalar(_expected(100), {"rel": "0.02"}, _actual(101.5)).match


def test_a_mismatch_carries_the_difference():
    comparison = reference.compare_scalar(_expected(100), None, _actual(90))
    assert comparison.match is False
    assert comparison.diff["differences"][0] == {"row": 0, "column": "value", "expected": 100, "actual": 90}


def test_null_equals_only_null():
    assert reference.compare_scalar(_expected(None), None, _actual(None)).match
    assert not reference.compare_scalar(_expected(None), None, _actual(0)).match
    assert not reference.compare_scalar(_expected(0), None, _actual(None)).match


def test_an_empty_result_equals_only_an_expected_empty_result():
    empty = results.Tabular(["value"], [])
    assert reference.compare_scalar({"columns": ["value"], "rows": []}, None, empty).match
    assert not reference.compare_scalar({"columns": ["value"], "rows": []}, None, _actual(None)).match
    assert not reference.compare_scalar(_expected(None), None, empty).match


def test_only_a_single_value_column_result_can_be_a_reference():
    with pytest.raises(reference.ReferenceInvalid) as several:
        reference.compare_scalar(_expected(1, 2), None, _actual(1))
    assert several.value.code == "reference_not_scalar"
    with pytest.raises(reference.ReferenceInvalid) as no_value:
        reference.compare_scalar({"columns": ["total"], "rows": [[1]]}, None, _actual(1))
    assert no_value.value.code == "reference_not_scalar"
    with pytest.raises(reference.ReferenceInvalid) as wide_expected:
        reference.compare_scalar({"columns": ["value", "other"], "rows": [[1, 2]]}, None, _actual(1))
    assert wide_expected.value.code == "reference_not_scalar"
    with pytest.raises(reference.ReferenceInvalid) as wide_actual:
        reference.compare_scalar(_expected(1), None, results.Tabular(["value", "other"], [[1, 2]]))
    assert wide_actual.value.code == "reference_not_scalar"
    with pytest.raises(reference.ReferenceInvalid) as long_actual:
        reference.compare_scalar(_expected(1), None, _actual(1, 1))
    assert long_actual.value.code == "reference_not_scalar"


@pytest.mark.parametrize(
    "raw",
    [
        {"from": "2026-02-01", "to": "2026-02-01"},
        {"from": "2026-03-01", "to": "2026-02-01"},
        {"from": "2026-01-01", "to": "2026-02-01", "dimensions": ["country"]},
        {"from": "2026-01-01", "to": "2026-02-01", "grain": "month"},
        {"from": "2026-01-01", "to": "2026-02-01", "filters": {"country": {"a": 1}}},
        {"from": "2026-01-01", "to": "2026-02-01", "extra": 1},
        {"from": "not-a-date", "to": "2026-02-01"},
    ],
)
def test_the_reference_request_is_an_explicit_scalar_period(raw):
    with pytest.raises(reference.ReferenceInvalid):
        reference.normalize_reference_request(raw)


def test_equal_requests_hash_equally():
    first = reference.normalize_reference_request(
        {"from": "2026-01-01", "to": "2026-02-01", "filters": {"b": 1, "a": "x"}}
    )
    second = reference.normalize_reference_request(
        {"to": "2026-02-01", "from": "2026-01-01", "filters": {"a": "x", "b": 1}, "dimensions": []}
    )
    assert reference.request_hash(first) == reference.request_hash(second)
