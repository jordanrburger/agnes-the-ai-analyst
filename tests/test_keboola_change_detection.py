"""The scheduled Keboola sync downloads only what changed upstream.

A `local` row that is DUE by its `sync_schedule` used to be re-downloaded on
every tick regardless of whether Storage had received new data. Now the bare
sweep asks Storage first (`lastImportDate` / `lastChangeDate`, one bucket
listing per connection) and drops a due row whose parquet is already newer
than anything upstream (`connectors.keboola.change_detection`, wired in
`app.api.sync._drop_unchanged_keboola_rows`).

Three layers:
  1. the pure rule — `select_unchanged` — with every fail-open case;
  2. the two I/O helpers against a real `extract.duckdb` and a fake listing;
  3. `_run_sync` end-to-end: an unchanged table is left out of the extractor's
     stdin, the pass merges instead of pruning, the job result names the
     skipped rows, and the two bypasses (`tables=[...]`, switch off) extract.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar

import pytest

from app.api import sync as sync_module
from connectors.keboola import change_detection as cd
from src.duckdb_conn import _open_duckdb
from src.repositories.table_registry import TableRegistryRepository

T0 = datetime(2026, 9, 23, 8, 0, tzinfo=UTC)
EARLIER = T0 - timedelta(hours=1)
LATER = T0 + timedelta(minutes=1)


def _row(name="orders", bucket="in.c-sales", source_table=None):
    return {"id": name, "name": name, "bucket": bucket, "source_table": source_table or name, "query_mode": "local"}


def _times(last_import=EARLIER, last_change=None, is_alias=False):
    return cd.UpstreamChangeTimes(last_import=last_import, last_change=last_change, is_alias=is_alias)


# ---- Layer 1: the rule ------------------------------------------------------


class TestSelectUnchanged:
    def test_import_older_than_extraction_is_skipped(self):
        skipped = cd.select_unchanged([_row()], {"in.c-sales.orders": _times(EARLIER)}, {"orders": T0})
        assert [s["table"] for s in skipped] == ["orders"]
        assert skipped[0]["reason"] == cd.SKIP_REASON_UNCHANGED
        assert skipped[0]["table_id"] == "in.c-sales.orders"

    def test_import_equal_to_extraction_is_skipped(self):
        """`extracted_at` is the run's start; an import stamped at exactly
        that instant was visible to it."""
        assert cd.select_unchanged([_row()], {"in.c-sales.orders": _times(T0)}, {"orders": T0})

    def test_import_newer_than_extraction_is_extracted(self):
        assert cd.select_unchanged([_row()], {"in.c-sales.orders": _times(LATER)}, {"orders": T0}) == []

    def test_a_newer_change_date_alone_forces_extraction(self):
        """A row deletion or schema change bumps `lastChangeDate` without an
        import — the wider signal must win."""
        upstream = {"in.c-sales.orders": _times(last_import=EARLIER, last_change=LATER)}
        assert cd.select_unchanged([_row()], upstream, {"orders": T0}) == []

    def test_no_timestamp_at_all_is_extracted(self):
        upstream = {"in.c-sales.orders": _times(last_import=None, last_change=None)}
        assert cd.select_unchanged([_row()], upstream, {"orders": T0}) == []

    def test_alias_tables_are_never_skipped(self):
        """An alias's own dates do not describe its source table."""
        upstream = {"in.c-sales.orders": _times(EARLIER, is_alias=True)}
        assert cd.select_unchanged([_row()], upstream, {"orders": T0}) == []

    def test_no_extract_on_disk_is_extracted(self):
        assert cd.select_unchanged([_row()], {"in.c-sales.orders": _times(EARLIER)}, {}) == []

    def test_table_missing_from_listing_is_extracted(self):
        assert cd.select_unchanged([_row()], {}, {"orders": T0}) == []

    def test_row_without_bucket_is_extracted(self):
        assert cd.select_unchanged([_row(bucket="")], {"orders": _times(EARLIER)}, {"orders": T0}) == []

    def test_row_whose_last_sync_errored_is_extracted(self):
        """Its parquet may be stale or missing whatever Storage says."""
        upstream = {"in.c-sales.orders": _times(EARLIER)}
        assert cd.select_unchanged([_row()], upstream, {"orders": T0}, failed_names={"orders"}) == []

    @pytest.mark.parametrize(
        "filters",
        [
            '[{"column": "d", "operator": "ge", "values": ["{{last_3_months}}"]}]',
            [{"column": "d", "operator": "eq", "values": ["{{today}}"]}],
        ],
    )
    def test_a_moving_date_window_is_always_re_extracted(self, filters):
        """`{{last_3_months}}` selects a different window tomorrow even if
        Storage never receives a byte — the schedule, not upstream, decides."""
        row = {**_row(), "where_filters": filters}
        assert cd.select_unchanged([row], {"in.c-sales.orders": _times(EARLIER)}, {"orders": T0}) == []

    def test_a_static_where_filter_can_still_be_skipped(self):
        row = {**_row(), "where_filters": '[{"column": "country", "operator": "eq", "values": ["CZ"]}]'}
        assert cd.select_unchanged([row], {"in.c-sales.orders": _times(EARLIER)}, {"orders": T0})

    def test_a_meta_row_whose_parquet_is_gone_is_re_extracted(self):
        upstream = {"in.c-sales.orders": _times(EARLIER)}
        assert cd.select_unchanged([_row()], upstream, {"orders": T0}, data_present=lambda _n: False) == []
        assert cd.select_unchanged([_row()], upstream, {"orders": T0}, data_present=lambda _n: True)

    def test_local_data_present_accepts_a_file_or_a_partition_dir(self, tmp_path):
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "orders.parquet").write_bytes(b"")
        (tmp_path / "data" / "sales").mkdir()
        assert cd.local_data_present(tmp_path, "orders") is True
        assert cd.local_data_present(tmp_path, "sales") is True
        assert cd.local_data_present(tmp_path, "missing") is False

    def test_bucket_prefixed_source_table_resolves_to_the_same_id(self):
        """Rows from the pre-fix wizard store `<bucket>.<table>` in
        `source_table`; the id must not double the bucket."""
        row = _row(source_table="in.c-sales.orders")
        assert cd.keboola_table_id(row) == "in.c-sales.orders"
        assert cd.select_unchanged([row], {"in.c-sales.orders": _times(EARLIER)}, {"orders": T0})

    def test_only_the_unchanged_rows_of_a_mixed_pass_are_skipped(self):
        rows = [_row("orders"), _row("customers"), _row("invoices")]
        upstream = {
            "in.c-sales.orders": _times(EARLIER),
            "in.c-sales.customers": _times(EARLIER),
            "in.c-sales.invoices": _times(LATER),
        }
        on_disk = {"orders": T0, "customers": T0, "invoices": T0}
        assert sorted(s["table"] for s in cd.select_unchanged(rows, upstream, on_disk)) == ["customers", "orders"]


