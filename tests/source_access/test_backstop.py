from __future__ import annotations

import logging
import re
from pathlib import Path

import duckdb
import pytest

from tests._remote_attach_gate_util import allow_every_remote_source
from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.source_access.passthrough_fixture import _register, passthrough  # noqa: F401


def _write_bq_extract(data_dir: Path) -> Path:
    extracts = data_dir / "extracts"
    db_file = extracts / "bigquery" / "extract.duckdb"
    db_file.parent.mkdir(parents=True, exist_ok=True)
    c = duckdb.connect(str(db_file))
    try:
        c.execute("CREATE TABLE _remote_attach (alias VARCHAR, extension VARCHAR, url VARCHAR, token_env VARCHAR)")
        c.execute("INSERT INTO _remote_attach VALUES ('bq', 'bigquery', 'project=test-data-prj', '')")
    finally:
        c.close()
    return extracts


def _secret_names(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM duckdb_secrets()").fetchall()}


def _databases(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT database_name FROM duckdb_databases()").fetchall()}


class _Recorder:
    _INTERCEPT = re.compile(r"LOAD bigquery|SECRET|TYPE bigquery|bq_query_timeout")

    def __init__(self, conn):
        self._conn = conn
        self.intercepted: list[str] = []

    def execute(self, sql, *args, **kwargs):
        if self._INTERCEPT.search(sql) and not sql.lstrip().upper().startswith("DROP SECRET"):
            self.intercepted.append(sql)
            return self._conn.execute("SELECT 1")
        return self._conn.execute(sql, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._conn, name)


class _Mode:
    def __setitem__(self, key, value):
        set_bigquery_connection_mode("passthrough" if value else "service")


@pytest.fixture
def mode(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BIGQUERY_PROJECT", "test-data-prj")
    _register("bq.fin.ue", name="ue", source_table="ue")
    state = _Mode()
    state["passthrough"] = True
    allow_every_remote_source(monkeypatch)
    return state


def _register_service_table() -> None:
    set_bigquery_connection_mode("service", connection_id="bq-service", default=False)
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    try:
        TableRegistryRepository(conn).register(
            id="bq.fin.svc",
            name="svc",
            source_type="bigquery",
            bucket="fin",
            source_table="svc",
            query_mode="remote",
            connection_id="bq-service",
        )
    finally:
        conn.close()


@pytest.fixture
def no_metadata_token(monkeypatch):
    calls: list[int] = []

    def _token():
        calls.append(1)
        return "service-token"

    monkeypatch.setattr("src.db.get_metadata_token", _token)
    yield calls
    assert calls == [], "the service metadata token was fetched in passthrough mode"


@pytest.fixture
def metadata_token(monkeypatch):
    calls: list[int] = []

    def _token():
        calls.append(1)
        return "service-token"

    monkeypatch.setattr("src.db.get_metadata_token", _token)
    return calls


def _recorded_reattach(tmp_path, **kwargs) -> _Recorder:
    from src.db import _reattach_remote_extensions

    extracts = _write_bq_extract(tmp_path)
    conn = duckdb.connect()
    conn.execute(f"ATTACH '{extracts / 'bigquery' / 'extract.duckdb'}' AS bigquery (READ_ONLY)")
    recorder = _Recorder(conn)
    _reattach_remote_extensions(recorder, extracts, **kwargs)
    return recorder


def test_backstop_no_bq_secret_on_read_connection(tmp_path, monkeypatch, mode, no_metadata_token):
    from src.db import get_analytics_db_readonly

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_ANALYTICS_BACKEND", raising=False)
    _write_bq_extract(tmp_path)

    conn = get_analytics_db_readonly()
    try:
        assert "bigquery" in _databases(conn)
        assert not any(name.startswith("bq_secret_") for name in _secret_names(conn))
        assert "bq" not in _databases(conn)
        loaded = conn.execute("SELECT loaded FROM duckdb_extensions() WHERE extension_name = 'bigquery'").fetchall()
        assert loaded in ([], [(False,)])
    finally:
        conn.close()


def test_backstop_withholds_load_secret_and_attach(tmp_path, mode, no_metadata_token):
    recorder = _recorded_reattach(tmp_path)

    assert recorder.intercepted == []
    assert "bq" not in _databases(recorder)


def test_backstop_inactive_in_service_mode(tmp_path, mode, metadata_token):
    mode["passthrough"] = False
    recorder = _recorded_reattach(tmp_path)

    assert metadata_token == [1]
    assert any(s.startswith("LOAD bigquery") for s in recorder.intercepted), recorder.intercepted
    assert any("SECRET bq_secret_bq" in s for s in recorder.intercepted), recorder.intercepted
    assert any("TYPE bigquery" in s and s.startswith("ATTACH") for s in recorder.intercepted), recorder.intercepted


def test_mixed_modes_keep_the_service_attach(tmp_path, mode, metadata_token):
    _register_service_table()
    recorder = _recorded_reattach(tmp_path)

    assert metadata_token == [1]
    assert any("SECRET bq_secret_bq" in s for s in recorder.intercepted), recorder.intercepted
    assert any("TYPE bigquery" in s and s.startswith("ATTACH") for s in recorder.intercepted), recorder.intercepted


def test_rebuild_keeps_the_service_attach_in_passthrough(tmp_path, mode, metadata_token):
    recorder = _recorded_reattach(tmp_path, service_bigquery=True)

    assert metadata_token == [1]
    assert any("SECRET bq_secret_bq" in s for s in recorder.intercepted), recorder.intercepted


def test_backstop_detaches_an_already_attached_bigquery_alias(tmp_path, mode, no_metadata_token):
    from src.db import _reattach_remote_extensions

    extracts = _write_bq_extract(tmp_path)
    conn = duckdb.connect()
    conn.execute(f"ATTACH '{extracts / 'bigquery' / 'extract.duckdb'}' AS bigquery (READ_ONLY)")
    conn.execute("ATTACH ':memory:' AS bq")

    _reattach_remote_extensions(conn, extracts)

    assert "bq" not in _databases(conn)


def test_backstop_logs_once_per_process(tmp_path, mode, no_metadata_token, caplog, monkeypatch):
    from src import db

    monkeypatch.setattr(db, "_bigquery_backstop_logged", False)
    caplog.set_level(logging.INFO, logger="src.db")
    _recorded_reattach(tmp_path)
    _recorded_reattach(tmp_path / "again")

    lines = [r for r in caplog.records if "passthrough" in r.getMessage() and r.levelno == logging.INFO]
    assert len(lines) == 1, [r.getMessage() for r in lines]


def test_backstop_withholds_the_service_attach_when_the_mode_is_unresolvable(
    tmp_path, mode, monkeypatch, no_metadata_token
):
    from src.source_access import modes
    from src.source_access.refusals import EnforcementUnresolvable

    mode["passthrough"] = False

    def _boom(**_kw):
        raise EnforcementUnresolvable("registry_unreadable")

    monkeypatch.setattr(modes, "load_snapshot", _boom)
    recorder = _recorded_reattach(tmp_path)

    assert recorder.intercepted == []


def test_query_passthrough_works_with_backstop_active(passthrough, monkeypatch, no_metadata_token):
    import os

    from src import db
    from src.source_access import modes

    assert modes.any_bigquery_passthrough() is True
    allow_every_remote_source(monkeypatch)
    _write_bq_extract(Path(os.environ["DATA_DIR"]))
    opened: list = []

    def _real_readonly(*a, **k):
        conn = db.get_analytics_db_readonly(*a, **k)
        opened.append(_secret_names(conn))
        return conn

    monkeypatch.setattr("app.api.query.get_analytics_db_readonly", _real_readonly)
    r = passthrough.client.post(
        "/api/query",
        json={"sql": "SELECT count(*) FROM ue WHERE country = 'CZ'", "limit": 100},
        headers={"Authorization": f"Bearer {passthrough.token}"},
    )

    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [[1], [2]]
    [call] = passthrough.runner.calls
    assert call["bq"].user_id == "admin1"
    assert all(not any(n.startswith("bq_secret_") for n in names) for names in opened), opened


def _ducklake_available() -> bool:
    try:
        probe = duckdb.connect(":memory:")
        try:
            probe.execute("INSTALL ducklake")
            probe.execute("LOAD ducklake")
        finally:
            probe.close()
        return True
    except Exception:
        return False


@pytest.fixture
def ducklake_reader(tmp_path, monkeypatch):
    if not _ducklake_available():
        pytest.skip("DuckDB 'ducklake' extension unavailable")
    import src.analytics_backend as ab
    import src.ducklake_session as ds

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for var in ("AGNES_DUCKLAKE_CATALOG_DSN", "AGNES_DUCKLAKE_DATA_PATH"):
        monkeypatch.delenv(var, raising=False)
    _write_bq_extract(tmp_path)
    monkeypatch.setattr(
        ds,
        "_remote_registry_rows_by_source",
        lambda: {"bigquery": [{"id": "bq.fin.ue", "name": "ue", "source_type": "bigquery", "query_mode": "remote"}]},
    )
    ab.reset_analytics_backend_cache()
    ds.close_ducklake_sessions()
    yield ds
    ds.close_ducklake_sessions()
    ab.reset_analytics_backend_cache()


def test_backstop_ducklake_reader_no_bq_secret(ducklake_reader, mode, no_metadata_token):
    for _ in range(2):
        ducklake_reader.get_ducklake_read().close()
        physical = ducklake_reader._read_conn
        assert "bigquery" in _databases(physical)
        assert not any(name.startswith("bq_secret_") for name in _secret_names(physical))
        assert "bq" not in _databases(physical)


def test_ducklake_reader_reopens_when_the_mode_flips(ducklake_reader, mode, monkeypatch):
    monkeypatch.setattr("src.db.get_metadata_token", lambda: "service-token")
    opens: list[int] = []
    real_open = ducklake_reader._attach_remote_read_sources

    def _counting(conn, **kwargs):
        opens.append(1)
        return real_open(conn, **kwargs)

    monkeypatch.setattr(ducklake_reader, "_attach_remote_read_sources", _counting)
    mode["passthrough"] = False
    ducklake_reader.get_ducklake_read().close()
    ducklake_reader.get_ducklake_read().close()
    assert opens == [1]

    mode["passthrough"] = True
    ducklake_reader.get_ducklake_read().close()

    assert opens == [1, 1]
