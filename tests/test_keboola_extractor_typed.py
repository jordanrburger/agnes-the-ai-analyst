"""Integration test: _extract_via_legacy produces typed parquet.

Post-v0.46.0 / v27: `_extract_via_legacy` uses two clients:
  - KeboolaStorageClient (Storage API export-async) for the data export
  - KeboolaClient (kbcstorage SDK) only for column-level metadata
    (provider-cascade PyArrow schema)

Tests stub both: the storage client writes a CSV at the requested path,
the metadata client returns the schema/dtypes/date_columns. When metadata
is unreachable, the parquet is written without a schema (string-typed)
but the export still succeeds.
"""
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

# kbcstorage is an optional dependency — the Keboola legacy code path
# import-binds it at module load. Skip the whole file cleanly on installs
# that don't ship the connector (CI base image, contributor laptops
# without the extras group). The real-coverage path stays intact when
# the dep IS installed.
pytest.importorskip("kbcstorage")


def _stub_storage_client(monkeypatch, csv_payload):
    """Monkeypatch KeboolaStorageClient so export_table_to_csv writes a
    fixed CSV body to the path the extractor passes in."""
    from connectors.keboola.storage_api import KeboolaStorageClient

    def fake_init(self, *, url, token, session=None):
        pass

    def fake_export(self, table_id, csv_path, export_filter=None):
        Path(csv_path).write_text(csv_payload)

    monkeypatch.setattr(KeboolaStorageClient, "__init__", fake_init)
    monkeypatch.setattr(KeboolaStorageClient, "export_table_to_csv", fake_export)