class TestParseStorageTimestamp:
    @pytest.mark.parametrize(
        "raw",
        ["2026-09-23T10:00:00+0200", "2026-09-23T10:00:00+02:00", "2026-09-23T08:00:00Z", "2026-09-23T08:00:00"],
    )
    def test_every_storage_shape_lands_on_the_same_utc_instant(self, raw):
        assert cd.parse_storage_timestamp(raw) == T0

    @pytest.mark.parametrize("raw", [None, "", "yesterday", 12345])
    def test_garbage_is_none_not_an_exception(self, raw):
        assert cd.parse_storage_timestamp(raw) is None


# ---- Layer 2: the I/O helpers -------------------------------------------------


def _write_extract(path: Path, rows: dict[str, datetime | None], query_mode="local") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = _open_duckdb(str(path))
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS _meta (table_name VARCHAR, description VARCHAR, rows BIGINT, "
            "size_bytes BIGINT, extracted_at TIMESTAMP, query_mode VARCHAR)"
        )
        for name, stamp in rows.items():
            conn.execute("INSERT INTO _meta VALUES (?, '', 1, 1, ?, ?)", [name, stamp, query_mode])
    finally:
        conn.close()


class TestReadExtractedAt:
    def test_reads_local_rows_as_aware_utc(self, tmp_path):
        db = tmp_path / "extract.duckdb"
        _write_extract(db, {"orders": T0})
        assert cd.read_extracted_at(db) == {"orders": T0}

    def test_missing_file_means_nothing_is_known(self, tmp_path):
        assert cd.read_extracted_at(tmp_path / "nope.duckdb") == {}

    def test_remote_rows_and_null_stamps_are_ignored(self, tmp_path):
        db = tmp_path / "extract.duckdb"
        _write_extract(db, {"live": T0}, query_mode="remote")
        _write_extract(db, {"orders": None})
        assert cd.read_extracted_at(db) == {}

    def test_an_extract_without_meta_is_not_an_error(self, tmp_path):
        db = tmp_path / "extract.duckdb"
        _open_duckdb(str(db)).close()
        assert cd.read_extracted_at(db) == {}


