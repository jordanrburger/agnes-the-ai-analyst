from __future__ import annotations

from datetime import date

import duckdb
import pytest

from src.semantic.metric_compiler import CompileError, compile_invalid_time_check, compile_metric_request
from src.semantic.metric_contract import (
    ContractInvalid,
    definition_hash,
    normalize_contract,
)

TODAY = date(2026, 10, 9)
BASE = {
    "table": "orders",
    "aggregate": "SUM(amount)",
    "required_predicates": ["status = 'active'"],
    "time_column": "created_on",
    "dimensions": ["country"],
    "grains": ["day", "week", "month"],
}
RANGE = {"time_range": {"last_days": 30}}


def _compile(request=None, **contract):
    return compile_metric_request({**BASE, **contract}, {**RANGE, **(request or {})}, today=TODAY)


@pytest.mark.parametrize(
    "aggregate",
    [
        "SUM(amount) OVER (PARTITION BY country)",
        "SUM((SELECT 1))",
        "SUM(lower(name))",
        "SUM(SUM(amount))",
        "SUM(other.amount)",
        "amount",
        "SUM(amount); DROP TABLE orders",
        "SUM(amount) FILTER (WHERE x > 1)",
        "SUM(CAST(amount AS STRUCT(a INT)))",
        "COUNT(*, (SELECT 1))",
        "SUM(CAST(amount AS DECIMAL(99, 2)))",
        "SUM(CAST(amount AS DECIMAL(10, 20)))",
        "SUM(CAST(amount AS DECIMAL(0, 0)))",
        "SUM(CAST(amount AS DOUBLE(5)))",
    ],
)
def test_aggregate_outside_the_allowlist_is_refused(aggregate):
    with pytest.raises(ContractInvalid):
        normalize_contract({**BASE, "aggregate": aggregate})


@pytest.mark.parametrize(
    "predicate",
    ["status IN (SELECT status FROM secrets)", "EXISTS (SELECT 1)", "lower(status) = 'a'", "SUM(amount) > 1", "status"],
)
def test_predicate_outside_the_allowlist_is_refused(predicate):
    with pytest.raises(ContractInvalid):
        normalize_contract({**BASE, "required_predicates": [predicate]})


def test_required_predicates_are_always_in_the_compiled_sql():
    sql = _compile({"filters": {"country": "CZ"}}).sql
    assert '"t"."status" = \'active\'' in sql
    assert sql.index("status") < sql.index("country")


def test_literals_are_escaped_and_hostile_values_refused():
    sql = _compile({"filters": {"country": "x' OR 1=1 --"}}).sql
    assert "'x'' OR 1=1 --'" in sql
    for bad in (None, float("nan"), float("inf"), "a\x00b", [], {"a": 1}, 2**70):
        with pytest.raises(CompileError):
            _compile({"filters": {"country": bad}})


@pytest.mark.parametrize(
    "request_body",
    [
        {"dimensions": ["zip"]},
        {"filters": {"zip": "x"}},
        {"grain": "year"},
        {"unexpected": 1},
        {"time_range": {"last_days": 0}},
        {"time_range": {"from": "2026-02-01", "to": "2026-01-01"}},
        {"filters": {"country": list(range(101))}},
    ],
)
def test_request_outside_the_contract_is_refused(request_body):
    with pytest.raises(CompileError):
        _compile(request_body)


def test_time_range_is_required():
    with pytest.raises(CompileError) as caught:
        compile_metric_request(BASE, {}, today=TODAY)
    assert caught.value.code == "time_range_required"


