from __future__ import annotations

import pytest

from tests.source_access.passthrough_fixture import _auth, passthrough  # noqa: F401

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


@pytest.mark.parametrize("who", ["admin_token", "analyst_token"])
@pytest.mark.parametrize("sql", DIRECT_CALLS)
def test_api_query_refuses_direct_bigquery_extension_calls(passthrough, who, sql):  # noqa: F811
    r = passthrough.client.post("/api/query", json={"sql": sql}, headers=_auth(passthrough.seeded[who]))

    assert r.status_code == 403, r.text
    assert not any("bigquery_" in s.lower() for s in passthrough.analytics.fetched)


@pytest.mark.parametrize("sql", DIRECT_CALLS)
def test_direct_bigquery_extension_calls_are_refused_without_passthrough(seeded_app, sql):
    r = seeded_app["client"].post("/api/query", json={"sql": sql}, headers=_auth(seeded_app["analyst_token"]))

    assert r.status_code == 403, r.text


@pytest.mark.parametrize("sql", ["SELECT bigquery_x FROM t", "SELECT 'bigquery_scan(' AS x"])
def test_names_that_only_look_like_bigquery_calls_are_not_refused(sql):
    from app.api.query import _has_sql_string_table_function

    assert not _has_sql_string_table_function(sql.lower())
