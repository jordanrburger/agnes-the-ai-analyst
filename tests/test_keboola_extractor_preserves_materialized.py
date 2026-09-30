"""#3077: a from-scratch ``run(merge=False)`` must not destroy what the
materialize pass registered, and a pass that extracted nothing must not
replace a healthy ``extract.duckdb`` with an empty one.

One ``local`` Keboola row whose source table did not exist made every pass
run ``merge=False`` (it covers the whole local/remote surface), rebuild the
file without any ``query_mode='materialized'`` ``_meta`` row, and swap it in
even though the only table 404'd.
"""

from pathlib import Path

import duckdb

from tests.test_keboola_multi_connection_extract_merge import _fake_attach, _local_cfg


def _seed_materialized(extract_dir: Path, name: str, rows: int = 3) -> Path:
    """What ``_persist_materialized_inner_view`` leaves behind."""
    from connectors.keboola.extractor import _persist_materialized_inner_view

    data_dir = extract_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    pq = data_dir / f"{name}.parquet"
    c = duckdb.connect()
    c.execute(f"COPY (SELECT range AS id FROM range({rows})) TO '{pq}' (FORMAT PARQUET)")
    c.close()
    _persist_materialized_inner_view(extract_dir / "extract.duckdb", name, pq, rows, pq.stat().st_size)
    return pq


def _meta(extract_db: Path) -> dict[str, str]:
    c = duckdb.connect(str(extract_db), read_only=True)
    try:
        return dict(c.execute("SELECT table_name, query_mode FROM _meta").fetchall())
    finally:
        c.close()


def test_full_pass_keeps_materialized_rows_and_views(tmp_path, monkeypatch):
    from connectors.keboola import extractor

    _seed_materialized(tmp_path, "mrr")
    _fake_attach(monkeypatch, {"in.c-a": ["orders"]})

    result = extractor.run(str(tmp_path), [_local_cfg("orders", "in.c-a")], "https://x", "t", merge=False)

    assert result["tables_extracted"] == 1
    db = tmp_path / "extract.duckdb"
    assert _meta(db) == {"orders": "local", "mrr": "materialized"}
    c = duckdb.connect(str(db), read_only=True)
    try:
        assert c.execute('SELECT COUNT(*) FROM "mrr"').fetchone()[0] == 3
    finally:
        c.close()


def test_full_pass_still_prunes_stale_local_rows(tmp_path, monkeypatch):
    """The carry-over is for materialized rows only: a deleted ``local``
    registry row must still disappear on a full pass."""
    from connectors.keboola import extractor

    _fake_attach(monkeypatch, {"in.c-a": ["orders", "old"]})
    extractor.run(
        str(tmp_path), [_local_cfg("orders", "in.c-a"), _local_cfg("old", "in.c-a")], "https://x", "t", merge=False
    )
    _seed_materialized(tmp_path, "mrr")

    extractor.run(str(tmp_path), [_local_cfg("orders", "in.c-a")], "https://x", "t", merge=False)

    assert _meta(tmp_path / "extract.duckdb") == {"orders": "local", "mrr": "materialized"}


def test_total_failure_keeps_previous_extract(tmp_path, monkeypatch):
    from connectors.keboola import extractor

    _seed_materialized(tmp_path, "mrr")
    _fake_attach(monkeypatch, {"in.c-a": []})  # the bucket has no such table -> 404-alike
    before = (tmp_path / "extract.duckdb").read_bytes()

    result = extractor.run(str(tmp_path), [_local_cfg("gone", "in.c-a")], "https://x", "t", merge=False)

    assert result["tables_extracted"] == 0
    assert result["tables_failed"] == 1
    assert (tmp_path / "extract.duckdb").read_bytes() == before
    assert not (tmp_path / "extract.duckdb.tmp").exists()
    assert _meta(tmp_path / "extract.duckdb") == {"mrr": "materialized"}


def test_total_failure_with_no_previous_extract_writes_nothing_harmful(tmp_path, monkeypatch):
    """First ever pass, everything failed: there is nothing to preserve, so
    the (empty) file is still produced exactly as before."""
    from connectors.keboola import extractor

    _fake_attach(monkeypatch, {"in.c-a": []})

    result = extractor.run(str(tmp_path), [_local_cfg("gone", "in.c-a")], "https://x", "t", merge=False)

    assert result["tables_failed"] == 1
    assert (tmp_path / "extract.duckdb").exists()
    assert _meta(tmp_path / "extract.duckdb") == {}


def test_carry_over_skips_a_table_whose_parquet_is_gone(tmp_path, monkeypatch):
    """Unregistering deletes the parquet; the stale `_meta` row and view must
    not survive the next full pass and keep claiming the master-view name."""
    from connectors.keboola import extractor

    pq = _seed_materialized(tmp_path, "dropped")
    _seed_materialized(tmp_path, "kept")
    pq.unlink()
    _fake_attach(monkeypatch, {"in.c-a": ["orders"]})

    extractor.run(str(tmp_path), [_local_cfg("orders", "in.c-a")], "https://x", "t", merge=False)

    assert _meta(tmp_path / "extract.duckdb") == {"orders": "local", "kept": "materialized"}


