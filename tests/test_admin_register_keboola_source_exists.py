"""#3077: registering a Keboola `local`/`remote` row whose Storage table does
not exist must be refused at registration, not discovered as a 404 on every
sync pass. An unreachable Keboola never blocks registry management: it
registers with a warning.
"""

from __future__ import annotations

import pytest

from connectors.keboola.storage_api import StorageApiError


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _payload(name="ghost", **kw) -> dict:
    p = {
        "name": name,
        "source_type": "keboola",
        "bucket": "out.c-gold",
        "source_table": "gold_mql_assessment",
        "query_mode": "local",
    }
    p.update(kw)
    return p


class _Client:
    def __init__(self, exc=None):
        self.exc = exc
        self.asked = []

    def get_table_info(self, table_id):
        self.asked.append(table_id)
        if self.exc:
            raise self.exc
        return {"id": table_id}


def _use_client(monkeypatch, client):
    monkeypatch.setattr("app.api.sync._resolve_keboola_credentials", lambda conn_id: ("https://k.example", "tok"))
    monkeypatch.setattr("connectors.keboola.storage_api.KeboolaStorageClient", lambda **kw: client)


def test_missing_source_table_is_refused_with_422(seeded_app, monkeypatch):
    client = _Client(StorageApiError("GET x -> HTTP 404: not found", status=404, body={}))
    _use_client(monkeypatch, client)

    r = seeded_app["client"].post(
        "/api/admin/register-table", json=_payload(), headers=_auth(seeded_app["admin_token"])
    )

    assert r.status_code == 422, r.text
    assert "out.c-gold.gold_mql_assessment" in r.text
    assert client.asked == ["out.c-gold.gold_mql_assessment"]
    from src.repositories import table_registry_repo

    assert table_registry_repo().get_by_name("ghost") is None


def test_existing_source_table_registers(seeded_app, monkeypatch):
    _use_client(monkeypatch, _Client())
    r = seeded_app["client"].post(
        "/api/admin/register-table", json=_payload("real"), headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 201, r.text
    assert "warnings" not in r.json()


def test_full_table_id_in_source_table_is_normalised(seeded_app, monkeypatch):
    client = _Client()
    _use_client(monkeypatch, client)
    r = seeded_app["client"].post(
        "/api/admin/register-table",
        json=_payload("full_id", source_table="out.c-gold.gold_mql_assessment"),
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 201, r.text
    assert client.asked == ["out.c-gold.gold_mql_assessment"]


@pytest.mark.parametrize("exc", [StorageApiError("boom", status=503, body={}), ConnectionError("down")])
def test_unreachable_keboola_registers_with_a_warning(seeded_app, monkeypatch, exc):
    _use_client(monkeypatch, _Client(exc))
    r = seeded_app["client"].post(
        "/api/admin/register-table", json=_payload("flaky"), headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 201, r.text
    assert any("could not be verified" in w for w in r.json()["warnings"])


def test_materialized_rows_are_checked(seeded_app, monkeypatch):
    client = _Client(StorageApiError("404", status=404, body={}))
    _use_client(monkeypatch, client)
    r = seeded_app["client"].post(
        "/api/admin/register-table",
        json={
            "name": "mat_ok",
            "source_type": "keboola",
            "query_mode": "materialized",
            "bucket": "out.c-gold",
            "source_table": "elsewhere",
        },
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 422, r.text
    assert client.asked == ["out.c-gold.elsewhere"]


def test_precheck_reports_missing_table(seeded_app, monkeypatch):
    _use_client(monkeypatch, _Client(StorageApiError("404", status=404, body={})))
    r = seeded_app["client"].post(
        "/api/admin/register-table/precheck", json=_payload(), headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 422, r.text


def test_no_credentials_configured_skips_the_check_silently(seeded_app, monkeypatch):
    from app.api.sync import _KeboolaCredentialError

    def no_creds(conn_id):
        raise _KeboolaCredentialError("not configured")

    monkeypatch.setattr("app.api.sync._resolve_keboola_credentials", no_creds)
    r = seeded_app["client"].post(
        "/api/admin/register-table", json=_payload("nocreds"), headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 201, r.text
    assert "warnings" not in r.json()
