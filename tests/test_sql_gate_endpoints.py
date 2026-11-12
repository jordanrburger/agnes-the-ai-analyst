from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.query import _CATALOG_METADATA_MESSAGE
from tests.test_query_scanner_matches_duckdb_lexer import (
    HIDDEN_REFERENCE_PAYLOADS,
    INTERNAL_HIDDEN_REFERENCE_PAYLOADS,
    LOCAL_CATALOG_HIDDEN_REFERENCE_PAYLOADS,
)

RECURSIVE_ANCHOR = (
    "WITH RECURSIVE secret_view AS (SELECT * FROM secret_view UNION ALL "
    "SELECT * FROM secret_view WHERE false) SELECT * FROM secret_view"
)

HIDDEN = [
    "SELECT * FROM 'x.parquet'",
    "SELECT * FROM read_csv('x.csv')",
    "SELECT * FROM glob('*')",
    "SELECT getenv('HOME')",
    "SELECT * FROM information_schema.tables",
    "SHOW TABLES",
    "SHOW TABLES FROM jira",
    "SELECT * FROM (SHOW TABLES FROM jira)",
    "SELECT * FROM (SHOW ALL TABLES)",
    "SELECT * FROM (SHOW SCHEMAS)",
    "PIVOT orders ON a USING sum(a)",
    "SELECT * FROM secret_view",
    'SELECT * FROM "SECRET_VIEW"',
    "WITH x AS (SELECT * FROM secret_view), secret_view AS (SELECT 1) SELECT * FROM x",
    RECURSIVE_ANCHOR,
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


@pytest.mark.parametrize("extra_layers", [True, False])
def test_recursive_cte_anchor_cannot_read_an_ungranted_view(analyst_client, monkeypatch, extra_layers):
    from app.api import query as query_module

    if not extra_layers:
        monkeypatch.setattr(query_module, "_extra_deny", lambda layer, sql, check: None)
    response = analyst_client.post("/api/query", json={"sql": RECURSIVE_ANCHOR})
    assert response.status_code == 403, response.text
    assert "classified" not in response.text


@pytest.mark.parametrize("token_key", ["analyst_token", "admin_token"])
def test_show_tables_listings_are_catalog_metadata_for_every_caller(gated_app, token_key):
    from pathlib import Path

    client = _Client(gated_app["client"], gated_app[token_key])
    default_catalog = Path(gated_app["env"]["analytics_db"]).stem
    for sql in [
        f"SHOW TABLES FROM {default_catalog}",
        f"SELECT * FROM (SHOW TABLES FROM {default_catalog})",
        "SELECT * FROM (SHOW TABLES FROM main)",
        "SELECT * FROM (SHOW TABLES FROM jira)",
    ]:
        response = client.post("/api/query", json={"sql": sql})
        assert response.status_code == 400, (sql, response.text)
        assert "secret_view" not in response.text
        assert response.json()["detail"] == _CATALOG_METADATA_MESSAGE, (sql, response.text)


@pytest.mark.parametrize("sql", ["SELECT * FROM (DESCRIBE granted_view)", "SELECT * FROM (SUMMARIZE granted_view)"])
def test_describe_and_summarize_of_a_granted_view_are_refused_by_the_catalog_layer(analyst_client, sql):
    response = analyst_client.post("/api/query", json={"sql": sql})
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == _CATALOG_METADATA_MESSAGE


CTE_NAMED_LIKE_SECRET = "WITH secret_view AS (SELECT 1 AS id) SELECT * FROM secret_view"


def test_cte_named_like_an_ungranted_view_is_refused_by_the_extra_layer(analyst_client, caplog):
    import logging

    with caplog.at_level(logging.WARNING):
        response = analyst_client.post("/api/query", json={"sql": CTE_NAMED_LIKE_SECRET})
    assert response.status_code == 403, response.text
    assert any(
        "layer=view_names" in r.getMessage() for r in caplog.records if "sql_gate_disagreement" in r.getMessage()
    )


def test_cte_named_like_an_ungranted_view_passes_the_gate_alone(analyst_client, monkeypatch):
    from app.api import query as query_module

    monkeypatch.setattr(query_module, "_extra_deny", lambda layer, sql, check: None)
    response = analyst_client.post("/api/query", json={"sql": CTE_NAMED_LIKE_SECRET})
    assert response.status_code == 200, response.text


def test_extra_layer_falls_back_to_the_gate_reading_when_unparseable():
    from app.api import query as query_module

    gate = {"secret_view"}.__contains__
    references = query_module._unscoped_reference_test("select * from `p.d.secret_view`", gate)
    assert references is gate


def test_extra_layer_reading_keeps_every_gate_name():
    from app.api import query as query_module

    references = query_module._unscoped_reference_test("select 1", {"bq_only"}.__contains__)
    assert references("bq_only") and not references("other")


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


class _ServiceJob:
    job_id = "job_1"
    total_bytes_processed = 1024
    total_bytes_billed = 10_485_760

    def __init__(self, failure=None):
        self._failure = failure

    def result(self, timeout=None):
        if self._failure is not None:
            raise self._failure
        return self

    def to_arrow(self, create_bqstorage_client=True):
        import pyarrow as pa

        if self._failure is not None:
            raise self._failure
        return pa.table({"c0": [42]})


class _ServiceClient:
    def __init__(self, failure=None):
        self.calls: list[dict] = []
        self._failure = failure

    def query(self, sql, job_config=None, **kwargs):
        self.calls.append({"sql": sql, "job_config": job_config, **kwargs})
        return _ServiceJob(self._failure)


class _ServiceBq:
    class projects:
        data = "test-data-prj"
        billing = "test-billing-prj"

    def __init__(self, failure=None):
        self._client = _ServiceClient(failure)

    def client(self):
        return self._client


def _reject_pushdown(monkeypatch) -> _ServiceBq:
    from google.api_core import exceptions as gexc

    service = _ServiceBq(gexc.BadRequest("Syntax error: Unexpected token at [1:42]"))
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: service, raising=False)
    return service


