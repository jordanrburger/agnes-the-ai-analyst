"""AGN-002 P1: a personal access token always expires, within one year.

`POST /auth/tokens` and the admin service-account mint share `mint_pat`, so
both are held to the same ceiling. Tokens already issued without an expiry
keep working; this only changes what can be minted from now on.
"""

from __future__ import annotations

import uuid

import jwt as _jwt
import pytest
import typer
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token

_ONE_YEAR_SECONDS = 365 * 86400


@pytest.fixture
def session_client(e2e_env, shared_app):
    from src.db import get_system_db
    from src.repositories.users import UserRepository

    uid = str(uuid.uuid4())
    conn = get_system_db()
    UserRepository(conn).create(id=uid, email="cap@test.com", name="Cap")
    conn.close()
    client = TestClient(shared_app)
    client.headers.update({"Authorization": f"Bearer {create_access_token(user_id=uid, email='cap@test.com')}"})
    client.user_id = uid
    return client


def _pat_names(user_id: str) -> list[str]:
    from src.repositories import access_token_repo

    return [row["name"] for row in access_token_repo().list_for_user(user_id, include_revoked=True)]


def test_no_expiry_is_refused(session_client):
    r = session_client.post("/auth/tokens", json={"name": "forever", "expires_in_days": None})

    assert r.status_code == 400, r.text
    assert "must expire" in r.json()["detail"]
    assert _pat_names(session_client.user_id) == []


@pytest.mark.parametrize(
    "body",
    [{"expires_in_days": 366}, {"ttl_seconds": _ONE_YEAR_SECONDS + 1}],
    ids=["days", "seconds"],
)
def test_more_than_a_year_is_refused(session_client, body):
    r = session_client.post("/auth/tokens", json={"name": "long", **body})

    assert r.status_code == 400, r.text
    assert "365" in r.json()["detail"]
    assert _pat_names(session_client.user_id) == []


def test_exactly_a_year_is_allowed(session_client):
    r = session_client.post("/auth/tokens", json={"name": "yearly", "expires_in_days": 365})

    assert r.status_code == 201, r.text
    claims = _jwt.decode(r.json()["token"], options={"verify_signature": False})
    assert claims["exp"] - claims["iat"] == pytest.approx(_ONE_YEAR_SECONDS, abs=5)


def test_ttl_seconds_alone_is_an_expiry(session_client):
    r = session_client.post("/auth/tokens", json={"name": "short", "expires_in_days": None, "ttl_seconds": 7200})

    assert r.status_code == 201, r.text
    claims = _jwt.decode(r.json()["token"], options={"verify_signature": False})
    assert claims["exp"] - claims["iat"] == pytest.approx(7200, abs=5)


def test_ttl_seconds_wins_over_an_unused_days_value(session_client):
    r = session_client.post("/auth/tokens", json={"name": "ci", "ttl_seconds": 7200, "expires_in_days": 366})

    assert r.status_code == 201, r.text
    claims = _jwt.decode(r.json()["token"], options={"verify_signature": False})
    assert claims["exp"] - claims["iat"] == pytest.approx(7200, abs=5)


@pytest.mark.parametrize("days", [None, 366])
def test_service_account_mint_shares_the_cap(e2e_env, days):
    from app.api.tokens import CreateTokenRequest, mint_pat

    with pytest.raises(HTTPException) as exc:
        mint_pat("svc-id", "svc@test.com", CreateTokenRequest(name="ci", expires_in_days=days))

    assert exc.value.status_code == 400


@pytest.mark.parametrize("module", ["cli.commands.tokens", "cli.commands.admin_service_account"])
@pytest.mark.parametrize("ttl", ["never", "none", "no-expiry", ""])
def test_cli_no_longer_offers_never(module, ttl):
    import importlib

    parse_ttl = importlib.import_module(module)._parse_ttl

    with pytest.raises(typer.BadParameter):
        parse_ttl(ttl)
