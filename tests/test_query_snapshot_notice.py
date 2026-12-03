"""A local query that reads a local snapshot says so on stderr, with the snapshot's age (#8937)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import duckdb
import pytest

from cli.main import app
from cli.snapshot_meta import SnapshotMeta, write_meta
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    local = tmp_path / "local"
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(local))
    db_dir = local / "user" / "duckdb"
    snap_dir = local / "user" / "snapshots"
    db_dir.mkdir(parents=True)
    snap_dir.mkdir(parents=True)
    conn = duckdb.connect(str(db_dir / "analytics.duckdb"))
    conn.execute("CREATE TABLE orders (id INTEGER)")
    conn.execute("INSERT INTO orders VALUES (1), (2)")
    snap = snap_dir / "usage_daily.parquet"
    conn.execute(f"COPY (SELECT DATE '2026-11-25' AS d) TO '{snap}' (FORMAT parquet)")
    conn.execute(f"CREATE VIEW usage_daily AS SELECT * FROM read_parquet('{snap}')")
    conn.close()
    fetched = datetime.now(UTC) - timedelta(days=6, hours=1)
    write_meta(
        snap_dir,
        SnapshotMeta(
            name="usage_daily",
            table_id="usage_daily",
            select=None,
            where=None,
            limit=None,
            order_by=None,
            fetched_at=fetched.isoformat(),
            effective_as_of=fetched.isoformat(),
            rows=1,
            bytes_local=snap.stat().st_size,
            estimated_scan_bytes_at_fetch=0,
            result_hash_md5="",
        ),
    )
    return local, fetched


def _query(sql: str):
    return runner.invoke(app, ["query", sql, "--scope", "local", "--format", "json"])


def test_query_reading_a_snapshot_names_it_with_its_age(workspace):
    _, fetched = workspace
    result = _query("SELECT MAX(d) AS latest FROM usage_daily")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == [{"latest": "2026-11-25"}]
    lines = result.stderr.strip().splitlines()
    assert len(lines) == 1
    for part in ("usage_daily", fetched.date().isoformat(), "6d", "--remote", "snapshot refresh usage_daily"):
        assert part in lines[0]

    from cli.mcp import server as srv

    note = srv.query_local("SELECT MAX(d) FROM usage_daily")["note"]
    for part in ("usage_daily", fetched.date().isoformat(), "6d", 'scope="server"'):
        assert part in note


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT COUNT(*) AS n FROM orders",
        "SELECT 'usage_daily' AS name FROM orders -- usage_daily",
        "WITH usage_daily AS (SELECT 1 AS d) SELECT d FROM usage_daily",
    ],
)
def test_query_not_reading_a_snapshot_prints_no_notice(workspace, sql):
    result = _query(sql)
    assert result.exit_code == 0, result.output
    assert "[snapshot]" not in result.stderr
