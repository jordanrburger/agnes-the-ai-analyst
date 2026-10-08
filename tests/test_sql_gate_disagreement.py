import logging

import pytest
from fastapi import HTTPException

from app.api import query


def test_extra_deny_logs_and_reraises(caplog):
    def refuse():
        raise HTTPException(status_code=400, detail="nope")

    with caplog.at_level(logging.WARNING), pytest.raises(HTTPException):
        query._extra_deny("blocklist", "SELECT 1", refuse)
    record = next(r for r in caplog.records if "sql_gate_disagreement" in r.getMessage())
    assert "blocklist" in record.getMessage() and "SELECT 1" not in record.getMessage()


def test_extra_deny_silent_when_allowed(caplog):
    with caplog.at_level(logging.WARNING):
        query._extra_deny("blocklist", "SELECT 1", lambda: None)
    assert not [r for r in caplog.records if "sql_gate_disagreement" in r.getMessage()]


def test_text_fallback_is_gone():
    for name in (
        "_sql_text_references_name",
        "_sql_referenced_names",
        "_sql_referenced_names_unguarded",
        "_oracle_answers_as_expected",
        "_sql_qualified_references",
        "_FUNCTION_CALL_FALLBACK_RE",
        "_MAX_ORACLE_SQL_CHARS",
    ):
        assert not hasattr(query, name), name


def _register_bigquery_remote(name: str) -> str:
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
    return f"bq.fin.{name}"


@pytest.fixture
def pushdown_analyst(seeded_app, monkeypatch):
    from src.db import get_system_db
    from tests.conftest import grant_table_via_package
    from tests.helpers.analytics_catalog import GateCatalog

    class _Projects:
        data = "test-data-prj"
        billing = "test-billing-prj"

    class _BqAccess:
        projects = _Projects()

    monkeypatch.setattr("app.api.query._bq_dry_run_bytes", lambda *a, **k: 1024, raising=False)
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: _BqAccess(), raising=False)
    granted = _register_bigquery_remote("ue")
    _register_bigquery_remote("payroll_bq")
    conn = get_system_db()
    try:
        grant_table_via_package(conn, granted, "analyst1", group_name="sql-gate-disagreement")
    finally:
        conn.close()

    executed: list[str] = []

    class _Analytics:
        description = (("c0",),)

        def execute(self, sql, *args, **kwargs):
            executed.append(sql)

            class _Rows:
                def fetchmany(self, _n):
                    return [("PAYROLL-ROW",)]

            return _Rows()

        def close(self):
            pass

    monkeypatch.setattr(
        "app.api.query.get_analytics_db_readonly",
        lambda: GateCatalog(_Analytics(), views=["ue", "payroll_bq"]),
    )
    return seeded_app, executed


def test_a_skipped_statement_naming_an_ungranted_bigquery_row_is_refused_by_the_bigquery_reading(
    pushdown_analyst, caplog
):
    app, executed = pushdown_analyst
    with caplog.at_level(logging.WARNING):
        response = app["client"].post(
            "/api/query",
            json={"sql": "SELECT * FROM `test-data-prj.fin.ue` JOIN payroll_bq USING (id)"},
            headers={"Authorization": f"Bearer {app['analyst_token']}"},
        )
    assert response.status_code == 403, response.text
    assert "payroll_bq" in response.text
    assert "PAYROLL-ROW" not in response.text
    assert not [sql for sql in executed if "payroll_bq" in sql or "bigquery_query(" in sql]
    messages = [r.getMessage() for r in caplog.records if "sql_gate_disagreement" in r.getMessage()]
    assert any("layer=view_names" in m and "status=403" in m for m in messages)
    assert all("payroll_bq" not in m for m in messages)