class TestFetchUpstreamChangeTimes:
    def test_one_listing_per_distinct_bucket(self):
        calls = []

        def list_tables(bucket_id):
            calls.append(bucket_id)
            return [{"id": f"{bucket_id}.t", "lastImportDate": "2026-09-23T08:00:00Z", "isAlias": False}]

        out = cd.fetch_upstream_change_times(list_tables, ["in.c-a", "in.c-b", "in.c-a"])
        assert calls == ["in.c-a", "in.c-b"]
        assert out["in.c-a.t"].last_import == T0
        assert out["in.c-a.t"].is_alias is False

    def test_a_failing_bucket_is_absent_not_fatal(self):
        def list_tables(bucket_id):
            if bucket_id == "in.c-bad":
                raise RuntimeError("403")
            return [{"id": "in.c-ok.t", "lastChangeDate": "2026-09-23T08:00:00Z"}]

        out = cd.fetch_upstream_change_times(list_tables, ["in.c-bad", "in.c-ok"])
        assert set(out) == {"in.c-ok.t"}
        assert out["in.c-ok.t"].newest == T0


# ---- Layer 3: _run_sync end-to-end --------------------------------------------

_SURFACE = ("kbc_orders", "kbc_customers", "kbc_invoices")


class _FakeStorageClient:
    """Stands in for `KeboolaStorageClient`: `listing` is what every bucket
    listing returns; `calls` records the bucket ids asked for."""

    listing: ClassVar[list[dict]] = []
    calls: ClassVar[list[str]] = []

    def __init__(self, *, url, token, session=None):
        assert url and token, "the parent must resolve a credential before asking Storage"

    def list_tables(self, bucket_id=None):
        type(self).calls.append(bucket_id)
        return list(type(self).listing)


def _listing(**last_import_by_table: datetime) -> list[dict]:
    return [
        {"id": f"in.c-foo.{name}", "lastImportDate": stamp.isoformat(), "lastChangeDate": stamp.isoformat()}
        for name, stamp in last_import_by_table.items()
    ]


@pytest.fixture
def harness(tmp_path, monkeypatch):
    """Registry with three Keboola local rows, an extract whose `_meta` says
    every one was pulled at T0, the extractor subprocess faked (recording
    argv + the JSON table list on stdin), the orchestrator stubbed."""
    import src.db as _db_mod

    data_dir = tmp_path / "data"
    (data_dir / "state").mkdir(parents=True)
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("KEBOOLA_STACK_URL", "https://example.invalid")
    monkeypatch.setenv("KEBOOLA_STORAGE_TOKEN", "fake")
    monkeypatch.delenv("AGNES_KEBOOLA_SKIP_UNCHANGED", raising=False)

    conn = _db_mod.get_system_db()
    repo = TableRegistryRepository(conn)
    for name in _SURFACE:
        repo.register(
            id=name, name=name, source_type="keboola", query_mode="local", bucket="in.c-foo", source_table=name
        )
    _db_mod.close_system_db()

    _write_extract(data_dir / "extracts" / "keboola" / "extract.duckdb", {n: T0 for n in _SURFACE})
    (data_dir / "extracts" / "keboola" / "data").mkdir()
    for name in _SURFACE:
        (data_dir / "extracts" / "keboola" / "data" / f"{name}.parquet").write_bytes(b"")

    monkeypatch.setattr("app.instance_config.get_data_source_type", lambda: "keboola")
    monkeypatch.setattr("app.instance_config.get_value", lambda *args, **kw: kw.get("default", ""))

    _FakeStorageClient.listing = []
    _FakeStorageClient.calls = []
    monkeypatch.setattr("connectors.keboola.storage_api.KeboolaStorageClient", _FakeStorageClient)

    invocations: list[dict] = []

    class _FakePopen:
        def __init__(self, cmd, **kwargs):
            self._cmd = list(cmd)
            self.returncode = 0
            self.pid = 999

        def communicate(self, input=None, timeout=None):
            invocations.append({"cmd": self._cmd, "tables": [tc["name"] for tc in json.loads(input)]})
            return ("{}", "")

    monkeypatch.setattr(sync_module.subprocess, "Popen", _FakePopen)
    monkeypatch.setattr(
        "app.api.sync._run_materialized_pass",
        lambda _conn, _bq, *, tables=None, source_type=None: {"materialized": [], "skipped": [], "errors": []},
    )

    class _OrchStub:
        def rebuild(self):
            return {}

    monkeypatch.setattr("src.orchestrator.SyncOrchestrator", lambda *a, **kw: _OrchStub())
    return invocations