def test_legacy_path_writes_typed_parquet(tmp_path, monkeypatch):
    """When KeboolaClient.get_pyarrow_schema returns a schema, the parquet
    file must use those types — not VARCHAR."""
    from connectors.keboola.extractor import _extract_via_legacy

    _stub_storage_client(monkeypatch, "id,amount,created_on\n1,100,2025-01-15\n2,200,0000-00-00\n")

    fake_schema = pa.schema([
        pa.field("id", pa.int64()),
        pa.field("amount", pa.int64()),
        pa.field("created_on", pa.date32()),
    ])

    from connectors.keboola.client import KeboolaClient
    monkeypatch.setattr(KeboolaClient, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(KeboolaClient, "get_pyarrow_schema", lambda self, tid: fake_schema)
    monkeypatch.setattr(KeboolaClient, "get_pandas_dtypes", lambda self, tid: {
        "id": "Int64", "amount": "Int64",
    })
    monkeypatch.setattr(KeboolaClient, "get_date_columns", lambda self, tid: ["created_on"])

    pq_path = tmp_path / "company.parquet"
    tc = {"name": "company", "bucket": "in.c-crm", "source_table": "company"}
    _extract_via_legacy(tc, str(pq_path), "https://kbc.example", "tok")

    table = pq.read_table(pq_path)
    assert table.schema.field("id").type == pa.int64()
    assert table.schema.field("amount").type == pa.int64()
    assert table.schema.field("created_on").type == pa.date32()
    out = table.to_pylist()
    assert out[0]["amount"] == 100
    assert out[1]["created_on"] is None  # 0000-00-00 → NULL


def test_legacy_path_falls_back_to_string_when_schema_unavailable(tmp_path, monkeypatch, caplog):
    """If get_pyarrow_schema raises (Storage API metadata unreachable), the
    legacy path must still produce a parquet — just with string types —
    rather than crash. The warning is logged for visibility."""
    from connectors.keboola.extractor import _extract_via_legacy

    _stub_storage_client(monkeypatch, "id,amount\n1,100\n2,200\n")

    def boom_schema(self, table_id):
        raise RuntimeError("Storage API down")

    from connectors.keboola.client import KeboolaClient
    monkeypatch.setattr(KeboolaClient, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(KeboolaClient, "get_pyarrow_schema", boom_schema)
    monkeypatch.setattr(KeboolaClient, "get_pandas_dtypes", lambda self, tid: {})
    monkeypatch.setattr(KeboolaClient, "get_date_columns", lambda self, tid: [])

    pq_path = tmp_path / "company.parquet"
    tc = {"name": "company", "bucket": "in.c-crm", "source_table": "company"}

    import logging
    with caplog.at_level(logging.WARNING):
        _extract_via_legacy(tc, str(pq_path), "https://kbc.example", "tok")

    table = pq.read_table(pq_path)
    assert table.num_rows == 2
    assert "schema unavailable" in caplog.text.lower()


def test_legacy_path_with_no_metadata_returns_none_schema(tmp_path, monkeypatch):
    """When metadata API returns None (graceful — no exception, just no data),
    the legacy path skips schema enforcement and writes string-typed parquet."""
    from connectors.keboola.extractor import _extract_via_legacy

    _stub_storage_client(monkeypatch, "id,name\n1,foo\n")

    from connectors.keboola.client import KeboolaClient
    monkeypatch.setattr(KeboolaClient, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(KeboolaClient, "get_pyarrow_schema", lambda self, tid: None)
    monkeypatch.setattr(KeboolaClient, "get_pandas_dtypes", lambda self, tid: {})
    monkeypatch.setattr(KeboolaClient, "get_date_columns", lambda self, tid: [])

    pq_path = tmp_path / "out.parquet"
    tc = {"name": "company", "bucket": "in.c-crm", "source_table": "company"}
    _extract_via_legacy(tc, str(pq_path), "https://kbc.example", "tok")

    table = pq.read_table(pq_path)
    assert table.num_rows == 1


def test_legacy_path_passes_where_filters_to_storage_client(tmp_path, monkeypatch):
    """v27: where_filters parameter is forwarded as ExportFilter to
    KeboolaStorageClient.export_table_to_csv."""
    from connectors.keboola.extractor import _extract_via_legacy
    from connectors.keboola.storage_api import KeboolaStorageClient

    captured = {}

    def fake_init(self, *, url, token, session=None):
        pass

    def fake_export(self, table_id, csv_path, export_filter=None):
        captured["table_id"] = table_id
        captured["export_filter"] = export_filter
        Path(csv_path).write_text("id\n1\n")

    monkeypatch.setattr(KeboolaStorageClient, "__init__", fake_init)
    monkeypatch.setattr(KeboolaStorageClient, "export_table_to_csv", fake_export)

    from connectors.keboola.client import KeboolaClient
    monkeypatch.setattr(KeboolaClient, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(KeboolaClient, "get_pyarrow_schema", lambda self, tid: None)
    monkeypatch.setattr(KeboolaClient, "get_pandas_dtypes", lambda self, tid: {})
    monkeypatch.setattr(KeboolaClient, "get_date_columns", lambda self, tid: [])

    pq_path = tmp_path / "out.parquet"
    tc = {"name": "x", "bucket": "in.c-crm", "source_table": "x"}
    filters = [{"column": "date", "operator": "ge", "values": ["2026-01-01"]}]
    _extract_via_legacy(tc, str(pq_path), "https://kbc.example", "tok", where_filters=filters)

    assert captured["table_id"] == "in.c-crm.x"
    ef = captured["export_filter"]
    assert ef is not None
    assert ef.where_filters == filters


def _meta(provider, type_, length=None):
    entries = [{"provider": provider, "key": "KBC.datatype.basetype", "value": type_}]
    if length is not None:
        entries.append({"provider": provider, "key": "KBC.datatype.length", "value": length})
    return entries


def _decimal_client(monkeypatch):
    from connectors.keboola.client import KeboolaClient

    column_metadata = {
        "exact_key": _meta("storage", "NUMERIC", "19,0"),
        "bare_precision": _meta("storage", "DECIMAL", "10"),
        "mixed_providers": _meta("user", "NUMERIC") + _meta("storage", "NUMERIC", "19,0"),
        "number_no_length": _meta("storage", "NUMBER"),
        "too_wide": _meta("storage", "NUMERIC", "76,38"),
        "empty_length": _meta("storage", "NUMERIC", ""),
    }
    client = KeboolaClient.__new__(KeboolaClient)
    monkeypatch.setattr(KeboolaClient, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(
        KeboolaClient,
        "get_table_metadata",
        lambda self, table_id, **kw: {"column_metadata": column_metadata, "columns": list(column_metadata)},
    )
    return client


def _switch(monkeypatch, on):
    monkeypatch.setattr("app.switches.switch_value", lambda name: on if name == "keboola_exact_decimals" else False)


def test_exact_schema_only_trusts_the_winning_providers_length(monkeypatch, caplog):
    client = _decimal_client(monkeypatch)

    schema = client.get_pyarrow_schema("in.c-x.t", exact=True)

    assert schema.field("exact_key").type == pa.decimal128(19, 0)
    assert schema.field("bare_precision").type == pa.decimal128(10, 0)
    assert schema.field("mixed_providers").type == pa.float64()
    assert schema.field("number_no_length").type == pa.string()
    assert schema.field("too_wide").type == pa.float64()
    assert schema.field("empty_length").type == pa.float64()
    warning = " ".join(r.getMessage() for r in caplog.records if r.levelname == "WARNING")
    for lossy in ("mixed_providers", "number_no_length", "too_wide", "empty_length"):
        assert lossy in warning
    assert "exact_key" not in warning

    dtypes = client.get_pandas_dtypes("in.c-x.t", pyarrow_schema=schema)
    assert dtypes["exact_key"] == "object" and dtypes["bare_precision"] == "object"
    assert dtypes["mixed_providers"] == "float64"
    assert client.get_pandas_dtypes("in.c-x.t")["exact_key"] == "float64"

    legacy = client.get_pyarrow_schema("in.c-x.t")
    assert [f.type for f in legacy] == [
        pa.float64(), pa.float64(), pa.float64(), pa.string(), pa.float64(), pa.float64(),
    ]


def test_legacy_path_keeps_decimals_exact_from_one_switch_read(tmp_path, monkeypatch):
    from connectors.keboola.extractor import _extract_via_legacy

    _stub_storage_client(monkeypatch, "exact_key,mixed_providers,bare_precision,number_no_length,too_wide,empty_length\n"
                                      "1234567890123456789,1.5,7,x,2.5,3.5\n")
    _decimal_client(monkeypatch)
    monkeypatch.setattr("connectors.keboola.client.KeboolaClient.get_date_columns", lambda self, tid: [])
    _switch(monkeypatch, True)

    pq_path = tmp_path / "t.parquet"
    _extract_via_legacy({"name": "t", "bucket": "in.c-x", "source_table": "t"}, str(pq_path), "https://kbc.example", "tok")

    table = pq.read_table(pq_path)
    assert table.schema.field("exact_key").type == pa.decimal128(19, 0)
    assert str(table.column("exact_key")[0].as_py()) == "1234567890123456789"
    assert table.schema.field("mixed_providers").type == pa.float64()
    assert table.schema.field("number_no_length").type == pa.string()

    off_path = tmp_path / "off.parquet"
    _switch(monkeypatch, False)
    _extract_via_legacy({"name": "t", "bucket": "in.c-x", "source_table": "t"}, str(off_path), "https://kbc.example", "tok")
    assert pq.read_table(off_path).schema.field("exact_key").type == pa.float64()


def test_incremental_stores_exact_decimals_when_the_switch_is_on(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from connectors.keboola.client import KeboolaClient
    from connectors.keboola.incremental import extract_incremental

    _decimal_client(monkeypatch)
    monkeypatch.setattr(KeboolaClient, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(KeboolaClient, "get_date_columns", lambda self, tid: [])

    def fake_export(self, table_id, output_path, changed_since=None, **kw):
        Path(output_path).write_text(
            "exact_key,mixed_providers,bare_precision,number_no_length,too_wide,empty_length\n1,1.5,7,x,2.5,3.5\n"
        )
        return {"exported_rows": 1}

    monkeypatch.setattr(KeboolaClient, "export_table", fake_export)
    _switch(monkeypatch, True)

    pq_path = tmp_path / "data" / "t.parquet"
    extract_incremental(
        table_config={
            "id": "in.c-x.t", "name": "t", "bucket": "in.c-x", "source_table": "t",
            "primary_key": ["exact_key"], "incremental_window_days": 1, "max_history_days": None,
        },
        parquet_path=pq_path,
        last_sync=None,
        keboola_url="https://kbc.example",
        keboola_token="tok",
        now=datetime(2026, 5, 7, tzinfo=timezone.utc),
    )

    assert pq.read_table(pq_path).schema.field("exact_key").type == pa.decimal128(19, 0)
