from __future__ import annotations

import json
from unittest.mock import patch

import pytest
import yaml

from src.semantic import document_validation as dv
from src.semantic.dialect import (
    count_definition_only_metrics,
    count_warehouse_only_metrics,
    definition_only_dialect,
    resolve_local_expression,
)
from src.semantic_context import get_semantic_context, get_semantic_schema

DOC_0_3 = """version: 0.3.0.dev0
name: pbi
datasets:
  - name: sales
    source: db.s.sales
    fields:
      - name: amount
        expression: {dialects: [{dialect: DAX, expression: "[Amount]"}]}
    metrics:
      - name: total
        expression: {sql: "SUM(amount)"}
      - name: taken
        expression: {dialects: [{dialect: DAX, expression: "SUM(Sales[Amount])"}]}
metrics:
  - name: other
    expression: {dialects: [{dialect: ANSI_SQL, expression: "1"}]}
"""
CLASH = DOC_0_3.replace("name: other", "name: taken")
TWO_DATASETS = """version: 0.3.0.dev0
name: m
datasets:
  - name: sales
    source: db.s.sales
    metrics:
      - name: total
        expression: {sql: "SUM(a)"}
  - name: refunds
    source: db.s.refunds
    metrics:
      - name: total
        expression: {sql: "SUM(b)"}
"""
DOC_0_2 = "version: 0.2.0.dev0\nsemantic_model:\n  - name: m\n    datasets:\n      - {name: d, source: x}\n"


@pytest.fixture
def switch_on():
    with (
        patch.object(dv, "ossie_0_3_enabled", return_value=True),
        patch("src.semantic.dialect.definition_only_enabled", return_value=True),
        patch("src.semantic.projection.definition_only_enabled", return_value=True),
    ):
        yield


@pytest.fixture
def switch_off():
    with patch.object(dv, "ossie_0_3_enabled", return_value=False):
        yield


def test_switch_off_keeps_today_behaviour(switch_off):
    refused = dv.validate_document(DOC_0_3)
    assert not refused.ok
    assert "'semantic_model' is a required property" in refused.errors[0]
    assert dv.validate_document(DOC_0_2).ok
    assert get_semantic_schema(["metric"])["spec_version"] == "0.2.0.dev0"


def test_switch_on_stores_0_3_as_wrapped_model(switch_on):
    result = dv.validate_document(DOC_0_3)
    assert result.ok, result.errors
    assert result.spec_version == "0.3.0.dev0"
    model = result.parsed["semantic_model"][0]
    assert [m["name"] for m in model["metrics"]] == ["other", "total", "taken"]
    assert all("metrics" not in d for d in model["datasets"])
    assert "description" not in model["metrics"][1]
    for lifted in model["metrics"][1:]:
        assert json.loads(lifted["custom_extensions"][0]["data"]) == {"dataset": "db.s.sales"}
    assert dv.validate_document(yaml.safe_dump(result.parsed), accept_all_versions=True).ok


def test_name_clash_is_qualified_with_the_dataset(switch_on):
    result = dv.validate_document(CLASH)
    assert result.ok, result.errors
    assert [m["name"] for m in result.parsed["semantic_model"][0]["metrics"]] == ["taken", "total", "sales_taken"]


def test_same_metric_name_in_two_datasets_keeps_both(switch_on):
    result = dv.validate_document(TWO_DATASETS)
    assert result.ok, result.errors
    metrics = result.parsed["semantic_model"][0]["metrics"]
    assert [m["name"] for m in metrics] == ["total", "refunds_total"]
    assert [json.loads(m["custom_extensions"][0]["data"])["dataset"] for m in metrics] == [
        "db.s.sales",
        "db.s.refunds",
    ]


def test_wrapped_form_is_only_for_stored_documents(switch_on):
    text = yaml.safe_dump(
        {"version": "0.3.0.dev0", "semantic_model": [{"name": "m", "datasets": [{"name": "d", "source": "x"}]}]}
    )
    assert not dv.validate_document(text).ok
    assert dv.validate_document(text, accept_all_versions=True).ok


def test_stored_0_3_document_validates_with_switch_off(switch_off):
    stored = {"version": "0.3.0.dev0", "semantic_model": [{"name": "m", "datasets": [{"name": "d", "source": "x"}]}]}
    text = yaml.safe_dump(stored)
    assert not dv.validate_document(text).ok
    assert dv.validate_document(text, accept_all_versions=True).ok


def test_flat_document_labelled_0_2_is_read_as_0_3():
    flat = DOC_0_3.replace("version: 0.3.0.dev0", "version: 0.2.0.dev0")
    with patch.object(dv, "ossie_0_3_enabled", return_value=False):
        assert not dv.validate_document(flat).ok
    with patch.object(dv, "ossie_0_3_enabled", return_value=True):
        result = dv.validate_document(flat)
    assert result.ok, result.errors
    assert result.spec_version == "0.3.0.dev0"
    assert result.parsed["version"] == "0.3.0.dev0"
    assert [m["name"] for m in result.parsed["semantic_model"][0]["metrics"]] == ["other", "total", "taken"]
    assert dv.validate_document(yaml.safe_dump(result.parsed), accept_all_versions=True).ok


