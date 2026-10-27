"""End-to-end incremental sync with mocked Storage SDK."""
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

# Optional kbcstorage dep — skip cleanly on installs that don't ship it.
# See tests/test_keboola_extractor_typed.py for the same pattern.
pytest.importorskip("kbcstorage")


def test_first_sync_writes_parquet(tmp_path, monkeypatch):
    from connectors.keboola.incremental import extract_incremental
    from connectors.keboola.client import KeboolaClient

    csv_payload = "id,v\n1,10\n2,20\n"

    def fake_export(self, table_id, output_path, changed_since=None, **kw):
        Path(output_path).write_text(csv_payload)
        return {"exported_rows": 2}

    fake_schema = pa.schema([pa.field("id", pa.int64()), pa.field("v", pa.int64())])

    monkeypatch.setattr(KeboolaClient, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(KeboolaClient, "export_table", fake_export)
    monkeypatch.setattr(KeboolaClient, "get_pyarrow_schema", lambda self, tid: fake_schema)
    monkeypatch.setattr(KeboolaClient, "get_pandas_dtypes",
                        lambda self, tid: {"id": "Int64", "v": "Int64"})
    monkeypatch.setattr(KeboolaClient, "get_date_columns", lambda self, tid: [])

    pq_path = tmp_path / "data" / "company.parquet"

    result = extract_incremental(
        table_config={
            "id": "in.c-crm.company", "name": "company",
            "bucket": "in.c-crm", "source_table": "company",
            "primary_key": ["id"], "incremental_window_days": 1,
            "max_history_days": None,
        },
        parquet_path=pq_path,
        last_sync=None,
        keboola_url="https://kbc.example",
        keboola_token="tok",
        now=datetime(2026, 5, 7, tzinfo=timezone.utc),
    )

    assert result["rows"] == 2
    assert result["delta_rows"] == 2
    assert result["changed_since_used"] is None
    table = pq.read_table(pq_path)
    assert table.schema.field("id").type == pa.int64()


def test_subsequent_sync_merges_into_existing(tmp_path, monkeypatch):
    from connectors.keboola.incremental import extract_incremental
    from connectors.keboola.client import KeboolaClient

    fake_schema = pa.schema([pa.field("id", pa.int64()), pa.field("v", pa.int64())])
    pq_path = tmp_path / "data" / "company.parquet"
    pq_path.parent.mkdir(parents=True)
    pa_table = pa.table({
        "id": pa.array([1, 2], pa.int64()),
        "v": pa.array([10, 20], pa.int64()),
    })
    pq.write_table(pa_table, pq_path, compression="snappy")

    delta_payload = "id,v\n2,999\n3,30\n"
    captured = {}

    def fake_export(self, table_id, output_path, changed_since=None, **kw):
        captured["changed_since"] = changed_since
        Path(output_path).write_text(delta_payload)
        return {"exported_rows": 2}

    monkeypatch.setattr(KeboolaClient, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(KeboolaClient, "export_table", fake_export)
    monkeypatch.setattr(KeboolaClient, "get_pyarrow_schema", lambda self, tid: fake_schema)
    monkeypatch.setattr(KeboolaClient, "get_pandas_dtypes",
                        lambda self, tid: {"id": "Int64", "v": "Int64"})
    monkeypatch.setattr(KeboolaClient, "get_date_columns", lambda self, tid: [])

    last_sync = datetime(2026, 5, 6, 12, 0, 0, tzinfo=timezone.utc)
    result = extract_incremental(
        table_config={
            "id": "in.c-crm.company", "name": "company",
            "bucket": "in.c-crm", "source_table": "company",
            "primary_key": ["id"], "incremental_window_days": 1,
            "max_history_days": None,
        },
        parquet_path=pq_path,
        last_sync=last_sync,
        keboola_url="https://kbc.example", keboola_token="tok",
        now=datetime(2026, 5, 7, tzinfo=timezone.utc),
    )

    # changedSince = last_sync - 1 day window
    assert captured["changed_since"] == "2026-05-05T12:00:00+00:00"

    out = sorted(pq.read_table(pq_path).to_pylist(), key=lambda r: r["id"])
    assert out == [{"id": 1, "v": 10}, {"id": 2, "v": 999}, {"id": 3, "v": 30}]
    assert result["rows"] == 3
    assert result["delta_rows"] == 2


def test_zero_changes_is_noop(tmp_path, monkeypatch):
    from connectors.keboola.incremental import extract_incremental
    from connectors.keboola.client import KeboolaClient

    fake_schema = pa.schema([pa.field("id", pa.int64())])
    pq_path = tmp_path / "data" / "company.parquet"
    pq_path.parent.mkdir(parents=True)
    pa_table = pa.table({"id": pa.array([1, 2], pa.int64())})
    pq.write_table(pa_table, pq_path, compression="snappy")
    original_mtime = pq_path.stat().st_mtime
    original_bytes = pq_path.read_bytes()

    def fake_export(self, table_id, output_path, **kw):
        # Empty CSV — header only
        Path(output_path).write_text("id\n")
        return {"exported_rows": 0}

    monkeypatch.setattr(KeboolaClient, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(KeboolaClient, "export_table", fake_export)
    monkeypatch.setattr(KeboolaClient, "get_pyarrow_schema", lambda self, tid: fake_schema)
    monkeypatch.setattr(KeboolaClient, "get_pandas_dtypes", lambda self, tid: {"id": "Int64"})
    monkeypatch.setattr(KeboolaClient, "get_date_columns", lambda self, tid: [])

    result = extract_incremental(
        table_config={
            "id": "in.c-crm.company", "name": "company",
            "bucket": "in.c-crm", "source_table": "company",
            "primary_key": ["id"], "incremental_window_days": 1,
        },
        parquet_path=pq_path,
        last_sync=datetime(2026, 5, 6, tzinfo=timezone.utc),
        keboola_url="https://kbc.example", keboola_token="tok",
        now=datetime(2026, 5, 7, tzinfo=timezone.utc),
    )

    assert result["rows"] == 2
    assert result["delta_rows"] == 0
    assert pq_path.read_bytes() == original_bytes  # untouched


def test_legacy_bucket_prefixed_source_table_is_not_doubled(tmp_path, monkeypatch):
    """A row registered by the pre-fix Data-sources wizard stored the FULL
    Keboola id in source_table; composing `{bucket}.{source_table}` then
    produced `in.c-crm.in.c-crm.company` and every Storage API export 404'd.
    The incremental path must normalize at use, like the materialize/extract
    paths do."""
    from connectors.keboola.incremental import extract_incremental
    from connectors.keboola.client import KeboolaClient

    seen_ids = []

    def fake_export(self, table_id, output_path, changed_since=None, **kw):
        seen_ids.append(table_id)
        Path(output_path).write_text("id,v\n1,10\n")
        return {"exported_rows": 1}

    fake_schema = pa.schema([pa.field("id", pa.int64()), pa.field("v", pa.int64())])

    monkeypatch.setattr(KeboolaClient, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(KeboolaClient, "export_table", fake_export)
    monkeypatch.setattr(KeboolaClient, "get_pyarrow_schema", lambda self, tid: fake_schema)
    monkeypatch.setattr(KeboolaClient, "get_pandas_dtypes", lambda self, tid: {"id": "Int64", "v": "Int64"})
    monkeypatch.setattr(KeboolaClient, "get_date_columns", lambda self, tid: [])

    extract_incremental(
        table_config={
            "id": "in.c-crm.company", "name": "company",
            "bucket": "in.c-crm",
            "source_table": "in.c-crm.company",  # legacy wizard shape
            "primary_key": ["id"], "incremental_window_days": 1,
            "max_history_days": None,
        },
        parquet_path=tmp_path / "data" / "company.parquet",
        last_sync=None,
        keboola_url="https://kbc.example",
        keboola_token="tok",
        now=datetime(2026, 5, 7, tzinfo=timezone.utc),
    )

    assert seen_ids == ["in.c-crm.company"], seen_ids


BIG_KEY = "1234567890123456789"
CFG = {
    "id": "in.c-crm.company", "name": "company",
    "bucket": "in.c-crm", "source_table": "company",
    "primary_key": ["id"], "incremental_window_days": 1,
    "max_history_days": 3,
}


def _wire(monkeypatch, schema, csv_payload, exported_rows, dtypes, calls=None, schema_error=None):
    from connectors.keboola.client import KeboolaClient

    def fake_export(self, table_id, output_path, changed_since=None, **kw):
        if calls is not None:
            calls.append(changed_since)
        if csv_payload is None:
            raise RuntimeError("export failed")
        Path(output_path).write_text(csv_payload)
        return {"exported_rows": exported_rows}

    def fake_schema(self, tid, **kw):
        if schema_error:
            raise schema_error
        return schema

    monkeypatch.setattr(KeboolaClient, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(KeboolaClient, "export_table", fake_export)
    monkeypatch.setattr(KeboolaClient, "get_pyarrow_schema", fake_schema)
    monkeypatch.setattr(KeboolaClient, "get_pandas_dtypes", lambda self, tid, **kw: dtypes)
    monkeypatch.setattr(KeboolaClient, "get_date_columns", lambda self, tid: [])


def _run(pq_path, policy, cfg=None):
    from connectors.keboola.incremental import extract_incremental

    return extract_incremental(
        table_config={**(cfg or CFG), "__exact_decimals__": policy},
        parquet_path=pq_path,
        last_sync=datetime(2026, 5, 6, tzinfo=timezone.utc),
        keboola_url="https://kbc.example", keboola_token="tok",
        now=datetime(2026, 5, 7, tzinfo=timezone.utc),
    )


def _stored(tmp_path, id_type, ids):
    pq_path = tmp_path / "data" / "company.parquet"
    pq_path.parent.mkdir(parents=True)
    pq.write_table(pa.table({"id": pa.array(ids, id_type), "v": pa.array([1] * len(ids), pa.int64())}), pq_path)
    return pq_path


DEC = pa.schema([pa.field("id", pa.decimal128(19, 0)), pa.field("v", pa.int64())])
FLT = pa.schema([pa.field("id", pa.float64()), pa.field("v", pa.int64())])


def test_enabling_exact_decimals_rebuilds_the_whole_table_ignoring_max_history_days(tmp_path, monkeypatch):
    pq_path = _stored(tmp_path, pa.float64(), [1.0])
    calls = []
    _wire(monkeypatch, DEC, f"id,v\n{BIG_KEY},1\n7,2\n", 2, {"id": "object", "v": "Int64"}, calls)
    result = _run(pq_path, True)
    assert calls == [None]
    assert result["changed_since_used"] is None
    table = pq.read_table(pq_path)
    assert table.schema.field("id").type == pa.decimal128(19, 0)
    assert sorted(str(x) for x in table.column("id").to_pylist()) == [BIG_KEY, "7"]


def test_empty_rebuild_replaces_the_old_data_with_a_typed_empty_parquet(tmp_path, monkeypatch):
    pq_path = _stored(tmp_path, pa.float64(), [1.0])
    _wire(monkeypatch, DEC, "id,v\n", 0, {"id": "object", "v": "Int64"})
    assert _run(pq_path, True)["rows"] == 0
    table = pq.read_table(pq_path)
    assert table.num_rows == 0
    assert table.schema.field("id").type == pa.decimal128(19, 0)


def test_rollback_to_floating_point_rebuilds_a_decimal_parquet(tmp_path, monkeypatch):
    pq_path = _stored(tmp_path, pa.decimal128(19, 0), [5])
    monkeypatch.setattr("app.switches.switch_value", lambda name: True)
    _wire(monkeypatch, FLT, "id,v\n5,1\n6,2\n", 2, {"id": "float64", "v": "Int64"})
    _run(pq_path, False)
    table = pq.read_table(pq_path)
    assert table.schema.field("id").type == pa.float64()
    assert table.num_rows == 2


def test_failed_rebuild_leaves_the_old_parquet_and_the_next_run_rebuilds(tmp_path, monkeypatch):
    pq_path = _stored(tmp_path, pa.float64(), [1.0])
    before = pq_path.read_bytes()
    _wire(monkeypatch, DEC, None, 0, {"id": "object", "v": "Int64"})
    with pytest.raises(RuntimeError):
        _run(pq_path, True)
    assert pq_path.read_bytes() == before
    calls = []
    _wire(monkeypatch, DEC, f"id,v\n{BIG_KEY},1\n", 1, {"id": "object", "v": "Int64"}, calls)
    _run(pq_path, True)
    assert calls == [None]
    assert pq.read_table(pq_path).schema.field("id").type == pa.decimal128(19, 0)


def test_unavailable_schema_or_unreadable_footer_fails_the_table_without_publishing(tmp_path, monkeypatch):
    pq_path = _stored(tmp_path, pa.decimal128(19, 0), [5])
    before = pq_path.read_bytes()
    _wire(monkeypatch, None, "id,v\n5,9\n", 1, {}, schema_error=RuntimeError("down"))
    with pytest.raises(RuntimeError, match="Storage schema is unavailable"):
        _run(pq_path, True)
    assert pq_path.read_bytes() == before

    pq_path.write_bytes(b"PAR1" + b"\x00" * 64)
    _wire(monkeypatch, DEC, "id,v\n5,9\n", 1, {"id": "object", "v": "Int64"})
    with pytest.raises(Exception):
        _run(pq_path, True)
    assert pq_path.read_bytes() == b"PAR1" + b"\x00" * 64


def test_captured_off_policy_is_not_overridden_by_a_switch_turned_on_mid_run(tmp_path, monkeypatch):
    pq_path = _stored(tmp_path, pa.float64(), [1.0])
    monkeypatch.setattr("app.switches.switch_value", lambda name: True)
    seen = {}
    from connectors.keboola.client import KeboolaClient

    _wire(monkeypatch, FLT, "id,v\n1,5\n", 1, {"id": "float64", "v": "Int64"})

    def strict_schema(self, tid):
        seen["called"] = True
        return FLT

    monkeypatch.setattr(KeboolaClient, "get_pyarrow_schema", strict_schema)
    monkeypatch.setattr(KeboolaClient, "get_pandas_dtypes", lambda self, tid: {"id": "float64", "v": "Int64"})
    _run(pq_path, False)
    assert seen["called"]
    assert pq.read_table(pq_path).schema.field("id").type == pa.float64()


def test_decimal_merge_dedups_on_the_exact_value(tmp_path, monkeypatch):
    schema = pa.schema([pa.field("id", pa.decimal128(19, 2)), pa.field("v", pa.int64())])
    pq_path = _stored(tmp_path, pa.decimal128(19, 2), [Decimal("1.50"), Decimal("0.00"), Decimal("12345678901234567.89")])
    _wire(
        monkeypatch, schema,
        "id,v\n1.5,9\n-0,8\n 12345678901234567.890 ,7\n12345678901234568.00,6\n", 4,
        {"id": "object", "v": "Int64"},
    )
    result = _run(pq_path, True)
    assert result["rows"] == 4
    rows = {str(r["id"]): r["v"] for r in pq.read_table(pq_path).to_pylist()}
    assert rows == {"1.50": 9, "0.00": 8, "12345678901234567.89": 7, "12345678901234568.00": 6}


def test_decimal_primary_key_with_unstorable_text_fails_the_merge(tmp_path, monkeypatch):
    schema = pa.schema([pa.field("id", pa.decimal128(19, 2)), pa.field("v", pa.int64())])
    pq_path = _stored(tmp_path, pa.decimal128(19, 2), [Decimal("1.50")])
    before = pq_path.read_bytes()
    _wire(monkeypatch, schema, "id,v\nNaN,9\n", 1, {"id": "object", "v": "Int64"})
    with pytest.raises(RuntimeError, match="PK column 'id'"):
        _run(pq_path, True)
    assert pq_path.read_bytes() == before


def test_decimal_column_added_upstream_is_normalised_as_primary_key(tmp_path, monkeypatch):
    schema = pa.schema([pa.field("id", pa.decimal128(19, 2)), pa.field("v", pa.int64())])
    pq_path = tmp_path / "data" / "company.parquet"
    pq_path.parent.mkdir(parents=True)
    pq.write_table(pa.table({"v": pa.array([1], pa.int64())}), pq_path)
    from connectors.keboola.incremental import merge_parquet

    csv_path = tmp_path / "delta.csv"
    csv_path.write_text("id,v\n1.5,2\n1.50,3\n")
    merge_parquet(
        existing_parquet=pq_path, new_csv=csv_path, primary_key=["id"],
        dtypes={"id": "object", "v": "Int64"}, date_columns=[], pyarrow_schema=schema,
    )
    rows = pq.read_table(pq_path).to_pylist()
    rows = [r for r in rows if r["id"] is not None]
    assert [(r["id"], r["v"]) for r in rows] == [(Decimal("1.50"), 3)]

    csv_path.write_text("id,v\nNaN,2\n")
    with pytest.raises(RuntimeError, match="PK column 'id'"):
        merge_parquet(
            existing_parquet=pq_path, new_csv=csv_path, primary_key=["id"],
            dtypes={"id": "object", "v": "Int64"}, date_columns=[], pyarrow_schema=schema,
        )
