from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

HIDDEN = [
    "SELECT * FROM 'x.parquet'",
    "SELECT * FROM read_csv('x.csv')",
    "SELECT * FROM glob('*')",
    "SELECT getenv('HOME')",
    "SELECT * FROM information_schema.tables",
    "SHOW TABLES",
    "PIVOT orders ON a USING sum(a)",
    "SELECT * FROM secret_view",
    'SELECT * FROM "SECRET_VIEW"',
    "WITH x AS (SELECT * FROM secret_view), secret_view AS (SELECT 1) SELECT * FROM x",
]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _register(client, admin_token, *, name, source):
    response = client.post(
        "/api/admin/register-table",
        json={"name": name, "source_type": source, "query_mode": "local", "description": name},
        headers=_auth(admin_token),
    )
    assert response.status_code in (200, 201), response.text


@pytest.fixture
def gated_app(seeded_app, mock_extract_factory):
    client = seeded_app["client"]
    admin = seeded_app["admin_token"]
    _register(client, admin, name="granted_view", source="keboola")
    _register(client, admin, name="secret_view", source="jira")
    mock_extract_factory("keboola", [{"name": "granted_view", "data": [{"id": "1", "v": "public"}]}])
    mock_extract_factory("jira", [{"name": "secret_view", "data": [{"id": "1", "v": "classified"}]}])

    from src.orchestrator import SyncOrchestrator

    SyncOrchestrator(analytics_db_path=seeded_app["env"]["analytics_db"]).rebuild()

    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository
    from tests.conftest import grant_table_via_package

    conn = get_system_db()
    try:
        row = TableRegistryRepository(conn).get_by_name("granted_view")
        assert row, "granted_view not registered"
        grant_table_via_package(conn, row["id"], "analyst1", group_name="sql-gate-analyst1")
    finally:
        conn.close()
    return seeded_app


class _Client:
    def __init__(self, client: TestClient, token: str) -> None:
        self._client = client
        self._headers = _auth(token)

    def post(self, path: str, json: dict):
        return self._client.post(path, json=json, headers=self._headers)


@pytest.fixture
def analyst_client(gated_app):
    return _Client(gated_app["client"], gated_app["analyst_token"])


@pytest.fixture
def admin_client(gated_app):
    return _Client(gated_app["client"], gated_app["admin_token"])


@pytest.fixture
def extract_catalog_name():
    return "keboola"


@pytest.mark.parametrize("sql", HIDDEN)
def test_refused_through_api_query(analyst_client, sql):
    response = analyst_client.post("/api/query", json={"sql": sql})
    assert response.status_code in (400, 403, 413), response.text


def test_granted_view_runs(analyst_client):
    response = analyst_client.post("/api/query", json={"sql": "SELECT count(*) FROM granted_view"})
    assert response.status_code == 200, response.text


def test_over_inspection_limit_is_413(analyst_client, monkeypatch):
    monkeypatch.setattr("src.sql_length.max_inspected_sql_bytes", lambda: 64)
    response = analyst_client.post("/api/query", json={"sql": "SELECT " + ", ".join(["1"] * 40)})
    assert response.status_code == 413
    assert response.json()["detail"]["error"] == "sql_too_long_to_inspect"


def test_scan_from_query_is_gated(analyst_client):
    response = analyst_client.post("/api/v2/scan", json={"from_query": "SELECT * FROM 'x.parquet'"})
    assert response.status_code in (400, 403)


def test_scan_from_query_refuses_an_ungranted_view(analyst_client):
    response = analyst_client.post("/api/v2/scan", json={"from_query": "SELECT * FROM secret_view"})
    assert response.status_code == 403, response.text


def test_admin_reads_extract_catalog(admin_client, extract_catalog_name):
    response = admin_client.post(
        "/api/query", json={"sql": f"SELECT count(*) FROM {extract_catalog_name}.main.granted_view"}
    )
    assert response.status_code == 200, response.text