@pytest.fixture
def pushdown_app(seeded_app, monkeypatch):
    service = _ServiceBq()
    monkeypatch.setattr("app.api.query._bq_dry_run_bytes", lambda *a, **k: 1024, raising=False)
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: service, raising=False)
    _register_bigquery_remote("ue")
    seeded_app["service_bq"] = service
    return seeded_app


def _analytics_rejecting_the_pushdown(monkeypatch, executed: list[str]) -> _ServiceBq:
    from tests.helpers.analytics_catalog import GateCatalog

    class _Analytics:
        description = (("c0",),)

        def execute(self, sql, *args, **kwargs):
            executed.append(sql)

            class _Rows:
                def fetchmany(self, _n):
                    return [(1,)]

            return _Rows()

        def close(self):
            pass

    monkeypatch.setattr("app.api.query.get_analytics_db_readonly", lambda *a, **k: GateCatalog(_Analytics()))
    return _reject_pushdown(monkeypatch)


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

    monkeypatch.setattr("app.api.query.get_analytics_db_readonly", lambda *a, **k: GateCatalog(_Analytics()))
    response = pushdown_app["client"].post(
        "/api/query",
        json={"sql": "SELECT COUNT(*) FROM `test-data-prj.fin.ue` WHERE x = 1"},
        headers=_auth(pushdown_app["admin_token"]),
    )
    assert response.status_code == 200, response.text
    assert executed == []
    calls = pushdown_app["service_bq"].client().calls
    assert len(calls) == 1 and "fin.ue" in calls[0]["sql"]


