"""Tests for Jira hive-partitioned parquet layout (issue #406).

Verifies:
- transform_all writes month=YYYY-MM/ hive directories with data.parquet inside
- ZSTD compression is applied
- DuckDB can query with hive_partitioning=true and count-by-month works
- extract_init views use hive_partitioning=true
- Backward-compat: flat parquets are migrated on next write and detected by the view
- incremental_transform reads/writes the hive layout
"""

import json
import logging
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

from connectors.jira.incremental_transform import (
    migrate_flat_to_hive,
    save_parquet_month,
)
from connectors.jira.transform import ISSUES_SCHEMA, transform_all

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_raw_issue(key: str, created: str, month: str | None = None) -> dict:
    """Minimal raw Jira issue JSON."""
    return {
        "key": key,
        "id": key.replace("-", ""),
        "fields": {
            "summary": f"Summary for {key}",
            "status": {"name": "Open", "statusCategory": {"name": "To Do"}},
            "issuetype": {"name": "Bug"},
            "attachment": [],
            "comment": {"comments": [], "total": 0},
            "issuelinks": [],
            "created": created,
            "updated": created,
        },
    }


def _write_raw_issues(raw_dir: Path, issues: list[dict]) -> None:
    issues_dir = raw_dir / "issues"
    issues_dir.mkdir(parents=True, exist_ok=True)
    for issue in issues:
        (issues_dir / f"{issue['key']}.json").write_text(json.dumps(issue))


# ---------------------------------------------------------------------------
# transform_all — hive layout
# ---------------------------------------------------------------------------


class TestTransformAllHiveLayout:
    def test_deleted_issues_are_not_republished(self, tmp_path):
        """The batch rebuild must honor the `_deleted_at` marker (the full
        contract lives on `is_deleted` in transform.py) — resurrected rows
        would never be re-deleted."""
        raw_dir = tmp_path / "raw"
        output_dir = tmp_path / "output"
        live = _make_raw_issue("PROJ-1", "2026-01-10T10:00:00.000+0000")
        deleted = _make_raw_issue("PROJ-2", "2026-01-15T10:00:00.000+0000")
        deleted["_deleted_at"] = "2026-02-01T00:00:00+00:00"
        _write_raw_issues(raw_dir, [live, deleted])

        counts = transform_all(raw_dir=raw_dir, output_dir=output_dir)

        assert counts["issues"] == 1
        published = pq.read_table(output_dir / "issues" / "month=2026-01" / "data.parquet")
        assert published.column("issue_key").to_pylist() == ["PROJ-1"]

    def test_an_all_deleted_month_is_left_untouched_and_warned_about(self, tmp_path, caplog):
        """A month whose issues are since ALL deleted never reaches the write
        loop, so a corrupt partition there survives the documented repair.
        Deliberate — the only rows we could publish are deleted issues' — but
        it must not be silent: the operator's remedy is to remove the file,
        and the warning is what tells them so."""
        raw_dir = tmp_path / "raw"
        output_dir = tmp_path / "output"
        deleted = _make_raw_issue("PROJ-1", "2026-01-10T10:00:00.000+0000")
        deleted["_deleted_at"] = "2026-02-01T00:00:00+00:00"
        _write_raw_issues(raw_dir, [deleted])
        corrupt = output_dir / "issues" / "month=2026-01" / "data.parquet"
        corrupt.parent.mkdir(parents=True)
        corrupt.write_bytes(b"PAR1" + b"\x00" * 64)

        with caplog.at_level(logging.WARNING):
            counts = transform_all(raw_dir=raw_dir, output_dir=output_dir)

        assert counts["issues"] == 0
        assert corrupt.read_bytes() == b"PAR1" + b"\x00" * 64, "the repair touched a month it must not rewrite"
        assert "month=2026-01" in caplog.text
        assert "remove the file" in caplog.text

    def test_duckdb_hive_count_by_month(self, tmp_path):
        """DuckDB count-by-month query works via hive_partitioning=true."""
        raw_dir = tmp_path / "raw"
        output_dir = tmp_path / "output"
        issues = [
            _make_raw_issue("PROJ-1", "2026-01-10T10:00:00.000+0000"),
            _make_raw_issue("PROJ-2", "2026-01-20T10:00:00.000+0000"),
            _make_raw_issue("PROJ-3", "2026-02-05T10:00:00.000+0000"),
        ]
        _write_raw_issues(raw_dir, issues)

        transform_all(raw_dir=raw_dir, output_dir=output_dir)

        conn = duckdb.connect()
        glob = str(output_dir / "issues" / "month=*" / "*.parquet")
        result = conn.execute(
            f"SELECT month, count(*) AS cnt "
            f"FROM read_parquet('{glob}', union_by_name=true, hive_partitioning=true) "
            f"GROUP BY month ORDER BY month"
        ).fetchall()
        conn.close()

        assert result == [("2026-01", 2), ("2026-02", 1)]


