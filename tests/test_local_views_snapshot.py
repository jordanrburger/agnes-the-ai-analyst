from __future__ import annotations

import duckdb
import pytest

from src.db import (
    LOCAL_VIEWS_SNAPSHOT,
    _open_duckdb,
    discard_local_views_snapshot,
    get_analytics_db_readonly,
    local_view_names,
    snapshot_local_views,
)


class _RefusesCatalogScans:
    def __init__(self, conn):
        self._conn = conn
        self.scans = 0

    def execute(self, sql, *args, **kwargs):
        if "information_schema" in sql or "duckdb_views" in sql or "duckdb_tables" in sql:
            self.scans += 1
            raise AssertionError(f"catalog-wide scan on a connection that holds a snapshot: {sql}")
        return self._conn.execute(sql, *args, **kwargs)


@pytest.fixture
def analytics_file(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_ANALYTICS_BACKEND", raising=False)
    db_path = tmp_path / "analytics" / "server.duckdb"
    db_path.parent.mkdir(parents=True)
    conn = _open_duckdb(str(db_path))
    conn.execute("CREATE VIEW granted_v AS SELECT 1 AS a")
    conn.execute("CREATE VIEW secret_v AS SELECT 2 AS b")
    conn.execute("CREATE TABLE base_t AS SELECT 3 AS c")
    conn.close()
    return db_path


def test_readonly_open_snapshots_views_before_remote_catalogs_attach(analytics_file, monkeypatch):
    import src.db as db_module

    seen_at_attach: list[set[str]] = []

    def fake_reattach(conn, extracts_dir, **kwargs):
        seen_at_attach.append({r[0] for r in conn.execute(f"SELECT table_name FROM {LOCAL_VIEWS_SNAPSHOT}").fetchall()})
        return False

    monkeypatch.setattr(db_module, "_reattach_remote_extensions", fake_reattach)
    conn = get_analytics_db_readonly()
    try:
        assert seen_at_attach == [{"granted_v", "secret_v"}]
        assert local_view_names(conn) == {"granted_v", "secret_v"}
    finally:
        conn.close()


def test_local_view_names_reads_the_snapshot_without_a_catalog_scan(analytics_file):
    conn = get_analytics_db_readonly()
    try:
        guarded = _RefusesCatalogScans(conn)
        assert local_view_names(guarded) == {"granted_v", "secret_v"}
        assert guarded.scans == 0
    finally:
        conn.close()


def test_snapshot_is_a_point_in_time_inventory_of_the_connection():
    conn = duckdb.connect()
    conn.execute("CREATE VIEW before_v AS SELECT 1")
    snapshot_local_views(conn)
    conn.execute("CREATE VIEW after_v AS SELECT 2")
    assert local_view_names(conn) == {"before_v"}
    snapshot_local_views(conn)
    assert local_view_names(conn) == {"before_v", "after_v"}


def test_local_view_names_falls_back_to_the_catalog_without_a_snapshot():
    conn = duckdb.connect()
    conn.execute("CREATE VIEW plain_v AS SELECT 1")
    conn.execute("CREATE TABLE plain_t AS SELECT 1")
    assert local_view_names(conn) == {"plain_v"}
    assert local_view_names(conn.cursor()) == {"plain_v"}


def test_discard_removes_the_snapshot_and_tolerates_its_absence():
    conn = duckdb.connect()
    snapshot_local_views(conn)
    discard_local_views_snapshot(conn)
    with pytest.raises(duckdb.CatalogException):
        conn.execute(f"SELECT * FROM {LOCAL_VIEWS_SNAPSHOT}")
    discard_local_views_snapshot(conn)


@pytest.fixture
def guard(analytics_file, monkeypatch):
    from app.api import query as query_module

    monkeypatch.setattr(query_module, "_oracle_answers_as_expected", lambda: False)
    monkeypatch.setattr(
        query_module,
        "table_registry_repo",
        lambda: type("Repo", (), {"list_all": staticmethod(lambda: [{"id": "granted_v", "name": "granted_v"}])})(),
    )
    return query_module._enforce_non_admin_sql_rbac


def test_non_admin_guard_denies_an_ungranted_view_through_the_snapshot(guard):
    from fastapi import HTTPException

    for sql, denied in (("select * from granted_v", False), ("select * from secret_v", True)):
        conn = get_analytics_db_readonly()
        try:
            scanned = _RefusesCatalogScans(conn)
            if denied:
                with pytest.raises(HTTPException) as refused:
                    guard(scanned, sql, ["granted_v"])
                assert refused.value.status_code == 403
            else:
                guard(scanned, sql, ["granted_v"])
            assert scanned.scans == 0
        finally:
            conn.close()


def test_guard_consumes_the_snapshot_before_a_non_admin_statement_runs(guard):
    conn = get_analytics_db_readonly()
    try:
        guard(conn, "select * from granted_v", ["granted_v"])
        with pytest.raises(duckdb.CatalogException):
            conn.execute(f"SELECT * FROM {LOCAL_VIEWS_SNAPSHOT}")
    finally:
        conn.close()


def test_guard_executes_nothing_for_an_admin(guard):
    conn = get_analytics_db_readonly()
    try:
        scanned = _RefusesCatalogScans(conn)
        statements: list[str] = []
        scanned.execute = lambda sql, *a, **k: statements.append(sql)
        guard(scanned, "select * from granted_v", None)
        assert statements == []
    finally:
        conn.close()


@pytest.mark.parametrize(
    "sql",
    [
        "select * from temp.main._agnes_local_views",
        'select table_name from "_agnes_local_views"',
        "select 1 from granted_v g join _agnes_local_views v on true",
    ],
)
def test_select_only_guard_refuses_the_snapshot_by_name(sql):
    from fastapi import HTTPException

    from app.api.query import _assert_select_only

    with pytest.raises(HTTPException) as refused:
        _assert_select_only(sql)
    assert refused.value.status_code == 400