def test_switch_on_still_reads_0_2(switch_on):
    result = dv.validate_document(DOC_0_2)
    assert result.ok
    assert result.spec_version == "0.2.0.dev0"


def test_unknown_version_names_accepted_and_declared(switch_on):
    result = dv.validate_document("version: '9'\nsemantic_model: []\n")
    assert result.errors == ["version: this instance accepts 0.2.0.dev0, 0.3.0.dev0; the document declares '9'"]


def test_schema_surface_reports_served_version(switch_on):
    schema = get_semantic_schema(["metric"])
    assert schema["spec_version"] == "0.3.0.dev0"
    assert schema["accepted_versions"] == ["0.2.0.dev0", "0.3.0.dev0"]


@pytest.mark.parametrize(
    "expression",
    [
        {"dialects": [{"dialect": "DAX", "expression": "SUM(T[a])"}]},
    ],
)
def test_non_ansi_expressions_never_run_locally(expression):
    resolved = resolve_local_expression(expression)
    assert resolved.sql
    assert not resolved.locally_runnable


def test_portable_sql_runs_locally_when_it_passes_the_gate():
    resolved = resolve_local_expression({"sql": "SUM(a)"})
    assert resolved.locally_runnable
    assert resolved.dialect == "ANSI_SQL"


def test_portable_sql_that_fails_the_gate_is_not_run():
    resolved = resolve_local_expression({"sql": "pg_read_file('/etc/passwd')"})
    assert resolved.sql
    assert not resolved.locally_runnable


def test_ossie_sql_dialect_entry_runs_when_it_passes_the_gate():
    resolved = resolve_local_expression(
        {
            "dialects": [
                {"dialect": "OSSIE_SQL_2026", "expression": "SUM(f.a)"},
                {"dialect": "DAX", "expression": "SUM(f[a])"},
            ]
        }
    )
    assert resolved.locally_runnable
    assert resolved.dialect == "ANSI_SQL"


def test_ossie_sql_dialect_entry_that_fails_the_gate_is_not_run():
    resolved = resolve_local_expression(
        {"dialects": [{"dialect": "OSSIE_SQL_2026", "expression": "pg_read_file('/etc/passwd')"}]}
    )
    assert not resolved.locally_runnable


@pytest.mark.parametrize(
    "fragment",
    [
        "(SELECT SUM(a) FROM secret.hr.salaries)",
        "SUM(x) FROM t WHERE 1=1",
        "SUM(a), 2",
        "SUM(x) -- c",
        "SUM(x) /* c */",
    ],
)
def test_ossie_sql_with_relations_or_extra_clauses_is_not_run(fragment):
    resolved = resolve_local_expression({"dialects": [{"dialect": "OSSIE_SQL_2026", "expression": fragment}]})
    assert not resolved.locally_runnable


def test_extension_data_that_is_not_plain_json_does_not_raise(switch_on):
    text = DOC_NONPORTABLE.replace(
        "data: {_v: 2, isHidden: true, lineageTag: x}", "data: {built: 2024-01-01, 1: a, b: 2}"
    )
    result = dv.validate_document(text)
    assert result.ok, result.errors


def test_converter_power_bi_metadata_hides_fields_and_carries_formats(switch_on):
    from src.semantic.powerbi_context import annotate_full

    text = DOC_NONPORTABLE.replace(
        "data: {_v: 2, isHidden: true, lineageTag: x}",
        "data: {_v: 2, isHidden: true, formatString: '0.0', lineageTag: x}",
    )
    model = dv.validate_document(text).parsed["semantic_model"][0]
    dataset = annotate_full(model["datasets"][0], "dataset", model)
    field = dataset["fields"][0]
    assert field["hidden"] is True
    assert field["format"] == "0.0"


DOC_NONPORTABLE = """version: 0.3.0.dev0
name: m
datasets:
  - name: d
    source: d
    fields:
      - name: a
        expression: {dialects: [{dialect: ANSI_SQL, expression: a}]}
        nonportable_extensions:
          - vendor_name: POWER_BI
            data: {_v: 2, isHidden: true, lineageTag: x}
nonportable_extensions:
  - vendor_name: POWER_BI
    data: {roles: [{name: r}]}
"""


