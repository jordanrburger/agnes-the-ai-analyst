from __future__ import annotations

import tempfile
import uuid

import pytest

from app.instance_config import get_connect_page_enabled, reset_cache


@pytest.fixture
def fresh_db(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("DATA_DIR", tmp)
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-minimum-32-chars!!")
        monkeypatch.delenv("AGNES_HOME_ROUTE", raising=False)
        yield tmp


@pytest.fixture
def connect_page_on(monkeypatch):
    monkeypatch.setattr(
        "app.instance_config.load_instance_config",
        lambda: {"features": {"connect_page": True}},
        raising=False,
    )
    reset_cache()
    yield
    reset_cache()


def _new_person_session():
    from app.auth.jwt import create_access_token
    from src.db import close_system_db, get_system_db
    from src.repositories.users import UserRepository

    conn = get_system_db()
    try:
        uid = str(uuid.uuid4())
        UserRepository(conn).create(id=uid, email="new@example.com", name="new")
        return uid, create_access_token(user_id=uid, email="new@example.com")
    finally:
        conn.close()
        close_system_db()


def _client():
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app, follow_redirects=False)


def test_the_switch_is_off_by_default():
    assert get_connect_page_enabled() is False


def test_the_switch_is_on_when_configured(connect_page_on):
    assert get_connect_page_enabled() is True


def test_a_new_person_lands_on_home_connect_while_off(fresh_db):
    uid, session = _new_person_session()
    from app.auth._common import resolve_post_login_redirect

    assert resolve_post_login_redirect(uid) == "/home#connect"
    resp = _client().get("/", cookies={"access_token": session})
    assert resp.headers["location"] == "/home#connect"


def test_a_new_person_lands_on_connect_while_on(fresh_db, connect_page_on):
    uid, session = _new_person_session()
    from app.auth._common import resolve_post_login_redirect

    assert resolve_post_login_redirect(uid) == "/connect"
    resp = _client().get("/", cookies={"access_token": session})
    assert resp.headers["location"] == "/connect"


def test_an_onboarded_person_keeps_the_home_route_while_on(fresh_db, connect_page_on):
    uid, _session = _new_person_session()
    from src.db import close_system_db, get_system_db
    from src.repositories.users import UserRepository

    conn = get_system_db()
    try:
        UserRepository(conn).update(uid, onboarded=True)
    finally:
        conn.close()
        close_system_db()
    from app.auth._common import resolve_post_login_redirect

    assert resolve_post_login_redirect(uid) != "/connect"


def test_old_connector_links_go_to_home_while_off(seeded_app):
    c = seeded_app["client"]
    headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    assert c.get("/me/ai-connector", headers=headers, follow_redirects=False).headers["location"] == "/home#connect"
    assert c.get("/how-it-works?tool=cursor", headers=headers, follow_redirects=False).headers["location"] == (
        "/home?tool=cursor"
    )


def test_old_connector_links_go_to_connect_while_on(seeded_app, connect_page_on):
    c = seeded_app["client"]
    headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    assert c.get("/me/ai-connector", headers=headers, follow_redirects=False).headers["location"] == "/connect"
    assert c.get("/how-it-works?tool=cursor", headers=headers, follow_redirects=False).headers["location"] == (
        "/connect?tool=cursor"
    )
    assert c.get("/how-it-works", headers=headers, follow_redirects=False).headers["location"] == "/connect"


def test_the_connect_page_is_served(seeded_app):
    token = seeded_app["analyst_token"]
    resp = seeded_app["client"].get(
        "/connect",
        headers={"Authorization": f"Bearer {token}"},
        cookies={"access_token": token},
        follow_redirects=False,
    )
    assert resp.status_code == 200


def test_the_bootstrap_carries_the_switch(seeded_app, connect_page_on):
    from tests._page_refusal import page_bootstrap

    token = seeded_app["analyst_token"]
    boot = page_bootstrap(
        seeded_app["client"], "/home", headers={"Authorization": f"Bearer {token}"}, cookies={"access_token": token}
    )
    assert boot["switches"]["connect_page"] is True
