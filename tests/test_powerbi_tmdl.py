from __future__ import annotations

import json
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from src.semantic import document_validation as dv
from src.semantic.adapters.powerbi_tmdl import PowerBiTmdlAdapter
from src.semantic.powerbi_links import propose_links
from src.semantic.powerbi_tmdl import parse_tmdl, tmdl_models, tmdl_nodes_to_tmsl
from src.semantic.powerbi_tmsl import PowerBiModelError, convert_tmsl

ROOT = Path(__file__).parent / "fixtures" / "powerbi" / "retail_tmdl"


def _files(root: Path = ROOT) -> list[tuple[str, str]]:
    return [(p.relative_to(root).as_posix(), p.read_text()) for p in sorted(root.rglob("*.tmdl"))]


@pytest.fixture
def switch_on():
    with patch.object(dv, "ossie_0_3_enabled", lambda: True):
        yield


@pytest.fixture
def tmsl():
    (model,) = tmdl_models(_files())
    return model.tmsl["model"]


def _table(tmsl, name):
    return next(t for t in tmsl["tables"] if t["name"] == name)


def test_model_is_named_after_its_folder():
    (model,) = tmdl_models(_files())
    assert model.name == "retail"
    assert model.tmsl["name"] == "retail"


def test_measures_in_every_tmdl_form(tmsl):
    sales = _table(tmsl, "Sales")
    by_name = {m["name"]: m for m in sales["measures"]}
    assert by_name["Sales Amount"]["expression"] == "SUM(Sales[Amount])"
    assert by_name["Sales Amount"]["formatString"] == "#,0"
    assert by_name["Sales Amount"]["description"] == "Total sold amount."
    assert by_name["Sales LY"]["expression"].startswith("CALCULATE (")
    assert "DATEADD" in by_name["Sales LY"]["expression"]
    assert by_name["Sales LY"]["isHidden"] is True
    assert by_name["Margin Pct"]["expression"] == "DIVIDE ( [Margin], [Sales Amount] )"


def test_columns_calculated_columns_and_sort_by(tmsl):
    sales = _table(tmsl, "Sales")
    columns = {c["name"]: c for c in sales["columns"]}
    assert columns["Amount"]["sourceColumn"] == "AMOUNT"
    assert columns["DateKey"]["isHidden"] is True
    assert columns["DateKey"]["sortByColumn"] == "Amount"
    assert columns["Net"]["type"] == "calculated"
    assert columns["Net"]["expression"] == "[Amount] * 0.8"
    assert _table(tmsl, "Calendar")["columns"][0]["isKey"] is True


def test_relationships_keep_direction_activity_and_cardinality(tmsl):
    by_id = {r["name"][-1]: r for r in tmsl["relationships"]}
    assert (by_id["1"]["fromTable"], by_id["1"]["fromColumn"]) == ("Sales", "DateKey")
    assert (by_id["2"]["toTable"], by_id["2"]["toColumn"]) == ("Product Group", "Product Key")
    assert by_id["2"]["crossFilteringBehavior"] == "bothDirections"
    assert by_id["3"]["isActive"] is False
    assert (by_id["4"]["fromCardinality"], by_id["4"]["toCardinality"]) == ("many", "many")


def test_roles_hierarchies_expressions_cultures_and_partitions(tmsl):
    (role,) = tmsl["roles"]
    assert role["name"] == "Regional"
    assert "USERPRINCIPALNAME" in role["tablePermissions"][0]["filterExpression"]
    assert [lv["column"] for lv in _table(tmsl, "Calendar")["hierarchies"][0]["levels"]] == ["Year", "Month"]
    assert {e["name"] for e in tmsl["expressions"]} == {"Server", "Db"}
    assert tmsl["cultures"] == [{"name": "cs-CZ"}]
    assert "FCT_SALES" in _table(tmsl, "Sales")["partitions"][0]["source"]["expression"]
    entity = _table(tmsl, "Product Group")["partitions"][0]["source"]
    assert (entity["type"], entity["schemaName"], entity["entityName"]) == ("entity", "MART", "DIM_PRODUCT_GROUP")


