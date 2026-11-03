import pytest

pytest.importorskip("kbcstorage")

from app.api.admin import keboola_precision_notice
from connectors.keboola.partitioned import read_precision_notice, write_precision_notice


def test_notice_round_trips_and_clears(tmp_path):
    write_precision_notice(tmp_path, ["price", "amount"])
    assert read_precision_notice(tmp_path) == ["amount", "price"]
    write_precision_notice(tmp_path, [])
    assert read_precision_notice(tmp_path) == []


def test_unreadable_notice_is_empty(tmp_path):
    (tmp_path / "precision_notice.json").write_text("{not json", encoding="utf-8")
    assert read_precision_notice(tmp_path) == []


@pytest.fixture
def notice_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    table_dir = tmp_path / "extracts" / "keboola" / "data" / "orders"
    table_dir.mkdir(parents=True)
    write_precision_notice(table_dir, ["price"])
    return table_dir


def _row(**kw):
    return {"name": "orders", "source_type": "keboola", "sync_strategy": "partitioned", **kw}


def test_registry_returns_the_recorded_columns(notice_dir):
    assert keboola_precision_notice(_row()) == ["price"]


@pytest.mark.parametrize(
    "override",
    [{"sync_strategy": "full_refresh"}, {"query_mode": "materialized"}, {"source_type": "bigquery"}, {"name": "../orders"}],
)
def test_registry_ignores_rows_the_limitation_does_not_cover(notice_dir, override):
    assert keboola_precision_notice(_row(**override)) is None


def test_numeric_columns_lists_only_columns_stored_as_floating_point(monkeypatch):
    from connectors.keboola.client import KeboolaClient

    metadata = {
        "column_metadata": {
            "price": [{"provider": "user", "key": "KBC.datatype.basetype", "value": "NUMERIC"}],
            "legacy": [{"provider": "user", "key": "KBC.datatype.basetype", "value": "NUMBER"}],
            "name": [{"provider": "user", "key": "KBC.datatype.basetype", "value": "STRING"}],
        }
    }
    monkeypatch.setattr(KeboolaClient, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(KeboolaClient, "get_table_metadata", lambda self, tid: metadata)
    assert KeboolaClient().numeric_columns("in.c-a.t") == ["price"]
