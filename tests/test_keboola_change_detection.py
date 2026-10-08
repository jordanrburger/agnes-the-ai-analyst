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

    def test_an_import_inside_the_safety_margin_is_extracted(self):
        """Storage stamps whole seconds from its own clock: an import that
        landed 300 ms AFTER the snapshot can read as equal to or earlier than
        `extracted_at`. Equal, and anything within the margin, must extract."""
        for stamp in (T0, T0 - timedelta(seconds=1), T0 - cd.SKIP_SAFETY_MARGIN + timedelta(seconds=1)):
            assert cd.select_unchanged([_row()], {"in.c-sales.orders": _times(stamp)}, {"orders": T0}) == []

    def test_an_import_exactly_at_the_margin_is_skipped(self):
        stamp = T0 - cd.SKIP_SAFETY_MARGIN
        assert cd.select_unchanged([_row()], {"in.c-sales.orders": _times(stamp)}, {"orders": T0})

    def test_a_changed_extraction_input_is_extracted_even_when_storage_stood_still(self):
        """`where_filters: country = CZ` → `country = DE` with no Storage
        import in between: the parquet on disk is CZ rows and must go."""
        row = {**_row(), "where_filters": '[{"column": "country", "operator": "eq", "values": ["DE"]}]'}
        recorded = cd.extraction_fingerprint(
            {**_row(), "where_filters": '[{"column": "country", "operator": "eq", "values": ["CZ"]}]'}
        )
        upstream = {"in.c-sales.orders": _times(EARLIER)}
        assert cd.select_unchanged([row], upstream, {"orders": T0}, fingerprints={"orders": recorded}) == []
        assert cd.select_unchanged(
            [row], upstream, {"orders": T0}, fingerprints={"orders": cd.extraction_fingerprint(row)}
        )

    def test_no_recorded_fingerprint_is_extracted(self):
        """The first sweep after the upgrade, or a table never extracted
        since: nothing proves what is on disk matches the row."""
        upstream = {"in.c-sales.orders": _times(EARLIER)}
        assert cd.select_unchanged([_row()], upstream, {"orders": T0}, fingerprints={}) == []

    @pytest.mark.parametrize(
        "field", ["bucket", "source_table", "sync_strategy", "primary_key", "connection_id", "partition_by"]
    )
    def test_every_shaping_field_moves_the_fingerprint(self, field):
        base = cd.extraction_fingerprint(_row())
        assert cd.extraction_fingerprint({**_row(), field: "changed"}) != base

    def test_non_shaping_fields_do_not_move_the_fingerprint(self):
        base = cd.extraction_fingerprint(_row())
        edited = {**_row(), "description": "new text", "sync_schedule": "every 5m", "things_to_know": "x"}
        assert cd.extraction_fingerprint(edited) == base

    def test_the_connection_identity_is_part_of_the_fingerprint(self):
        """Devin BUG on #2758 round 2: the row names a connection; the stack
        or project behind that name can be repointed without the row
        changing, and the parquet on disk is then another project's data."""
        a = cd.extraction_fingerprint(_row(), "https://stack.example|project:1")
        b = cd.extraction_fingerprint(_row(), "https://stack.example|project:2")
        assert a != b
        assert a != cd.extraction_fingerprint(_row())

    def test_resolve_connection_identity_is_stack_plus_project(self):
        ident = cd.resolve_connection_identity(lambda: {"owner": {"id": 77}}, "https://Stack.Example/ ")
        assert ident == "https://stack.example|project:77"

    @pytest.mark.parametrize("verify", [dict, lambda: {"owner": {}}, lambda: None])
    def test_no_project_means_no_identity(self, verify):
        assert cd.resolve_connection_identity(verify, "https://stack.example") is None

    def test_a_failing_verify_means_no_identity_not_an_exception(self):
        def boom():
            raise RuntimeError("401")

        assert cd.resolve_connection_identity(boom, "https://stack.example") is None

    def test_a_missing_key_and_a_null_hash_the_same(self):
        """An upgrade that adds a registry column must not invalidate every
        table's record."""
        assert cd.extraction_fingerprint(_row()) == cd.extraction_fingerprint({**_row(), "partition_col": None})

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

    def test_local_data_present_accepts_a_file_or_a_populated_partition_dir(self, tmp_path):
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "orders.parquet").write_bytes(b"")
        (tmp_path / "data" / "sales").mkdir()
        (tmp_path / "data" / "sales" / "2026_09.parquet").write_bytes(b"")
        (tmp_path / "data" / "emptied").mkdir()
        assert cd.local_data_present(tmp_path, "orders") is True
        assert cd.local_data_present(tmp_path, "sales") is True
        assert cd.local_data_present(tmp_path, "emptied") is False, (
            "the view reads `<dir>/*.parquet`; a bare dir is not data"
        )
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

    def test_the_first_failing_bucket_ends_the_listing(self):
        """An unreachable stack must not cost one HTTP timeout per bucket
        before the fail-open extraction starts: stop at the first failure
        and leave every remaining bucket unlisted (so its rows extract)."""
        calls = []

        def list_tables(bucket_id):
            calls.append(bucket_id)
            if bucket_id == "in.c-bad":
                raise RuntimeError("timeout")
            return [{"id": f"{bucket_id}.t", "lastChangeDate": "2026-09-23T08:00:00Z"}]

        out = cd.fetch_upstream_change_times(list_tables, ["in.c-a", "in.c-bad", "in.c-z"])
        assert calls == ["in.c-a", "in.c-bad"], "in.c-z must not be attempted after a failure"
        assert set(out) == {"in.c-a.t"}
        assert out["in.c-a.t"].newest == T0

    def test_listed_buckets_names_only_the_buckets_storage_answered_for(self):
        """The result cannot tell an empty bucket from a failed one; the
        caller stamping "checked at" needs the buckets that were LISTED —
        an empty listing included, a failed or never-attempted one not."""

        def list_tables(bucket_id):
            if bucket_id == "in.c-bad":
                raise RuntimeError("timeout")
            return []  # an empty bucket is a successful listing

        listed: set[str] = set()
        out = cd.fetch_upstream_change_times(list_tables, ["in.c-a", "in.c-bad", "in.c-z"], listed_buckets=listed)
        assert out == {}
        assert listed == {"in.c-a"}


