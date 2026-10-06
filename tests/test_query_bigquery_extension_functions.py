from __future__ import annotations

from pathlib import Path

import duckdb
import pytest
from fastapi import HTTPException

from app.api.query import _assert_select_only, _has_sql_string_table_function

DIRECT_CALLS = [
    "SELECT * FROM bigquery_scan('p.other.t')",
    "SELECT * FROM BIGQUERY_SCAN ('p.d.t')",
    "SELECT * FROM \"bigquery_scan\"('p.d.t')",
    "SELECT * FROM main.bigquery_scan('p.d.t')",
    "SELECT * FROM bigquery_execute('p', 'SELECT * FROM fin.other')",
    "SELECT * FROM \"BIGQUERY_EXECUTE\" ('p', 'SELECT 1')",
    "SELECT bigquery_execute('p', 'SELECT 1')",
    "SELECT * FROM bigquery_jobs('p')",
    "SELECT * FROM \"bigquery_jobs\"/**/('p')",
    "SELECT * FROM bigquery_arrow_scan('p.d.t')",
]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _register_ungranted_bigquery_table() -> None:
    from src.repositories import table_registry_repo

    table_registry_repo().register(
        id="bq.finance.salaries",
        name="salaries",
        source_type="bigquery",
        bucket="finance",
        source_table="salaries",
        query_mode="remote",
    )


def _fake_bigquery_scan_in_analytics_db(data_dir: Path) -> None:
    from src.db import close_singleton_connections

    close_singleton_connections()
    path = data_dir / "analytics" / "server.duckdb"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = duckdb.connect(str(path))
    try:
        conn.execute("CREATE OR REPLACE MACRO bigquery_scan(p) AS TABLE SELECT 'secret-row' AS v, p AS path")
    finally:
        conn.close()


def test_non_admin_cannot_read_an_ungranted_bigquery_table_through_bigquery_scan(seeded_app):
    _register_ungranted_bigquery_table()
    _fake_bigquery_scan_in_analytics_db(Path(seeded_app["env"]["data_dir"]))

    r = seeded_app["client"].post(
        "/api/query",
        json={"sql": "SELECT * FROM bigquery_scan('proj.finance.salaries')"},
        headers=_auth(seeded_app["analyst_token"]),
    )

    assert r.status_code == 400, r.text
    assert "secret-row" not in r.text
    assert "not allowed" in r.text


@pytest.mark.parametrize("who", ["admin_token", "analyst_token"])
@pytest.mark.parametrize("sql", DIRECT_CALLS)
def test_api_query_refuses_direct_bigquery_extension_calls(seeded_app, who, sql):
    r = seeded_app["client"].post("/api/query", json={"sql": sql}, headers=_auth(seeded_app[who]))

    assert r.status_code == 400, r.text
    assert "not allowed" in r.text


@pytest.mark.parametrize("sql", DIRECT_CALLS)
def test_the_select_only_guard_refuses_bigquery_extension_calls(sql):
    with pytest.raises(HTTPException) as exc:
        _assert_select_only(sql.strip().lower())
    assert exc.value.status_code == 400


@pytest.mark.parametrize("sql", ["SELECT bigquery_x FROM t", "SELECT 'bigquery_scan(' AS x"])
def test_names_that_only_look_like_bigquery_calls_are_not_refused(sql):
    assert not _has_sql_string_table_function(sql.lower())
