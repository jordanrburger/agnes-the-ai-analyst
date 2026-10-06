from __future__ import annotations

import os
from pathlib import Path

import duckdb
import pytest

from tests._remote_attach_gate_util import allow_every_remote_source
from tests.helpers.bigquery_mode import register_bigquery_table, set_bigquery_connection_mode


def _bigquery_extension_available() -> bool:
    try:
        probe = duckdb.connect(":memory:")
        try:
            probe.execute("LOAD bigquery")
        finally:
            probe.close()
        return True
    except duckdb.Error:
        return False


def _ducklake_available() -> bool:
    try:
        probe = duckdb.connect(":memory:")
        try:
            probe.execute("LOAD ducklake")
        finally:
            probe.close()
        return True
    except duckdb.Error:
        return False


pytestmark = pytest.mark.skipif(not _bigquery_extension_available(), reason="DuckDB 'bigquery' extension unavailable")


def _write_bq_extract(data_dir: Path, url: str) -> Path:
    extract_dir = data_dir / "extracts" / "bigquery"
    extract_dir.mkdir(parents=True, exist_ok=True)
    tmp = extract_dir / "extract.duckdb.tmp"
    if tmp.exists():
        tmp.unlink()
    c = duckdb.connect(str(tmp))
    try:
        c.execute("CREATE TABLE _remote_attach (alias VARCHAR, extension VARCHAR, url VARCHAR, token_env VARCHAR)")
        c.execute("INSERT INTO _remote_attach VALUES ('bq', 'bigquery', ?, '')", [url])
        c.execute("CREATE TEMP MACRO bigquery_query(billing, sql) AS TABLE SELECT 1 AS x")
        c.execute("CREATE VIEW y_query AS SELECT * FROM bigquery_query('old-proj', 'SELECT 1 AS x')")
    finally:
        c.close()
    os.replace(tmp, extract_dir / "extract.duckdb")
    return data_dir / "extracts"


def _bq_target(conn) -> str | None:
    rows = conn.execute("SELECT path FROM duckdb_databases() WHERE database_name = 'bq'").fetchall()
    return rows[0][0] if rows else None


