"""Parquet-writing layer for app-owned tables (`src/data_apps/tables_store.py`).

Real DuckDB + tmp_path filesystem throughout — no `create_app()`, no HTTP,
no repository/network layer (that belongs to task C's service tests). Pure
naming/schema validation lives in `tests/test_data_app_tables_naming.py`.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from src.data_apps.tables_store import (
    CompactionResult,
    LockBusyError,
    RowCastError,
    append_part,
    bootstrap_table,
    compact_parts,
    dir_size_bytes,
    drop_table,
    list_parts,
    recount,
    refresh_meta,
    source_dir_for,
    table_lock,
    write_schema_part,
)
from src.duckdb_conn import _open_duckdb
from src.sql_ident import quote_ident

ANSWERS_COLUMNS = [{"name": "q1", "type": "VARCHAR"}]
SCORED_COLUMNS = [{"name": "q1", "type": "VARCHAR"}, {"name": "score", "type": "INTEGER"}]


def _append_and_backdate(source_dir, view, columns, rows, submitted_by, when) -> Path:
    """Append a part, then rename it as if it had been written at `when`.

    `compact_parts` derives a part's age purely from its FILENAME, not its
    mtime, so backdating the name is enough to make it a compaction
    candidate without waiting real wall-clock hours.
    """
    filename, _n, _size = append_part(source_dir, view, columns, rows, submitted_by=submitted_by)
    table_dir = source_dir / "data" / view
    old_path = table_dir / filename
    suffix = filename.rsplit("-", 1)[-1]
    ts = when.strftime("%Y%m%dT%H%M%S%f") + "Z"
    new_path = table_dir / f"{ts}-{suffix}"
    old_path.rename(new_path)
    return new_path


# --------------------------------------------------------------------------
# source_dir_for — containment
# --------------------------------------------------------------------------


def test_source_dir_for_accepts_a_normal_name(tmp_path):
    extracts_dir = tmp_path / "extracts"
    extracts_dir.mkdir()
    result = source_dir_for(extracts_dir, "data_app_x")
    assert result == (extracts_dir / "data_app_x").resolve()


def test_source_dir_for_rejects_traversal(tmp_path):
    extracts_dir = tmp_path / "extracts"
    extracts_dir.mkdir()
    with pytest.raises(ValueError):
        source_dir_for(extracts_dir, "../evil")


def test_source_dir_for_rejects_absolute_escape(tmp_path):
    extracts_dir = tmp_path / "extracts"
    extracts_dir.mkdir()
    with pytest.raises(ValueError):
        source_dir_for(extracts_dir, "../../etc/passwd")


# --------------------------------------------------------------------------
# table_lock
# --------------------------------------------------------------------------


def test_table_lock_mutual_exclusion_across_threads(tmp_path):
    source_dir = tmp_path / "src"
    source_dir.mkdir()
    events: list[str] = []

    def hold_then_release():
        with table_lock(source_dir, "v"):
            events.append("a-start")
            time.sleep(0.2)
            events.append("a-end")

    def wait_then_take():
        time.sleep(0.05)  # ensure the first thread gets there first
        with table_lock(source_dir, "v"):
            events.append("b-start")

    t1 = threading.Thread(target=hold_then_release)
    t2 = threading.Thread(target=wait_then_take)
    t1.start()
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert events.index("a-end") < events.index("b-start")


def test_table_lock_non_blocking_raises_after_retries(tmp_path):
    source_dir = tmp_path / "src"
    source_dir.mkdir()
    with (
        table_lock(source_dir, "v", blocking=True),
        pytest.raises(LockBusyError),
        table_lock(source_dir, "v", blocking=False, retries=2, retry_delay_s=0.01),
    ):
        pytest.fail("must not enter the locked region")


def test_table_lock_non_blocking_succeeds_when_free(tmp_path):
    source_dir = tmp_path / "src"
    source_dir.mkdir()
    entered = False
    with table_lock(source_dir, "v", blocking=False):
        entered = True
    assert entered


# --------------------------------------------------------------------------
# The pinned DuckDB 1.5.2 fact: CREATE VIEW over an empty glob raises IOException
# --------------------------------------------------------------------------


def test_empty_glob_raises_io_exception(tmp_path):
    conn = _open_duckdb(":memory:")
    try:
        glob = str(tmp_path / "data" / "nothing" / "*.parquet")
        with pytest.raises(duckdb.IOException):
            conn.execute(f"CREATE OR REPLACE VIEW v AS SELECT * FROM read_parquet('{glob}', union_by_name=true)")
    finally:
        conn.close()


# --------------------------------------------------------------------------
# bootstrap_table
# --------------------------------------------------------------------------


def test_bootstrap_table_creates_schema_part_meta_row_and_view(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    with table_lock(source_dir, view):
        size = bootstrap_table(source_dir, view, ANSWERS_COLUMNS, description="Survey answers")

    assert size > 0
    schema_path = source_dir / "data" / view / "_schema.parquet"
    assert schema_path.exists()
    assert schema_path.stat().st_size == size

    ext_db = source_dir / "extract.duckdb"
    conn = _open_duckdb(str(ext_db))
    try:
        meta_row = conn.execute("SELECT table_name, description, rows, size_bytes, query_mode FROM _meta").fetchone()
        assert meta_row == (view, "Survey answers", 0, size, "local")

        count = conn.execute(f'SELECT count(*) FROM "{view}"').fetchone()[0]
        assert count == 0

        cols = {d[0] for d in conn.execute(f'SELECT * FROM "{view}" LIMIT 0').description}
        assert cols == {"q1", "_submission_id", "_submitted_at", "_submitted_by"}
    finally:
        conn.close()


def test_bootstrap_table_is_idempotent_on_retry(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        size2 = bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
    ext_db = source_dir / "extract.duckdb"
    conn = _open_duckdb(str(ext_db))
    try:
        rows = conn.execute("SELECT count(*) FROM _meta WHERE table_name = ?", [view]).fetchone()[0]
        assert rows == 1
    finally:
        conn.close()
    assert size2 > 0


# --------------------------------------------------------------------------
# append_part
# --------------------------------------------------------------------------


def test_append_part_writes_one_part_with_system_columns(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, SCORED_COLUMNS)
        filename, n_rows, size_bytes = append_part(
            source_dir, view, SCORED_COLUMNS, [("yes", 5), ("no", None)], submitted_by="a@example.com"
        )

    assert n_rows == 2
    assert size_bytes > 0
    parts = list_parts(source_dir, view)
    assert [p.name for p in parts] == [filename]
    assert filename != "_schema.parquet"

    table_dir = source_dir / "data" / view
    conn = _open_duckdb(":memory:")
    try:
        glob = str(table_dir / "*.parquet")
        rows = conn.execute(
            f"SELECT q1, score, _submitted_by FROM read_parquet('{glob}', union_by_name=true) ORDER BY q1"
        ).fetchall()
        submission_ids = conn.execute(
            f"SELECT DISTINCT _submission_id FROM read_parquet('{glob}', union_by_name=true)"
        ).fetchall()
    finally:
        conn.close()
    assert rows == [("no", None, "a@example.com"), ("yes", 5, "a@example.com")]
    # Two rows in one append share one submitted_at but each gets its own submission id.
    assert len(submission_ids) == 2


def test_append_part_a_failure_mid_copy_leaves_no_stray_files(tmp_path, monkeypatch):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)

    table_dir = source_dir / "data" / view
    before = {p.name for p in table_dir.iterdir()}

    real_open = duckdb.connect

    class _FailOnCopy:
        def __init__(self, real_conn):
            self._real = real_conn

        def execute(self, sql, *args, **kwargs):
            if sql.strip().upper().startswith("COPY"):
                raise RuntimeError("simulated mid-write failure")
            return self._real.execute(sql, *args, **kwargs)

        def executemany(self, *args, **kwargs):
            return self._real.executemany(*args, **kwargs)

        def close(self):
            return self._real.close()

    def fake_connect(path, **kwargs):
        real_conn = real_open(path, **kwargs)
        if path == ":memory:":
            return _FailOnCopy(real_conn)
        return real_conn

    monkeypatch.setattr(duckdb, "connect", fake_connect)

    with table_lock(source_dir, view), pytest.raises(RuntimeError):
        append_part(source_dir, view, ANSWERS_COLUMNS, [("yes",)], submitted_by=None)

    after = {p.name for p in table_dir.iterdir()}
    assert after == before
    assert not any(name.endswith(".tmp") for name in after)
    assert not any(name.endswith(".parquet") and name != "_schema.parquet" for name in after)


def test_append_part_row_cast_error_never_echoes_value(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_scores"
    columns = [{"name": "score", "type": "INTEGER"}]
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, columns)
        with pytest.raises(RowCastError) as exc_info:
            append_part(source_dir, view, columns, [(1,), ("do-not-leak-me",)], submitted_by=None)

    err = exc_info.value
    assert err.row_index == 1
    assert err.column == "score"
    assert "do-not-leak-me" not in err.message
    assert "do-not-leak-me" not in str(err)

    table_dir = source_dir / "data" / view
    assert not any(p.name != "_schema.parquet" for p in table_dir.glob("*.parquet"))


# --------------------------------------------------------------------------
# write_schema_part — additive evolution
# --------------------------------------------------------------------------


def test_write_schema_part_evolve_old_parts_read_back_null(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        append_part(source_dir, view, ANSWERS_COLUMNS, [("yes",)], submitted_by=None)
        new_size = write_schema_part(source_dir, view, SCORED_COLUMNS)

    assert new_size > 0
    table_dir = source_dir / "data" / view
    conn = _open_duckdb(":memory:")
    try:
        glob = str(table_dir / "*.parquet")
        row = conn.execute(
            f"SELECT q1, score FROM read_parquet('{glob}', union_by_name=true) WHERE q1 = 'yes'"
        ).fetchone()
    finally:
        conn.close()
    assert row == ("yes", None)


# --------------------------------------------------------------------------
# compact_parts
# --------------------------------------------------------------------------


def test_compact_parts_merges_only_old_enough_parts_and_keeps_schema(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    now = datetime.now(UTC)
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        old1 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("a",)], None, now - timedelta(hours=10))
        old2 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("b",)], None, now - timedelta(hours=8))
        recent = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("c",)], None, now - timedelta(hours=1))
        result = compact_parts(source_dir, view, age_hours=6)

    assert isinstance(result, CompactionResult)
    assert result.skipped_reason is None
    assert set(result.merged_parts) == {old1.name, old2.name}
    assert result.rows == 2
    assert result.merged_path is not None

    remaining = {p.name for p in (source_dir / "data" / view).glob("*.parquet")}
    assert "_schema.parquet" in remaining
    assert old1.name not in remaining
    assert old2.name not in remaining
    assert recent.name in remaining
    assert result.merged_path.name in remaining


def test_compact_parts_preserves_row_counts(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    now = datetime.now(UTC)
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("a",), ("b",)], None, now - timedelta(hours=10))
        _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("c",)], None, now - timedelta(hours=8))
        rows_before, _size_before, _parts_before = recount(source_dir, view)
        result = compact_parts(source_dir, view, age_hours=6)
        rows_after, _size_after, parts_after = recount(source_dir, view)

    assert result.rows == 3
    assert rows_before == rows_after == 3
    assert parts_after == 1  # the two old parts collapsed into one


def test_compact_parts_too_few_parts(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    now = datetime.now(UTC)
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("a",)], None, now - timedelta(hours=10))
        result = compact_parts(source_dir, view, age_hours=6)
    assert result.skipped_reason == "too_few_parts"
    assert result.merged_path is None
    assert result.merged_parts == []


def test_compact_parts_too_large(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    now = datetime.now(UTC)
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("a",)], None, now - timedelta(hours=10))
        _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("b",)], None, now - timedelta(hours=9))
        result = compact_parts(source_dir, view, age_hours=6, max_candidate_bytes=1)
    assert result.skipped_reason == "too_large"


def test_compact_parts_only_oldest_fraction_limits_selection(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    now = datetime.now(UTC)
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        p1 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("a",)], None, now - timedelta(hours=20))
        p2 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("b",)], None, now - timedelta(hours=15))
        _p3 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("c",)], None, now - timedelta(hours=10))
        _p4 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("d",)], None, now - timedelta(hours=8))
        result = compact_parts(source_dir, view, age_hours=6, only_oldest_fraction=0.5)
    assert set(result.merged_parts) == {p1.name, p2.name}


# --------------------------------------------------------------------------
# recount / dir_size_bytes
# --------------------------------------------------------------------------


def test_recount(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        append_part(source_dir, view, ANSWERS_COLUMNS, [("a",), ("b",)], submitted_by=None)
        append_part(source_dir, view, ANSWERS_COLUMNS, [("c",)], submitted_by=None)

    rows, size_bytes, part_count = recount(source_dir, view)
    assert rows == 3
    assert part_count == 2
    assert size_bytes > 0
    assert size_bytes == dir_size_bytes(source_dir, view)


def test_recount_empty_table(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
    rows, size_bytes, part_count = recount(source_dir, view)
    assert rows == 0
    assert part_count == 0
    assert size_bytes > 0  # the schema part itself has bytes


# --------------------------------------------------------------------------
# refresh_meta
# --------------------------------------------------------------------------


def test_refresh_meta_updates_stats(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        ok = refresh_meta(source_dir, view, rows=5, size_bytes=1234)
    assert ok is True
    ext_db = source_dir / "extract.duckdb"
    conn = _open_duckdb(str(ext_db))
    try:
        row = conn.execute("SELECT rows, size_bytes FROM _meta WHERE table_name = ?", [view]).fetchone()
    finally:
        conn.close()
    assert row == (5, 1234)


def test_refresh_meta_never_raises_when_meta_missing(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    source_dir.mkdir(parents=True)
    ok = refresh_meta(source_dir, "nonexistent_view", rows=1, size_bytes=1, retries=1)
    assert ok is False


# --------------------------------------------------------------------------
# drop_table
# --------------------------------------------------------------------------


def test_drop_table_returns_true_when_meta_becomes_empty(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        result = drop_table(source_dir, view)
    assert result is True
    assert not (source_dir / "data" / view).exists()


def test_drop_table_returns_false_when_other_tables_remain(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    with table_lock(source_dir, "v1"):
        bootstrap_table(source_dir, "v1", ANSWERS_COLUMNS)
    with table_lock(source_dir, "v2"):
        bootstrap_table(source_dir, "v2", ANSWERS_COLUMNS)

    with table_lock(source_dir, "v1"):
        result = drop_table(source_dir, "v1")

    assert result is False
    assert not (source_dir / "data" / "v1").exists()
    assert (source_dir / "data" / "v2").exists()


# --- compaction commit protocol (Devin review on #2397) -----------------------
# The merge output is staged under `data/<view>/.compact/` (outside the live
# glob) and committed through a manifest; an interruption or unlink failure
# after the rename leaves duplicates only until the next locked operation
# reconciles them, never durably.


def _rows(source_dir, view) -> int:
    return recount(source_dir, view)[0]


def test_compaction_unlink_failure_keeps_manifest_and_next_operation_repairs(tmp_path, monkeypatch):
    from pathlib import Path as _P

    from src.data_apps import tables_store as ts

    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    now = datetime.now(UTC)
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        old1 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("a",)], None, now - timedelta(hours=10))
        old2 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("b",)], None, now - timedelta(hours=8))
        assert _rows(source_dir, view) == 2

        real_unlink = _P.unlink
        state = {"failed": False}

        def flaky_unlink(self, missing_ok=False):
            if self.name == old2.name and not state["failed"]:
                state["failed"] = True
                raise OSError("EBUSY: simulated unlink failure")
            return real_unlink(self, missing_ok=missing_ok)

        monkeypatch.setattr(_P, "unlink", flaky_unlink)
        with pytest.raises(RuntimeError, match="could not remove merged candidates"):
            compact_parts(source_dir, view, age_hours=6)
        monkeypatch.setattr(_P, "unlink", real_unlink)

        # Interrupted state: merged part + one candidate both live → duplicates,
        # and the manifest is still there to say so.
        manifests = list((source_dir / "data" / view / ts._STAGING_DIR_NAME).glob("*.manifest.json"))
        assert len(manifests) == 1
        assert old2.exists() and not old1.exists()
        live = {p.name for p in (source_dir / "data" / view).glob("*.parquet")}
        assert old2.name in live and any(n.startswith("compact-") for n in live)  # b is on disk twice

        # The next locked operation reconciles: duplicates gone, manifest gone
        # (`recount` runs `_reconcile_compaction` first, like every locked op).
        assert _rows(source_dir, view) == 2
        assert not old2.exists()
        assert list((source_dir / "data" / view / ts._STAGING_DIR_NAME).glob("*.manifest.json")) == []


def test_reconcile_finishes_a_merge_that_crashed_after_the_rename(tmp_path):
    import json as _json

    from src.data_apps import tables_store as ts

    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    now = datetime.now(UTC)
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        old1 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("a",)], None, now - timedelta(hours=10))
        old2 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("b",)], None, now - timedelta(hours=8))
        # Craft the post-rename crash state by hand: a "merged" part in the live
        # dir (any valid parquet stands in for it) plus the manifest naming it.
        table_dir = source_dir / "data" / view
        merged = table_dir / "compact-20260101T000000Z-deadbeef.parquet"
        merged.write_bytes(old1.read_bytes())
        staging = table_dir / ts._STAGING_DIR_NAME
        staging.mkdir(exist_ok=True)
        (staging / f"{merged.name}{ts._MANIFEST_SUFFIX}").write_text(
            _json.dumps({"merged": merged.name, "candidates": [old1.name, old2.name]})
        )

        ts._reconcile_compaction(source_dir, view)

        assert merged.exists()
        assert not old1.exists() and not old2.exists()
        assert list(staging.glob("*.manifest.json")) == []


def test_reconcile_discards_a_merge_that_crashed_before_the_rename(tmp_path):
    import json as _json

    from src.data_apps import tables_store as ts

    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    now = datetime.now(UTC)
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        old1 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("a",)], None, now - timedelta(hours=10))
        old2 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("b",)], None, now - timedelta(hours=8))
        table_dir = source_dir / "data" / view
        staging = table_dir / ts._STAGING_DIR_NAME
        staging.mkdir(exist_ok=True)
        staged = staging / "compact-20260101T000000Z-cafebabe.parquet"
        staged.write_bytes(old1.read_bytes())
        (staging / f"{staged.name}{ts._MANIFEST_SUFFIX}").write_text(
            _json.dumps({"merged": staged.name, "candidates": [old1.name, old2.name]})
        )
        (staging / "compact-20260101T000001Z-00000000.parquet").write_bytes(b"stray")  # no manifest at all

        ts._reconcile_compaction(source_dir, view)

        assert old1.exists() and old2.exists(), "the candidates are the only copy — never removed"
        assert not staged.exists()
        assert list(staging.iterdir()) == []
        assert _rows(source_dir, view) == 2


def test_write_schema_part_recreates_the_inner_view_with_the_new_column(tmp_path):
    """Read through the INNER VIEW in extract.duckdb (not `read_parquet`
    directly): after an additive evolve the view exposes the new column and
    old parts read back NULL for it (Devin review on #2397)."""
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    now = datetime.now(UTC)
    wider = [*ANSWERS_COLUMNS, {"name": "score", "type": "INTEGER"}]
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("a",)], None, now - timedelta(hours=1))
        write_schema_part(source_dir, view, wider)
        _append_and_backdate(source_dir, view, wider, [("b", 7)], None, now)

    conn = _open_duckdb(str(source_dir / "extract.duckdb"))
    try:
        cols = [r[0] for r in conn.execute(f"DESCRIBE {quote_ident(view)}").fetchall()]
        rows = conn.execute(f"SELECT q1, score FROM {quote_ident(view)} ORDER BY _submitted_at").fetchall()
    finally:
        conn.close()
    assert "score" in cols
    assert rows == [("a", None), ("b", 7)]


