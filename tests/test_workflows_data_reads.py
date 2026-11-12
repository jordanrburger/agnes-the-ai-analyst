from __future__ import annotations

import copy
import math
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from src.workflows import contracts, data_sources
from src.workflows.validator import validate_definition

ON = {"agent_workflows", "workflow_data_reads"}


@pytest.fixture
def switches_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    state = {"on": set(ON)}
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, *a, **k: name in state["on"] if name in ON else real(name, *a, **k),
    )
    return state


@pytest.fixture(autouse=True)
def _tables(monkeypatch):
    monkeypatch.setattr(data_sources, "table_identities", lambda sql: {"orders": "orders@2026-01-01"})


def _base() -> dict:
    return {
        "workflow": "data-brief",
        "goal": "Brief the team from current orders",
        "owner": "owner@example.com",
        "trigger": "manual",
        "budget": {"usd": 5},
        "bindings": {
            "docs": {"collection": "col_abc"},
            "alerts": {"slack_channel": "#alerts"},
            "reviewer": {"agent": "analyst"},
        },
        "do": [
            {"read": {"call": "agnes.query", "input": {"sql": "select id from orders"}}},
            {"kb": {"call": "agnes.search_collection", "input": {"collection": "$bindings.docs", "query": "terms"}}},
        ],
    }


def _codes(raw: dict) -> list[str]:
    return [i.code for i in validate_definition(raw).errors]


def test_the_data_contracts_exist_only_while_the_switch_is_on(switches_on):
    assert {"agnes.query", "agnes.search_collection"} <= {c.name for c in contracts.list_contracts()}
    assert validate_definition(_base()).valid

    switches_on["on"].discard("workflow_data_reads")
    assert contracts.get_contract("agnes.query") is None
    assert contracts.get_contract("agnes.search_collection") is None
    assert not {"agnes.query", "agnes.search_collection"} & {c.name for c in contracts.list_contracts()}
    assert "unknown_action" in _codes(_base())
    assert [d.code for d in contracts.detect_drift({"agnes.query": "sha256:x"})] == ["removed"]


@pytest.mark.parametrize(
    ("sql", "code"),
    [
        ("delete from orders", "sql_not_select"),
        ("select 1; select 2", "sql_not_select"),
        ("select * from $read.output.table", "sql_not_literal"),
        ("select * from orders where id = '$read.output.id'", "sql_not_literal"),
    ],
)
def test_a_query_is_one_fixed_select_gated_at_save(switches_on, sql, code):
    raw = _base()
    raw["do"] = [{"read": {"call": "agnes.query", "input": {"sql": sql}}}]
    raw["do"].insert(0, {"first": {"call": "agnes.query", "input": {"sql": "select 1"}}})
    assert code in _codes(raw)


def test_a_data_read_is_never_a_tool_an_agent_step_can_call(switches_on):
    for name in ("agnes.query", "agnes.search_collection"):
        raw = _base()
        raw["do"].append({"ask": {"agent": "$bindings.reviewer", "tools": [name], "task": "go"}})
        assert "tool_not_agent_readable" in _codes(raw)


def test_data_reach_an_agent_only_as_the_input_of_a_call_step(switches_on):
    raw = _base()
    raw["do"].append(
        {
            "ask": {
                "agent": "$bindings.reviewer",
                "task": "Summarize",
                "input": {"rows": "$read.output.rows", "notes": "$kb.output.results"},
                "output_schema": {"summary": "string"},
            }
        }
    )
    assert validate_definition(raw).valid


def test_a_collection_is_a_binding_and_never_a_literal_or_another_kind(switches_on):
    literal = _base()
    literal["do"][1]["kb"]["input"]["collection"] = "col_abc"
    assert "destination_not_bound" in _codes(literal)

    wrong = _base()
    wrong["do"][1]["kb"]["input"]["collection"] = "$bindings.alerts"
    assert "destination_not_bound" in _codes(wrong)

    from_output = _base()
    from_output["do"][1]["kb"]["input"]["collection"] = "$read.output.rows"
    assert "destination_from_data" in _codes(from_output)

    fine = _base()
    fine["do"][1]["kb"]["input"]["query"] = "Rows: $read.output.rows"
    assert validate_definition(fine).valid


def test_a_collection_binding_is_refused_while_the_switch_is_off(switches_on):
    switches_on["on"].discard("workflow_data_reads")
    raw = _base()
    raw["do"] = [{"wait": {"human": "$bindings.boss", "task": "look", "output_schema": {"ok": "bool"}}}]
    raw["bindings"]["boss"] = {"person": "boss@example.com"}
    assert "invalid_binding" in _codes(raw)


def _with_write(raw: dict) -> dict:
    raw = copy.deepcopy(raw)
    raw["do"].append(
        {
            "tell": {
                "call": "slack.post_message",
                "input": {"channel": "$bindings.alerts", "text": "Rows: $read.output.rows"},
                "approval": "none",
            }
        }
    )
    return raw


