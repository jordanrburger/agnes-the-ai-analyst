from __future__ import annotations

from pathlib import Path

import duckdb
import pytest
from fastapi import HTTPException

from src.source_access.refusals import SourceAccessRefusal
from tests._remote_attach_gate_util import allow_every_remote_source
from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.source_access.passthrough_fixture import _register
from tests.source_access.test_backstop import _ducklake_available, _Mode


@pytest.fixture
def topology(monkeypatch):
    import src.analytics_backend as ab

    state = {"backend": "ducklake", "dsn": "/data/analytics/catalog.ducklake"}
    monkeypatch.setattr(ab, "analytics_backend", lambda: state["backend"])
    monkeypatch.setattr(ab, "ducklake_catalog_dsn", lambda: state["dsn"])
    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: _NoRows())
    monkeypatch.setattr("src.repositories.source_connections_repo", lambda: _NoConnections())
    return state


class _NoRows:
    def list_by_source(self, source_type):
        return []


class _NoConnections:
    def list(self, source_type=None):
        return []

    def get_default(self, source_type):
        return None


def _connection(mode):
    return {"id": "c1", "source_type": "bigquery", "config": {"enforcement_mode": mode}}


def test_switch_to_passthrough_refused_on_ducklake_file_catalog(topology):
    from src.source_access.modes import gate_connection_write

    with pytest.raises(HTTPException) as exc:
        gate_connection_write(_connection("passthrough"), make_default=True)

    assert exc.value.status_code == 409
    detail = exc.value.detail
    assert detail["reason"] == "passthrough_blocked_by_ducklake_file_catalog"
    assert detail["connection"] == "bigquery"
    assert "Postgres" in detail["hint"]


@pytest.mark.parametrize(
    "backend, dsn",
    [("ducklake", "postgresql://u:p@db:5432/lake"), ("legacy", "/data/analytics/catalog.ducklake")],
)
def test_switch_to_passthrough_allowed_elsewhere(topology, backend, dsn):
    from src.source_access.modes import gate_connection_write

    topology.update(backend=backend, dsn=dsn)

    gate_connection_write(_connection("passthrough"), make_default=True)


def test_service_mode_never_blocked_by_the_topology(topology):
    from src.source_access.modes import gate_connection_write

    gate_connection_write(_connection("service"), make_default=True)


def test_connection_save_returns_the_409(seeded_app, monkeypatch):
    import src.analytics_backend as ab

    monkeypatch.setattr(ab, "analytics_backend", lambda: "ducklake")
    monkeypatch.setattr(ab, "ducklake_catalog_dsn", lambda: "/data/analytics/catalog.ducklake")
    r = seeded_app["client"].post(
        "/api/admin/source-connections",
        json={
            "name": "bq",
            "source_type": "bigquery",
            "is_default": True,
            "config": {"project": "my-test-project", "enforcement_mode": "passthrough"},
        },
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "passthrough_blocked_by_ducklake_file_catalog"


def _write_bq_extract_with_standin_view(data_dir: Path) -> None:
    db_file = data_dir / "extracts" / "bigquery" / "extract.duckdb"
    db_file.parent.mkdir(parents=True, exist_ok=True)
    c = duckdb.connect(str(db_file))
    try:
        c.execute("CREATE TABLE _remote_attach (alias VARCHAR, extension VARCHAR, url VARCHAR, token_env VARCHAR)")
        c.execute("INSERT INTO _remote_attach VALUES ('bq', 'bigquery', 'project=test-data-prj', '')")
        c.execute("CREATE VIEW ue AS SELECT 'service-row' AS secret")
    finally:
        c.close()


@pytest.fixture
def file_reader(tmp_path, monkeypatch):
    if not _ducklake_available():
        pytest.skip("DuckDB 'ducklake' extension unavailable")
    import src.analytics_backend as ab
    import src.ducklake_session as ds

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for var in ("AGNES_DUCKLAKE_CATALOG_DSN", "AGNES_DUCKLAKE_DATA_PATH"):
        monkeypatch.delenv(var, raising=False)
    _write_bq_extract_with_standin_view(tmp_path)
    allow_every_remote_source(monkeypatch)
    monkeypatch.setattr(
        ds,
        "_remote_registry_rows_by_source",
        lambda: {"bigquery": [{"id": "bq.fin.ue", "name": "ue", "source_type": "bigquery", "query_mode": "remote"}]},
    )
    _register("bq.fin.ue", name="ue", source_table="ue")
    state = _Mode()
    state["passthrough"] = True

    def _service_token():
        raise AssertionError("the service metadata token was fetched")

    monkeypatch.setattr("src.db.get_metadata_token", _service_token)
    ab.reset_analytics_backend_cache()
    ds.close_ducklake_sessions()
    writer = ds.get_ducklake_write()
    writer.execute(
        f"ATTACH IF NOT EXISTS '{tmp_path / 'extracts' / 'bigquery' / 'extract.duckdb'}' AS bigquery (READ_ONLY)"
    )
    writer.execute("CREATE TABLE lake.main.local_t AS SELECT 7 AS n")
    writer.execute("CREATE VIEW lake.main.wrap AS SELECT * FROM bigquery.ue")
    writer.close()
    yield ds, state
    ds.close_ducklake_sessions()
    ab.reset_analytics_backend_cache()


HINT_FRAGMENTS = ("Postgres", "service")


def _assert_refused(exc) -> None:
    assert exc.value.reason == "passthrough_path_unsupported"
    hint = exc.value.to_detail()["hint"]
    assert all(fragment in hint for fragment in HINT_FRAGMENTS), hint


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM bigquery.ue",
        "SELECT * FROM wrap",
        "SELECT n FROM local_t",
        "SELECT 1",
    ],
)
def test_file_catalog_reader_refuses_every_statement_in_passthrough(file_reader, sql):
    ds, _ = file_reader
    cursor = ds.get_ducklake_read()
    try:
        with pytest.raises(SourceAccessRefusal) as exc:
            cursor.execute(sql).fetchall()
    finally:
        cursor.close()

    _assert_refused(exc)