def test_compiled_sql_runs_and_applies_predicates_and_grain():
    con = duckdb.connect()
    con.execute("CREATE TABLE orders(amount DOUBLE, status VARCHAR, created_on DATE, country VARCHAR)")
    con.execute(
        "INSERT INTO orders VALUES (10,'active','2026-10-05','CZ'),(99,'cancelled','2026-10-05','CZ'),"
        "(5,'active','2026-10-06','SK')"
    )
    query = _compile({"dimensions": ["country"], "grain": "month"})
    rows = con.execute(query.sql).fetchall()
    assert [(r[1], r[2]) for r in rows] == [("CZ", 10.0), ("SK", 5.0)]
    assert query.params_echo["time_range"] == {"from": "2026-09-09", "to": "2026-10-09"}


def test_definition_hash_ignores_cosmetic_fields_and_tracks_meaning():
    metric = {"id": "m", "source": "manual", "table_name": "orders", "expression": "SUM(amount)", "sql": "x"}
    contract = normalize_contract(BASE)
    base = definition_hash(metric, contract)
    assert definition_hash({**metric, "description": "new text", "display_name": "N"}, contract) == base
    assert definition_hash({**metric, "expression": "SUM(amount) * 2"}, contract) != base
    assert definition_hash(metric, normalize_contract({**BASE, "required_predicates": []})) != base


def test_an_empty_filter_intersection_returns_no_row_even_for_a_scalar_metric():
    con = duckdb.connect()
    con.execute("CREATE TABLE orders(amount DOUBLE, status VARCHAR, created_on DATE, country VARCHAR)")
    con.execute("INSERT INTO orders VALUES (10,'active','2026-10-05','CZ')")
    scalar = compile_metric_request(
        {**BASE, "aggregate": "COUNT(*)"}, RANGE, today=TODAY, empty_filter_keys=("country",)
    )
    assert con.execute(scalar.sql).fetchall() == []
    grouped = compile_metric_request(
        BASE, {**RANGE, "dimensions": ["country"]}, today=TODAY, empty_filter_keys=("country",)
    )
    assert con.execute(grouped.sql).fetchall() == []


def test_contract_without_a_cast_keeps_its_hash():
    metric = {"id": "m", "source": "manual", "table_name": "orders", "expression": "SUM(amount)", "sql": "x"}
    contract = normalize_contract(BASE)
    assert "time_column_cast" not in contract
    assert normalize_contract({**BASE, "time_column_cast": None}) == contract
    assert definition_hash(metric, contract) == "c29cdb65ac060bda7dfb39be3766642c3746d85df5e64eb32fed27ff98776e74"
    assert definition_hash(metric, normalize_contract({**BASE, "time_column_cast": "DATE"})) != definition_hash(
        metric, contract
    )


def test_cast_is_a_closed_enum():
    with pytest.raises(ContractInvalid):
        normalize_contract({**BASE, "time_column_cast": "DATE); DROP TABLE orders; --"})


def test_text_time_column_needs_the_cast_and_invalid_values_are_counted_strictly():
    con = duckdb.connect()
    con.execute("CREATE TABLE orders(amount DOUBLE, status VARCHAR, created_on VARCHAR, country VARCHAR)")
    con.execute(
        "INSERT INTO orders VALUES (10,'active','2026-10-05','CZ'),(7,'active','05.10.2026','CZ'),"
        "(5,'active',NULL,'SK'),(99,'cancelled','garbage','SK')"
    )
    with pytest.raises(duckdb.Error):
        con.execute(_compile().sql).fetchall()
    contract = {**BASE, "time_column_cast": "DATE"}
    rows = con.execute(compile_metric_request(contract, RANGE, today=TODAY).sql).fetchall()
    assert rows == [(10.0,)]
    assert con.execute(compile_invalid_time_check(contract)).fetchone() == (1,)
    assert compile_invalid_time_check(BASE) is None
    scoped = compile_invalid_time_check(contract, filters={"country": ["CZ"]})
    assert con.execute(scoped).fetchone() == (1,)
    assert con.execute(compile_invalid_time_check(contract, filters={"country": ["SK"]})).fetchone() == (0,)
    assert con.execute(compile_invalid_time_check(contract, filters={"country": []})).fetchone() == (0,)