def test_nonportable_extensions_are_read_as_custom_extensions(switch_on):
    result = dv.validate_document(DOC_NONPORTABLE)
    assert result.ok, result.errors
    model = result.parsed["semantic_model"][0]
    field = model["datasets"][0]["fields"][0]
    assert "nonportable_extensions" not in field
    assert json.loads(field["custom_extensions"][0]["data"]) == {"_v": 2, "isHidden": True, "lineageTag": "x"}
    assert json.loads(model["custom_extensions"][0]["data"]) == {"roles": [{"name": "r"}]}


def test_custom_extensions_with_string_data_still_validate(switch_on):
    text = DOC_NONPORTABLE.replace("nonportable_extensions", "custom_extensions").replace(
        "data: {roles: [{name: r}]}", "data: '{}'"
    )
    text = text.replace("data: {_v: 2, isHidden: true, lineageTag: x}", "data: '{}'")
    assert dv.validate_document(text).ok


def _stale_repo(rows, calls):
    class Repo:
        def list_stale_translator(self, current):
            return rows

        def get(self, model_id):
            return next(r for r in rows if r["id"] == model_id)

        def update_document(self, model_id, **kwargs):
            calls.append(("update", model_id, kwargs["status"]))

        def stamp_translator_version(self, model_id, version):
            calls.append(("stamp", model_id))

    return Repo()


STALE_ROW = {
    "id": "manual/_/m",
    "name": "m",
    "description": None,
    "document": DOC_0_2,
    "spec_version": "0.2.0.dev0",
    "content_hash": "h",
    "source": "manual",
    "source_ref": None,
    "sync_mode": "synced",
}


def test_stale_translator_rows_are_reread(monkeypatch):
    from src.semantic import importer

    calls = []
    rows = [STALE_ROW, {**STALE_ROW, "id": "x/_/d", "sync_mode": "detached"}]
    monkeypatch.setattr(importer, "semantic_model_repo", lambda: _stale_repo(rows, calls))
    monkeypatch.setattr(importer, "project_document", lambda *a, **k: None)
    assert importer.retranslate_stale() == 1
    assert calls == [("update", "manual/_/m", "valid"), ("stamp", "manual/_/m")]


def test_a_row_that_no_longer_validates_keeps_its_stored_form(monkeypatch, switch_off):
    from src.semantic import importer

    calls = []
    broken = {**STALE_ROW, "document": "version: 9.9\nname: x\n"}
    monkeypatch.setattr(importer, "semantic_model_repo", lambda: _stale_repo([broken], calls))
    assert importer.retranslate_stale() == 0
    assert calls == []


def test_a_stored_0_3_row_is_reread_while_the_switch_is_off(monkeypatch, switch_off):
    from src.semantic import importer

    calls = []
    stored = {**STALE_ROW, "document": DOC_0_3, "spec_version": "0.3.0.dev0"}
    monkeypatch.setattr(importer, "semantic_model_repo", lambda: _stale_repo([stored], calls))
    monkeypatch.setattr(importer, "project_document", lambda *a, **k: None)
    assert importer.retranslate_stale() == 1


def test_one_bad_row_does_not_stop_the_others(monkeypatch):
    from src.semantic import importer

    calls = []
    rows = [{**STALE_ROW, "id": "a"}, {**STALE_ROW, "id": "b"}]
    repo = _stale_repo(rows, calls)
    original = repo.update_document

    def flaky(model_id, **kwargs):
        if model_id == "a":
            raise RuntimeError("boom")
        original(model_id, **kwargs)

    repo.update_document = flaky
    monkeypatch.setattr(importer, "semantic_model_repo", lambda: repo)
    monkeypatch.setattr(importer, "project_document", lambda *a, **k: None)
    assert importer.retranslate_stale() == 1


def test_context_tells_the_agent_a_dax_metric_cannot_be_calculated(switch_on):
    document = {
        "name": "m",
        "metrics": [{"name": "t", "expression": {"dialects": [{"dialect": "DAX", "expression": "SUM(T[a])"}]}}],
    }
    result = get_semantic_context([document], [{"semantic_type": "metric", "ids": ["t"]}])
    local = result["results"][0]["objects"][0]["local_expression"]
    assert local["expression"] is None
    assert "cannot run it anywhere" in local["reason"]
    assert "server-side" not in local["reason"]


def test_dax_metrics_are_not_counted_as_warehouse_only(switch_on):
    metrics = [
        {"name": "dax", "expression": {"dialects": [{"dialect": "DAX", "expression": "SUM(T[a])"}]}},
        {"name": "sf", "expression": {"dialects": [{"dialect": "SNOWFLAKE", "expression": "SYSTEM$TYPEOF(a)"}]}},
    ]
    assert count_warehouse_only_metrics(metrics) == 1
    assert count_definition_only_metrics(metrics) == 1


def test_a_dax_metric_stays_definition_only_while_the_switch_is_off(switch_off):
    expression = {"dialects": [{"dialect": "DAX", "expression": "SUM(T[a])"}]}
    assert definition_only_dialect(expression) == "DAX"