def test_reconcile_reports_whether_the_live_part_set_changed(tmp_path):
    """`reconcile_compaction` (public) tells the caller whether it FINISHED a
    merge — that is when the durable counters need a recount (Devin round 6):
    True only after the post-rename crash case, False for a clean table and for
    the pre-rename case (the candidates stay, nothing live changed)."""
    import json as _json

    from src.data_apps import tables_store as ts

    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    now = datetime.now(UTC)
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        assert ts.reconcile_compaction(source_dir, view) is False, "no staging dir at all"

        old1 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("a",)], None, now - timedelta(hours=10))
        old2 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("b",)], None, now - timedelta(hours=8))
        table_dir = source_dir / "data" / view
        staging = table_dir / ts._STAGING_DIR_NAME
        staging.mkdir(exist_ok=True)

        # Pre-rename crash: staged output discarded, candidates untouched → no live change.
        staged = staging / "compact-20260101T000000Z-cafebabe.parquet"
        staged.write_bytes(old1.read_bytes())
        (staging / f"{staged.name}{ts._MANIFEST_SUFFIX}").write_text(
            _json.dumps({"merged": staged.name, "candidates": [old1.name, old2.name]})
        )
        assert ts.reconcile_compaction(source_dir, view) is False
        assert old1.exists() and old2.exists()

        # Post-rename crash: the merge is finished here → the live set changed.
        merged = table_dir / "compact-20260101T000001Z-deadbeef.parquet"
        merged.write_bytes(old1.read_bytes())
        (staging / f"{merged.name}{ts._MANIFEST_SUFFIX}").write_text(
            _json.dumps({"merged": merged.name, "candidates": [old1.name, old2.name]})
        )
        assert ts.reconcile_compaction(source_dir, view) is True
        assert not old1.exists() and not old2.exists()
        assert ts.reconcile_compaction(source_dir, view) is False, "idempotent: nothing left to finish"


