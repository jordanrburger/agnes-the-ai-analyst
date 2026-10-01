from __future__ import annotations

import hashlib
import uuid

import pytest
from fastapi.testclient import TestClient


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