def test_document_matches_what_the_bim_converter_builds(tmsl):
    result = convert_tmsl(json.dumps({"name": "retail", "model": tmsl}))
    doc = result.document
    assert sorted(d["name"] for d in doc["datasets"]) == ["Calendar", "Product Group", "Sales"]
    assert {m["name"] for m in doc["metrics"]} == {"Sales Amount", "Sales LY", "Margin Pct"}
    assert len(doc["relationships"]) == 2
    assert any("inactive" in n for n in result.notes)
    assert any("many_to_many" in n for n in result.notes)
    stash = json.loads(doc["custom_extensions"][0]["data"])["powerbi"]
    assert stash["roles"][0]["name"] == "Regional"


def test_adapter_documents_validate_as_ossie_0_3(switch_on):
    documents = PowerBiTmdlAdapter().extract({"files": _files()})
    assert len(documents) == 1
    result = dv.validate_document(documents[0])
    assert result.ok, result.errors
    model = result.parsed["semantic_model"][0]
    assert all(m["expression"]["dialects"][0]["dialect"] == "DAX" for m in model["metrics"])


def test_adapter_refuses_while_the_switch_is_off():
    with patch.object(dv, "ossie_0_3_enabled", lambda: False), pytest.raises(ValueError, match="switched off"):
        PowerBiTmdlAdapter().extract({"files": _files()})


def test_adapter_reads_files_given_as_a_mapping(switch_on):
    documents = PowerBiTmdlAdapter().extract({"files": dict(_files())})
    assert yaml.safe_load(documents[0])["name"] == "retail"


def test_adapter_without_tmdl_files_says_so(switch_on):
    with pytest.raises(ValueError, match="no .tmdl model"):
        PowerBiTmdlAdapter().extract({"files": []})


def test_two_models_in_one_repo_become_two_documents(switch_on, tmp_path):
    for name in ("sales", "finance"):
        shutil.copytree(ROOT / "retail.SemanticModel", tmp_path / "src" / name / f"{name}.SemanticModel")
    documents = PowerBiTmdlAdapter().extract({"files": _files(tmp_path)})
    assert sorted(yaml.safe_load(d)["name"] for d in documents) == ["finance", "sales"]


def test_the_warehouse_table_of_each_dataset_is_recovered(switch_on):
    doc = yaml.safe_load(PowerBiTmdlAdapter().extract({"files": _files()})[0])
    proposals = {p["dataset"]: p for p in propose_links(doc, [])}
    assert [c["table"] for c in proposals["Sales"]["candidates"]] == ["FCT_SALES"]
    assert [c["table"] for c in proposals["Product Group"]["candidates"]] == ["MART.DIM_PRODUCT_GROUP"]


def test_git_source_reads_the_tmdl_files_of_a_clone(switch_on):
    from src.semantic import transports

    def fake_clone(*, dest, **_kwargs):
        shutil.copytree(ROOT, dest)
        return dest

    source = {
        "id": "s1",
        "kind": "git",
        "adapter": "powerbi_tmdl",
        "config": {"repo_url": "https://git.example.com/pbip.git"},
    }
    with (
        patch.object(transports, "_clone", fake_clone),
        patch.object(transports, "validate_git_config"),
        patch.object(transports, "stored_token", lambda _id: None),
    ):
        documents = transports.load_documents(source)
    assert [yaml.safe_load(d)["name"] for d in documents] == ["retail"]


def test_upload_source_reads_files_from_its_config(switch_on):
    from src.semantic import transports

    source = {"id": "s2", "kind": "upload", "adapter": "powerbi_tmdl", "config": {"files": dict(_files())}}
    assert len(transports.load_documents(source)) == 1


@pytest.mark.parametrize(
    "text, expected",
    [
        ("table T\n\tmeasure M = 1\n\t\tisHidden\n", True),
        ("table T\n\tmeasure M = 1\n\t\tisHidden: false\n", False),
    ],
)
def test_boolean_property_forms(text, expected):
    (table,) = parse_tmdl(text)
    assert table.children[0].props["isHidden"] is expected


def test_space_indented_and_bom_files_keep_their_members():
    text = "﻿table Sales\n  column Amount\n    dataType: double\n  measure Total = SUM(Sales[Amount])\n"
    tmsl = tmdl_nodes_to_tmsl(parse_tmdl(text), "m")
    table = tmsl["model"]["tables"][0]
    assert [c["name"] for c in table["columns"]] == ["Amount"]
    assert [m["name"] for m in table["measures"]] == ["Total"]


def test_a_member_outside_a_table_is_refused_not_dropped():
    files = [("m.SemanticModel/definition/tables/t.tmdl", "table T\ncolumn A\n")]
    with pytest.raises(PowerBiModelError, match="indentation"):
        tmdl_models(files)