def test_a_skipped_statement_falling_back_to_duckdb_is_refused_by_the_gate(pushdown_app, monkeypatch):
    executed: list[str] = []
    service = _analytics_rejecting_the_pushdown(monkeypatch, executed)
    response = pushdown_app["client"].post(
        "/api/query",
        json={"sql": "SELECT COUNT(*) FROM `test-data-prj.fin.ue` WHERE x = 1"},
        headers=_auth(pushdown_app["admin_token"]),
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["error"] == "sql_not_parseable"
    assert executed == []
    assert len(service.client().calls) == 1


def test_a_gated_statement_falling_back_to_duckdb_still_runs(pushdown_app, monkeypatch):
    executed: list[str] = []
    service = _analytics_rejecting_the_pushdown(monkeypatch, executed)
    response = pushdown_app["client"].post(
        "/api/query",
        json={"sql": "SELECT (count(*))::INT FROM ue"},
        headers=_auth(pushdown_app["admin_token"]),
    )
    assert response.status_code == 200, response.text
    assert len(service.client().calls) == 1
    assert executed[-1] == "SELECT (count(*))::INT FROM ue"
    assert not any("bigquery_query(" in sql for sql in executed)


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
    service = _reject_pushdown(monkeypatch)

    executed: list[str] = []

    class _Analytics:
        description = (("c0",),)

        def execute(self, sql, *args, **kwargs):
            executed.append(sql)

            class _Rows:
                def fetchmany(self, _n):
                    return [("LOCAL-SECRET",)]

            return _Rows()

        def close(self):
            pass

    monkeypatch.setattr(
        "app.api.query.get_analytics_db_readonly",
        lambda *a, **k: GateCatalog(_Analytics(), views=["ue"], tables=["payroll"]),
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
    assert len(service.client().calls) == 1


def _onto_secret_view(sql: str) -> str:
    if sql.endswith(".main.t") or ".main.t " in sql:
        sql = sql.replace("secret", "jira").replace(".main.t", ".main.secret_view")
    return (
        sql.replace("ue_src", "secret_view")
        .replace("fin", "main")
        .replace("bq", "jira")
        .replace("users", "secret_view")
    )


def _bypass_corpus() -> list[str]:
    hidden = [
        *HIDDEN_REFERENCE_PAYLOADS,
        *INTERNAL_HIDDEN_REFERENCE_PAYLOADS,
        *LOCAL_CATALOG_HIDDEN_REFERENCE_PAYLOADS,
    ]
    return [_onto_secret_view(sql) for sql in hidden] + [
        "SELECT * FROM 'x.parquet'",
        "SELECT * FROM read_parquet('x')",
        "SELECT * FROM glob('*')",
        "SELECT $$x$$, * FROM secret_view",
        "SELECT * FROM `secret_view`",
        "SELECT * FROM secret\u200b_view",
        "SELECT E'a'\n'b', * FROM secret_view",
        "SELECT * FROM glob ('*')",
        "SELECT * FROM bigquery_scan('p.d.t')",
        "SELECT * FROM query_table('secret_view')",
        "SELECT json_execute_serialized_sql('')",
        RECURSIVE_ANCHOR,
    ]


BYPASS_CORPUS = _bypass_corpus()


def test_corpus_maps_every_hidden_reference_onto_the_ungranted_view():
    mapped = BYPASS_CORPUS[: len(BYPASS_CORPUS) - 12]
    assert len(mapped) == 42
    assert all("secret_view" in sql for sql in mapped)
    assert not any("ue_src" in sql or "bq" in sql or "users" in sql for sql in mapped)


@pytest.mark.parametrize("sql", BYPASS_CORPUS)
def test_gate_alone_refuses_every_known_bypass(analyst_client, monkeypatch, sql):
    from app.api import query as query_module

    verdicts: list[object] = []
    real_verdict = query_module._sql_gate_verdict

    def _recording_verdict(*args, **kwargs):
        verdict = real_verdict(*args, **kwargs)
        verdicts.append(verdict)
        return verdict

    monkeypatch.setattr(query_module, "_extra_deny", lambda layer, sql, check: None)
    monkeypatch.setattr(
        query_module, "_plan_bq_routing", lambda sql, conn: query_module._BqRouting((sql, False, None, None))
    )
    monkeypatch.setattr(query_module, "_sql_gate_verdict", _recording_verdict)
    response = analyst_client.post("/api/query", json={"sql": sql})
    assert response.status_code in (400, 403, 413), (sql, response.status_code, response.text)
    assert "classified" not in response.text
    assert len(verdicts) == 1, (sql, response.status_code, response.text)
    assert isinstance(verdicts[0], HTTPException), (sql, verdicts[0])
    assert verdicts[0].status_code == response.status_code, (sql, verdicts[0].detail, response.text)
    assert verdicts[0].detail == response.json()["detail"], (sql, verdicts[0].detail, response.text)


def test_hybrid_over_inspection_limit_is_413(admin_client, monkeypatch):
    monkeypatch.setattr("src.sql_length.max_inspected_sql_bytes", lambda: 64)
    response = admin_client.post(
        "/api/query/hybrid", json={"sql": "SELECT " + ", ".join(["1"] * 40), "register_bq": {}}
    )
    assert response.status_code == 413, response.text
    assert "query.max_inspected_sql_bytes" in response.json()["detail"]


def test_hybrid_missing_snapshot_is_503(admin_client, monkeypatch):
    from src import db

    monkeypatch.setattr(db, "snapshot_local_views", lambda conn: None)
    response = admin_client.post(
        "/api/query/hybrid", json={"sql": "SELECT count(*) FROM granted_view", "register_bq": {}}
    )
    assert response.status_code == 503, response.text
    assert "catalog_gate_unavailable" in response.json()["detail"]


def test_hybrid_other_gate_refusals_stay_400(admin_client):
    response = admin_client.post("/api/query/hybrid", json={"sql": "SELECT getenv('HOME')", "register_bq": {}})
    assert response.status_code == 400, response.text


@pytest.fixture
def internal_without_analytics(gated_app, monkeypatch):
    import duckdb

    from connectors.internal.registry import ensure_internal_package_seeded, ensure_internal_tables_registered
    from src.db import get_system_db
    from tests.test_internal_tables_stack_gated import ANALYST_ID, _grant_usage_package

    ensure_internal_package_seeded(newly_registered=ensure_internal_tables_registered())
    conn = get_system_db()
    try:
        _grant_usage_package(conn, ANALYST_ID)
    finally:
        conn.close()

    def _unavailable(*_a, **_k):
        raise duckdb.IOException("analytics database cannot be opened")

    monkeypatch.setattr("app.api.query.get_analytics_db_readonly", _unavailable)
    return _Client(gated_app["client"], gated_app["analyst_token"])


def test_internal_query_answers_while_analytics_cannot_open(internal_without_analytics):
    response = internal_without_analytics.post("/api/query", json={"sql": "SELECT COUNT(*) FROM agnes_sessions"})
    assert response.status_code == 200, response.text


def test_internal_query_mixing_a_master_view_is_refused_while_analytics_cannot_open(internal_without_analytics):
    response = internal_without_analytics.post(
        "/api/query", json={"sql": "SELECT COUNT(*) FROM agnes_sessions, granted_view"}
    )
    assert response.status_code == 403, response.text


def test_a_query_without_internal_refs_still_fails_while_analytics_cannot_open(internal_without_analytics):
    with pytest.raises(Exception, match="analytics database cannot be opened"):
        internal_without_analytics.post("/api/query", json={"sql": "SELECT count(*) FROM granted_view"})