class TestFingerprintFile:
    def test_roundtrip_merges_and_is_atomic(self, tmp_path):
        assert cd.read_extraction_fingerprints(tmp_path) == {}
        cd.write_extraction_fingerprints(tmp_path, [_row("orders")])
        cd.write_extraction_fingerprints(tmp_path, [_row("customers")])
        recorded = cd.read_extraction_fingerprints(tmp_path)
        assert recorded == {
            "orders": cd.extraction_fingerprint(_row("orders")),
            "customers": cd.extraction_fingerprint(_row("customers")),
        }
        assert not list(tmp_path.glob(".change_detection.*.tmp")), "temp file must be renamed away"

    def test_prune_drops_records_for_tables_no_longer_registered(self, tmp_path):
        cd.write_extraction_fingerprints(tmp_path, [_row("orders"), _row("gone"), _row("renamed")])
        cd.prune_extraction_fingerprints(tmp_path, {"orders", "customers"})
        assert set(cd.read_extraction_fingerprints(tmp_path)) == {"orders"}
        # Nothing stale → the file is left alone (no rewrite).
        before = (tmp_path / cd.FINGERPRINT_FILE).stat().st_mtime_ns
        cd.prune_extraction_fingerprints(tmp_path, {"orders"})
        assert (tmp_path / cd.FINGERPRINT_FILE).stat().st_mtime_ns == before

    def test_prune_without_a_file_is_a_no_op(self, tmp_path):
        cd.prune_extraction_fingerprints(tmp_path, {"orders"})
        assert not (tmp_path / cd.FINGERPRINT_FILE).exists()

    def test_a_corrupt_file_reads_as_nothing_recorded(self, tmp_path):
        (tmp_path / cd.FINGERPRINT_FILE).write_text("{not json", encoding="utf-8")
        assert cd.read_extraction_fingerprints(tmp_path) == {}
        # …and a later write recovers rather than raising.
        cd.write_extraction_fingerprints(tmp_path, [_row()])
        assert set(cd.read_extraction_fingerprints(tmp_path)) == {"orders"}