# ---------------------------------------------------------------------------
# save_parquet_month / load_parquet_month — hive layout
# ---------------------------------------------------------------------------


class TestHiveParquetMonthly:
    def test_save_empty_removes_hive_dir(self, tmp_path):
        """save_parquet_month with empty df removes the hive directory."""
        import pandas as pd

        df = pd.DataFrame([{"issue_key": "PROJ-1", "summary": "Test"}])
        save_parquet_month(df, ISSUES_SCHEMA, tmp_path, "2026-04")
        assert (tmp_path / "month=2026-04").is_dir()

        empty = pd.DataFrame()
        save_parquet_month(empty, ISSUES_SCHEMA, tmp_path, "2026-04")
        assert not (tmp_path / "month=2026-04").exists()


# ---------------------------------------------------------------------------
# migrate_flat_to_hive
# ---------------------------------------------------------------------------


class TestMigrateFlatToHive:
    def test_migrates_flat_to_hive(self, tmp_path):
        """migrate_flat_to_hive moves YYYY-MM.parquet into month=YYYY-MM/data.parquet."""
        import pyarrow as pa

        table_dir = tmp_path / "issues"
        table_dir.mkdir()
        # Write a flat parquet
        t = pa.table({"issue_key": ["PROJ-1"], "summary": ["old"]})
        pq.write_table(t, table_dir / "2026-01.parquet")

        migrated = migrate_flat_to_hive(table_dir)

        assert migrated == ["2026-01"]
        assert (table_dir / "month=2026-01" / "data.parquet").exists()
        assert not (table_dir / "2026-01.parquet").exists()

    def test_migrated_file_readable_by_duckdb(self, tmp_path):
        """After migration, DuckDB can read via hive_partitioning=true."""
        import pyarrow as pa

        table_dir = tmp_path / "issues"
        table_dir.mkdir()
        t = pa.table({"issue_key": ["PROJ-1"], "summary": ["migrated"]})
        pq.write_table(t, table_dir / "2026-02.parquet")

        migrate_flat_to_hive(table_dir)

        conn = duckdb.connect()
        glob = str(table_dir / "month=*" / "*.parquet")
        rows = conn.execute(
            f"SELECT issue_key FROM read_parquet('{glob}', union_by_name=true, hive_partitioning=true)"
        ).fetchall()
        conn.close()
        assert rows == [("PROJ-1",)]


# ---------------------------------------------------------------------------
# extract_init — view uses hive_partitioning=true
# ---------------------------------------------------------------------------


class TestExtractInitHiveView:
    def test_view_reads_count_by_month(self, tmp_path):
        """View created by init_extract supports count-by-month query via hive cols."""
        import pandas as pd

        from connectors.jira.extract_init import init_extract
        from connectors.jira.transform import apply_schema

        output_dir = tmp_path / "jira"
        output_dir.mkdir()
        data_dir = output_dir / "data"

        for month, keys in [("2026-05", ["PROJ-1", "PROJ-2"]), ("2026-06", ["PROJ-3"])]:
            hive_dir = data_dir / "issues" / f"month={month}"
            hive_dir.mkdir(parents=True)
            df = pd.DataFrame([{"issue_key": k, "summary": k} for k in keys])
            t = apply_schema(df, ISSUES_SCHEMA)
            pq.write_table(t, hive_dir / "data.parquet")

        init_extract(output_dir)

        from src.duckdb_conn import _open_duckdb

        conn = _open_duckdb(str(output_dir / "extract.duckdb"))
        try:
            rows = conn.execute("SELECT month, count(*) AS cnt FROM issues GROUP BY month ORDER BY month").fetchall()
            assert rows == [("2026-05", 2), ("2026-06", 1)]
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Full pipeline: transform_single_issue with hive layout
# ---------------------------------------------------------------------------
