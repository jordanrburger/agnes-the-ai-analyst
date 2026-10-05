from __future__ import annotations

import duckdb
import pytest

from tests.source_access.passthrough_fixture import _auth, passthrough  # noqa: F401
from tests.source_access.test_hybrid_main_sql_guard import _bigquery_file, _hybrid, mixed_hybrid  # noqa: F401
from tests.source_access.test_read_guard import MASKER_DESYNC_STATEMENTS
from tests.source_access.test_service_bq_references import mixed  # noqa: F401


@pytest.fixture
def guarded_query_reader(mixed, monkeypatch, tmp_path):  # noqa: F811
    from src.source_access import modes
    from src.source_access.read_guard import guard_reader

    path = _bigquery_file(tmp_path)
    opened: list[object] = []

    def _reader():
        conn = duckdb.connect(":memory:")
        conn.execute(f"ATTACH '{path}' AS bq (READ_ONLY)")
        opened.append(conn)
        return guard_reader(conn, modes.bigquery_read_posture().protection)

    monkeypatch.setattr("app.api.query.get_analytics_db_readonly", _reader)
    yield mixed
    for conn in opened:
        conn.close()


@pytest.mark.parametrize("who", ["admin_token", "analyst_token"])
@pytest.mark.parametrize("sql", MASKER_DESYNC_STATEMENTS)
def test_query_refuses_a_statement_that_desyncs_the_text_maskers(guarded_query_reader, sql, who):
    r = guarded_query_reader.client.post(
        "/api/query", json={"sql": sql}, headers=_auth(guarded_query_reader.seeded[who])
    )

    assert r.status_code in (400, 403, 409), r.text
    assert "SERVICE-SECRET" not in r.text


@pytest.mark.parametrize("sql", MASKER_DESYNC_STATEMENTS)
def test_hybrid_refuses_a_statement_that_desyncs_the_text_maskers(mixed_hybrid, sql):  # noqa: F811
    seeded_app, opened = mixed_hybrid
    r = _hybrid(seeded_app, sql)

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    assert "SERVICE-SECRET" not in r.text
    assert opened == []


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 'a\\' AS z, 1 AS x$$, * FROM (PIVOT bq.fin/**/.ue_src ON x USING first(secret)) -- $$ ''",
        "SELECT 'a\\' AS z, 1 AS x$$, * FROM bq.fin.ue_src -- $$ ''",
    ],
)
def test_query_never_serves_an_ungranted_bigquery_table_through_a_dollar_after_a_name(
    seeded_app, monkeypatch, tmp_path, sql
):
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    try:
        TableRegistryRepository(conn).register(
            id="bq.fin.ue", name="ue", source_type="bigquery", bucket="fin", source_table="ue_src", query_mode="remote"
        )
    finally:
        conn.close()
    path = _bigquery_file(tmp_path)

    def _reader():
        reader = duckdb.connect(":memory:")
        reader.execute(f"ATTACH '{path}' AS bq (READ_ONLY)")
        return reader

    monkeypatch.setattr("app.api.query.get_analytics_db_readonly", _reader)
    monkeypatch.setattr("app.api.query._bq_dry_run_bytes", lambda *a, **k: 1024, raising=False)
    r = seeded_app["client"].post("/api/query", json={"sql": sql}, headers=_auth(seeded_app["analyst_token"]))

    assert r.status_code in (400, 403), r.text
    assert "SERVICE-SECRET" not in r.text


def _with_unregistered_view(path: str) -> None:
    conn = duckdb.connect(path)
    try:
        conn.execute("CREATE VIEW ops.unreg_view AS SELECT * FROM fin.ue_src")
    finally:
        conn.close()


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM bq.ops.unreg_view",
        'SELECT * FROM "bq"/**/."ops" -- c\n."unreg_view"',
        "SELECT * FROM (PIVOT bq.ops.unreg_view ON x USING first(secret))",
    ],
)
def test_hybrid_refuses_an_unregistered_bigquery_path(mixed_hybrid, monkeypatch, tmp_path, sql):  # noqa: F811
    from connectors.bigquery.access import BqAccess, BqProjects
    from tests.helpers.bq_references import fake_service_dry_run

    _with_unregistered_view(str(tmp_path / "bq.duckdb"))
    service = BqAccess(BqProjects(billing="test-data-prj", data="test-data-prj"), client_factory=lambda p: object())
    monkeypatch.setattr("connectors.bigquery.access.get_bq_access", lambda: service)
    fake_service_dry_run(monkeypatch, referenced=[("test-data-prj", "fin", "ue_src")])
    seeded_app, opened = mixed_hybrid
    r = _hybrid(seeded_app, sql)

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    assert "SERVICE-SECRET" not in r.text
    assert opened == []


def test_hybrid_still_reads_a_registered_service_path(mixed_hybrid, monkeypatch):  # noqa: F811
    from connectors.bigquery.access import BqAccess, BqProjects
    from tests.helpers.bq_references import fake_service_dry_run

    service = BqAccess(BqProjects(billing="test-data-prj", data="test-data-prj"), client_factory=lambda p: object())
    monkeypatch.setattr("connectors.bigquery.access.get_bq_access", lambda: service)
    fake_service_dry_run(monkeypatch, referenced=[("test-data-prj", "ops", "svc_src")])
    seeded_app, _opened = mixed_hybrid
    r = _hybrid(seeded_app, "SELECT secret FROM bq.ops.svc_src WHERE 'a--b' <> 'c'")

    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [["svc-row"]]