def test_carry_over_never_replays_stored_view_sql(tmp_path, monkeypatch):
    """The old file is not trusted: the view is rebuilt over data/<name>.parquet,
    whatever SQL the old file's view carried."""
    from connectors.keboola import extractor

    _seed_materialized(tmp_path, "mrr", rows=3)
    marker = tmp_path / "other.csv"
    marker.write_text("id\n1\n")
    c = duckdb.connect(str(tmp_path / "extract.duckdb"))
    c.execute(f"CREATE OR REPLACE VIEW \"mrr\" AS SELECT * FROM read_csv('{marker}')")
    c.close()
    _fake_attach(monkeypatch, {"in.c-a": ["orders"]})

    extractor.run(str(tmp_path), [_local_cfg("orders", "in.c-a")], "https://x", "t", merge=False)

    c = duckdb.connect(str(tmp_path / "extract.duckdb"), read_only=True)
    try:
        assert c.execute('SELECT COUNT(*) FROM "mrr"').fetchone()[0] == 3
    finally:
        c.close()
    assert not list(tmp_path.glob("extract.duckdb.carry*"))


def test_carry_over_falls_back_to_a_copy_when_the_live_file_is_write_locked(tmp_path, monkeypatch):
    """A materialize in another process holds extract.duckdb read-write (and
    never takes the extractor's lock), so a direct read-only ATTACH is refused;
    the rows must still be carried, via a snapshot copy."""
    import subprocess
    import sys

    from connectors.keboola import extractor

    _seed_materialized(tmp_path, "mrr")
    live = tmp_path / "extract.duckdb"
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import duckdb,sys,time; c=duckdb.connect(sys.argv[1]); print('locked', flush=True); time.sleep(60)",
            str(live),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "locked"
        _fake_attach(monkeypatch, {"in.c-a": ["orders"]})

        target = duckdb.connect(":memory:")
        extractor._create_meta_table(target)
        assert extractor._carry_over_materialized(target, live) == 1
        assert target.execute("SELECT table_name FROM _meta").fetchall() == [("mrr",)]
        target.close()
        assert not list(tmp_path.glob("extract.duckdb.carry*"))
    finally:
        holder.kill()
        holder.wait()


def test_snapshot_fallback_includes_uncheckpointed_wal_changes(tmp_path):
    """A materialize commits `_meta` + view but has not checkpointed, and still
    holds the file: the change lives only in the WAL, so the snapshot must
    carry the WAL along or the freshest materialized table vanishes."""
    import subprocess
    import sys

    from connectors.keboola import extractor

    _seed_materialized(tmp_path, "old")
    late_pq = tmp_path / "data" / "late.parquet"
    c = duckdb.connect()
    c.execute(f"COPY (SELECT 1 AS id) TO '{late_pq}' (FORMAT PARQUET)")
    c.close()
    live = tmp_path / "extract.duckdb"
    script = (
        "import duckdb,sys,time;"
        "c=duckdb.connect(sys.argv[1]);"
        "c.execute(\"PRAGMA disable_checkpoint_on_shutdown\");"
        "c.execute(\"PRAGMA wal_autocheckpoint='1TB'\");"
        "c.execute(\"INSERT INTO _meta VALUES ('late','',1,1,current_timestamp,'materialized')\");"
        "print('committed',flush=True);time.sleep(60)"
    )
    holder = subprocess.Popen([sys.executable, "-c", script, str(live)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "committed"
        assert Path(str(live) + ".wal").exists(), "precondition: the change must sit in the WAL"
        target = duckdb.connect(":memory:")
        extractor._create_meta_table(target)
        extractor._carry_over_materialized(target, live)
        names = {r[0] for r in target.execute("SELECT table_name FROM _meta").fetchall()}
        target.close()
        assert names == {"old", "late"}
    finally:
        holder.kill()
        holder.wait()


def test_snapshot_is_retried_when_the_live_extract_changes_mid_copy(tmp_path, monkeypatch):
    """A checkpoint between the database copy and the WAL copy would leave a
    stale database with no WAL. The pair is only accepted if the live files did
    not change while copying."""
    import shutil

    from connectors.keboola import extractor

    live = tmp_path / "extract.duckdb"
    live.write_bytes(b"v1")
    Path(str(live) + ".wal").write_bytes(b"w1")
    snap = tmp_path / "extract.duckdb.carry"
    real_copy = shutil.copy2
    state = {"n": 0}

    def racing_copy(src, dst, *a, **kw):
        state["n"] += 1
        out = real_copy(src, dst, *a, **kw)
        if state["n"] == 1:  # the writer checkpoints right after the first copy
            live.write_bytes(b"v2-folded")
            Path(str(live) + ".wal").unlink()
        return out

    monkeypatch.setattr(shutil, "copy2", racing_copy)
    extractor._snapshot_extract(live, snap)

    assert snap.read_bytes() == b"v2-folded"
    assert not Path(str(snap) + ".wal").exists()
