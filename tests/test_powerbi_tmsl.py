from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from src.semantic import document_validation as dv
from src.semantic.dialect import definition_only_dialect
from src.semantic.powerbi_tmsl import PowerBiModelError, convert_tmsl

FIXTURE = Path(__file__).parent / "fixtures" / "powerbi" / "retail_model.bim"


@pytest.fixture(autouse=True)
def definition_only_on():
    with (
        patch("src.semantic.dialect.definition_only_enabled", return_value=True),
        patch("src.semantic.projection.definition_only_enabled", return_value=True),
    ):
        yield


@pytest.fixture(scope="module")
def result():
    return convert_tmsl(FIXTURE.read_text())


def _stash(obj: dict) -> dict:
    return json.loads(obj["custom_extensions"][0]["data"])


def _by_name(items: list[dict]) -> dict:
    return {item["name"]: item for item in items}


def test_document_is_valid_ossie_0_3(result):
    with patch.object(dv, "ossie_0_3_enabled", return_value=True):
        validated = dv.validate_document(result.to_yaml())
    assert validated.ok, validated.errors
    assert validated.spec_version == "0.3.0.dev0"


def test_only_describable_tables_become_datasets(result):
    doc = result.document
    assert [d["name"] for d in doc["datasets"]] == ["Sales", "Customer"]
    stash = json.loads(doc["custom_extensions"][0]["data"])["powerbi"]
    excluded = {e["name"]: e["reason"] for e in stash["excluded_tables"]}
    assert excluded == {
        "LocalDateTable_1a2b": "auto_date_table",
        "Staging": "private",
        "Time Intelligence": "calculation_group",
    }


def test_dataset_source_is_never_guessed_from_power_query(result):
    sources = {d["name"]: d["source"] for d in result.document["datasets"]}
    assert sources == {"Sales": "powerbi:Sales", "Customer": "powerbi:Customer"}
    sales = _by_name(result.document["datasets"])["Sales"]
    partitions = _stash(sales)["powerbi"]["partitions"]
    assert "Snowflake.Databases" in partitions[0]["source"]["expression"]


def test_columns_keep_type_hidden_state_and_formats(result):
    fields = _by_name(_by_name(result.document["datasets"])["Sales"]["fields"])
    assert "RowNumber-2662979B" not in fields
    assert fields["Amount"]["datatype"] == "Decimal"
    assert fields["Amount"]["expression"]["dialects"][0] == {"dialect": "ANSI_SQL", "expression": '"AMOUNT"'}
    assert _stash(fields["Amount"])["powerbi"]["formatString"] == "#,0.00"
    assert _stash(fields["SalesKey"])["powerbi"]["isHidden"] is True
    assert fields["OrderDate"]["dimension"] == {"is_time": True}
    assert fields["AmountWithTax"]["expression"]["dialects"][0]["dialect"] == "DAX"


def test_measures_are_dax_definitions_bound_to_their_table(result):
    metrics = _by_name(result.document["metrics"])
    assert set(metrics) == {"Total Sales", "Margin", "Placeholder"}
    assert metrics["Margin"]["expression"]["dialects"][0]["expression"].startswith("DIVIDE(\n")
    stash = _stash(metrics["Total Sales"])
    assert stash["dataset"] == "Sales"
    assert stash["powerbi"]["kpi"] == {"targetExpression": "1000"}
    assert all(definition_only_dialect(m["expression"]) == "DAX" for m in metrics.values())


def test_only_active_one_to_many_relationships_are_joins(result):
    relationships = result.document["relationships"]
    assert [(r["name"], r["from"], r["to"]) for r in relationships] == [("sales-customer", "Sales", "Customer")]
    assert _stash(relationships[0])["powerbi"]["crossFilteringBehavior"] == "bothDirections"
    stash = json.loads(result.document["custom_extensions"][0]["data"])["powerbi"]
    assert {r["name"]: r["reason"] for r in stash["relationships_not_modelled"]} == {
        "sales-ship": "inactive",
        "mn": "many_to_many",
    }


def test_row_level_security_and_the_rest_are_kept_for_later(result):
    stash = json.loads(result.document["custom_extensions"][0]["data"])["powerbi"]
    role = stash["roles"][0]
    assert role["name"] == "Regional Manager"
    assert role["tablePermissions"][0]["filterExpression"] == "[Region] = USERPRINCIPALNAME()"
    assert stash["perspectives"][0]["name"] == "Finance"
    assert stash["cultures"] == ["cs-CZ"]
    assert stash["expressions"][0]["name"] == "ServerName"


