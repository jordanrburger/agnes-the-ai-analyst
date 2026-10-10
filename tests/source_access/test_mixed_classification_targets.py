from __future__ import annotations

import pytest

from tests.helpers.bq_references import fake_service_dry_run
from tests.source_access import test_service_bq_references as _refs
from tests.source_access.passthrough_fixture import _auth
from tests.source_access.test_service_bq_references import PROJECT, UE_REF, _register

mixed = _refs.mixed
passthrough = _refs.passthrough
with_passthrough_view = _refs.with_passthrough_view

OTHER_REF = ("other-prj", "fin", "ue_src")


@pytest.fixture
def cross_project(mixed, monkeypatch):
    monkeypatch.setattr("src.source_access.modes._default_project", lambda *_a: PROJECT)
    _register(
        "bq.fin.ue_other",
        name="ue_other",
        bucket="fin",
        source_table="ue_src",
        connection_id="bq-service",
        bq_fqn="other-prj.fin.ue_src",
    )
    return mixed


def _analyst_token(*table_ids):
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from tests.conftest import grant_table_via_package

    conn = get_system_db()
    try:
        for table_id in table_ids:
            grant_table_via_package(conn, table_id, "analyst1", group_name=f"Readers {table_id}")
    finally:
        conn.close()
    return create_access_token("analyst1", "analyst@test.com")


def test_a_service_row_over_a_same_named_table_in_another_project_reads_as_service(cross_project, monkeypatch):
    fake_service_dry_run(monkeypatch, referenced=[OTHER_REF])

    r = cross_project.client.post(
        "/api/query", json={"sql": "SELECT * FROM ue_other"}, headers=_auth(cross_project.token)
    )

    assert r.status_code == 200, r.text
    assert cross_project.runner.calls == []
    assert any("bigquery_query(" in s for s in cross_project.analytics.fetched)


def test_the_passthrough_row_is_not_refused_because_another_project_has_a_same_named_table(cross_project):
    r = cross_project.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(cross_project.token))

    assert r.status_code == 200, r.text
    assert [c["bq"].user_id for c in cross_project.runner.calls] == ["admin1"]


def test_an_analyst_granted_only_the_cross_project_row_never_sees_the_passthrough_name(cross_project, monkeypatch):
    fake_service_dry_run(monkeypatch, referenced=[OTHER_REF])
    token = _analyst_token("bq.fin.ue_other")

    r = cross_project.client.post("/api/query", json={"sql": "SELECT * FROM ue_other"}, headers=_auth(token))

    assert r.status_code == 200, r.text
    assert '"ue"' not in r.text


def test_a_refusal_never_names_a_passthrough_table_the_analyst_is_not_granted(with_passthrough_view, monkeypatch):
    fake_service_dry_run(monkeypatch, referenced=[UE_REF])
    token = _analyst_token("bq.ops.svc_view")

    r = with_passthrough_view.client.post("/api/query", json={"sql": "SELECT * FROM svc_view"}, headers=_auth(token))

    assert r.status_code in (400, 403), r.text
    assert '"ue"' not in r.text
    assert "passthrough_tables" not in r.text
    assert with_passthrough_view.runner.calls == []


def test_an_admin_refusal_still_names_the_tables(with_passthrough_view, monkeypatch):
    fake_service_dry_run(monkeypatch, referenced=[UE_REF])

    r = with_passthrough_view.client.post(
        "/api/query", json={"sql": "SELECT * FROM svc_view"}, headers=_auth(with_passthrough_view.token)
    )

    assert r.status_code == 400, r.text
    assert r.json()["detail"]["passthrough_tables"] == ["ue"]


def test_a_statement_naming_both_modes_is_still_mixed(cross_project, monkeypatch):
    fake_service_dry_run(monkeypatch, referenced=[OTHER_REF, UE_REF])

    r = cross_project.client.post(
        "/api/query", json={"sql": "SELECT * FROM ue_other JOIN ue USING (id)"}, headers=_auth(cross_project.token)
    )

    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "mixed_enforcement_unsupported"
    assert detail["passthrough_tables"] == ["ue"]
    assert detail["service_tables"] == ["ue_other"]
