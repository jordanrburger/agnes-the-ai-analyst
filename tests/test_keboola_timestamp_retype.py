import datetime as dt

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

pytest.importorskip("kbcstorage")

from connectors.keboola.extractor import _retype_parquet_streaming
from connectors.keboola.parquet_io import apply_schema_to_table

UTC_8_40 = dt.datetime.fromisoformat("2026-10-20T08:40:01")


def _write(path, **columns):
    pq.write_table(pa.table({k: pa.array(v, pa.string()) for k, v in columns.items()}), path)


@pytest.mark.parametrize(
    "text",
    [
        "2026-10-20 08:40:01.000 Z",
        "2026-10-20 08:40:01.000Z",
        "2026-10-20 08:40:01 +00:00",
        "2026-10-20 10:40:01 +0200",
        "2026-10-20 08:40:01",
        "2026-10-20T08:40:01Z",
        "Tue, 20 Oct 2026 08:40:01 Z",
        "Tue, 20 Oct 2026 08:40:01.000 Z",
        "Tue, 20 Oct 2026 08:40:01.000000000 Z",
    ],
)
def test_storage_timestamp_text_loads_as_utc(tmp_path, text):
    path = tmp_path / "t.parquet"
    _write(path, ts=[text, "", None])
    _retype_parquet_streaming(path, pa.schema([("ts", pa.timestamp("us"))]))
    table = pq.read_table(path)
    assert table.schema.field("ts").type == pa.timestamp("us")
    assert table.column("ts").to_pylist() == [UTC_8_40, None, None]


def test_timestamptz_target_reads_the_space_before_z(tmp_path):
    path = tmp_path / "t.parquet"
    _write(path, ts=["2026-10-20 08:40:01.000 Z", "Tue, 20 Oct 2026 08:40:01 Z"])
    _retype_parquet_streaming(path, pa.schema([("ts", pa.timestamp("us", tz="UTC"))]))
    assert pq.read_table(path).column("ts").to_pylist() == [UTC_8_40.replace(tzinfo=dt.UTC)] * 2


def test_a_stray_unparsable_value_becomes_null_and_the_column_stays_typed(tmp_path):
    path = tmp_path / "t.parquet"
    _write(path, ts=["2026-10-20 08:40:01", "0000-00-00 00:00:00"])
    _retype_parquet_streaming(path, pa.schema([("ts", pa.timestamp("us"))]))
    table = pq.read_table(path)
    assert table.schema.field("ts").type == pa.timestamp("us")
    assert table.column("ts").to_pylist() == [UTC_8_40, None]


def test_a_column_where_nothing_parses_stays_text(tmp_path):
    path = tmp_path / "t.parquet"
    _write(path, bad=["not a date", "also not"])
    _retype_parquet_streaming(path, pa.schema([("bad", pa.timestamp("us"))]))
    assert pq.read_table(path).column("bad").to_pylist() == ["not a date", "also not"]


def test_pandas_fallback_keeps_mixed_formats_instead_of_nulling_them():
    table = pa.table({"ts": pa.array(["2026-10-20 08:40:01.000 Z", "2026-10-20 08:40:01", ""], pa.string())})
    result = apply_schema_to_table(table, pa.schema([("ts", pa.timestamp("us"))]))
    assert result.column("ts").to_pylist() == [UTC_8_40, UTC_8_40, None]


def test_pandas_fallback_nulls_a_stray_unparsable_value():
    table = pa.table({"ts": pa.array(["2026-10-20 08:40:01", "not a date"], pa.string())})
    result = apply_schema_to_table(table, pa.schema([("ts", pa.timestamp("us"))]))
    assert result.column("ts").to_pylist() == [UTC_8_40, None]


def test_pandas_fallback_keeps_the_column_when_nothing_parses():
    table = pa.table({"ts": pa.array(["nope", "not a date"], pa.string())})
    result = apply_schema_to_table(table, pa.schema([("ts", pa.timestamp("us"))]))
    assert result.column("ts").to_pylist() == ["nope", "not a date"]


def test_all_null_timestamp_history_is_reloaded_once(tmp_path):
    from connectors.keboola.parquet_io import mark_timestamp_checked, timestamp_reload_columns

    schema = pa.schema([("id", pa.string()), ("ts", pa.timestamp("us")), ("gone", pa.timestamp("us"))])
    path = tmp_path / "t.parquet"
    pq.write_table(
        pa.table({"id": ["a"], "ts": pa.array([None], pa.timestamp("us")), "gone": pa.array([None], pa.timestamp("us"))}),
        path,
    )
    marker = tmp_path / ".timestamp_checked"
    assert timestamp_reload_columns(marker, [path], schema) == ["gone", "ts"]
    mark_timestamp_checked(marker)
    assert timestamp_reload_columns(marker, [path], schema) == []


def test_surrounding_whitespace_is_ignored(tmp_path):
    path = tmp_path / "t.parquet"
    _write(path, ts=["2026-10-20 08:40:01 ", " 2026-10-20 08:40:01.000 Z"])
    _retype_parquet_streaming(path, pa.schema([("ts", pa.timestamp("us"))]))
    assert pq.read_table(path).column("ts").to_pylist() == [UTC_8_40, UTC_8_40]
