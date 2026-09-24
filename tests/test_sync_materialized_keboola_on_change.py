"""TEAG-45: an `on_change` Keboola MATERIALIZED row is checked against Storage
inside `_run_materialized_pass` before it is re-exported.

`is_table_due` admits an `on_change` row on every sweep on purpose — the
"did it change" decision is made downstream. For `query_mode='local'` rows
that is `_drop_unchanged_keboola_rows`; materialized rows never reach the
extractor, so without the twin gate under test here the wizard's default
*Whole table* registration was re-exported every cycle whether or not
Storage moved (Devin review on #2773).

Same unit style as tests/test_sync_trigger_keboola_materialized.py: the
Keboola `materialize_query` is patched, `KeboolaStorageClient` is faked.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar
from unittest.mock import MagicMock, patch

import duckdb
import pytest

from connectors.bigquery.access import BqAccess, BqProjects
from connectors.keboola import change_detection as cd
from src.db import _ensure_schema
from src.repositories.sync_state import SyncStateRepository
from src.repositories.table_registry import TableRegistryRepository

NOW = datetime.now(UTC)
EXPORTED_AT = NOW - timedelta(hours=2)
UPSTREAM_OLDER = EXPORTED_AT - timedelta(hours=1)
UPSTREAM_NEWER = EXPORTED_AT + timedelta(minutes=5)
IDENTITY = "https://connection.keboola.com|project:4242"


class _FakeStorageClient:
    listing: ClassVar[list[dict]] = []
    calls: ClassVar[list[str]] = []
    listing_fails: ClassVar[bool] = False

    def __init__(self, *, url, token, session=None):
        assert url and token

    def list_tables(self, bucket_id=None):
        type(self).calls.append(bucket_id)
        if type(self).listing_fails:
            raise RuntimeError("timeout")
        return list(type(self).listing)

    def verify_token(self):
        return {"owner": {"id": 4242, "name": "fake"}}


def _listing(**stamp_by_table: datetime) -> list[dict]:
    return [
        {"id": f"in.c-sales.{name}", "lastImportDate": s.isoformat(), "lastChangeDate": s.isoformat()}
        for name, s in stamp_by_table.items()
    ]


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Registry + sync_state on a scratch DuckDB, one `on_change` materialized
    Keboola row exported two hours ago (parquet on disk, fingerprint
    recorded), the Storage client faked."""
    conn = duckdb.connect(str(tmp_path / "system.duckdb"))
    _ensure_schema(conn)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KEBOOLA_STORAGE_TOKEN", "fake-token")
    monkeypatch.setattr("app.api.sync.table_registry_repo", lambda: TableRegistryRepository(conn))
    monkeypatch.setattr("app.api.sync.sync_state_repo", lambda: SyncStateRepository(conn))
    monkeypatch.setattr("connectors.keboola.storage_api.KeboolaStorageClient", _FakeStorageClient)

    def _fake_get_value(*keys, default=None):
        if keys == ("data_source", "keboola", "stack_url"):
            return "https://connection.keboola.com/"
        if keys == ("data_source", "keboola", "token_env"):
            return "KEBOOLA_STORAGE_TOKEN"
        if keys == ("data_source", "bigquery", "max_bytes_per_materialize"):
            return default if default is not None else 0
        return default

    monkeypatch.setattr("app.instance_config.get_value", _fake_get_value)

    repo = TableRegistryRepository(conn)
    repo.register(
        id="orders",
        name="orders",
        source_type="keboola",
        query_mode="materialized",
        bucket="in.c-sales",
        source_table="orders",
        sync_schedule="on_change",
    )
    row = repo.list_all()[0]
    SyncStateRepository(conn).update_sync(table_id="orders", rows=10, file_size_bytes=100, hash="h", key_kind="id")
    conn.execute("UPDATE sync_state SET last_sync = ? WHERE table_id = 'orders'", [EXPORTED_AT.replace(tzinfo=None)])

    extract_dir = tmp_path / "data" / "extracts" / "keboola"
    (extract_dir / "data").mkdir(parents=True)
    (extract_dir / "data" / "orders.parquet").write_bytes(b"PAR1" + b"\x00" * 16 + b"PAR1")
    cd.write_extraction_fingerprints(extract_dir, [row], connection_identity=IDENTITY)

    _FakeStorageClient.listing = []
    _FakeStorageClient.calls = []
    _FakeStorageClient.listing_fails = False

    @contextmanager
    def _session(_p):
        c = duckdb.connect(":memory:")
        try:
            yield c
        finally:
            c.close()

    bq = BqAccess(
        BqProjects(billing="t", data="t"), client_factory=lambda _p: MagicMock(), duckdb_session_factory=_session
    )
    yield {"conn": conn, "bq": bq, "extract_dir": extract_dir, "row": row}
    conn.close()