class TestSidecarV2:
    """The v2 per-table status record (fp / checked_at / upstream_changed_at
    / last_outcome), read/write compatibility with v1, and record_change_checks."""

    def test_write_stamps_version_2_and_last_outcome_extracted(self, tmp_path):
        cd.write_extraction_fingerprints(tmp_path, [_row("orders")])
        raw = json.loads((tmp_path / cd.FINGERPRINT_FILE).read_text(encoding="utf-8"))
        assert raw["version"] == 2
        assert raw["tables"]["orders"]["fp"] == cd.extraction_fingerprint(_row("orders"))
        assert raw["tables"]["orders"]["last_outcome"] == "extracted"
        assert raw["tables"]["orders"]["checked_at"] is None
        assert raw["tables"]["orders"]["upstream_changed_at"] is None

    def test_read_extraction_fingerprints_still_returns_bare_strings(self, tmp_path):
        cd.write_extraction_fingerprints(tmp_path, [_row("orders")])
        assert cd.read_extraction_fingerprints(tmp_path) == {"orders": cd.extraction_fingerprint(_row("orders"))}

    def test_v1_file_reads_as_v2_shape_with_null_status(self, tmp_path):
        (tmp_path / cd.FINGERPRINT_FILE).write_text(
            json.dumps({"version": 1, "tables": {"orders": "deadbeef"}}), encoding="utf-8"
        )
        status = cd.read_table_status(tmp_path)
        assert status == {
            "orders": {
                "fp": "deadbeef",
                "checked_at": None,
                "upstream_changed_at": None,
                "last_outcome": None,
                "extracted_at": None,
            }
        }
        assert cd.read_extraction_fingerprints(tmp_path) == {"orders": "deadbeef"}

    def test_record_change_checks_stamps_checked_at_and_upstream_changed_at(self, tmp_path):
        cd.write_extraction_fingerprints(tmp_path, [_row("orders")])
        cd.record_change_checks(
            tmp_path,
            {"orders": {"checked_at": "2026-09-23T08:00:00+00:00", "upstream_changed_at": None, "outcome": "skipped"}},
        )
        status = cd.read_table_status(tmp_path)["orders"]
        assert status["checked_at"] == "2026-09-23T08:00:00+00:00"
        assert status["upstream_changed_at"] is None
        assert status["last_outcome"] == "skipped"

    def test_record_change_checks_with_no_outcome_preserves_last_outcome(self, tmp_path):
        cd.write_extraction_fingerprints(tmp_path, [_row("orders")])
        cd.record_change_checks(
            tmp_path,
            {
                "orders": {
                    "checked_at": "2026-09-23T08:00:00+00:00",
                    "upstream_changed_at": "2026-09-23T07:59:30+00:00",
                    "outcome": None,
                }
            },
        )
        status = cd.read_table_status(tmp_path)["orders"]
        assert status["checked_at"] == "2026-09-23T08:00:00+00:00"
        assert status["upstream_changed_at"] == "2026-09-23T07:59:30+00:00"
        assert status["last_outcome"] == "extracted", (
            "outcome=None must not clobber what write_extraction_fingerprints set"
        )

    def test_record_change_checks_skips_a_table_with_no_existing_record(self, tmp_path):
        cd.record_change_checks(
            tmp_path, {"never_extracted": {"checked_at": "x", "upstream_changed_at": None, "outcome": "skipped"}}
        )
        assert cd.read_table_status(tmp_path) == {}

    def test_write_extraction_fingerprints_preserves_checked_at(self, tmp_path):
        cd.write_extraction_fingerprints(tmp_path, [_row("orders")])
        cd.record_change_checks(
            tmp_path,
            {"orders": {"checked_at": "2026-09-23T08:00:00+00:00", "upstream_changed_at": None, "outcome": "skipped"}},
        )
        # A later extraction (the row was re-extracted on a later tick) must
        # not wipe the checked_at/upstream_changed_at the change check wrote.
        cd.write_extraction_fingerprints(tmp_path, [_row("orders")])
        status = cd.read_table_status(tmp_path)["orders"]
        assert status["checked_at"] == "2026-09-23T08:00:00+00:00"
        assert status["last_outcome"] == "extracted"

    def test_extracted_at_is_recorded_when_given_and_preserved_otherwise(self, tmp_path):
        """The materialized pass records the export's START; the extractor
        path (whose truth is `_meta.extracted_at`) passes nothing and must
        not wipe what an earlier materialized export recorded."""
        cd.write_extraction_fingerprints(tmp_path, [_row("orders")], extracted_at=T0)
        assert cd.read_table_status(tmp_path)["orders"]["extracted_at"] == T0.isoformat()
        cd.write_extraction_fingerprints(tmp_path, [_row("orders")])
        assert cd.read_table_status(tmp_path)["orders"]["extracted_at"] == T0.isoformat()
        cd.write_extraction_fingerprints(tmp_path, [_row("orders")], extracted_at=LATER)
        assert cd.read_table_status(tmp_path)["orders"]["extracted_at"] == LATER.isoformat()

    def test_relative_placeholder_in_a_materialized_source_query_counts(self):
        """A materialized row's filter spec lives in `source_query` (JSON) and
        `materialize_query` resolves the same placeholders there."""
        assert cd.has_relative_where_filter(
            {"name": "orders", "source_query": '{"where_filters": [{"column": "day", "values": ["{{today}}"]}]}'}
        )
        assert not cd.has_relative_where_filter(
            {"name": "orders", "source_query": '{"where_filters": [{"column": "day", "values": ["2026-01-01"]}]}'}
        )
        assert not cd.has_relative_where_filter({"name": "orders", "source_query": None, "where_filters": None})

    def test_prune_keeps_working_on_v2(self, tmp_path):
        cd.write_extraction_fingerprints(tmp_path, [_row("orders"), _row("gone")])
        cd.prune_extraction_fingerprints(tmp_path, {"orders"})
        status = cd.read_table_status(tmp_path)
        assert set(status) == {"orders"}
        assert status["orders"]["fp"] == cd.extraction_fingerprint(_row("orders"))