# --------------------------------------------------------------------------
# Manifest durability + recovery from the merged part's metadata (Devin round 8)
# --------------------------------------------------------------------------


def _two_old_parts(tmp_path):
    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    now = datetime.now(UTC)
    bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
    old1 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("a",)], None, now - timedelta(hours=10))
    old2 = _append_and_backdate(source_dir, view, ANSWERS_COLUMNS, [("b",)], None, now - timedelta(hours=8))
    return source_dir, view, old1, old2


def test_manifest_is_fsynced_and_the_merged_part_records_its_candidates(tmp_path, monkeypatch):
    import os as _os

    from src.data_apps import tables_store as ts

    synced: list[int] = []
    real_fsync = _os.fsync
    monkeypatch.setattr(ts.os, "fsync", lambda fd: (synced.append(fd), real_fsync(fd)))

    source_dir, view, old1, old2 = _two_old_parts(tmp_path)
    with table_lock(source_dir, view):
        result = compact_parts(source_dir, view, age_hours=6)
    assert result.merged_path is not None
    assert len(synced) >= 2, "manifest bytes AND its directory entry are fsync'd before the publish"
    assert ts._candidates_from_parquet(result.merged_path) == sorted([old1.name, old2.name])
    assert ts._candidates_from_parquet(source_dir / "data" / view / "_schema.parquet") is None


