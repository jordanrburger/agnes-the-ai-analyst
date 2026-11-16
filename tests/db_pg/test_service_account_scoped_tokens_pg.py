from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import yaml

from src.auth_error_literals import AUTH_DETAIL_BY_REASON

from ._parity_sweep_util import build_seeded_client

SCOPE_REFUSED = AUTH_DETAIL_BY_REASON["pat_scope_forbidden"]


def _settings(tmp_path, overlay: dict) -> None:
    from app import instance_config

    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump(overlay))
    instance_config._instance_config = None


def _client(tmp_path, monkeypatch, pg_engine, **sections):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _settings(tmp_path, {"features": {"service_accounts_v2": True}, **sections})
    return client, {"Authorization": f"Bearer {admin_token}"}


def _account(client, admin, slug: str) -> dict:
    r = client.post("/api/admin/service-accounts", json={"name": slug, "slug": slug}, headers=admin)
    assert r.status_code == 201, r.text
    return r.json()


def _mint(client, admin, account: dict, **body):
    return client.post(
        f"/api/admin/service-accounts/{account['id']}/tokens", json={"name": "ci", **body}, headers=admin
    )


def _bearer(minted) -> dict:
    assert minted.status_code == 201, minted.text
    return {"Authorization": f"Bearer {minted.json()['token']}"}


def _params(row: dict) -> dict:
    params = row["params"]
    return json.loads(params) if isinstance(params, str) else params


def test_a_scoped_token_reaches_only_what_its_scopes_admit(tmp_path, monkeypatch, pg_engine):
    from src.repositories import audit_repo

    client, admin = _client(tmp_path, monkeypatch, pg_engine, service_accounts={"default_token_ttl_days": 30})
    account = _account(client, admin, "sync-hr")

    minted = _mint(client, admin, account, scopes=["read:data", "read:data"])
    reader = _bearer(minted)
    assert minted.json()["scopes"] == ["read:data"]
    lifetime = datetime.fromisoformat(minted.json()["expires_at"]) - datetime.now(UTC)
    assert timedelta(days=29) < lifetime <= timedelta(days=30)
    detail = client.get(f"/api/admin/service-accounts/{account['id']}", headers=admin).json()
    assert [(t["scope"], t["scopes"]) for t in detail["tokens"]] == [("general", ["read:data"])]

    assert client.get("/api/catalog/tables", headers=reader).status_code == 200
    for refused in (
        client.get("/api/me", headers=reader),
        client.post("/auth/tokens", json={"name": "wider"}, headers=reader),
        client.get("/api/admin/service-accounts", headers=reader),
        client.get("/api/data-apps/x/tables", headers=reader),
        client.post("/api/catalog/profile/orders/refresh", headers=reader),
    ):
        assert (refused.status_code, refused.json()["detail"]) == (401, SCOPE_REFUSED)

    created, _ = audit_repo().query(action="token.create", limit=5)
    assert [_params(r)["scopes"] for r in created] == [["read:data"]]


def test_minting_scopes_is_validated_and_needs_the_switch(tmp_path, monkeypatch, pg_engine):
    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    account = _account(client, admin, "sync-crm")

    for bad in (
        "write:everything",
        "import:directory:crm",
        "data-app:crm",
        "read:data:all",
    ):
        r = _mint(client, admin, account, scopes=["read:data", bad])
        assert r.status_code == 422, r.text
        assert (r.json()["detail"]["error"], r.json()["detail"]["scope"]) == ("token_scope_invalid", bad)
    assert _mint(client, admin, account, scopes=["read:data"]).status_code == 201
    human = client.post("/auth/tokens", json={"name": "mine", "scopes": ["read:data"]}, headers=admin)
    assert (human.status_code, human.json()["detail"]["error"]) == (422, "token_scopes_service_accounts_only")

    _settings(tmp_path, {"features": {"service_accounts_v2": False}})
    off = _mint(client, admin, account, scopes=["read:data"])
    assert (off.status_code, off.json()["detail"]["error"]) == (409, "service_accounts_v2_disabled")
    assert _mint(client, admin, account).status_code == 201


def test_the_expiry_sweep_warns_the_admins_once_per_token(tmp_path, monkeypatch, pg_engine):
    from app.services.service_account_token_expiry import KIND, run_service_account_token_expiry
    from src.repositories import access_token_repo, notifications_inbox_repo

    client, admin = _client(tmp_path, monkeypatch, pg_engine)
    account = _account(client, admin, "sync-erp")
    soon = _mint(client, admin, account, name="nightly", scopes=["read:data"], expires_in_days=5).json()
    _mint(client, admin, account, name="later", expires_in_days=60)
    assert client.post("/auth/tokens", json={"name": "mine", "expires_in_days": 5}, headers=admin).status_code == 201
    access_token_repo().mark_used(soon["id"], ip="203.0.113.7")

    def notices() -> list[dict]:
        return [n for n in notifications_inbox_repo().list_for_user("admin1") if n["kind"] == KIND]

    assert run_service_account_token_expiry({})["warned"] == [soon["id"]]
    assert run_service_account_token_expiry({})["warned"] == []

    [notice] = notices()
    text = f"{notice['title']} {notice['body']}"
    for expected in ("sync-erp", "nightly", "read:data", "203.0.113.7", soon["expires_at"][:10]):
        assert expected in text, (expected, text)
    assert (notice["url"], notice["resolved_at"]) == (f"/admin/service-accounts/{account['id']}", None)

    assert client.delete(f"/auth/admin/tokens/{soon['id']}", headers=admin).status_code == 204
    run_service_account_token_expiry({})
    assert [n["resolution"] for n in notices()] == ["Token revoked"]

    replacement = _mint(client, admin, account, name="nightly", expires_in_days=5).json()
    assert run_service_account_token_expiry({})["warned"] == [replacement["id"]]
    assert len(notices()) == 2