# ---- Layer 3: _run_sync end-to-end --------------------------------------------

_SURFACE = ("kbc_orders", "kbc_customers", "kbc_invoices")


class _FakeStorageClient:
    """Stands in for `KeboolaStorageClient`: `listing` is what every bucket
    listing returns; `calls` records the bucket ids asked for."""

    listing: ClassVar[list[dict]] = []
    calls: ClassVar[list[str]] = []
    # When set, every bucket listing fails the way an unreachable stack does.
    listing_fails: ClassVar[bool] = False

    def __init__(self, *, url, token, session=None):
        assert url and token, "the parent must resolve a credential before asking Storage"

    def list_tables(self, bucket_id=None):
        type(self).calls.append(bucket_id)
        if type(self).listing_fails:
            raise RuntimeError("timeout")
        return list(type(self).listing)

    # The project the fake credential reaches; a test repoints it to prove
    # the recorded fingerprint stops matching.
    project_id: ClassVar[int] = 4242

    def verify_token(self):
        return {"owner": {"id": type(self).project_id, "name": "fake"}}


_IDENTITY = "https://example.invalid|project:4242"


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

    conn = _db_mod.get_system_db()
    repo = TableRegistryRepository(conn)
    for name in _SURFACE:
        repo.register(
            id=name,
            name=name,
            source_type="keboola",
            query_mode="local",
            bucket="in.c-foo",
            source_table=name,
            sync_schedule="on_change",
        )
    registry_rows = repo.list_all()
    _db_mod.close_system_db()

    _write_extract(data_dir / "extracts" / "keboola" / "extract.duckdb", {n: T0 for n in _SURFACE})
    # What an earlier sweep would have recorded: every table extracted with
    # the registry row exactly as it stands now.
    cd.write_extraction_fingerprints(data_dir / "extracts" / "keboola", registry_rows, connection_identity=_IDENTITY)
    (data_dir / "extracts" / "keboola" / "data").mkdir()
    for name in _SURFACE:
        (data_dir / "extracts" / "keboola" / "data" / f"{name}.parquet").write_bytes(b"")

    monkeypatch.setattr("app.instance_config.get_data_source_type", lambda: "keboola")
    monkeypatch.setattr("app.instance_config.get_value", lambda *args, **kw: kw.get("default", ""))

    _FakeStorageClient.listing = []
    _FakeStorageClient.calls = []
    _FakeStorageClient.listing_fails = False
    _FakeStorageClient.project_id = 4242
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