def test_reconcile_repairs_a_corrupt_committed_manifest_from_the_merged_parts_metadata(tmp_path, monkeypatch):
    """Crash right after step 3 with a manifest that turns out unreadable: the
    merged part's own metadata names the candidates, so recovery still finishes
    the merge instead of leaving every row queryable twice."""
    from src.data_apps import tables_store as ts

    source_dir, view, old1, old2 = _two_old_parts(tmp_path)
    monkeypatch.setattr(ts, "_finish_compaction", lambda *a, **k: None)  # "crash" after the publish
    with table_lock(source_dir, view):
        result = compact_parts(source_dir, view, age_hours=6)
        assert old1.exists() and old2.exists() and result.merged_path.exists(), "duplicated state"
        manifest = source_dir / "data" / view / ts._STAGING_DIR_NAME / f"{result.merged_path.name}{ts._MANIFEST_SUFFIX}"
        manifest.write_text('{"merged": "compact-truncated')  # torn write
        monkeypatch.undo()

        assert ts.reconcile_compaction(source_dir, view) is True
        assert not old1.exists() and not old2.exists()
        assert not manifest.exists()
        assert _rows(source_dir, view) == 2


def test_a_corrupt_committed_manifest_without_metadata_fails_closed(tmp_path):
    """No manifest content and no metadata in the merged part: the duplicates
    cannot be identified, so the manifest is KEPT, appends/recounts carry on,
    and compaction refuses rather than merging the duplicates for good."""
    from src.data_apps import tables_store as ts

    source_dir, view, old1, old2 = _two_old_parts(tmp_path)
    table_dir = source_dir / "data" / view
    merged = table_dir / "compact-20260101T000000Z-deadbeef.parquet"
    merged.write_bytes(old1.read_bytes())  # a plain part: no `agnes_compaction` metadata
    staging = table_dir / ts._STAGING_DIR_NAME
    staging.mkdir(exist_ok=True)
    manifest = staging / f"{merged.name}{ts._MANIFEST_SUFFIX}"
    manifest.write_text("not json")
    with table_lock(source_dir, view):
        assert ts.reconcile_compaction(source_dir, view) is False
        assert manifest.exists(), "kept, never discarded blindly"
        assert old1.exists() and old2.exists() and merged.exists()
        assert recount(source_dir, view)[2] == 3, "recount still works (non-strict)"
        with pytest.raises(ts.CompactionRecoveryError):
            compact_parts(source_dir, view, age_hours=6)
        assert old1.exists() and old2.exists(), "compaction touched nothing"