def test_unusable_measures_are_reported_not_hidden(result):
    assert any("'Empty'" in note and "skipped" in note for note in result.notes)
    assert any("'sales-ship'" in note and "inactive" in note for note in result.notes)


@pytest.mark.parametrize("text", ["not json", "[]", '{"name": "x"}', '{"model": {"tables": []}}'])
def test_unreadable_models_are_refused_with_a_reason(text):
    with pytest.raises(PowerBiModelError):
        convert_tmsl(text)


def test_model_wrapped_in_a_tmsl_command_is_read():
    wrapped = json.dumps(
        {"createOrReplace": {"database": {"name": "W", "model": json.loads(FIXTURE.read_text())["model"]}}}
    )
    assert convert_tmsl(wrapped).document["name"] == "W"


def test_adapter_refuses_while_the_switch_is_off():
    from src.semantic.adapters.powerbi_tmsl import PowerBiTmslAdapter

    with patch("app.switches.switch_value", return_value=False), pytest.raises(ValueError, match="switched off"):
        PowerBiTmslAdapter().extract({"documents": [FIXTURE.read_text()]})


def test_adapter_returns_yaml_documents_while_the_switch_is_on():
    from src.semantic.adapters.powerbi_tmsl import PowerBiTmslAdapter

    with patch("app.switches.switch_value", return_value=True):
        documents = PowerBiTmslAdapter().extract({"documents": [FIXTURE.read_text()]})
    assert len(documents) == 1 and documents[0].startswith("version: 0.3.0.dev0")


def test_adapter_names_the_model_that_cannot_be_read():
    from src.semantic.adapters.powerbi_tmsl import PowerBiTmslAdapter

    with patch("app.switches.switch_value", return_value=True), pytest.raises(ValueError, match="Power BI model 2"):
        PowerBiTmslAdapter().extract({"documents": [FIXTURE.read_text(), "not json"]})


def _context(document: dict, semantic_type: str, ids: list[str] | None = None) -> dict:
    from src.semantic_context import get_semantic_context

    selection: dict = {"semantic_type": semantic_type}
    if ids:
        selection["ids"] = ids
    return get_semantic_context([document], [selection])["results"][0]


def _with_hidden_margin(document: dict) -> dict:
    import copy

    hidden = copy.deepcopy(document)
    for metric in hidden["metrics"]:
        if metric["name"] == "Margin":
            metric["custom_extensions"] = [
                {
                    "vendor_name": "AGNES",
                    "data": json.dumps({"_v": 1, "dataset": "Sales", "powerbi": {"isHidden": True}}),
                }
            ]
    return hidden


def test_listing_leaves_hidden_metrics_out_and_says_so(result):
    listed = _context(_with_hidden_margin(result.document), "metric")
    assert {o["name"] for o in listed["objects"]} == {"Total Sales", "Placeholder"}
    assert listed["hidden_omitted"] == 1


def test_asking_for_a_hidden_metric_by_name_still_returns_it(result):
    asked = _context(_with_hidden_margin(result.document), "metric", ["Margin"])
    assert asked["objects"][0]["hidden"] is True
    assert "hidden_omitted" not in asked


def test_dataset_detail_carries_formats_hidden_fields_and_unusable_joins(result):
    sales = _context(result.document, "dataset", ["Sales"])["objects"][0]
    fields = {f["name"]: f for f in sales["fields"]}
    assert fields["Amount"]["format"] == "#,0.00"
    assert fields["SalesKey"]["hidden"] is True
    assert any("inactive relationship Sales.OrderDate -> Customer.CustomerKey" in n for n in sales["not_joinable"])
    assert any("many to many" in n for n in sales["not_joinable"])


def test_metric_detail_carries_its_format(result):
    detail = _context(result.document, "metric", ["Total Sales"])["objects"][0]
    assert detail["format"] == "#,0"
    assert "cannot run it anywhere" in detail["local_expression"]["reason"]


def test_import_notes_list_what_the_import_left_out(result):
    from src.semantic.powerbi_context import import_notes

    notes = import_notes(result.document)
    assert any("has no expression" in n for n in notes)
    assert any("inactive" in n for n in notes)
    assert any("many to many" in n for n in notes)
