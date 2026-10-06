import pytest

from app.api.tokens import CreateTokenRequest, mint_pat
from app.auth.jwt import verify_token
from src.repositories import access_token_repo
from tests.db_pg._parity_sweep_util import build_seeded_client


@pytest.fixture
def seeded_app(tmp_path, monkeypatch, pg_engine):
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from app.auth.jwt import create_access_token

    return {"client": client, "admin_token": admin_token, "analyst_token": create_access_token("analyst1", "analyst@test.com")}


def _revoked(minted):
    return access_token_repo().get_by_id(minted["id"])["revoked_at"] is not None


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _cli_login_pat(seeded_app):
    from app.auth.jwt import create_access_token
    import hashlib
    import uuid

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(
        user_id="analyst1",
        email="analyst@test.com",
        token_id=token_id,
        typ="pat",
        extra_claims={"scope": "cli-login"},
    )
    access_token_repo().create(
        id=token_id,
        user_id="analyst1",
        name="cli",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=None,
        surface="all",
    )
    return jwt_token


def test_a_cli_login_token_mints_a_telemetry_token(seeded_app):
    pat = _cli_login_pat(seeded_app)
    r = seeded_app["client"].post("/auth/tokens/telemetry", json={"device": "laptop"}, headers=_bearer(pat))
    assert r.status_code == 201, r.text
    assert r.json()["expires_at"] is None
    assert r.json()["name"] == "telemetry · laptop"
    assert verify_token(r.json()["token"])["scope"] == "telemetry"


def test_minting_twice_for_one_device_replaces_the_token(seeded_app):
    client = seeded_app["client"]
    h = _bearer(seeded_app["analyst_token"])
    first = client.post("/auth/tokens/telemetry", json={"device": "laptop"}, headers=h).json()
    second = client.post("/auth/tokens/telemetry", json={"device": "laptop"}, headers=h).json()
    assert _revoked(first)
    assert not _revoked(second)


def test_another_device_keeps_its_token(seeded_app):
    client = seeded_app["client"]
    h = _bearer(seeded_app["analyst_token"])
    other = client.post("/auth/tokens/telemetry", json={"device": "desktop"}, headers=h).json()
    client.post("/auth/tokens/telemetry", json={"device": "laptop"}, headers=h)
    assert not _revoked(other)


def test_a_telemetry_token_cannot_mint_another(seeded_app):
    minted = mint_pat("analyst1", "analyst@test.com", CreateTokenRequest(name="t", scope="telemetry", expires_in_days=None))
    r = seeded_app["client"].post("/auth/tokens/telemetry", json={"device": "x"}, headers=_bearer(minted.token))
    assert r.status_code == 401


def test_a_non_person_scope_token_cannot_mint_one(seeded_app):
    minted = mint_pat("analyst1", "analyst@test.com", CreateTokenRequest(name="svc", scope="data-app-service:x"))
    r = seeded_app["client"].post("/auth/tokens/telemetry", json={"device": "x"}, headers=_bearer(minted.token))
    assert r.status_code in (401, 403)


def test_unauthenticated_is_refused(seeded_app):
    assert seeded_app["client"].post("/auth/tokens/telemetry", json={"device": "x"}).status_code == 401


def test_the_device_is_validated(seeded_app):
    h = _bearer(seeded_app["analyst_token"])
    for bad in ("", "x" * 61, "tab\there"):
        r = seeded_app["client"].post("/auth/tokens/telemetry", json={"device": bad}, headers=h)
        assert r.status_code == 422


def test_duckdb_answers_the_typed_501_and_mints_nothing(tmp_path, monkeypatch):
    from app.auth.jwt import create_access_token

    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    client, _ = build_seeded_client("duckdb", tmp_path, monkeypatch, None)
    h = _bearer(create_access_token("analyst1", "analyst@test.com"))
    r = client.post("/auth/tokens/telemetry", json={"device": "laptop"}, headers=h)
    assert r.status_code == 501
    assert r.json()["error"] == "requires_postgres_backend"
    assert [t for t in access_token_repo().list_for_user("analyst1") if t["name"].startswith("telemetry")] == []
