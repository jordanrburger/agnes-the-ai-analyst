from __future__ import annotations

from types import SimpleNamespace

import pyarrow as pa
import pytest

from tests.helpers.bigquery_mode import set_bigquery_connection_mode

DEFAULT_CAP = 5_368_709_120

UE_ROW = {
    "id": "bq.fin.ue",
    "name": "ue",
    "source_type": "bigquery",
    "bucket": "fin",
    "source_table": "ue",
    "query_mode": "remote",
}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _register(table_id, *, name, source_type="bigquery", bucket="fin", source_table=None, query_mode="remote"):
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    try:
        TableRegistryRepository(conn).register(
            id=table_id,
            name=name,
            source_type=source_type,
            bucket=bucket,
            source_table=source_table or name,
            query_mode=query_mode,
        )
    finally:
        conn.close()


class _BoomClientBqAccess:
    def __init__(self):
        from connectors.bigquery.access import BqProjects

        self.projects = BqProjects(billing="test-billing-prj", data="test-data-prj")

    def client(self):  # pragma: no cover - reaching this is the failure
        raise AssertionError("the service BigQuery client was used in passthrough mode")

    def duckdb_session(self):  # pragma: no cover
        raise AssertionError("the service DuckDB BigQuery session was used in passthrough mode")


class _RecordingAnalytics:
    description = (("c0",),)

    def __init__(self):
        self.sqls: list[str] = []
        self.fetched: list[str] = []

    def execute(self, sql, *args, **kwargs):
        self.sqls.append(sql)
        outer = self

        class _R:
            def fetchall(self):
                return []

            def fetchone(self):
                return ("memory",) if "current_database()" in sql.lower() else None

            def fetchmany(self, _n):
                outer.fetched.append(sql)
                return [("service-row",)]

            def arrow(self):
                outer.fetched.append(sql)
                return pa.table({"c0": ["service-row"]})

        return _R()

    def close(self):
        pass


@pytest.fixture
def passthrough(seeded_app, monkeypatch):
    set_bigquery_connection_mode("passthrough")
    service = _BoomClientBqAccess()
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: service, raising=False)

    def _no_dry_run(*a, **k):
        raise AssertionError("_bq_dry_run_bytes (jobs.insert) ran for a passthrough table")

    monkeypatch.setattr("app.api.query._bq_dry_run_bytes", _no_dry_run, raising=False)

    def _no_service_jobs(*a, **k):
        raise AssertionError("run_bq_query_to_arrow (service/jobs.insert) ran for a passthrough table")

    monkeypatch.setattr("app.api.query.run_bq_query_to_arrow", _no_service_jobs, raising=False)

    analytics = _RecordingAnalytics()
    monkeypatch.setattr("app.api.query.get_analytics_db_readonly", lambda: analytics, raising=False)
    _register("bq.fin.ue", name="ue", source_table="ue")
    return SimpleNamespace(
        client=seeded_app["client"],
        token=seeded_app["admin_token"],
        analytics=analytics,
        runner=SimpleNamespace(calls=[]),
        token_calls=[],
        monkeypatch=monkeypatch,
        seeded=seeded_app,
    )


def assert_reads_unavailable(response) -> None:
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["reason"] == "passthrough_reads_unavailable"
