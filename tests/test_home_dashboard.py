from __future__ import annotations

import re
import tempfile
import uuid

import pytest


@pytest.fixture
def fresh_db(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("DATA_DIR", tmp)
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-minimum-32-chars!!")
        monkeypatch.delenv("AGNES_HOME_ROUTE", raising=False)
        yield tmp


def _session() -> str:
    from app.auth.jwt import create_access_token
    from src.db import close_system_db, get_system_db
    from src.repositories.users import UserRepository

    conn = get_system_db()
    try:
        uid = str(uuid.uuid4())
        UserRepository(conn).create(id=uid, email="u@example.com", name="Una Example")
        return create_access_token(user_id=uid, email="u@example.com")
    finally:
        conn.close()
        close_system_db()


def _switch_home_on(monkeypatch) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "home_dashboard" or real(name))


def _get(path: str, token: str):
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app, follow_redirects=False).get(path, cookies={"access_token": token})


def test_dashboard_redirects_while_home_is_off(fresh_db):
    token = _session()

    resp = _get("/dashboard", token)

    assert resp.status_code == 302
    assert resp.headers["location"] == "/library"


def test_dashboard_is_the_home_page_when_switched_on(fresh_db, monkeypatch):
    _switch_home_on(monkeypatch)
    token = _session()

    resp = _get("/dashboard", token)

    assert resp.status_code == 200
    assert 'id="agnes-spa"' in resp.text
    home_link = re.search(r'<a\b[^>]*\bid="nav-home"[^>]*>', resp.text)
    assert home_link is not None
    assert 'href="/dashboard"' in home_link.group(0)
    assert 'aria-current="page"' in home_link.group(0)


def test_dashboard_still_requires_sign_in_when_switched_on(fresh_db, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    _switch_home_on(monkeypatch)

    resp = TestClient(app, follow_redirects=False).get("/dashboard")

    assert resp.status_code in (302, 401)
    assert "agnes-spa" not in resp.text


def test_calendar_connect_from_home_returns_home():
    from app.api.mcp_oauth_connect import _login_return_path
    from app.auth.oauth_connect_state import sign_connect_state, verify_connect_state

    state = sign_connect_state("google_calendar", "user-1", "nonce", origin="home")

    assert verify_connect_state(state)["origin"] == "home"
    assert _login_return_path(state) == "/dashboard"


def test_the_unread_poll_stops_using_admin_checks_once_they_expire(monkeypatch):
    from app.services import admin_dashboard

    monkeypatch.setattr(admin_dashboard, "_cache_value", [])
    monkeypatch.setattr(admin_dashboard, "_cache_at", admin_dashboard.time.monotonic())
    assert admin_dashboard.needs_fixing_if_cached() == []
    monkeypatch.setattr(
        admin_dashboard, "_cache_at", admin_dashboard.time.monotonic() - admin_dashboard._ZONE_FIXING_TTL_SECONDS
    )
    assert admin_dashboard.needs_fixing_if_cached() is None
