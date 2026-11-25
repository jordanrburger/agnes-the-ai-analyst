from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def self_confirmed_elevation(monkeypatch):
    monkeypatch.setattr("app.api.cli_auth.elevation_mode", lambda: "self")


@pytest.fixture
def admin_client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    client = TestClient(shared_app)
    resp = client.post(
        "/auth/bootstrap",
        json={"email": "admin@example.com", "name": "Admin", "password": "TestPass123!"},
    )
    assert resp.status_code == 200, resp.text
    from src.repositories import users_repo

    row = users_repo().get_by_email("admin@example.com")
    return client, {"id": row["id"], "email": row["email"]}


def _mint_pat(user: dict, scope: str) -> str:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(
        user_id=user["id"],
        email=user["email"],
        token_id=token_id,
        typ="pat",
        extra_claims={"scope": scope},
    )
    access_token_repo().create(
        id=token_id,
        user_id=user["id"],
        name=scope,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface="stack",
    )
    return token


@pytest.mark.parametrize("scope", ["mcp-headless", "cowork", "cowork-bundle"])
def test_rescope_refuses_delegated_pats(admin_client, scope):
    client, admin = admin_client

    resp = client.post(
        "/cli/auth/rescope-surface", json={}, headers={"Authorization": f"Bearer {_mint_pat(admin, scope)}"}
    )

    assert resp.status_code == 403
    assert "token" not in resp.json()


def test_rescope_still_serves_the_cli_login_pat(admin_client):
    client, admin = admin_client

    resp = client.post(
        "/cli/auth/rescope-surface", json={}, headers={"Authorization": f"Bearer {_mint_pat(admin, 'cli-login')}"}
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["surface"] == "all"


def _end(token_id: str, how: str) -> None:
    from src.repositories import access_token_repo

    repo = access_token_repo()
    if how == "revoke":
        repo.revoke(token_id)
        return
    row = repo.get_by_id(token_id)
    repo.delete(token_id)
    if how == "expire":
        repo.create(
            id=token_id,
            user_id=row["user_id"],
            name=row["name"],
            token_hash=row["token_hash"],
            prefix=row["prefix"],
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
            surface=row["surface"],
        )


@pytest.mark.parametrize("how", ["revoke", "delete", "expire"])
def test_the_rescoped_token_ends_with_the_pat_that_asked_for_it(admin_client, how):
    from app.auth.jwt import verify_token

    client, admin = admin_client
    client.cookies.clear()
    parent = _mint_pat(admin, "cli-login")
    resp = client.post("/cli/auth/rescope-surface", json={}, headers={"Authorization": f"Bearer {parent}"})
    assert resp.status_code == 200, resp.text
    child = {"Authorization": f"Bearer {resp.json()['token']}"}
    assert client.get("/api/me", headers=child).status_code == 200

    _end(verify_token(parent)["jti"], how)

    assert client.get("/api/me", headers=child).status_code == 401


def test_a_token_rescoped_from_a_rescoped_token_ends_with_the_first_pat(admin_client):
    from app.auth.jwt import verify_token

    client, admin = admin_client
    client.cookies.clear()
    first = _mint_pat(admin, "cli-login")
    tokens = [first]
    for _ in range(2):
        resp = client.post("/cli/auth/rescope-surface", json={}, headers={"Authorization": f"Bearer {tokens[-1]}"})
        assert resp.status_code == 200, resp.text
        tokens.append(resp.json()["token"])

    _end(verify_token(first)["jti"], "revoke")

    assert [client.get("/api/me", headers={"Authorization": f"Bearer {t}"}).status_code for t in tokens] == [
        401,
        401,
        401,
    ]


def test_a_rescope_chain_stops_growing(admin_client):
    from app.api.cli_auth import max_rescope_ancestors

    client, admin = admin_client
    client.cookies.clear()
    token = _mint_pat(admin, "cli-login")
    statuses = []
    limit = max_rescope_ancestors()
    for _ in range(limit + 3):
        resp = client.post("/cli/auth/rescope-surface", json={}, headers={"Authorization": f"Bearer {token}"})
        statuses.append(resp.status_code)
        if resp.status_code != 200:
            break
        token = resp.json()["token"]

    assert statuses == [200] * (limit + 1) + [409]
    assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_artifact_credentials_minted_with_a_rescoped_token_end_with_the_first_pat(admin_client):
    from starlette.requests import Request

    from app.artifacts.reader_auth import _binding_holds, _pat_user, origin_credential, origin_credential_live
    from app.auth.jwt import verify_token

    client, admin = admin_client
    client.cookies.clear()
    first = _mint_pat(admin, "cli-login")
    resp = client.post("/cli/auth/rescope-surface", json={}, headers={"Authorization": f"Bearer {first}"})
    assert resp.status_code == 200, resp.text
    request = Request(
        {"type": "http", "headers": [(b"authorization", f"Bearer {resp.json()['token']}".encode())], "path": "/"}
    )
    origin = origin_credential(request)
    _user, binding = _pat_user(request)
    assert origin_credential_live(origin, admin)
    assert _binding_holds({"bnd": binding}, admin["id"])

    _end(verify_token(first)["jti"], "revoke")

    assert not origin_credential_live(origin, admin)
    assert not _binding_holds({"bnd": binding}, admin["id"])


def test_an_elevation_needs_a_browser_approval_for_its_minutes(admin_client, monkeypatch):
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo
    from tests._pkce import loopback_query, new_pkce, start_body

    monkeypatch.setattr("app.api.cli_auth.elevation_mode", lambda: "browser")
    client, admin = admin_client
    client.cookies.clear()
    parent = {"Authorization": f"Bearer {_mint_pat(admin, 'cli-login')}"}
    session = {"Authorization": f"Bearer {create_access_token(admin['id'], admin['email'])}"}
    rescope = "/cli/auth/rescope-surface"

    assert client.post(rescope, json={"ttl_minutes": 1}, headers=parent).status_code == 422
    unconfirmed = client.post(rescope, json={"ttl_minutes": 60}, headers=parent)
    assert unconfirmed.status_code == 403
    assert unconfirmed.json()["detail"]["code"] == "elevation_needs_browser"
    assert client.post(rescope, json={}, headers=parent).status_code == 403

    verifier, challenge = new_pkce()
    approved = client.post("/cli/auth/start", json={**start_body(challenge), "elevate_minutes": 60}, headers=session)
    assert approved.status_code == 200, approved.text
    code = loopback_query(approved.json()["redirect_url"])["code"]
    confirmation = {"code": code, "code_verifier": verifier}

    assert client.post(rescope, json={"ttl_minutes": 30, **confirmation}, headers=parent).status_code == 400
    assert client.post("/cli/auth/exchange", json={**confirmation, "name": "x"}).status_code == 400
    resp = client.post(rescope, json={"ttl_minutes": 60, **confirmation}, headers=parent)

    assert resp.status_code == 200, resp.text
    left = datetime.fromisoformat(resp.json()["expires_at"]) - datetime.now(UTC)
    assert timedelta(minutes=59) < left <= timedelta(minutes=60)
    row = access_token_repo().get_by_id(resp.json()["token_id"])
    assert (row["surface"], row["name"]) == ("all", "Agnes CLI (elevated, 60 min)")
    assert client.get("/api/me", headers={"Authorization": f"Bearer {resp.json()['token']}"}).status_code == 200
    assert client.post(rescope, json={"ttl_minutes": 60, **confirmation}, headers=parent).status_code == 400
