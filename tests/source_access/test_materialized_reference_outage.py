from __future__ import annotations

import pytest

from tests.source_access.passthrough_fixture import _auth


@pytest.fixture
def outage(seeded_app, monkeypatch):
    from src.repositories import table_registry_repo
    from src.source_access import modes
    from src.source_access.refusals import EnforcementUnresolvable

    table_registry_repo().register(
        id="revenue_copy",
        name="revenue_copy",
        source_type="bigquery",
        bucket="fin",
        source_table="revenue",
        query_mode="materialized",
        source_query="SELECT 1",
    )

    def _boom(**_kw):
        raise EnforcementUnresolvable("registry_unreadable")

    monkeypatch.setattr(modes, "load_snapshot", _boom)
    return seeded_app


def _query(app, sql):
    return app["client"].post("/api/query", json={"sql": sql}, headers=_auth(app["admin_token"]))


def test_a_statement_without_a_materialized_bigquery_reference_runs_during_an_outage(outage):
    r = _query(outage, "SELECT 42 AS n")

    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [[42]]


def test_a_materialized_bigquery_reference_is_still_refused_during_an_outage(outage):
    r = _query(outage, "SELECT * FROM revenue_copy")

    assert r.status_code == 503, r.text
    assert r.json()["detail"]["reason"] == "enforcement_unresolvable"
