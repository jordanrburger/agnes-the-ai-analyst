from __future__ import annotations

import time

import pytest

from src.data_apps import snapshots
from src.data_apps.snapshots import SnapshotError


@pytest.fixture(autouse=True)
def _data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))


def _make(rows=None, caller="u1"):
    rows = rows if rows is not None else [[i, f"e{i % 3}", i * 1.5] for i in range(10)]
    return snapshots.create(
        app_id="app1",
        caller_id=caller,
        action="entities",
        columns=["n", "entity", "kpi"],
        rows=rows,
    )


def test_query_aggregates_the_saved_rows():
    meta = _make()
    out = snapshots.query(meta, "SELECT entity, count(*) AS c FROM snapshot GROUP BY entity ORDER BY entity")
    assert out["columns"] == ["entity", "c"]
    assert out["fetched"] == [("e0", 4), ("e1", 3), ("e2", 3)]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT * FROM other_table",
        "SELECT * FROM main.snapshot UNION SELECT * FROM information_schema.tables",
        "DROP TABLE snapshot",
        "SELECT 1; SELECT 2",
        "SELECT 1",
    ],
)
def test_only_the_snapshot_table_can_be_read(sql):
    meta = _make()
    with pytest.raises(SnapshotError) as exc:
        snapshots.query(meta, sql)
    assert exc.value.code == "snapshot_sql_invalid"


def test_the_row_limit_truncates():
    meta = _make()
    out = snapshots.query(meta, "SELECT * FROM snapshot", limit=4)
    assert len(out["fetched"]) == 4 and out["truncated"] is True


def test_only_the_person_who_read_it_can_open_it():
    meta = _make()
    with pytest.raises(SnapshotError) as other:
        snapshots.get("app1", meta.id, "u2")
    assert other.value.code == "snapshot_not_found"
    assert snapshots.get("app1", meta.id, "u1").id == meta.id


def test_a_copy_lives_one_hour_and_is_then_gone():
    meta = _make()
    assert snapshots.get("app1", meta.id, "u1", now=time.time() + snapshots.RETENTION_S - 60).id == meta.id
    with pytest.raises(SnapshotError) as late:
        snapshots.get("app1", meta.id, "u1", now=time.time() + snapshots.RETENTION_S + 1)
    assert late.value.code == "snapshot_expired"


def test_purge_removes_copies_past_the_retention():
    _make()
    assert snapshots.purge_expired("app1", now=time.time() + snapshots.RETENTION_S + 1) == 1
    assert snapshots.purge_expired("app1") == 0