def test_admin_unknown_relation_is_400_not_found(admin_client):
    response = admin_client.post("/api/query", json={"sql": "SELECT * FROM no_such_relation"})
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["error"] == "sql_reference_not_found"


def test_hybrid_refuses_file_source(admin_client):
    response = admin_client.post("/api/query/hybrid", json={"sql": "SELECT * FROM 'x.parquet'", "register_bq": {}})
    assert response.status_code in (400, 403)


def test_missing_snapshot_is_503(analyst_client, monkeypatch):
    from src import db

    monkeypatch.setattr(db, "snapshot_local_views", lambda conn: None)
    response = analyst_client.post("/api/query", json={"sql": "SELECT count(*) FROM granted_view"})
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["reason"] == "catalog_gate_unavailable"


def _register_bigquery_remote(name: str) -> None:
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    try:
        TableRegistryRepository(conn).register(
            id=f"bq.fin.{name}",
            name=name,
            source_type="bigquery",
            bucket="fin",
            source_table=name,
            query_mode="remote",
        )
    finally:
        conn.close()


@pytest.fixture
def pushdown_app(seeded_app, monkeypatch):
    class _Projects:
        data = "test-data-prj"
        billing = "test-billing-prj"

    class _BqAccess:
        projects = _Projects()

    monkeypatch.setattr("app.api.query._bq_dry_run_bytes", lambda *a, **k: 1024, raising=False)
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: _BqAccess(), raising=False)
    _register_bigquery_remote("ue")
    return seeded_app


def _analytics_rejecting_the_pushdown(monkeypatch, executed: list[str]):
    from tests.helpers.analytics_catalog import GateCatalog

    class _Analytics:
        description = (("c0",),)

        def execute(self, sql, *args, **kwargs):
            executed.append(sql)
            if "bigquery_query(" in sql:
                raise RuntimeError("BinderException: Query execution failed: Syntax error: Unexpected token at [1:42]")

            class _Rows:
                def fetchmany(self, _n):
                    return [(1,)]

            return _Rows()

        def close(self):
            pass

    monkeypatch.setattr("app.api.query.get_analytics_db_readonly", lambda: GateCatalog(_Analytics()))


def test_whole_statement_pushdown_skips_the_duckdb_gate(pushdown_app, monkeypatch):
    executed: list[str] = []
    from tests.helpers.analytics_catalog import GateCatalog

    class _Analytics:
        description = (("c0",),)

        def execute(self, sql, *args, **kwargs):
            executed.append(sql)

            class _Rows:
                def fetchmany(self, _n):
                    return [(42,)]

            return _Rows()

        def close(self):
            pass

    monkeypatch.setattr("app.api.query.get_analytics_db_readonly", lambda: GateCatalog(_Analytics()))
    response = pushdown_app["client"].post(
        "/api/query",
        json={"sql": "SELECT COUNT(*) FROM `test-data-prj.fin.ue` WHERE x = 1"},
        headers=_auth(pushdown_app["admin_token"]),
    )
    assert response.status_code == 200, response.text
    assert len(executed) == 1
    assert "bigquery_query(" in executed[0]