def test_unchanged_tables_are_left_out_and_the_pass_merges(harness, tmp_path):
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

    status = cd.read_table_status(tmp_path / "data" / "extracts" / "keboola")
    assert status["kbc_orders"]["last_outcome"] == "skipped"
    assert status["kbc_customers"]["last_outcome"] == "skipped"
    assert status["kbc_orders"]["checked_at"] is not None
    assert status["kbc_invoices"]["last_outcome"] == "extracted", (
        "the extracted row's outcome is stamped by write_extraction_fingerprints, not the change check"
    )


def test_nothing_changed_means_no_extractor_run_at_all(harness):
    _FakeStorageClient.listing = _listing(kbc_orders=EARLIER, kbc_customers=EARLIER, kbc_invoices=EARLIER)
    sink: dict = {}

    assert sync_module._run_sync(tables=None, result_sink=sink) is True

    assert harness == []
    assert len(sink["skipped_unchanged"]) == 3
    assert sink["synced_tables"] == []


def test_a_failed_listing_extracts_everything_and_stamps_no_check(harness, tmp_path):
    """Storage unreachable: fail open (every due table extracts) AND record
    nothing — a `checked_at` for a bucket nobody listed would tell the admin
    a check happened that did not."""
    extract_dir = tmp_path / "data" / "extracts" / "keboola"
    cd.record_change_checks(
        extract_dir,
        {"kbc_orders": {"checked_at": "2026-09-22T08:00:00+00:00", "upstream_changed_at": None, "outcome": None}},
    )
    _FakeStorageClient.listing_fails = True
    sink: dict = {}

    assert sync_module._run_sync(tables=None, result_sink=sink) is True

    assert len(harness) == 1
    assert sorted(harness[0]["tables"]) == sorted(_SURFACE)
    assert sink["skipped_unchanged"] == []
    status = cd.read_table_status(extract_dir)
    assert status["kbc_orders"]["checked_at"] == "2026-09-22T08:00:00+00:00", "the earlier stamp is preserved"
    assert status["kbc_customers"].get("checked_at") is None, "no listing, no check stamp"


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


def test_a_scheduled_row_extracts_unconditionally_with_no_storage_lookup(harness, tmp_path, monkeypatch):
    """A table on a plain cadence (`every 1m`, not `on_change`) means
    "download when due" — exactly the pre-#2758 behaviour. It must be
    extracted even though Storage would say it is unchanged, and no bucket
    listing may happen at all when every due row is like this one."""
    import src.db as _db_mod

    conn = _db_mod.get_system_db()
    repo = TableRegistryRepository(conn)
    for name in _SURFACE:
        repo.register(
            id=name,
            name=name,
            source_type="keboola",
            query_mode="local",
            bucket="in.c-foo",
            source_table=name,
            sync_schedule="every 1m",
        )
    _db_mod.close_system_db()
    # Due: last_sync (from sync_state, unset here) is None -> always due.
    _FakeStorageClient.listing = _listing(kbc_orders=EARLIER, kbc_customers=EARLIER, kbc_invoices=EARLIER)
    sink: dict = {}

    sync_module._run_sync(tables=None, result_sink=sink)

    assert len(harness) == 1
    assert sorted(harness[0]["tables"]) == sorted(_SURFACE)
    assert sink["skipped_unchanged"] == []
    assert _FakeStorageClient.calls == [], "a scheduled (non on_change) row never triggers a Storage lookup"


def test_a_manual_row_is_never_in_the_bare_sweep_but_extracts_on_explicit_trigger(harness, tmp_path):
    import src.db as _db_mod

    conn = _db_mod.get_system_db()
    TableRegistryRepository(conn).register(
        id="kbc_orders",
        name="kbc_orders",
        source_type="keboola",
        query_mode="local",
        bucket="in.c-foo",
        source_table="kbc_orders",
        sync_schedule="manual",
    )
    _db_mod.close_system_db()
    _FakeStorageClient.listing = _listing(kbc_customers=LATER, kbc_invoices=LATER)

    sync_module._run_sync(tables=None)
    assert len(harness) == 1
    assert "kbc_orders" not in harness[0]["tables"]

    harness.clear()
    sync_module._run_sync(tables=["kbc_orders"])
    assert len(harness) == 1
    assert harness[0]["tables"] == ["kbc_orders"]


