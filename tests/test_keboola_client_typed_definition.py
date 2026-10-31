"""Column types of a typed Keboola table come from the native definition."""

from unittest.mock import MagicMock

import pyarrow as pa
import pytest

pytest.importorskip("kbcstorage")

from connectors.keboola.client import KeboolaClient  # noqa: E402


@pytest.fixture(autouse=True)
def _native_definition_on(monkeypatch):
    monkeypatch.setattr("connectors.keboola.client.native_definition_enabled", lambda: True)


def _client(tmp_path, monkeypatch, table_detail):
    monkeypatch.setattr(KeboolaClient, "__init__", lambda self, **kw: None)
    client = KeboolaClient()
    client.client = MagicMock()
    client.client.tables.detail.return_value = table_detail
    client.metadata_cache = {}
    client.metadata_cache_path = tmp_path / "meta.json"
    return client


def _entry(key, value, provider="storage"):
    return {"provider": provider, "key": key, "value": value}


TYPED_AFTER_SWAP = {
    "id": "in.c-x.t",
    "name": "t",
    "bucket": {"id": "in.c-x"},
    "columns": ["id", "amount", "created"],
    "isTyped": True,
    "definition": {
        "columns": [
            {"name": "id", "basetype": "INTEGER", "definition": {"type": "NUMBER", "length": "38,0"}},
            {"name": "amount", "basetype": "NUMERIC", "definition": {"type": "NUMBER", "length": "19,4"}},
            {"name": "created", "basetype": "DATE", "definition": []},
        ]
    },
    "columnMetadata": {
        "id": [_entry("KBC.datatype.basetype", "STRING")],
        "amount": [_entry("KBC.datatype.basetype", "STRING")],
        "created": [_entry("KBC.datatype.basetype", "STRING")],
    },
}


def test_typed_table_types_come_from_definition_not_stale_metadata(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, TYPED_AFTER_SWAP)

    schema = client.get_pyarrow_schema("in.c-x.t")

    assert schema.field("id").type == pa.int64()
    assert schema.field("amount").type == pa.decimal128(19, 4)
    assert schema.field("created").type == pa.date32()
    assert client.get_date_columns("in.c-x.t") == ["created"]
    assert client.get_table_metadata("in.c-x.t")["is_typed"] is True


def test_non_typed_table_keeps_column_metadata_types(tmp_path, monkeypatch):
    detail = {
        "id": "in.c-x.t",
        "name": "t",
        "bucket": {"id": "in.c-x"},
        "columns": ["id"],
        "isTyped": False,
        "definition": {"columns": [{"name": "id", "definition": []}]},
        "columnMetadata": {"id": [_entry("KBC.datatype.basetype", "INTEGER")]},
    }
    client = _client(tmp_path, monkeypatch, detail)

    schema = client.get_pyarrow_schema("in.c-x.t")

    assert schema.field("id").type == pa.int64()
    assert client.get_table_metadata("in.c-x.t")["is_typed"] is False


def test_typed_alias_without_own_definition_reads_the_source_definition(tmp_path, monkeypatch):
    detail = {
        "id": "in.c-x.alias",
        "name": "alias",
        "bucket": {"id": "in.c-x"},
        "columns": ["id"],
        "isTyped": True,
        "isAlias": True,
        "definition": [],
        "columnMetadata": {},
        "sourceTable": {
            "definition": {"columns": [{"name": "id", "basetype": "INTEGER", "definition": {"type": "NUMBER"}}]},
            "columnMetadata": {"id": [_entry("KBC.datatype.basetype", "STRING")]},
        },
    }
    client = _client(tmp_path, monkeypatch, detail)

    schema = client.get_pyarrow_schema("in.c-x.alias")

    assert schema.field("id").type == pa.int64()


def test_typed_table_without_definition_columns_has_no_schema(tmp_path, monkeypatch):
    detail = {
        "id": "in.c-x.t",
        "name": "t",
        "bucket": {"id": "in.c-x"},
        "columns": ["id"],
        "isTyped": True,
        "definition": [],
        "columnMetadata": {"id": [_entry("KBC.datatype.basetype", "INTEGER")]},
    }
    client = _client(tmp_path, monkeypatch, detail)

    assert client.get_pyarrow_schema("in.c-x.t") is None


def test_typed_table_keeps_column_metadata_types_while_the_switch_is_off(tmp_path, monkeypatch):
    monkeypatch.setattr("connectors.keboola.client.native_definition_enabled", lambda: False)
    client = _client(tmp_path, monkeypatch, TYPED_AFTER_SWAP)

    schema = client.get_pyarrow_schema("in.c-x.t")

    assert schema.field("id").type == pa.string()
    assert client.get_table_metadata("in.c-x.t")["native_definition"] is False


def test_cached_metadata_is_refreshed_when_the_switch_changes(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, TYPED_AFTER_SWAP)
    client.get_table_metadata("in.c-x.t")
    monkeypatch.setattr("connectors.keboola.client.native_definition_enabled", lambda: False)

    metadata = client.get_table_metadata("in.c-x.t")

    assert metadata["native_definition"] is False
    assert client.client.tables.detail.call_count == 2