def test_a_corrupt_manifest_for_an_uncommitted_merge_is_discarded(tmp_path):
    from src.data_apps import tables_store as ts

    source_dir, view, old1, old2 = _two_old_parts(tmp_path)
    staging = source_dir / "data" / view / ts._STAGING_DIR_NAME
    staging.mkdir(exist_ok=True)
    staged = staging / "compact-20260101T000000Z-cafebabe.parquet"
    staged.write_bytes(old1.read_bytes())
    manifest = staging / f"{staged.name}{ts._MANIFEST_SUFFIX}"
    manifest.write_text("{")
    with table_lock(source_dir, view):
        assert ts.reconcile_compaction(source_dir, view) is False
    assert not staged.exists() and not manifest.exists()
    assert old1.exists() and old2.exists(), "the candidates are the only copy"


def test_a_keyed_append_is_findable_by_its_tag_and_still_dated(tmp_path):
    from src.data_apps import tables_store as ts
    from src.data_apps.tables import idempotency_part_tag

    source_dir = tmp_path / "extracts" / "data_app_x"
    view = "app_x_answers"
    tag = idempotency_part_tag("submission-1")
    with table_lock(source_dir, view):
        bootstrap_table(source_dir, view, ANSWERS_COLUMNS)
        assert ts.find_part_by_tag(source_dir, view, tag) is None
        filename, n, _size = append_part(
            source_dir, view, ANSWERS_COLUMNS, [("a",), ("b",)], submitted_by=None, part_tag=tag
        )
        assert filename.endswith(f"-{tag}.parquet")
        found = ts.find_part_by_tag(source_dir, view, tag)
        assert found is not None and found.name == filename
        assert ts.part_row_count(found) == 2 == n
        assert ts._part_timestamp(found) is not None, "the tag replaces only the random suffix; the age is still parsed"
        # An unrelated random-suffix part and a compaction output never match a tag glob.
        append_part(source_dir, view, ANSWERS_COLUMNS, [("c",)], submitted_by=None)
        assert ts.find_part_by_tag(source_dir, view, idempotency_part_tag("submission-2")) is None