def test_a_mixed_pass_lists_the_bucket_once_and_skips_only_on_change_rows(harness, tmp_path):
    """kbc_orders/kbc_customers stay `on_change` (the harness default);
    kbc_invoices is switched to a plain cadence. Only the on_change rows are
    checked against Storage, and unchanged ones are skipped; the scheduled
    row extracts unconditionally alongside them."""
    import src.db as _db_mod

    conn = _db_mod.get_system_db()
    TableRegistryRepository(conn).register(
        id="kbc_invoices",
        name="kbc_invoices",
        source_type="keboola",
        query_mode="local",
        bucket="in.c-foo",
        source_table="kbc_invoices",
        sync_schedule="every 1m",
    )
    _db_mod.close_system_db()
    _FakeStorageClient.listing = _listing(kbc_orders=EARLIER, kbc_customers=LATER)
    sink: dict = {}

    sync_module._run_sync(tables=None, result_sink=sink)

    assert len(harness) == 1
    assert sorted(harness[0]["tables"]) == ["kbc_customers", "kbc_invoices"]
    assert sorted(s["table"] for s in sink["skipped_unchanged"]) == ["kbc_orders"]
    assert _FakeStorageClient.calls == ["in.c-foo"], "one listing for the bucket, covering only the on_change rows"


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


def test_an_edited_filter_re_extracts_even_when_storage_stood_still(harness, tmp_path):
    """Devin BUG_0001 on #2758: an admin flips `where_filters` from CZ to DE;
    Storage has no new import, so the timestamps alone would keep serving CZ
    rows forever. The recorded extraction fingerprint no longer matches, so
    the table is re-extracted — and the run records the NEW fingerprint, so
    the sweep after that skips it again."""
    import src.db as _db_mod

    conn = _db_mod.get_system_db()
    TableRegistryRepository(conn).register(
        id="kbc_orders",
        name="kbc_orders",
        source_type="keboola",
        query_mode="local",
        bucket="in.c-foo",
        source_table="kbc_orders",
        sync_schedule="on_change",
        where_filters='[{"column": "country", "operator": "eq", "values": ["DE"]}]',
    )
    edited_row = TableRegistryRepository(conn).get("kbc_orders")
    _db_mod.close_system_db()
    _FakeStorageClient.listing = _listing(kbc_orders=EARLIER, kbc_customers=EARLIER, kbc_invoices=EARLIER)
    sink: dict = {}

    sync_module._run_sync(tables=None, result_sink=sink)

    assert len(harness) == 1
    assert harness[0]["tables"] == ["kbc_orders"]
    assert sorted(s["table"] for s in sink["skipped_unchanged"]) == ["kbc_customers", "kbc_invoices"]
    recorded = cd.read_extraction_fingerprints(tmp_path / "data" / "extracts" / "keboola")
    assert recorded["kbc_orders"] == cd.extraction_fingerprint(edited_row, _IDENTITY), (
        "the run must record what it extracted with, bound to the connection it extracted through"
    )

    # Second sweep, still nothing new upstream: now the record matches → skipped.
    harness.clear()
    _write_extract(tmp_path / "data" / "extracts" / "keboola" / "extract.duckdb", {"kbc_orders": LATER})
    sink2: dict = {}
    sync_module._run_sync(tables=None, result_sink=sink2)
    assert harness == []
    assert len(sink2["skipped_unchanged"]) == 3


def test_a_repointed_connection_re_extracts_everything(harness):
    """Same rows, same Storage stamps, but the credential now reaches another
    project: the recorded fingerprints were bound to project 4242, so nothing
    may be skipped — the parquet on disk is the OLD project's data."""
    _FakeStorageClient.project_id = 9999
    _FakeStorageClient.listing = _listing(kbc_orders=EARLIER, kbc_customers=EARLIER, kbc_invoices=EARLIER)
    sink: dict = {}

    sync_module._run_sync(tables=None, result_sink=sink)

    assert len(harness) == 1
    assert sorted(harness[0]["tables"]) == sorted(_SURFACE)
    assert sink["skipped_unchanged"] == []


