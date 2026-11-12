from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.pbi_access_inventory import (
    AUDIENCES_NOT_EXPOSED,
    Redactor,
    fetch_app_users,
    main,
    normalize_dax,
    read_credentials,
    recover_sources,
    render_text,
    scrub_connection_secrets,
    source_table_name,
    source_table_names,
)

FIXTURE = Path(__file__).parent / "fixtures" / "pbi_scan_raw.json"


def test_normalize_dax_groups_literal_variants_and_keeps_names():
    west = normalize_dax('[Region]="West"')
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
    listed = normalize_dax('[Region] IN {"North", "South", "East"} && [Year]>=2020')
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
    assert snowflake[0]["warehouse"] == "WH"
    assert snowflake[0]["database"] == "SALES"
    parameters = {"Account": '"acct.example.com" meta [IsParameterQuery=true, Type="Text"]', "Db": '"SALES" meta [x=1]'}
    parameterized = recover_sources(
        'let Source = Snowflake.Databases(Account, "WH", [Implementation="2.0"]),\n'
        ' D = Source{[Name=Db, Kind="Database"]}[Data],\n'
        ' /* S = Source{[Name="OLD", Kind="Schema"]}[Data], Old = Snowflake.Databases("x", "y"), */\n'
        ' S = D{[Name=#"Db", Kind="Schema"]}[Data], // trailing note\n'
        ' T = S{[Name="FACT", Kind="Table"]}[Data]\nin T',
        parameters,
    )
    assert len(parameterized) == 1
    assert parameterized[0]["server"] == "acct.example.com"
    assert source_table_name(parameterized[0]) == "SALES.FACT"
    assert parameterized[0]["database"] == "SALES"
    native_query = recover_sources(
        'let Source = Value.NativeQuery(Snowflake.Databases("acct", "WH"){[Name="SALES"]}[Data], '
        '"SELECT *#(lf)FROM#(tab)SALES.PUBLIC.ORDERS#(cr,lf)WHERE 1 = 1", null, [EnableFolding=true]) in Source'
    )
    assert native_query[0]["database"] == "SALES"
    assert source_table_names(native_query[0]) == ["SALES.PUBLIC.ORDERS"]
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
    combined = recover_sources(
        'let Source = Sql.Database("db.example.com", "DWH"), '
        'A = Source{[Schema="raw", Item="staging"]}[Data], B = Source{[Schema="dim", Item="customer"]}[Data], '
        'Q = Value.NativeQuery(Source, "select * from public.final") in Q'
    )
    assert sorted(name for source in combined for name in source_table_names(source)) == [
        "dim.customer",
        "public.final",
        "public.final",
        "raw.staging",
    ]
    scrubbed = recover_sources('let Source = Odbc.DataSource("dsn=wh;uid=svc;pwd=hunter2", [Query="x"]) in Source')
    assert scrubbed[0]["server"] == "dsn=wh;uid=svc;pwd=<redacted>"
    assert scrub_connection_secrets("https://api.example.com/data?sig=abc") == "https://api.example.com/data?<redacted>"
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
    assert [t["source_status"] for t in sales["tables"]] == ["resolved", "resolved", "no_connector"]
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


def test_app_users_fetch_requested_workspaces_first_and_flag_bad_payloads():
    class FakeApi:
        def __init__(self):
            self.paths = []

        def get(self, path, params=None):
            self.paths.append(path)
            return {"value": "not-a-list"} if path.endswith("/bad/users") else {"value": [{"identifier": "g"}]}

    api = FakeApi()
    apps = [
        {"id": "other", "workspaceId": "w1"},
        {"id": "bad", "workspaceId": "w2"},
        {"id": "mine", "workspaceId": "w2"},
    ]
    users = fetch_app_users(api, apps, 2, {"w2"})  # type: ignore[arg-type]
    assert api.paths == ["admin/apps/bad/users", "admin/apps/mine/users"]
    assert users["other"] == {"status": "skipped_rate_limit"}
    assert users["bad"] == {"status": "invalid_response"}
    assert users["mine"]["status"] == "listed"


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
