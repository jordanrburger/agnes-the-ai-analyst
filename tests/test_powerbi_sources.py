from __future__ import annotations

from pathlib import Path

import pytest

from scripts import pbi_access_inventory as script
from src.semantic import powerbi_sources as server
from src.semantic.powerbi_links import (
    CONNECTOR_WITHOUT_TABLE,
    NO_CONNECTOR,
    NO_EXPRESSION,
    RESOLVED,
    SCHEMA_AND_TABLE,
    TABLE_NAME,
    propose_links,
)
from src.semantic.powerbi_tmsl import convert_tmsl

MODEL = (Path(__file__).parent / "fixtures" / "powerbi" / "retail_model.bim").read_text()

EXPRESSIONS = [
    'let Source = Sql.Database("srv", "retail"), T = Source{[Schema="dbo",Item="sales"]}[Data] in T',
    (
        'let Source = Snowflake.Databases("acme.snowflakecomputing.com","WH"), D = Source{[Name="DB",Kind="Database"]}[Data], '
        'S = D{[Name="PUBLIC",Kind="Schema"]}[Data], T = S{[Name="ORDERS",Kind="Table"]}[Data] in T'
    ),
    'let Source = Sql.Database("srv", "db", [Query="select * from dbo.a join dbo.b on 1=1"]) in Source',
    "let x = 1 in x",
    "",
]


@pytest.mark.parametrize("expression", EXPRESSIONS)
def test_server_copy_gives_the_same_answer_as_the_standalone_script(expression):
    assert server.recover_sources(expression) == script.recover_sources(expression)


def test_secrets_are_scrubbed_the_same_way():
    value = "Server=a;Password=hunter2;x=1 https://h/p?sig=abc"
    assert server.scrub_connection_secrets(value) == script.scrub_connection_secrets(value)


REGISTRY = [
    {"id": "orders", "name": "orders", "bucket": "PUBLIC", "source_table": "ORDERS"},
    {"id": "customer_tbl", "name": "customer", "bucket": "PUBLIC", "source_table": "CUSTOMER"},
    {"id": "other", "name": "other", "bucket": "RAW", "source_table": "CUSTOMER"},
]


def _proposals():
    return {p["dataset"]: p for p in propose_links(convert_tmsl(MODEL).document, REGISTRY)}


def test_entity_partition_is_matched_on_schema_and_table():
    customer = _proposals()["Customer"]
    assert customer["status"] == RESOLVED
    assert customer["candidates"][0]["table"] == "PUBLIC.CUSTOMER"
    assert customer["matches"] == [{"table_id": "customer_tbl", "matched_by": SCHEMA_AND_TABLE}]


def test_a_table_in_another_schema_is_not_offered():
    assert all(m["table_id"] != "other" for m in _proposals()["Customer"]["matches"])


def test_m_partition_without_navigation_names_the_connector_but_no_table():
    sales = _proposals()["Sales"]
    assert sales["status"] == CONNECTOR_WITHOUT_TABLE
    assert sales["candidates"] == [] and sales["matches"] == []


def test_dataset_without_partitions_has_no_expression():
    document = convert_tmsl(MODEL).document
    for dataset in document["datasets"]:
        dataset.pop("custom_extensions", None)
    assert {p["status"] for p in propose_links(document, REGISTRY)} == {NO_EXPRESSION}


def test_calculated_partition_has_no_connector():
    import json

    document = convert_tmsl(MODEL).document
    stash = {
        "_v": 1,
        "powerbi": {"partitions": [{"name": "c", "source": {"type": "calculated", "expression": "ROW()"}}]},
    }
    document["datasets"][0]["custom_extensions"] = [{"vendor_name": "AGNES", "data": json.dumps(stash)}]
    assert propose_links(document, REGISTRY)[0]["status"] == NO_CONNECTOR


def test_navigation_on_a_snowflake_partition_resolves_and_matches():
    import json

    document = convert_tmsl(MODEL).document
    partition = {"name": "o", "source": {"type": "m", "expression": EXPRESSIONS[1]}}
    stash = {"_v": 1, "powerbi": {"partitions": [partition]}}
    document["datasets"][0]["custom_extensions"] = [{"vendor_name": "AGNES", "data": json.dumps(stash)}]
    first = propose_links(document, REGISTRY)[0]
    assert first["status"] == RESOLVED
    assert first["matches"] == [{"table_id": "orders", "matched_by": SCHEMA_AND_TABLE}]


def test_a_bare_table_name_is_a_weaker_match():
    from src.semantic.powerbi_links import matches_for

    found = matches_for([{"table": "orders"}], REGISTRY)
    assert found == [{"table_id": "orders", "matched_by": TABLE_NAME}]
