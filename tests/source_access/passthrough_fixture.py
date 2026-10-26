from __future__ import annotations

from types import SimpleNamespace

import pyarrow as pa
import pytest

from tests.helpers.analytics_catalog import GateCatalog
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


class _UserRunner:
    def __init__(self, *, table=None, job_info=None, exc=None):
        self.calls: list[dict] = []
        self.table = table if table is not None else pa.table({"n": [1, 2]})
        self.job_info = job_info or {"bq_job_id": "job_user_1", "bytes_scanned": 2048, "bytes_billed": 10_485_760}
        self.exc = exc

    def __call__(self, bq, sql, **kwargs):
        from connectors.bigquery.delegated import UserBqAccess

        assert isinstance(bq, UserBqAccess), f"executor got a non-user access: {type(bq).__name__}"
        self.calls.append({"bq": bq, "sql": sql, **kwargs})
        if self.exc is not None:
            raise self.exc
        return self.table, dict(self.job_info)


@pytest.fixture
def passthrough(seeded_app, monkeypatch):
    import connectors.bigquery.delegated as sa_bq

    set_bigquery_connection_mode("passthrough")
    service = _BoomClientBqAccess()
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: service, raising=False)
    monkeypatch.setattr(sa_bq, "get_bq_access", lambda: service)

    token_calls: list[str] = []

    def _token(user_id, *, connection_key):
        assert connection_key == "bigquery"
        token_calls.append(user_id)
        return f"tok-{user_id}", 1

    monkeypatch.setattr(sa_bq, "get_valid_access_token", _token)
    claims: list[tuple[str | None, str]] = []
    monkeypatch.setattr(sa_bq, "claim_private", lambda session_id, person: claims.append((session_id, person.user_id)))

    def _no_dry_run(*a, **k):
        raise AssertionError("_bq_dry_run_bytes (jobs.insert) ran in passthrough mode")

    monkeypatch.setattr("app.api.query._bq_dry_run_bytes", _no_dry_run, raising=False)

    def _no_service_jobs(*a, **k):
        raise AssertionError("run_bq_query_to_arrow (service/jobs.insert) ran in passthrough mode")

    monkeypatch.setattr("app.api.query.run_bq_query_to_arrow", _no_service_jobs, raising=False)

    analytics = _RecordingAnalytics()
    monkeypatch.setattr(
        "app.api.query.get_analytics_db_readonly", lambda *a, **k: GateCatalog(analytics), raising=False
    )
    runner = _UserRunner()
    monkeypatch.setattr(sa_bq, "run_user_query_to_arrow", runner)
    _register("bq.fin.ue", name="ue", source_table="ue")
    return SimpleNamespace(
        client=seeded_app["client"],
        token=seeded_app["admin_token"],
        analytics=analytics,
        runner=runner,
        token_calls=token_calls,
        claims=claims,
        monkeypatch=monkeypatch,
        seeded=seeded_app,
    )


def _no_bigquery_on_analytics(analytics: _RecordingAnalytics) -> None:
    assert not any("bigquery_query(" in s for s in analytics.sqls), analytics.sqls
    assert analytics.fetched == [], analytics.fetched


def allow_service_jobs(monkeypatch) -> None:
    from connectors.bigquery.access import run_bq_query_to_arrow

    monkeypatch.setattr("app.api.query.run_bq_query_to_arrow", run_bq_query_to_arrow, raising=False)