def test_the_record_is_bound_to_the_credential_that_extracted_not_a_later_one(harness, tmp_path, monkeypatch):
    """Devin round 3 on #2758: the identity must come from the exact
    credential handed to the subprocess. Here the project behind the
    connection "rotates" right after dispatch — every verify call after the
    second answers project 9999 — and the record must still say 4242, the
    project whose bytes are on disk. (Call 1 = the skip check, call 2 = the
    dispatch-time capture; a post-extraction re-resolve would be call 3.)"""
    calls = {"n": 0}

    def verify(self):
        calls["n"] += 1
        return {"owner": {"id": 4242 if calls["n"] <= 2 else 9999}}

    monkeypatch.setattr(_FakeStorageClient, "verify_token", verify)
    _FakeStorageClient.listing = _listing(kbc_orders=LATER, kbc_customers=LATER, kbc_invoices=LATER)

    sync_module._run_sync(tables=None)

    assert len(harness) == 1
    import src.db as _db_mod

    conn = _db_mod.get_system_db()
    live_row = TableRegistryRepository(conn).get("kbc_orders")
    _db_mod.close_system_db()
    recorded = cd.read_extraction_fingerprints(tmp_path / "data" / "extracts" / "keboola")
    assert recorded["kbc_orders"] == cd.extraction_fingerprint(live_row, _IDENTITY), (
        "recorded identity must be the one captured at dispatch (4242)"
    )
    assert recorded["kbc_orders"] != cd.extraction_fingerprint(live_row, "https://example.invalid|project:9999")
    assert calls["n"] == 2, "identity is never re-resolved after extraction"


def test_unregistered_tables_lose_their_record_on_the_next_sweep(harness, tmp_path):
    extract_dir = tmp_path / "data" / "extracts" / "keboola"
    cd.write_extraction_fingerprints(
        extract_dir, [_row("kbc_long_gone", bucket="in.c-foo")], connection_identity=_IDENTITY
    )
    assert "kbc_long_gone" in cd.read_extraction_fingerprints(extract_dir)
    _FakeStorageClient.listing = _listing(kbc_orders=EARLIER, kbc_customers=EARLIER, kbc_invoices=EARLIER)

    sync_module._run_sync(tables=None)

    assert set(cd.read_extraction_fingerprints(extract_dir)) == set(_SURFACE)


def test_no_project_identity_means_nothing_is_skipped_or_recorded(harness, tmp_path, monkeypatch):
    monkeypatch.setattr(_FakeStorageClient, "verify_token", lambda self: {})
    extract_dir = tmp_path / "data" / "extracts" / "keboola"
    (extract_dir / cd.FINGERPRINT_FILE).unlink()
    _FakeStorageClient.listing = _listing(kbc_orders=EARLIER, kbc_customers=EARLIER, kbc_invoices=EARLIER)

    sync_module._run_sync(tables=None)

    assert len(harness) == 1, "no identity → fail open → extract"
    assert cd.read_extraction_fingerprints(extract_dir) == {}, "a record not bound to a project proves nothing"


def test_a_failed_table_keeps_its_old_fingerprint(harness, tmp_path):
    """The extractor reports one table failed: its record must not be
    refreshed, or the next sweep would trust a parquet that was never
    rewritten."""
    extract_dir = tmp_path / "data" / "extracts" / "keboola"
    before = cd.read_extraction_fingerprints(extract_dir)
    (extract_dir / cd.FINGERPRINT_FILE).write_text('{"version": 1, "tables": {}}', encoding="utf-8")
    _FakeStorageClient.listing = _listing(kbc_orders=LATER, kbc_customers=LATER, kbc_invoices=LATER)

    class _FailingPopen:
        def __init__(self, cmd, **kwargs):
            self.returncode = 2
            self.pid = 999

        def communicate(self, input=None, timeout=None):
            return (
                json.dumps(
                    {"tables_extracted": 2, "tables_failed": 1, "errors": [{"table": "kbc_orders", "error": "boom"}]}
                ),
                "",
            )

    import pytest as _pytest

    mp = _pytest.MonkeyPatch()
    mp.setattr(sync_module.subprocess, "Popen", _FailingPopen)
    try:
        sync_module._run_sync(tables=None)
    finally:
        mp.undo()

    after = cd.read_extraction_fingerprints(extract_dir)
    assert set(after) == {"kbc_customers", "kbc_invoices"}, "only the tables the pass counted as synced are recorded"
    assert before  # sanity: the harness had seeded a full record before we cleared it
