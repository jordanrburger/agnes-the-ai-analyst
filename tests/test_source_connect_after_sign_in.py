from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.api import source_credentials as api
from src.source_access.refusals import EnforcementUnresolvable

REPO_ROOT = Path(__file__).resolve().parents[1]
CONNECT = "/api/source-credentials/bigquery/connect"


class _Creds:
    def __init__(self):
        self.rows: dict[str, dict] = {}

    def get(self, connection_key, user_id):
        return self.rows.get(user_id)


@pytest.fixture
def wired(monkeypatch):
    state = {"passthrough": True}
    creds = _Creds()

    def _passthrough():
        if isinstance(state["passthrough"], Exception):
            raise state["passthrough"]
        return state["passthrough"]

    monkeypatch.setattr(api, "any_bigquery_passthrough", _passthrough)
    monkeypatch.setattr(api, "source_user_credentials_repo", lambda: creds)
    return state, creds


def _next_of(location: str) -> str:
    parsed = urlparse(location)
    assert parsed.path == CONNECT
    return parse_qs(parsed.query)["next"][0]


@pytest.mark.parametrize("provider", ["sso", "microsoft", "keboola", "email", "password"])
def test_a_non_google_sign_in_continues_to_connect_bigquery(wired, provider):
    target = api.connect_after_sign_in({}, "u1", "/catalog?x=1", provider=provider)
    assert _next_of(target) == "/catalog?x=1"


def test_google_sign_in_never_takes_the_extra_step(wired):
    assert api.connect_after_sign_in({}, "u1", "/catalog", provider="google") == "/catalog"


def test_a_connected_person_lands_on_the_target(wired):
    _state, creds = wired
    creds.rows["u1"] = {"status": "active"}
    assert api.connect_after_sign_in({}, "u1", "/catalog", provider="sso") == "/catalog"


def test_an_expired_credential_is_offered_the_connect_step(wired):
    _state, creds = wired
    creds.rows["u1"] = {"status": "expired"}
    assert _next_of(api.connect_after_sign_in({}, "u1", "/catalog", provider="sso")) == "/catalog"


def test_no_step_while_nothing_reads_as_the_person(wired):
    state, _creds = wired
    state["passthrough"] = False
    assert api.connect_after_sign_in({}, "u1", "/catalog", provider="sso") == "/catalog"


def test_an_unresolvable_mode_is_not_passthrough(wired):
    state, _creds = wired
    state["passthrough"] = EnforcementUnresolvable("registry_unreadable")
    assert api.connect_after_sign_in({}, "u1", "/catalog", provider="sso") == "/catalog"


def test_the_step_is_offered_once_per_sign_in(wired):
    session: dict = {}
    first = api.connect_after_sign_in(session, "u1", "/catalog", provider="sso")
    again = api.connect_after_sign_in(session, "u1", "/catalog", provider="sso")
    assert first.startswith(CONNECT)
    assert again == "/catalog"


def test_a_sign_in_that_was_for_the_connect_flow_does_not_wrap_it(wired):
    target = f"{CONNECT}?next=%2Fcatalog"
    assert api.connect_after_sign_in({}, "u1", target, provider="sso") == target


def test_a_credential_store_failure_never_blocks_sign_in(wired, monkeypatch):
    def _down():
        raise RuntimeError("db down")

    monkeypatch.setattr(api, "source_user_credentials_repo", _down)
    assert api.connect_after_sign_in({}, "u1", "/catalog", provider="sso") == "/catalog"


@pytest.mark.parametrize(
    ("module", "provider"),
    [("sso", "sso"), ("microsoft", "microsoft"), ("keboola", "keboola"), ("email", "email"), ("password", "password")],
)
def test_every_non_google_browser_sign_in_passes_through_the_landing_step(module, provider):
    source = (REPO_ROOT / "app" / "auth" / "providers" / f"{module}.py").read_text()
    assert re.search(rf'sign_in_landing\([^)]*provider="{provider}"\)', source)


@pytest.fixture
def password_client(tmp_path, monkeypatch, shared_app, wired):
    from argon2 import PasswordHasher

    from src.db import get_system_db
    from src.repositories.users import UserRepository

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-32chars-minimum!!!!!")
    monkeypatch.setenv("AGNES_AUTH_PROVIDERS", "password")
    conn = get_system_db()
    try:
        UserRepository(conn).create(
            id="pw1", email="pw@test.com", name="PW", password_hash=PasswordHasher().hash("testpass123")
        )
    finally:
        conn.close()
    return TestClient(shared_app, follow_redirects=False)


def _password_login(client, next_path: str = "/catalog"):
    return client.post(
        "/auth/password/login/web",
        data={"email": "pw@test.com", "password": "testpass123", "next": next_path},
    )


def test_a_password_sign_in_redirects_to_connect_and_keeps_its_target(password_client):
    resp = _password_login(password_client)
    assert resp.status_code == 302, resp.text
    assert "access_token" in resp.cookies
    assert _next_of(resp.headers["location"]) == "/catalog"


def test_a_second_password_sign_in_in_the_same_browser_does_not_loop(password_client):
    assert _password_login(password_client).headers["location"].startswith(CONNECT)
    assert _password_login(password_client).headers["location"] == "/catalog"


def test_a_connected_person_signs_in_straight_to_the_target(password_client, wired):
    _state, creds = wired
    creds.rows["pw1"] = {"status": "active"}
    assert _password_login(password_client).headers["location"] == "/catalog"
