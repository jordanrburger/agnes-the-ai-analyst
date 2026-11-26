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
        key=snapshots.request_key("entities", {}),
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


def test_an_old_copy_is_still_served_with_its_age_until_the_retention_ends():
    meta = _make()
    later = time.time() + snapshots.fresh_ttl_s() + 3600
    assert meta.public(later)["fresh"] is False
    assert meta.public(later)["age_seconds"] >= snapshots.fresh_ttl_s()
    assert snapshots.get("app1", meta.id, "u1", now=later).id == meta.id
    gone = time.time() + snapshots.keep_s() + 1
    with pytest.raises(SnapshotError) as late:
        snapshots.get("app1", meta.id, "u1", now=gone)
    assert late.value.code == "snapshot_expired"


def test_the_freshness_window_is_a_server_setting_defaulting_to_eight_hours(monkeypatch):
    assert snapshots.fresh_ttl_s() == 8 * 3600
    monkeypatch.setattr(
        "app.instance_config.get_value", lambda *k, default=None: 3 if k[-1] == "agent_snapshot_ttl_hours" else default
    )
    assert snapshots.fresh_ttl_s() == 3 * 3600
    monkeypatch.setattr("app.instance_config.get_value", lambda *k, default=None: 0)
    assert snapshots.fresh_ttl_s() == 8 * 3600


def test_a_copy_is_found_by_caller_and_request_only_and_a_newer_one_replaces_it():
    meta = _make()
    key = snapshots.request_key("entities", {})
    assert snapshots.find_latest("app1", "u1", key).id == meta.id
    assert snapshots.find_latest("app1", "u2", key) is None
    assert snapshots.find_latest("app1", "u1", snapshots.request_key("entities", {"x": 1})) is None
    newer = _make()
    assert snapshots.find_latest("app1", "u1", key).id == newer.id
    with pytest.raises(SnapshotError):
        snapshots.get("app1", meta.id, "u1")


def test_purge_removes_copies_past_the_retention():
    meta = _make()
    assert snapshots.purge_expired("app1", now=time.time() + snapshots.keep_s() + 1) == 1
    assert snapshots.find_latest("app1", "u1", meta.key) is None


def test_only_copies_nearing_the_end_of_freshness_and_still_used_are_due_for_refresh():
    meta = _make()
    assert snapshots.due_for_refresh() == []
    near = time.time() + snapshots.fresh_ttl_s()
    assert [m.id for m in snapshots.due_for_refresh(now=near)] == [meta.id]
    abandoned = snapshots.create(
        app_id="app2",
        caller_id="u1",
        action="entities",
        key="k",
        columns=["n"],
        rows=[[1]],
        last_used_at=time.time() - snapshots.keep_s() - 5,
    )
    assert abandoned.id not in [m.id for m in snapshots.due_for_refresh(now=near)]