def test_every_table_a_query_reads_is_a_source_the_owner_acknowledges_per_destination(switches_on):
    result = validate_definition(_with_write(_base()))
    assert result.valid, [i.public() for i in result.errors]
    required = result.disclosure["acknowledgements_required"]
    assert any(p["source"]["kind"] == "agnes_table" and p["source"]["value"] == "orders" for p in required)
    assert any(p["source"]["kind"] == "collection" and p["source"]["binding"] == "docs" for p in required)
    assert {p["destination"]["kind"] for p in required} == {"slack_channel"}
    assert result.disclosure["blocked"] == []


def test_a_table_lookup_that_fails_blocks_the_pair_instead_of_dropping_the_source(switches_on, monkeypatch):
    def broken(sql):
        raise RuntimeError("the catalog is down")

    monkeypatch.setattr(data_sources, "table_identities", broken)
    result = validate_definition(_with_write(_base()))
    assert result.valid
    blocked = [p for p in result.disclosure["blocked"] if p["source"]["kind"] == "agnes_table"]
    assert blocked and blocked[0]["source"]["value"] is None
    assert not [p for p in result.disclosure["acknowledgements_required"] if p["source"]["kind"] == "agnes_table"]


def test_the_data_pairs_are_supported_only_while_the_switch_is_on(switches_on):
    assert ("agnes_table", "slack_channel") in data_sources.supported_disclosure_pairs()
    assert ("collection", "artifact") in data_sources.supported_disclosure_pairs()
    switches_on["on"].discard("workflow_data_reads")
    assert ("agnes_table", "slack_channel") not in data_sources.supported_disclosure_pairs()
    assert ("linear_project", "slack_channel") in data_sources.supported_disclosure_pairs()


@pytest.mark.parametrize(
    "sql",
    [
        "select 1; drop table t",
        "insert into t values (1)",
        "select * from read_csv('/etc/passwd')",
        "attach 'x.db'",
        "",
        "   ",
    ],
)
def test_the_static_gate_refuses_what_is_not_a_single_select(sql):
    assert data_sources.static_sql_problem(sql)


def test_the_static_gate_accepts_a_select_and_a_with_query():
    assert data_sources.static_sql_problem("select a, b from orders where a > 1") is None
    assert data_sources.static_sql_problem("with x as (select 1 as a) select a from x;") is None
    assert data_sources.static_sql_problem("select 1 " + "-- c" * 6000)


def _result(columns, rows, truncated=False):
    return SimpleNamespace(columns=columns, rows=rows, truncated=truncated)


def test_query_values_become_plain_json_and_never_nan_or_binary_objects():
    out = data_sources.shape_query_result(
        _result(
            ["a", "b", "c", "d", "e", "f"],
            [[1, Decimal("1.50"), datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC), math.nan, b"\x00\x01", {"k": (1, 2)}]],
        ),
        ["orders"],
    )
    row = out["rows"][0]
    assert row[0] == 1 and row[1] == "1.50" and row[2].startswith("2026-01-02T03:04:05")
    assert row[3] is None and row[4] == "0001" and row[5] == {"k": [1, 2]}
    assert out["columns"] == ["a", "b", "c", "d", "e", "f"]
    assert out["row_count"] == 1 and out["truncated"] is False
    assert out["sources"] == ["agnes_table:orders"]


def test_the_result_is_cut_at_two_megabytes_and_says_so():
    big = "x" * 5000
    out = data_sources.shape_query_result(_result(["t"], [[big] for _ in range(1000)]), ["orders"])
    assert out["truncated"] is True
    assert 0 < out["row_count"] < 1000
    import json

    assert len(json.dumps(out)) <= data_sources.MAX_RESULT_BYTES + 4096


def test_the_engines_row_cap_is_carried_into_the_answer():
    out = data_sources.shape_query_result(_result(["a"], [[i] for i in range(10)], truncated=True), [])
    assert out["truncated"] is True and out["row_count"] == 10 and out["sources"] == []


def test_a_workflow_byte_budget_narrows_result_collection_and_leaves_other_callers_alone():
    from src import result_rows

    default = result_rows.max_result_bytes()
    with result_rows.result_bytes_budget(1000):
        assert result_rows.max_result_bytes() == 1000
        rows, truncated = result_rows.iter_rows(
            ([("x" * 400)] for _ in range(100)), 1000, result_rows.max_result_bytes()
        )
        assert truncated and len(rows) < 10
    with result_rows.result_bytes_budget(default * 2):
        assert result_rows.max_result_bytes() == default
    assert result_rows.max_result_bytes() == default


def test_the_whole_answer_including_columns_stays_inside_the_budget():
    import json

    wide = ["c" * 1000 for _ in range(50)]
    out = data_sources.shape_query_result(_result(wide, [["x" * 5000] for _ in range(1000)]), ["orders"])
    assert len(json.dumps(out)) <= data_sources.MAX_RESULT_BYTES


def test_columns_alone_over_the_budget_return_a_truncated_empty_answer():
    import json

    wide = [f"{i}_" + "c" * 1024 for i in range(2048)]
    out = data_sources.shape_query_result(_result(wide, []), ["orders"])
    assert out["truncated"] is True and out["rows"] == [] and out["columns"] == []
    assert len(json.dumps(out)) <= data_sources.MAX_RESULT_BYTES