def test_unchanged_tables_are_left_out_and_the_pass_merges(harness):
    """Two of three tables last imported before T0 → only the third reaches
    the extractor, with `--merge` so the two keep their views, and the job
    result names them."""
    _FakeStorageClient.listing = _listing(kbc_orders=EARLIER, kbc_customers=EARLIER, kbc_invoices=LATER)
    sink: dict = {}

    assert sync_module._run_sync(tables=None, result_sink=sink) is True

    assert len(harness) == 1
    assert harness[0]["tables"] == ["kbc_invoices"]
    assert "--merge" in harness[0]["cmd"], "a pass narrowed by the change check must not prune its siblings"
    assert sorted(s["table"] for s in sink["skipped_unchanged"]) == ["kbc_customers", "kbc_orders"]
    assert sink["synced_tables"] == ["kbc_invoices"], "a skipped table is not a synced one"
    assert _FakeStorageClient.calls == ["in.c-foo"], "one listing per bucket, not one per table"


def test_nothing_changed_means_no_extractor_run_at_all(harness):
    _FakeStorageClient.listing = _listing(kbc_orders=EARLIER, kbc_customers=EARLIER, kbc_invoices=EARLIER)
    sink: dict = {}

    assert sync_module._run_sync(tables=None, result_sink=sink) is True

    assert harness == []
    assert len(sink["skipped_unchanged"]) == 3
    assert sink["synced_tables"] == []


def test_everything_changed_keeps_the_full_sweep_prune(harness):
    _FakeStorageClient.listing = _listing(kbc_orders=LATER, kbc_customers=LATER, kbc_invoices=LATER)
    sink: dict = {}

    sync_module._run_sync(tables=None, result_sink=sink)

    assert len(harness) == 1
    assert sorted(harness[0]["tables"]) == sorted(_SURFACE)
    assert "--merge" not in harness[0]["cmd"]
    assert sink["skipped_unchanged"] == []


def test_an_explicit_trigger_extracts_even_an_unchanged_table(harness):
    """`tables=[...]` is the operator saying "now" — it bypasses the change
    check the same way it bypasses the schedule."""
    _FakeStorageClient.listing = _listing(kbc_orders=EARLIER, kbc_customers=EARLIER, kbc_invoices=EARLIER)
    sink: dict = {}

    sync_module._run_sync(tables=["kbc_orders"], result_sink=sink)

    assert len(harness) == 1
    assert harness[0]["tables"] == ["kbc_orders"]
    assert sink["skipped_unchanged"] == []
    assert _FakeStorageClient.calls == [], "no Storage lookup on the explicit path"


def test_switch_off_restores_download_everything(harness, monkeypatch):
    monkeypatch.setenv("AGNES_KEBOOLA_SKIP_UNCHANGED", "false")
    _FakeStorageClient.listing = _listing(kbc_orders=EARLIER, kbc_customers=EARLIER, kbc_invoices=EARLIER)
    sink: dict = {}

    sync_module._run_sync(tables=None, result_sink=sink)

    assert len(harness) == 1
    assert sorted(harness[0]["tables"]) == sorted(_SURFACE)
    assert sink["skipped_unchanged"] == []
    assert _FakeStorageClient.calls == []


def test_a_storage_failure_falls_open_to_extracting(harness, monkeypatch):
    def _boom(self, bucket_id=None):
        raise RuntimeError("storage down")

    monkeypatch.setattr(_FakeStorageClient, "list_tables", _boom)

    sync_module._run_sync(tables=None)

    assert len(harness) == 1
    assert sorted(harness[0]["tables"]) == sorted(_SURFACE)


def test_a_table_whose_last_sync_errored_is_re_extracted(harness):
    from src.repositories import sync_state_repo

    sync_state_repo().set_error("kbc_orders", "export failed", key_kind="id")
    _FakeStorageClient.listing = _listing(kbc_orders=EARLIER, kbc_customers=EARLIER, kbc_invoices=EARLIER)
    sink: dict = {}

    sync_module._run_sync(tables=None, result_sink=sink)

    assert len(harness) == 1
    assert harness[0]["tables"] == ["kbc_orders"]
    assert sorted(s["table"] for s in sink["skipped_unchanged"]) == ["kbc_customers", "kbc_invoices"]