def _bq_secrets(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT name FROM duckdb_secrets()").fetchall() if r[0].startswith("bq_secret_")]


@pytest.fixture
def service_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_ANALYTICS_BACKEND", raising=False)
    monkeypatch.setattr("src.db.get_metadata_token", lambda: "service-token")
    register_bigquery_table("bq.fin.shared", name="y_service", source_table="shared")
    set_bigquery_connection_mode("service")
    allow_every_remote_source(monkeypatch)
    return tmp_path


def _move_project(monkeypatch, project: str) -> None:
    monkeypatch.setenv("BIGQUERY_PROJECT", project)


def _long_lived_reader_on(extracts: Path, project: str):
    conn = duckdb.connect()
    conn.execute(f"ATTACH '{extracts / 'bigquery' / 'extract.duckdb'}' AS bigquery (READ_ONLY)")
    conn.execute("LOAD bigquery")
    conn.execute("CREATE SECRET bq_secret_bq (TYPE bigquery, ACCESS_TOKEN 'stale')")
    conn.execute(f"ATTACH 'project={project}' AS bq (TYPE bigquery, READ_ONLY)")
    return conn


def test_an_attached_alias_on_the_old_project_is_detached_while_the_extract_lags(service_mode, monkeypatch):
    from src.db import _reattach_remote_extensions

    extracts = _write_bq_extract(service_mode, "project=old-proj")
    conn = _long_lived_reader_on(extracts, "old-proj")
    _move_project(monkeypatch, "new-proj")

    _reattach_remote_extensions(conn, extracts, service_bigquery=True)

    assert _bq_target(conn) is None
    assert _bq_secrets(conn) == []


def test_an_attached_alias_on_the_old_project_follows_a_rebuilt_extract(service_mode, monkeypatch):
    from src.db import _reattach_remote_extensions

    extracts = _write_bq_extract(service_mode, "project=new-proj")
    conn = _long_lived_reader_on(extracts, "old-proj")
    _move_project(monkeypatch, "new-proj")

    _reattach_remote_extensions(conn, extracts, service_bigquery=True)

    assert _bq_target(conn) == "new-proj"


def test_the_legacy_reader_withholds_an_extract_built_for_another_project(service_mode, monkeypatch):
    from src.db import get_analytics_db_readonly

    _write_bq_extract(service_mode, "project=old-proj")
    _move_project(monkeypatch, "new-proj")

    conn = get_analytics_db_readonly()
    try:
        assert _bq_target(conn) is None
        assert _bq_secrets(conn) == []
    finally:
        conn.close()

    _write_bq_extract(service_mode, "project=new-proj")

    conn = get_analytics_db_readonly()
    try:
        assert _bq_target(conn) == "new-proj"
    finally:
        conn.close()


def test_the_legacy_reader_withholds_when_no_project_resolves(service_mode, monkeypatch):
    from src.db import get_analytics_db_readonly

    _write_bq_extract(service_mode, "project=old-proj")
    monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
    monkeypatch.setattr("connectors.bigquery.access.bigquery_projects", lambda: None)

    conn = get_analytics_db_readonly()
    try:
        assert _bq_target(conn) is None
    finally:
        conn.close()


def _resolve_projects(monkeypatch, *, data: str, billing: str) -> None:
    from connectors.bigquery.access import BqProjects
    from src.db import invalidate_bigquery_attach_url_cache

    monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
    monkeypatch.setattr("connectors.bigquery.access.bigquery_projects", lambda: BqProjects(billing=billing, data=data))
    invalidate_bigquery_attach_url_cache()


def test_a_billing_project_in_the_attach_url_still_matches(service_mode, monkeypatch):
    from src.db import get_analytics_db_readonly

    _write_bq_extract(service_mode, "project=data-proj billing_project=bill-proj")
    _resolve_projects(monkeypatch, data="data-proj", billing="bill-proj")

    conn = get_analytics_db_readonly()
    try:
        assert _bq_target(conn) == "data-proj"
    finally:
        conn.close()


def test_the_legacy_reader_withholds_an_extract_billing_another_project(service_mode, monkeypatch):
    from src.db import get_analytics_db_readonly

    _write_bq_extract(service_mode, "project=data-proj billing_project=old-bill")
    _resolve_projects(monkeypatch, data="data-proj", billing="new-bill")

    conn = get_analytics_db_readonly()
    try:
        assert _bq_target(conn) is None
        assert _bq_secrets(conn) == []
    finally:
        conn.close()


def test_an_attach_url_written_before_billing_projects_were_recorded_still_matches():
    from connectors.bigquery.access import BqProjects, attach_url_matches

    split = BqProjects(billing="bill-proj", data="data-proj")
    same = BqProjects(billing="data-proj", data="data-proj")

    assert attach_url_matches("project=data-proj", split)
    assert attach_url_matches("project=data-proj billing_project=bill-proj", split)
    assert attach_url_matches("project=data-proj", same)
    assert not attach_url_matches("project=data-proj billing_project=old-bill", split)
    assert not attach_url_matches("project=data-proj billing_project=old-bill", same)
    assert not attach_url_matches("project=other-proj", split)
    assert not attach_url_matches("project=other-proj billing_project=bill-proj", split)
    assert not attach_url_matches("", split)
    assert not attach_url_matches(None, split)
    assert not attach_url_matches("project=data-proj", None)


def test_the_legacy_reader_keeps_a_pre_upgrade_extract_once_a_billing_project_resolves(service_mode, monkeypatch):
    from src.db import get_analytics_db_readonly

    _write_bq_extract(service_mode, "project=data-proj")
    _resolve_projects(monkeypatch, data="data-proj", billing="bill-proj")

    conn = get_analytics_db_readonly()
    try:
        assert _bq_target(conn) == "data-proj"
        assert _bq_secrets(conn) == ["bq_secret_bq"]
    finally:
        conn.close()


def test_the_legacy_reader_still_withholds_a_pre_upgrade_extract_on_another_data_project(service_mode, monkeypatch):
    from src.db import get_analytics_db_readonly

    _write_bq_extract(service_mode, "project=old-proj")
    _resolve_projects(monkeypatch, data="data-proj", billing="bill-proj")

    conn = get_analytics_db_readonly()
    try:
        assert _bq_target(conn) is None
        assert _bq_secrets(conn) == []
    finally:
        conn.close()


@pytest.fixture
def ducklake_reader(service_mode, monkeypatch):
    if not _ducklake_available():
        pytest.skip("DuckDB 'ducklake' extension unavailable")
    import src.analytics_backend as ab
    import src.ducklake_session as ds

    for var in ("AGNES_DUCKLAKE_CATALOG_DSN", "AGNES_DUCKLAKE_DATA_PATH"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(
        ds,
        "_remote_registry_rows_by_source",
        lambda: {
            "bigquery": [
                {"id": "bq.fin.shared", "name": "y_service", "source_type": "bigquery", "query_mode": "remote"}
            ]
        },
    )
    ab.reset_analytics_backend_cache()
    ds.close_ducklake_sessions()
    yield ds
    ds.close_ducklake_sessions()
    ab.reset_analytics_backend_cache()


def _read_target(ds) -> str | None:
    ds.get_ducklake_read().close()
    return _bq_target(ds._read_conn)


def test_the_ducklake_reader_drops_its_attach_when_the_project_moves(ducklake_reader, service_mode, monkeypatch):
    _write_bq_extract(service_mode, "project=old-proj")
    _move_project(monkeypatch, "old-proj")
    assert _read_target(ducklake_reader) == "old-proj"

    _move_project(monkeypatch, "new-proj")

    assert _read_target(ducklake_reader) is None
    assert _bq_secrets(ducklake_reader._read_conn) == []
    assert _read_target(ducklake_reader) is None

    _write_bq_extract(service_mode, "project=new-proj")

    assert _read_target(ducklake_reader) == "new-proj"
    assert _bq_secrets(ducklake_reader._read_conn) == ["bq_secret_bq"]


def _attached(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT database_name FROM duckdb_databases()").fetchall()}


def _query_view_error(reader) -> str:
    with pytest.raises(duckdb.Error) as exc:
        reader.execute("SELECT * FROM bigquery.y_query").fetchall()
    return str(exc.value)


@pytest.fixture
def no_adc(service_mode, monkeypatch):
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(service_mode / "no-adc.json"))


def test_a_moved_project_leaves_no_bigquery_view_bindable_on_the_ducklake_reader(
    ducklake_reader, service_mode, no_adc, monkeypatch
):
    _write_bq_extract(service_mode, "project=old-proj")
    _move_project(monkeypatch, "old-proj")
    assert _read_target(ducklake_reader) == "old-proj"

    _move_project(monkeypatch, "new-proj")

    for _ in range(2):
        reader = ducklake_reader.get_ducklake_read()
        try:
            assert "bigquery" not in _attached(reader)
            assert _bq_target(reader) is None
            error = _query_view_error(reader)
        finally:
            reader.close()
        assert "credentials" not in error.lower()

    _write_bq_extract(service_mode, "project=new-proj")

    assert _read_target(ducklake_reader) == "new-proj"
    assert "bigquery" in _attached(ducklake_reader._read_conn)


def test_no_resolvable_project_leaves_no_bigquery_view_bindable_on_the_ducklake_reader(
    ducklake_reader, service_mode, no_adc, monkeypatch
):
    _write_bq_extract(service_mode, "project=old-proj")
    _move_project(monkeypatch, "old-proj")
    assert _read_target(ducklake_reader) == "old-proj"

    monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
    monkeypatch.setattr("connectors.bigquery.access.bigquery_projects", lambda: None)

    reader = ducklake_reader.get_ducklake_read()
    try:
        assert "bigquery" not in _attached(reader)
        assert "credentials" not in _query_view_error(reader).lower()
    finally:
        reader.close()


def test_the_ducklake_reader_returns_to_an_unchanged_extract_when_the_project_moves_back(
    ducklake_reader, service_mode, monkeypatch
):
    _write_bq_extract(service_mode, "project=old-proj")
    _move_project(monkeypatch, "old-proj")
    assert _read_target(ducklake_reader) == "old-proj"

    _move_project(monkeypatch, "new-proj")
    assert _read_target(ducklake_reader) is None

    _move_project(monkeypatch, "old-proj")

    assert _read_target(ducklake_reader) == "old-proj"
    assert _bq_secrets(ducklake_reader._read_conn) == ["bq_secret_bq"]


def test_the_ducklake_reader_withholds_a_moved_billing_project(ducklake_reader, service_mode, no_adc, monkeypatch):
    _write_bq_extract(service_mode, "project=data-proj billing_project=old-bill")
    _resolve_projects(monkeypatch, data="data-proj", billing="old-bill")
    assert _read_target(ducklake_reader) == "data-proj"

    _resolve_projects(monkeypatch, data="data-proj", billing="new-bill")

    reader = ducklake_reader.get_ducklake_read()
    try:
        assert "bigquery" not in _attached(reader)
        assert _bq_target(reader) is None
    finally:
        reader.close()


def test_the_ducklake_reader_keeps_a_pre_upgrade_extract_once_a_billing_project_resolves(
    ducklake_reader, service_mode, monkeypatch
):
    _write_bq_extract(service_mode, "project=data-proj")
    _resolve_projects(monkeypatch, data="data-proj", billing="bill-proj")

    assert _read_target(ducklake_reader) == "data-proj"
    assert _bq_secrets(ducklake_reader._read_conn) == ["bq_secret_bq"]


def test_the_ducklake_writer_keeps_a_pre_upgrade_extract_once_a_billing_project_resolves(
    ducklake_reader, service_mode, monkeypatch
):
    extracts = _write_bq_extract(service_mode, "project=data-proj")
    _resolve_projects(monkeypatch, data="data-proj", billing="bill-proj")

    assert _sync_writer(ducklake_reader, extracts) == "data-proj"


def _sync_writer(ds, extracts: Path) -> str | None:
    from src.orchestrator import SyncOrchestrator

    writer = ds.get_ducklake_write()
    try:
        SyncOrchestrator()._sync_ducklake_remote_views(writer, extracts, only_source="bigquery", claimed_pairs=None)
    finally:
        writer.close()
    return _bq_target(ds._write_conn)


def test_the_ducklake_writer_follows_a_rebuilt_extract(ducklake_reader, service_mode, monkeypatch):
    extracts = _write_bq_extract(service_mode, "project=old-proj")
    _move_project(monkeypatch, "old-proj")
    assert _sync_writer(ducklake_reader, extracts) == "old-proj"

    _move_project(monkeypatch, "new-proj")
    _write_bq_extract(service_mode, "project=new-proj")

    assert _sync_writer(ducklake_reader, extracts) == "new-proj"
    assert _sync_writer(ducklake_reader, extracts) == "new-proj"


@pytest.fixture
def with_query_row(ducklake_reader, service_mode, monkeypatch):
    other = service_mode / "extracts" / "other"
    other.mkdir(parents=True, exist_ok=True)
    c = duckdb.connect(str(other / "extract.duckdb"))
    try:
        c.execute("CREATE TABLE t_other AS SELECT 1 AS x")
    finally:
        c.close()
    monkeypatch.setattr(
        ducklake_reader,
        "_remote_registry_rows_by_source",
        lambda: {
            "bigquery": [{"id": "bq.fin.q", "name": "y_query", "source_type": "bigquery", "query_mode": "remote"}],
            "other": [{"id": "other.t", "name": "t_other", "source_type": "other", "query_mode": "remote"}],
        },
    )
    return ducklake_reader


@pytest.fixture
def adc_calls(monkeypatch):
    calls: list[int] = []

    def refuse(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("ADC must not be consulted")

    monkeypatch.setattr("google.auth.default", refuse)
    return calls


def _full_sync(ds, extracts: Path) -> None:
    from src.orchestrator import SyncOrchestrator

    writer = ds.get_ducklake_write()
    try:
        SyncOrchestrator()._sync_ducklake_remote_views(writer, extracts, only_source=None, claimed_pairs=None)
    finally:
        writer.close()


def _lake_views(conn) -> set[str]:
    rows = conn.execute(
        "SELECT table_name FROM information_schema.views WHERE table_catalog='lake' AND table_schema='main'"
    ).fetchall()
    return {r[0] for r in rows}


def _view_create_failures(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "remote view create failed" in r.getMessage()]


def _stale_writer(ds, service_mode, monkeypatch, caplog) -> Path:
    extracts = _write_bq_extract(service_mode, "project=old-proj")
    _move_project(monkeypatch, "old-proj")
    _full_sync(ds, extracts)
    assert _bq_target(ds._write_conn) == "old-proj"
    writer = ds.get_ducklake_write()
    try:
        writer.execute("CREATE OR REPLACE VIEW lake.main.y_query AS SELECT 1 AS x")
    finally:
        writer.close()
    caplog.clear()
    return extracts


def test_the_ducklake_writer_binds_no_bigquery_view_on_a_stale_extract(
    with_query_row, service_mode, no_adc, adc_calls, monkeypatch, caplog
):
    import logging

    caplog.set_level(logging.WARNING)
    extracts = _stale_writer(with_query_row, service_mode, monkeypatch, caplog)
    _move_project(monkeypatch, "new-proj")

    for _ in range(2):
        _full_sync(with_query_row, extracts)
        assert _view_create_failures(caplog) == []
        assert "bigquery" not in _attached(with_query_row._write_conn)
        assert _bq_target(with_query_row._write_conn) is None
        assert _bq_secrets(with_query_row._write_conn) == []

    assert _lake_views(with_query_row._write_conn) >= {"y_query", "t_other"}
    assert adc_calls == []


def test_the_ducklake_writer_binds_no_bigquery_view_when_no_project_resolves(
    with_query_row, service_mode, no_adc, adc_calls, monkeypatch, caplog
):
    import logging

    caplog.set_level(logging.WARNING)
    extracts = _stale_writer(with_query_row, service_mode, monkeypatch, caplog)
    monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
    monkeypatch.setattr("connectors.bigquery.access.bigquery_projects", lambda: None)

    _full_sync(with_query_row, extracts)

    assert _view_create_failures(caplog) == []
    assert "bigquery" not in _attached(with_query_row._write_conn)
    assert "t_other" in _lake_views(with_query_row._write_conn)
    assert adc_calls == []


def test_the_ducklake_writer_does_not_reattach_what_the_reader_quarantined(
    with_query_row, service_mode, no_adc, adc_calls, monkeypatch, caplog
):
    extracts = _stale_writer(with_query_row, service_mode, monkeypatch, caplog)
    with_query_row.get_ducklake_read().close()
    _move_project(monkeypatch, "new-proj")

    reader = with_query_row.get_ducklake_read()
    try:
        assert "bigquery" not in _attached(reader)
        _full_sync(with_query_row, extracts)
        assert "bigquery" not in _attached(with_query_row._read_conn)
        assert "credentials" not in _query_view_error(reader).lower()
    finally:
        reader.close()
    assert adc_calls == []


def test_the_ducklake_writer_returns_to_a_rebuilt_extract_after_a_stale_one(
    with_query_row, service_mode, monkeypatch, caplog
):
    extracts = _stale_writer(with_query_row, service_mode, monkeypatch, caplog)
    _move_project(monkeypatch, "new-proj")
    _full_sync(with_query_row, extracts)
    assert _bq_target(with_query_row._write_conn) is None

    _write_bq_extract(service_mode, "project=new-proj")
    _full_sync(with_query_row, extracts)

    assert _bq_target(with_query_row._write_conn) == "new-proj"
    assert "bigquery" in _attached(with_query_row._write_conn)


def test_the_quarantine_records_the_projects_its_check_used(ducklake_reader, service_mode, monkeypatch):
    from connectors.bigquery.access import BqProjects
    from src.db import invalidate_bigquery_attach_url_cache

    _write_bq_extract(service_mode, "project=old-proj")
    monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
    answers: list[str] = []

    def projects():
        return BqProjects(billing="", data=answers.pop(0) if answers else "old-proj")

    monkeypatch.setattr("connectors.bigquery.access.bigquery_projects", projects)
    invalidate_bigquery_attach_url_cache()
    assert _read_target(ducklake_reader) == "old-proj"

    answers.append("new-proj")
    invalidate_bigquery_attach_url_cache()
    assert _read_target(ducklake_reader) is None

    invalidate_bigquery_attach_url_cache()
    assert _read_target(ducklake_reader) == "old-proj"


@pytest.fixture
def connection_reads(ducklake_reader, monkeypatch):
    from connectors.bigquery.access import BqProjects
    from src.db import invalidate_bigquery_attach_url_cache

    monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
    reads: list[bool] = []
    row = {"config": {"project": "old-proj"}}

    def resolve():
        reads.append(ducklake_reader._read_lock.locked())
        return BqProjects(billing="", data=row["config"]["project"])

    monkeypatch.setattr("connectors.bigquery.access.bigquery_projects", resolve)
    invalidate_bigquery_attach_url_cache()
    yield ducklake_reader, reads, row
    invalidate_bigquery_attach_url_cache()


def test_the_ducklake_reader_reuses_a_fresh_projects_read(connection_reads, service_mode):
    ds, reads, _ = connection_reads
    _write_bq_extract(service_mode, "project=old-proj")

    for _ in range(3):
        _read_target(ds)

    assert len(reads) == 1
    assert reads == [False]


def test_the_ducklake_reader_rereads_the_projects_after_the_ttl(connection_reads, service_mode, monkeypatch):
    import time

    ds, reads, _ = connection_reads
    _write_bq_extract(service_mode, "project=old-proj")
    _read_target(ds)
    now = time.monotonic()
    monkeypatch.setattr("src.db.time.monotonic", lambda: now + 5.1)

    _read_target(ds)

    assert len(reads) == 2


def test_an_invalidated_projects_read_takes_effect_on_the_next_request(connection_reads, service_mode):
    from src.db import invalidate_bigquery_attach_url_cache

    ds, reads, row = connection_reads
    _write_bq_extract(service_mode, "project=old-proj")
    assert _read_target(ds) == "old-proj"

    row["config"] = {"project": "new-proj"}
    invalidate_bigquery_attach_url_cache()

    assert _read_target(ds) is None
    assert reads == [False, False]


def test_a_projects_read_from_before_a_move_does_not_lift_a_later_quarantine(
    ducklake_reader, service_mode, no_adc, monkeypatch
):
    import threading

    _write_bq_extract(service_mode, "project=old-proj")
    _move_project(monkeypatch, "old-proj")
    assert _read_target(ducklake_reader) == "old-proj"

    real_cached = ducklake_reader.cached_bigquery_attach_url
    read_done = threading.Event()
    release = threading.Event()

    def paused_cached():
        value = real_cached()
        if threading.current_thread().name == "r1":
            read_done.set()
            release.wait(10)
        return value

    monkeypatch.setattr(ducklake_reader, "cached_bigquery_attach_url", paused_cached)
    errors: list[Exception] = []

    def r1():
        try:
            ducklake_reader.get_ducklake_read().close()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=r1, name="r1")
    thread.start()
    assert read_done.wait(10)

    _move_project(monkeypatch, "new-proj")
    assert _read_target(ducklake_reader) is None
    assert ducklake_reader._read_bigquery_quarantine == "project=new-proj"

    release.set()
    thread.join(10)
    assert errors == []

    assert _bq_target(ducklake_reader._read_conn) is None
    assert _bq_secrets(ducklake_reader._read_conn) == []
    assert ducklake_reader._read_bigquery_quarantine == "project=new-proj"


def test_a_stale_projects_value_in_the_cache_does_not_lift_a_quarantine(
    ducklake_reader, service_mode, no_adc, monkeypatch
):
    import time

    from connectors.bigquery.access import BqProjects
    from src.db import invalidate_bigquery_attach_url_cache

    _write_bq_extract(service_mode, "project=old-proj")
    monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
    project = {"data": "old-proj"}
    monkeypatch.setattr(
        "connectors.bigquery.access.bigquery_projects", lambda: BqProjects(billing="", data=project["data"])
    )
    invalidate_bigquery_attach_url_cache()
    assert _read_target(ducklake_reader) == "old-proj"

    project["data"] = "new-proj"
    invalidate_bigquery_attach_url_cache()
    assert _read_target(ducklake_reader) is None

    monkeypatch.setattr("src.db._bigquery_attach_url_cached", ("", "project=old-proj", time.monotonic()))

    assert _read_target(ducklake_reader) is None
    assert _bq_secrets(ducklake_reader._read_conn) == []
    assert ducklake_reader._read_bigquery_quarantine == "project=new-proj"


def test_a_stale_projects_value_in_the_cache_does_not_lift_a_quarantine_on_reopen(
    ducklake_reader, service_mode, no_adc, monkeypatch
):
    import time

    from connectors.bigquery.access import BqProjects
    from src.db import invalidate_bigquery_attach_url_cache

    _write_bq_extract(service_mode, "project=old-proj")
    monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
    project = {"data": "old-proj"}
    monkeypatch.setattr(
        "connectors.bigquery.access.bigquery_projects", lambda: BqProjects(billing="", data=project["data"])
    )
    invalidate_bigquery_attach_url_cache()
    assert _read_target(ducklake_reader) == "old-proj"

    project["data"] = "new-proj"
    invalidate_bigquery_attach_url_cache()
    assert _read_target(ducklake_reader) is None

    monkeypatch.setattr("src.db._bigquery_attach_url_cached", ("", "project=old-proj", time.monotonic()))
    ducklake_reader.close_ducklake_sessions()

    assert _read_target(ducklake_reader) is None
    assert _bq_secrets(ducklake_reader._read_conn) == []
    assert ducklake_reader._read_bigquery_quarantine == "project=new-proj"


_BQ_REMOTE_ROWS = {
    "bigquery": [{"id": "bq.fin.q", "name": "y_query", "source_type": "bigquery", "query_mode": "remote"}]
}


def test_a_leftover_probe_alias_does_not_hide_a_stale_extract_from_the_writer(service_mode, monkeypatch):
    from src.ducklake_session import _BIGQUERY_EXTRACT_PROBE, withhold_stale_bigquery_extract

    extracts = _write_bq_extract(service_mode, "project=old-proj")
    _move_project(monkeypatch, "new-proj")
    conn = duckdb.connect()
    try:
        conn.execute(f"ATTACH '{extracts / 'bigquery' / 'extract.duckdb'}' AS {_BIGQUERY_EXTRACT_PROBE} (READ_ONLY)")

        assert withhold_stale_bigquery_extract(conn, _BQ_REMOTE_ROWS) is True
        assert _BIGQUERY_EXTRACT_PROBE not in _attached(conn)
    finally:
        conn.close()


def test_an_unreadable_extract_attach_target_counts_as_stale_for_the_writer(service_mode, monkeypatch):
    from src.ducklake_session import _BIGQUERY_EXTRACT_PROBE, withhold_stale_bigquery_extract

    extract_dir = service_mode / "extracts" / "bigquery"
    extract_dir.mkdir(parents=True, exist_ok=True)
    c = duckdb.connect(str(extract_dir / "extract.duckdb"))
    try:
        c.execute("CREATE TABLE _remote_attach (alias VARCHAR, extension VARCHAR)")
        c.execute("INSERT INTO _remote_attach VALUES ('bq', 'bigquery')")
    finally:
        c.close()
    _move_project(monkeypatch, "old-proj")
    conn = duckdb.connect()
    try:
        assert withhold_stale_bigquery_extract(conn, _BQ_REMOTE_ROWS) is True
        assert _BIGQUERY_EXTRACT_PROBE not in _attached(conn)
    finally:
        conn.close()
