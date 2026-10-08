from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests._remote_attach_gate_util import allow_every_remote_source
from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.source_access.test_per_row_enforcement import _register_pinned, _write_two_table_extract


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def ungranted(seeded_app, monkeypatch):
    from src.orchestrator import SyncOrchestrator

    monkeypatch.delenv("AGNES_ANALYTICS_BACKEND", raising=False)
    allow_every_remote_source(monkeypatch)
    _write_two_table_extract(Path(os.environ["DATA_DIR"]))
    set_bigquery_connection_mode("service")
    set_bigquery_connection_mode("passthrough", connection_id="bq-pt", default=False)
    _register_pinned("bq.fin.ue", name="ue", connection_id="bq-pt")
    _register_pinned("bq.fin.svc", name="svc", connection_id="bq-mode")
    SyncOrchestrator().rebuild()
    return seeded_app["client"], seeded_app["analyst_token"]


def _query(client, token, sql):
    return client.post("/api/query", json={"sql": sql}, headers=_auth(token))


def _shape(r):
    detail = r.json().get("detail")
    return r.status_code, type(detail).__name__


@pytest.mark.parametrize(
    ("passthrough_sql", "service_sql"),
    [
        ("SELECT v FROM ue", "SELECT v FROM svc"),
        ("SELECT * FROM ue LIMIT 1", "SELECT * FROM svc LIMIT 1"),
        ("SELECT v FROM bigquery.ue", "SELECT v FROM bigquery.svc"),
    ],
)
def test_an_ungranted_passthrough_table_answers_like_any_ungranted_table(ungranted, passthrough_sql, service_sql):
    client, token = ungranted
    passthrough = _query(client, token, passthrough_sql)
    service = _query(client, token, service_sql)
    assert service.status_code == 403, service.text
    assert _shape(passthrough) == _shape(service), (passthrough.text, service.text)
    assert "passthrough" not in passthrough.text
    assert passthrough.json()["detail"] == service.json()["detail"].replace("svc", "ue")


def test_v2_sample_of_an_ungranted_passthrough_table_is_not_in_stack(ungranted):
    client, token = ungranted
    passthrough = client.get("/api/v2/sample/bq.fin.ue", headers=_auth(token))
    service = client.get("/api/v2/sample/bq.fin.svc", headers=_auth(token))
    assert passthrough.status_code == service.status_code == 403, (passthrough.text, service.text)
    assert "passthrough" not in passthrough.text


def test_catalog_detail_of_an_ungranted_passthrough_table_is_not_leaked(ungranted):
    client, token = ungranted
    passthrough = client.get("/api/catalog/tables/bq.fin.ue", headers=_auth(token))
    service = client.get("/api/catalog/tables/bq.fin.svc", headers=_auth(token))
    assert passthrough.status_code == service.status_code, (passthrough.text, service.text)
    assert "passthrough" not in passthrough.text


@pytest.fixture
def registry_only(seeded_app):
    set_bigquery_connection_mode("service")
    set_bigquery_connection_mode("passthrough", connection_id="bq-pt", default=False)
    _register_pinned("bq.fin.ue", name="ue", connection_id="bq-pt")
    _register_pinned("bq.fin.svc", name="svc", connection_id="bq-mode")


def _rbac(sql, allowed):
    import duckdb
    from fastapi import HTTPException

    from app.api.query import _enforce_non_admin_sql_rbac, _relation_names_test
    from src.sql_gate import Refusal, parse_sql, refusal_to_http

    analytics = duckdb.connect()
    try:
        parsed = parse_sql(sql, max_bytes=1 << 20)
        if isinstance(parsed, Refusal):
            raise refusal_to_http(parsed)
        _enforce_non_admin_sql_rbac(analytics, sql.lower(), allowed, _relation_names_test(parsed))
    except HTTPException as exc:
        return exc
    finally:
        analytics.close()
    return None


def test_a_passthrough_table_with_no_view_anywhere_is_not_in_stack(registry_only):
    from src.rbac import table_not_in_stack_message

    exc = _rbac("SELECT v FROM ue", allowed=set())
    assert exc is not None
    assert exc.status_code == 403
    assert exc.detail == table_not_in_stack_message("ue")


def test_a_granted_passthrough_table_passes_the_rbac_gate(registry_only):
    assert _rbac("SELECT v FROM ue", allowed={"bq.fin.ue"}) is None


def test_an_unregistered_name_is_left_to_the_engine(registry_only):
    assert _rbac("SELECT v FROM nosuch", allowed=set()) is None