def test_file_catalog_reader_refuses_every_entry_point(file_reader):
    ds, _ = file_reader
    cursor = ds.get_ducklake_read()
    calls = (
        lambda: cursor.sql("SELECT * FROM wrap"),
        lambda: cursor.query("SELECT 1"),
        lambda: cursor.table("local_t"),
        lambda: cursor.view("wrap"),
        lambda: cursor.executemany("SELECT ?", [[1]]),
        lambda: cursor.cursor().execute("SELECT 1"),
        lambda: cursor.fetchall(),
    )
    try:
        for call in calls:
            with pytest.raises(SourceAccessRefusal) as exc:
                call()
            _assert_refused(exc)
    finally:
        cursor.close()


def test_refusal_happens_before_any_execution():
    from src.source_access.ducklake_guard import PassthroughFileCatalogReader

    class _Exploding:
        def __getattr__(self, name):
            raise AssertionError(f"the underlying reader was touched: {name}")

    reader = PassthroughFileCatalogReader(_Exploding())
    for call in (
        lambda: reader.execute("SELECT * FROM bigquery.ue"),
        lambda: reader.sql("SELECT 1"),
        lambda: reader.table("ue"),
        lambda: reader.fetchall(),
    ):
        with pytest.raises(SourceAccessRefusal) as exc:
            call()
        _assert_refused(exc)


def test_file_catalog_reader_unguarded_in_service_mode(file_reader, monkeypatch):
    ds, state = file_reader
    state["passthrough"] = False
    monkeypatch.setenv("BIGQUERY_PROJECT", "test-data-prj")
    cursor = ds.get_ducklake_read()
    try:
        assert cursor.execute("SELECT secret FROM bigquery.ue").fetchall() == [("service-row",)]
        assert cursor.execute("SELECT n FROM local_t").fetchall() == [(7,)]
    finally:
        cursor.close()


def test_service_bigquery_catalog_is_detached_before_anything_reads_the_catalog(tmp_path, monkeypatch):
    from src.db import _reattach_remote_extensions

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    _register("bq.fin.ue", name="ue", source_table="ue")
    set_bigquery_connection_mode("passthrough")
    extracts = tmp_path / "extracts"
    extracts.mkdir()
    seen: list[str] = []

    class _Conn:
        def execute(self, sql, *a):
            seen.append(sql)

            class _R:
                def fetchall(self):
                    if "type = 'bigquery'" in sql:
                        return [("bq", "test-data-prj")]
                    return [("memory",), ("bq",)]

            return _R()

    _reattach_remote_extensions(_Conn(), extracts)

    assert "DETACH bq" in seen
    assert not any("information_schema" in s for s in seen)


def test_file_catalog_reader_refused_when_a_single_table_is_passthrough(file_reader):
    ds, state = file_reader
    state["passthrough"] = False
    set_bigquery_connection_mode("passthrough", connection_id="bq-pt", default=False)
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    try:
        TableRegistryRepository(conn).register(
            id="bq.fin.pt",
            name="pt",
            source_type="bigquery",
            bucket="fin",
            source_table="pt",
            query_mode="remote",
            connection_id="bq-pt",
        )
    finally:
        conn.close()

    cursor = ds.get_ducklake_read()
    try:
        with pytest.raises(SourceAccessRefusal) as exc:
            cursor.execute("SELECT n FROM local_t")
        _assert_refused(exc)
    finally:
        cursor.close()