def _run(env, *, tables=None):
    from app.api import sync as sync_mod

    kb_called = MagicMock(
        return_value={"table_id": "orders", "rows": 1, "bytes": 100, "md5": "abc", "path": "x"},
    )
    with patch("connectors.keboola.extractor.materialize_query", kb_called):
        summary = sync_mod._run_materialized_pass(env["conn"], env["bq"], tables=tables)
    return summary, kb_called


def test_unchanged_upstream_skips_the_export_and_stamps_the_check(env):
    _FakeStorageClient.listing = _listing(orders=UPSTREAM_OLDER)

    summary, kb_called = _run(env)

    assert not kb_called.called, "Storage reported nothing newer than the last export"
    assert summary["materialized"] == []
    assert [s["table"] for s in summary["skipped_unchanged"]] == ["orders"]
    assert {"table": "orders", "reason": "unchanged_upstream"} in summary["skipped"]
    assert _FakeStorageClient.calls == ["in.c-sales"], "one listing per bucket"
    status = cd.read_table_status(env["extract_dir"])["orders"]
    assert status["last_outcome"] == "skipped"
    assert status["checked_at"] is not None
    assert status["upstream_changed_at"] == UPSTREAM_OLDER.isoformat()


def test_changed_upstream_exports_and_records_the_fingerprint(env):
    _FakeStorageClient.listing = _listing(orders=UPSTREAM_NEWER)
    # A stale record proves the export re-stamps it.
    cd.write_extraction_fingerprints(
        env["extract_dir"], [{**env["row"], "source_query": "old"}], connection_identity=IDENTITY
    )

    summary, kb_called = _run(env)

    assert kb_called.called
    assert summary["materialized"] == ["orders"]
    assert summary["skipped_unchanged"] == []
    status = cd.read_table_status(env["extract_dir"])["orders"]
    assert status["last_outcome"] == "extracted"
    assert status["fp"] == cd.extraction_fingerprint(env["row"], IDENTITY)


def test_a_targeted_trigger_bypasses_the_check(env):
    _FakeStorageClient.listing = _listing(orders=UPSTREAM_OLDER)

    summary, kb_called = _run(env, tables=["orders"])

    assert kb_called.called, "an operator naming the table is an explicit request"
    assert _FakeStorageClient.calls == [], "no Storage lookup on a targeted trigger"
    assert summary["materialized"] == ["orders"]


def test_a_failed_listing_exports_and_stamps_nothing(env):
    _FakeStorageClient.listing_fails = True

    summary, kb_called = _run(env)

    assert kb_called.called, "fail open"
    assert summary["skipped_unchanged"] == []
    status = cd.read_table_status(env["extract_dir"])["orders"]
    assert status.get("checked_at") is None, "no listing, no check stamp"


def test_a_scheduled_materialized_row_never_asks_storage(env):
    conn = env["conn"]
    conn.execute("UPDATE table_registry SET sync_schedule = 'every 1m' WHERE id = 'orders'")
    _FakeStorageClient.listing = _listing(orders=UPSTREAM_OLDER)

    summary, kb_called = _run(env)

    assert kb_called.called, "a plain cadence downloads whenever due, unconditionally"
    assert _FakeStorageClient.calls == []
    assert summary["skipped_unchanged"] == []


def test_a_missing_parquet_is_never_proven_unchanged(env):
    (env["extract_dir"] / "data" / "orders.parquet").unlink()
    _FakeStorageClient.listing = _listing(orders=UPSTREAM_OLDER)

    summary, kb_called = _run(env)

    assert kb_called.called, "nothing on disk to keep"
    assert summary["skipped_unchanged"] == []


def test_the_harness_stub_shape_is_tolerated_by_run_sync():
    """`_run_sync` folds the pass's `skipped_unchanged` into the job result
    with `.get`, so an older summary shape without the key is fine."""
    import inspect

    from app.api import sync as sync_mod

    src = inspect.getsource(sync_mod._run_sync)
    assert 'mat_summary.get("skipped_unchanged")' in src


def test_parquet_dir_is_the_keboola_extract_data_dir(env):
    """The materialized check reads the same sidecar the extractor path
    writes, one directory above the parquets."""
    from app.api.sync import _KeboolaMaterializedChangeCheck

    check = _KeboolaMaterializedChangeCheck(Path(env["extract_dir"]) / "data")
    assert check._extract_dir == env["extract_dir"]
