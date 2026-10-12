from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.pbi_access_inventory import (
    AUDIENCES_NOT_EXPOSED,
    Redactor,
    main,
    normalize_dax,
    read_credentials,
    recover_sources,
    render_text,
    source_table_name,
)

FIXTURE = Path(__file__).parent / "fixtures" / "pbi_scan_raw.json"


def test_normalize_dax_groups_literal_variants_and_keeps_names():
    west = normalize_dax('[Region] = "West"')
    east = normalize_dax('[Region]   =   "East"')
    other_column = normalize_dax('[Country] = "West"')
    assert west["pattern"] == east["pattern"] == "[Region] = <s>"
    assert other_column["pattern"] != west["pattern"]
    assert other_column["shape"] == west["shape"] == "[<c>] = <s>"
    assert west["dynamic"] is False


def test_normalize_dax_detects_dynamic_filters_and_folds_lists():
    dynamic = normalize_dax("'Access'[UserEmail] = userprincipalname()")
    assert dynamic["pattern"] == "'Access'[UserEmail] = USERPRINCIPALNAME()"
    assert dynamic["dynamic"] is True
    assert dynamic["functions"] == ["USERPRINCIPALNAME"]
    listed = normalize_dax('[Region] IN {"North", "South", "East"} && [Year] >= 2020')
    assert listed["pattern"] == "[Region] IN {<s>, ...} && [Year] >= <n>"
    assert listed["dynamic"] is False


def test_recover_sources_reads_navigation_steps_and_shared_expressions():
    snowflake = recover_sources(
        'let\n Source = Snowflake.Databases("acct.example.com", "WH"),\n'
        ' DB = Source{[Name="SALES", Kind="Database"]}[Data],\n'
        ' T = DB{[Name="FACT", Kind="Table"]}[Data]\nin T'
    )
    assert snowflake[0]["connector"] == "Snowflake.Databases"
    assert snowflake[0]["server"] == "acct.example.com"
    assert snowflake[0]["item"] == "FACT"
    shared = {"Warehouse": 'let Source = Sql.Database("db.example.com", "DWH") in Source'}
    via_shared = recover_sources(
        'let\n Source = Warehouse,\n T = Source{[Schema="security", Item="access"]}[Data]\nin T', shared
    )
    assert via_shared[0]["via_shared_expression"] == "Warehouse"
    assert via_shared[0]["database"] == "DWH"
    assert source_table_name(via_shared[0]) == "security.access"
    native = recover_sources(
        'let Source = Sql.Database("db.example.com", "DWH"), '
        'Q = Value.NativeQuery(Source, "select * from crm.accounts a join crm.owners o on o.id = a.owner_id") in Q'
    )
    assert source_table_name(native[0]) == "crm.accounts, crm.owners"
    assert recover_sources("let Source = List.Dates(#date(2020,1,1), 10, #duration(1,0,0,0)) in Source") == []


def test_hostile_expressions_finish_and_do_not_crash():
    quotes = "let Source = Sql.Database(" + '"' * 20000
    assert recover_sources(quotes)[0]["connector"] == "Sql.Database"
    unterminated = 'let Source = Sql.Database("a", "b"), T = Source{[Schema="s", Item="t"' + "x" * 20000
    assert recover_sources(unterminated)[0]["server"] == "a"
    identifiers = "a" * 50000 + " = " + "b." * 20000
    assert normalize_dax(identifiers)["functions"] == []
    assert "<s>" in normalize_dax("[x] = " + '"' * 30001)["pattern"]
    assert "<email>" in Redactor(True).expression('[m] = "' + "a." * 30000 + 'a@example.com"')


def test_replay_inventory_counts_patterns_and_redacts_principals(tmp_path):
    out = tmp_path / "inventory.json"
    assert main(["--from-raw", str(FIXTURE), "--json", str(out), "--quiet"]) == 0
    inventory = json.loads(out.read_text())
    summary = inventory["summary"]
    assert summary["datasets"] == 3
    assert summary["datasets_with_rls"] == 3
    assert summary["filters"] == 6
    assert summary["distinct_patterns"] == 4
    assert summary["distinct_shapes"] == 3
    assert summary["dynamic_patterns"] == 2
    top = inventory["filter_patterns"][0]
    assert top["pattern"] == "[Region] = <s>"
    assert top["count"] == 3
    assert {u["dataset_name"] for u in top["uses"]} == {"Sales Model", "Ledger (not refreshed)"}
    sales = inventory["workspaces"][0]["datasets"][0]
    assert sales["apps"] == [{"id": "eeeeeeee-0000-4000-8000-000000000001", "name": "Sales App"}]
    assert sales["tables"][0]["source_tables"] == ["PUBLIC.FACT_SALES"]
    assert sales["tables"][1]["source_tables"] == ["security.region_access"]
    assert sales["tables"][2]["source_tables"] == []
    assert sales["datasources"][0]["server"] == "warehouse.example.com"
    assert inventory["apps"][0]["app_audiences"] == AUDIENCES_NOT_EXPOSED
    assert inventory["apps"][0]["users_status"] == "listed"
    assert summary["datasets_without_schema"] == {
        "Unsupported request. Dataset was not refreshed since the setting was enabled.": 1
    }
    serialized = out.read_text()
    assert "@example.com" not in serialized
    assert sales["roles"][0]["members"][0]["id"] == "88888888-0000-4000-8000-000000000001"
    assert sales["roles"][0]["members"][0]["name"].startswith("h:")
    assert render_text(inventory).count("\n") > 10


def test_no_redact_keeps_principals_and_filter_literals(tmp_path):
    out = tmp_path / "inventory.json"
    assert main(["--from-raw", str(FIXTURE), "--json", str(out), "--no-redact", "--quiet"]) == 0
    inventory = json.loads(out.read_text())
    assert inventory["redacted"] is False
    accounts = inventory["workspaces"][0]["datasets"][1]
    assert accounts["roles"][0]["members"][0]["name"] == "account-managers@example.com"
    assert "vip.manager@example.com" in accounts["roles"][0]["table_filters"][1]["expression"]


def test_missing_credentials_refuse_without_a_terminal():
    def no_prompt(label: str) -> str:
        raise SystemExit(2)

    with pytest.raises(SystemExit) as exc:
        read_credentials({"PBI_TENANT_ID": "t", "PBI_CLIENT_ID": "c"}, no_prompt, no_prompt)
    assert exc.value.code == 2
    tenant, client, secret = read_credentials(
        {"PBI_TENANT_ID": " t ", "PBI_CLIENT_ID": "c", "PBI_CLIENT_SECRET": "s"}, no_prompt, no_prompt
    )
    assert (tenant, client, secret) == ("t", "c", "s")
