from __future__ import annotations

import os
import subprocess

import duckdb
import pytest

from tests.helpers.bigquery_mode import set_bigquery_connection_mode

PROJECT_ENV = "AGNES_E2E_BQ_SANDBOX_PROJECT"
MOVED_PROJECT = "agnes-e2e-moved-away"
BASE_TABLE = "move_base_table"
VIEW = "move_view"
PINNED_VIEW = "move_pinned_view"
NAMES = (BASE_TABLE, VIEW, PINNED_VIEW)

pytestmark = pytest.mark.skipif(
    not os.environ.get(PROJECT_ENV),
    reason=f"live BigQuery sandbox e2e: set {PROJECT_ENV} to the provisioned sandbox project",
)


def _controller_token() -> str:
    done = subprocess.run(
        ["gcloud", "auth", "print-access-token"], capture_output=True, text=True, check=False, timeout=120
    )
    lines = done.stdout.strip().splitlines()
    if done.returncode != 0 or not lines:
        pytest.fail(f"could not get the controller's access token: {done.stderr.strip()[-500:]}", pytrace=False)
    return lines[-1].strip()


def _register(project: str) -> None:
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    try:
        repo = TableRegistryRepository(conn)
        for name, dataset, table, bq_fqn in (
            (BASE_TABLE, "src_audit", "audit_log", None),
            (VIEW, "dv_restricted", "v_audit_log", None),
            (PINNED_VIEW, "dv_mixed", "v_orders_mixed", f"{project}.dv_mixed.v_orders_mixed"),
        ):
            repo.register(
                id=f"bq.{dataset}.{table}",
                name=name,
                source_type="bigquery",
                bucket=dataset,
                source_table=table,
                query_mode="remote",
                bq_fqn=bq_fqn,
            )
    finally:
        conn.close()


@pytest.fixture
def lake(tmp_path, monkeypatch):
    import src.analytics_backend as ab
    import src.ducklake_session as ds

    project = os.environ[PROJECT_ENV]
    token = _controller_token()
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_ANALYTICS_BACKEND", "ducklake")
    for var in ("AGNES_DUCKLAKE_CATALOG_DSN", "AGNES_DUCKLAKE_DATA_PATH"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("BIGQUERY_PROJECT", project)
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(tmp_path / "no-adc.json"))
    monkeypatch.setattr("src.db.get_metadata_token", lambda: token)
    monkeypatch.setattr("connectors.bigquery.extractor.get_metadata_token", lambda: token)
    for sub in ("extracts", "analytics", "state"):
        (tmp_path / sub).mkdir()
    set_bigquery_connection_mode("service")
    _register(project)
    ab.reset_analytics_backend_cache()
    ds.close_ducklake_sessions()
    yield ds
    ds.close_ducklake_sessions()
    ab.reset_analytics_backend_cache()


def _rebuild() -> None:
    from src.orchestrator import SyncOrchestrator

    SyncOrchestrator().rebuild()


def _count(ds, name: str) -> int:
    reader = ds.get_ducklake_read()
    try:
        return reader.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
    finally:
        reader.close()


def _refusal(ds, name: str) -> str:
    reader = ds.get_ducklake_read()
    try:
        with pytest.raises(duckdb.Error) as exc:
            reader.execute(f'SELECT COUNT(*) FROM "{name}"').fetchall()
    finally:
        reader.close()
    return str(exc.value).lower()


def _wrappers(ds) -> set[str]:
    writer = ds.get_ducklake_write()
    try:
        return {
            r[0]
            for r in writer.execute(
                "SELECT view_name FROM duckdb_views() WHERE database_name = 'lake' AND schema_name = 'main'"
            ).fetchall()
        }
    finally:
        writer.close()


def _extract_identity(ds) -> tuple[int, int] | None:
    return ds._bigquery_extract_identity()


def test_a_project_move_stops_every_service_bigquery_read_until_a_matching_rebuild(lake, monkeypatch):
    from connectors.bigquery.extractor import rebuild_from_registry

    project = os.environ[PROJECT_ENV]
    built = rebuild_from_registry()
    assert built["tables_registered"] == len(NAMES), built
    _rebuild()
    assert set(NAMES) <= _wrappers(lake)
    baseline = {name: _count(lake, name) for name in NAMES}
    assert all(baseline.values()), baseline

    monkeypatch.setenv("BIGQUERY_PROJECT", MOVED_PROJECT)

    refusals = {name: _refusal(lake, name) for name in NAMES}
    assert all("does not exist" in r and "credential" not in r for r in refusals.values()), refusals
    attached = lake._read_conn.execute("SELECT database_name FROM duckdb_databases()").fetchall()
    assert "bigquery" not in {r[0] for r in attached}

    before_move_rebuild = _extract_identity(lake)
    _rebuild()
    assert _extract_identity(lake) != before_move_rebuild

    monkeypatch.setenv("BIGQUERY_PROJECT", project)
    _rebuild()

    assert set(NAMES) <= _wrappers(lake)
    assert {name: _count(lake, name) for name in NAMES} == baseline


def _sync_writer(ds) -> list[str]:
    from src.orchestrator import SyncOrchestrator

    writer = ds.get_ducklake_write()
    try:
        SyncOrchestrator()._sync_ducklake_remote_views(writer, ds._extracts_dir(), only_source=None, claimed_pairs=None)
        return [r[0] for r in writer.execute("SELECT database_name FROM duckdb_databases()").fetchall()]
    finally:
        writer.close()


def test_a_writer_sync_in_the_stale_window_reopens_no_service_bigquery_read(lake, monkeypatch, caplog):
    import logging

    from connectors.bigquery.extractor import rebuild_from_registry

    built = rebuild_from_registry()
    assert built["tables_registered"] == len(NAMES), built
    _rebuild()
    assert all(_count(lake, name) for name in NAMES)

    monkeypatch.setenv("BIGQUERY_PROJECT", MOVED_PROJECT)
    reader = lake.get_ducklake_read()
    try:
        caplog.set_level(logging.WARNING)
        attached = _sync_writer(lake)
        assert "bigquery" not in attached and "bq" not in attached
        assert not [r for r in caplog.records if "remote view create failed" in r.getMessage()]
        for name in NAMES:
            with pytest.raises(duckdb.Error) as exc:
                reader.execute(f'SELECT COUNT(*) FROM "{name}"').fetchall()
            assert "credential" not in str(exc.value).lower()
    finally:
        reader.close()
    assert set(NAMES) <= _wrappers(lake)