def test_a_skipped_statement_falling_back_to_duckdb_is_refused_by_the_gate(pushdown_app, monkeypatch):
    executed: list[str] = []
    _analytics_rejecting_the_pushdown(monkeypatch, executed)
    response = pushdown_app["client"].post(
        "/api/query",
        json={"sql": "SELECT COUNT(*) FROM `test-data-prj.fin.ue` WHERE x = 1"},
        headers=_auth(pushdown_app["admin_token"]),
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["error"] == "sql_not_parseable"
    assert len(executed) == 1
    assert "bigquery_query(" in executed[0]


def test_a_gated_statement_falling_back_to_duckdb_still_runs(pushdown_app, monkeypatch):
    executed: list[str] = []
    _analytics_rejecting_the_pushdown(monkeypatch, executed)
    response = pushdown_app["client"].post(
        "/api/query",
        json={"sql": "SELECT (count(*))::INT FROM ue"},
        headers=_auth(pushdown_app["admin_token"]),
    )
    assert response.status_code == 200, response.text
    assert executed[1] == "SELECT (count(*))::INT FROM ue"


def test_a_routing_error_skips_the_gate_and_is_raised_where_routing_runs(monkeypatch):
    from fastapi import HTTPException

    from app.api import query as query_module

    refusal = HTTPException(status_code=400, detail={"reason": "bq_sql_read_differently"})

    def _refuse(sql, conn):
        raise refusal

    monkeypatch.setattr(query_module, "_bq_remote_execution_plan", _refuse)
    routing = query_module._plan_bq_routing("SELECT 1", None)
    assert routing.skips_local_gate
    with pytest.raises(HTTPException) as caught:
        routing.execution_plan()
    assert caught.value is refusal


def test_a_local_statement_does_not_skip_the_gate(monkeypatch):
    from app.api import query as query_module

    monkeypatch.setattr(query_module, "_bq_remote_execution_plan", lambda sql, conn: (sql, False, None, None))
    assert not query_module._plan_bq_routing("SELECT 1", None).skips_local_gate


def _query_audit_rows(action: str) -> list[tuple]:
    from src.db import get_system_db

    conn = get_system_db()
    try:
        return conn.execute(
            "SELECT user_id, resource, result FROM audit_log WHERE action = ? ORDER BY timestamp",
            [action],
        ).fetchall()
    finally:
        conn.close()


def test_a_gate_refusal_is_audited_like_an_rbac_refusal(gated_app):
    before = _query_audit_rows("query.local")
    response = gated_app["client"].post(
        "/api/query",
        json={"sql": "SELECT * FROM secret_view"},
        headers=_auth(gated_app["analyst_token"]),
    )
    assert response.status_code == 403, response.text
    after = _query_audit_rows("query.local")
    assert len(after) == len(before) + 1
    assert after[-1] == ("analyst1", "table:secret_view", "error.403")


def test_a_non_admin_fallback_with_an_ungranted_local_table_is_refused_by_the_gate(pushdown_app, monkeypatch):
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository
    from tests.conftest import grant_table_via_package
    from tests.helpers.analytics_catalog import GateCatalog
    from tests.helpers.bq_references import fake_service_dry_run

    conn = get_system_db()
    try:
        row = TableRegistryRepository(conn).get_by_name("ue")
        grant_table_via_package(conn, row["id"], "analyst1", group_name="sql-gate-pushdown")
    finally:
        conn.close()
    fake_service_dry_run(monkeypatch, referenced=[("test-data-prj", "fin", "ue")])

    executed: list[str] = []

    class _Analytics:
        description = (("c0",),)

        def execute(self, sql, *args, **kwargs):
            executed.append(sql)
            if "bigquery_query(" in sql:
                raise RuntimeError("BinderException: Query execution failed: Syntax error: Unexpected token at [1:42]")

            class _Rows:
                def fetchmany(self, _n):
                    return [("LOCAL-SECRET",)]

            return _Rows()

        def close(self):
            pass

    monkeypatch.setattr(
        "app.api.query.get_analytics_db_readonly",
        lambda: GateCatalog(_Analytics(), views=["ue"], tables=["payroll"]),
    )
    response = pushdown_app["client"].post(
        "/api/query",
        json={"sql": "SELECT * FROM ue JOIN payroll USING (id)"},
        headers=_auth(pushdown_app["analyst_token"]),
    )
    assert response.status_code == 403, response.text
    assert "payroll" in response.text
    assert "LOCAL-SECRET" not in response.text
    assert "SELECT * FROM ue JOIN payroll USING (id)" not in executed
    assert any("bigquery_query(" in sql for sql in executed)
