from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from tests._fake_graph import CLIENT_ID, TENANT_ID, FakeGraph
from tests.db_pg._parity_sweep_util import build_seeded_client

BASE = "/api/admin/group-sources/entra"


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    from app.auth.group_sources import entra
    from app.auth.group_sources.entra_client import GraphClient

    fake = FakeGraph()
    fake.add_user("oid-admin", "admin@test.com")
    fake.set_groups("oid-admin", [("g-admins", "", "Agnes admins")])
    entra.set_client_factory(
        lambda tenant_id, client_id, secret: GraphClient(tenant_id, client_id, secret, http=fake.client())
    )
    from app.auth.jwt import create_access_token

    yield client, admin_token, create_access_token("analyst1", "analyst@test.com"), fake
    entra.set_client_factory(None)


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _configure(client, admin_token, fake: FakeGraph, **overrides):
    body = {"tenant_id": TENANT_ID, "client_id": CLIENT_ID, "group_prefix": ""}
    body.update(overrides)
    resp = client.put(f"{BASE}/config", json=body, headers=_h(admin_token))
    assert resp.status_code == 200, resp.text
    resp = client.put(f"{BASE}/client-secret", json={"value": fake.client_secret}, headers=_h(admin_token))
    assert resp.status_code == 204, resp.text


def test_admin_gate_and_unconfigured_status(env):
    client, admin_token, analyst_token, _ = env
    assert client.get(BASE).status_code == 401
    assert client.get(BASE, headers=_h(analyst_token)).status_code == 403
    body = client.get(BASE, headers=_h(admin_token)).json()
    assert (body["enabled"], body["secret_present"], body["tenant_id"]) == (False, False, "")
    assert "GroupMember.Read.All" in body["it_request"] and "User.Read.All" in body["it_request"]


def test_bad_ids_are_refused(env):
    client, admin_token, _, _ = env
    resp = client.put(f"{BASE}/config", json={"tenant_id": "contoso", "client_id": CLIENT_ID}, headers=_h(admin_token))
    assert resp.status_code == 422 and "tenant_id" in resp.text


def test_test_enable_and_disable_follow_the_connection(env):
    client, admin_token, _, fake = env
    _configure(client, admin_token, fake)
    test = client.post(f"{BASE}/test", json={}, headers=_h(admin_token)).json()
    assert test["ok"] and [g["name"] for g in test["groups"]] == ["Agnes admins"]
    on = client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token)).json()
    assert on["enabled"] is True
    fake.permissions_granted = False
    status = client.get(BASE, headers=_h(admin_token)).json()
    assert status["enabled"] is True
    off = client.put(f"{BASE}/state", json={"enabled": False}, headers=_h(admin_token)).json()
    assert off["enabled"] is False
    from app.auth.group_sources import entra

    fake.permissions_granted = True
    fake.token_error = {"error": "invalid_client", "error_codes": [7000222]}
    entra.reset_clients()
    failed = client.put(f"{BASE}/state", json={"enabled": True}, headers=_h(admin_token)).json()
    assert failed["enabled"] is False and failed["test"]["error_code"] == "secret_expired"


def test_no_endpoint_ever_returns_the_client_secret(env):
    client, admin_token, _, fake = env
    _configure(client, admin_token, fake)
    for method, path in [("GET", BASE), ("GET", f"{BASE}/bindings"), ("POST", f"{BASE}/test")]:
        resp = client.request(method, path, headers=_h(admin_token), json={} if method == "POST" else None)
        assert fake.client_secret not in resp.text
    assert client.get(BASE, headers=_h(admin_token)).json()["secret_present"] is True
    assert client.delete(f"{BASE}/client-secret", headers=_h(admin_token)).status_code == 204
    assert client.get(BASE, headers=_h(admin_token)).json()["secret_present"] is False


def test_generic_editor_cannot_change_the_entra_source(env):
    client, admin_token, _, fake = env
    _configure(client, admin_token, fake)
    resp = client.post(
        "/api/admin/server-config",
        json={"sections": {"group_sources": {"entra": {"enabled": True}}}},
        headers=_h(admin_token),
    )
    assert resp.status_code == 422 and "group-source entra enable" in resp.text
    resp = client.post(
        "/api/admin/server-config",
        json={"sections": {"group_sources": {"entra": {"client_secret": "x"}}}},
        headers=_h(admin_token),
    )
    assert resp.status_code == 422


def test_duckdb_backend_answers_a_typed_501(tmp_path, monkeypatch):
    client, admin_token = build_seeded_client("duckdb", tmp_path, monkeypatch, None)
    resp = client.get(BASE, headers=_h(admin_token))
    assert resp.status_code == 501 and resp.json()["error"] == "requires_postgres_backend"
