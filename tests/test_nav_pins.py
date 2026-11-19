from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from src.data_apps import views_service
from src.data_apps.views import parse_views_file
from src.models.nav_pins import NAV_PIN_LIMIT
from src.repositories.nav_pins_pg import NavPinLimitReached

DECLARED = json.dumps(
    {
        "views": [{"name": "v", "table": "t"}],
        "tabs": [
            {"id": "spend", "label": "Spend", "path": "/spend"},
            {"id": "teams", "label": "Teams", "path": "/teams"},
        ],
    }
)


class FakeNavPins:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def list_for_user(self, user_id):
        return [r for r in self.rows if r["user_id"] == user_id]

    def add(self, user_id, kind, app_slug, tab_id, *, limit):
        for r in self.rows:
            if (r["user_id"], r["kind"], r["app_slug"], r["tab_id"]) == (user_id, kind, app_slug, tab_id):
                return dict(r), False
        if len(self.list_for_user(user_id)) >= limit:
            raise NavPinLimitReached
        row = {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "kind": kind,
            "app_slug": app_slug,
            "tab_id": tab_id,
            "position": len(self.rows),
        }
        self.rows.append(row)
        return dict(row), True

    def delete(self, user_id, pin_id):
        for r in self.rows:
            if r["id"] == pin_id and r["user_id"] == user_id:
                self.rows.remove(r)
                return dict(r)
        return None

    def delete_many(self, user_id, pin_ids):
        before = len(self.rows)
        self.rows = [r for r in self.rows if not (r["user_id"] == user_id and r["id"] in pin_ids)]
        return before - len(self.rows)


@pytest.fixture
def api(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    from src.db import get_system_db
    from src.repositories import data_apps_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    users = UserRepository(conn)
    users.create(id="u1", email="owner@test.com", name="Owner")
    users.create(id="u2", email="stranger@test.com", name="Stranger")
    conn.close()
    for slug in ("demo", "second", "third"):
        data_apps_repo().create(slug=slug, name=slug.title(), owner_user_id="u1")
    store = FakeNavPins()
    monkeypatch.setattr("app.api.nav_pins.nav_pins_repo", lambda: store)
    monkeypatch.setattr(views_service, "load_declaration", lambda row: parse_views_file(DECLARED))
    monkeypatch.setattr("app.instance_config.get_app_nav_pins_enabled", lambda: True)
    client = TestClient(shared_app)
    client.store = store
    return client


def _auth(uid: str = "u1", email: str = "owner@test.com") -> dict:
    return {"Authorization": f"Bearer {create_access_token(user_id=uid, email=email)}"}


def _pin(api, **body):
    return api.post("/api/nav-pins", json=body, headers=_auth())


class TestNavPins:
    def test_pin_an_app_and_a_tab_then_list(self, api):
        app = _pin(api, kind="app", app_slug="demo")
        assert app.status_code == 201
        assert app.json()["href"] == "/apps/view/demo" and app.json()["app_name"] == "Demo"
        tab = _pin(api, kind="app_tab", app_slug="demo", tab_id="spend")
        assert tab.status_code == 201
        assert tab.json()["href"] == "/apps/view/demo?tab=spend" and tab.json()["tab_label"] == "Spend"
        listing = api.get("/api/nav-pins", headers=_auth()).json()
        assert listing["limit"] == NAV_PIN_LIMIT
        assert [p["href"] for p in listing["pins"]] == ["/apps/view/demo", "/apps/view/demo?tab=spend"]

    def test_pinning_twice_returns_the_same_pin(self, api):
        first = _pin(api, kind="app", app_slug="demo").json()
        again = _pin(api, kind="app", app_slug="demo")
        assert again.status_code == 200 and again.json()["id"] == first["id"]
        assert len(api.store.rows) == 1

    def test_refuses_the_thirteenth_pin(self, api):
        for n in range(NAV_PIN_LIMIT):
            api.store.add("u1", "app_tab", "demo", f"t{n}", limit=NAV_PIN_LIMIT)
        r = _pin(api, kind="app", app_slug="demo")
        assert r.status_code == 409
        assert r.json()["detail"]["error"] == "nav_pin_limit_reached"
        assert "12" in r.json()["detail"]["message"]

    def test_cannot_pin_an_app_one_cannot_open(self, api):
        r = api.post(
            "/api/nav-pins", json={"kind": "app", "app_slug": "demo"}, headers=_auth("u2", "stranger@test.com")
        )
        missing = api.post(
            "/api/nav-pins", json={"kind": "app", "app_slug": "nope"}, headers=_auth("u2", "stranger@test.com")
        )
        assert r.status_code == 404 and missing.status_code == 404
        assert r.json() == missing.json()
        assert api.store.rows == []

    def test_tab_must_be_declared_and_match_the_kind(self, api):
        unknown = _pin(api, kind="app_tab", app_slug="demo", tab_id="nope")
        assert unknown.status_code == 422 and unknown.json()["detail"]["error"] == "tab_not_found"
        assert _pin(api, kind="app_tab", app_slug="demo").status_code == 422
        assert _pin(api, kind="app", app_slug="demo", tab_id="spend").status_code == 422

    def test_a_tab_the_app_no_longer_declares_shows_its_id(self, api):
        api.store.add("u1", "app_tab", "demo", "retired", limit=NAV_PIN_LIMIT)
        pins = api.get("/api/nav-pins", headers=_auth()).json()["pins"]
        assert pins[0]["tab_label"] == "retired"

    def test_pins_of_an_app_one_cannot_open_are_hidden_not_named(self, api):
        api.store.add("u2", "app", "demo", None, limit=NAV_PIN_LIMIT)
        r = api.get("/api/nav-pins", headers=_auth("u2", "stranger@test.com"))
        assert r.json()["pins"] == []
        assert "Demo" not in r.text
        assert len(api.store.rows) == 1

    def test_pins_of_a_deleted_app_are_hidden_and_removed(self, api):
        api.store.add("u1", "app", "ghost", None, limit=NAV_PIN_LIMIT)
        api.store.add("u1", "app", "demo", None, limit=NAV_PIN_LIMIT)
        pins = api.get("/api/nav-pins", headers=_auth()).json()["pins"]
        assert [p["app_slug"] for p in pins] == ["demo"]
        assert [r["app_slug"] for r in api.store.rows] == ["demo"]

    def test_unpin_only_your_own(self, api):
        pin = _pin(api, kind="app", app_slug="demo").json()
        other = api.delete(f"/api/nav-pins/{pin['id']}", headers=_auth("u2", "stranger@test.com"))
        assert other.status_code == 404 and len(api.store.rows) == 1
        assert api.delete(f"/api/nav-pins/{pin['id']}", headers=_auth()).status_code == 204
        assert api.store.rows == []
        assert api.delete(f"/api/nav-pins/{pin['id']}", headers=_auth()).status_code == 404

    def test_switch_off_is_404(self, api, monkeypatch):
        monkeypatch.setattr("app.instance_config.get_app_nav_pins_enabled", lambda: False)
        for r in (
            api.get("/api/nav-pins", headers=_auth()),
            _pin(api, kind="app", app_slug="demo"),
            api.delete("/api/nav-pins/x", headers=_auth()),
        ):
            assert r.status_code == 404 and r.json()["detail"] == "app_nav_pins_disabled"

    def test_anonymous_is_401(self, api):
        assert api.get("/api/nav-pins").status_code == 401


def test_the_in_agnes_view_switch_is_a_precondition(monkeypatch):
    from app import instance_config

    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "app_nav_pins")
    assert instance_config.get_app_nav_pins_enabled() is False
    monkeypatch.setattr("app.switches.switch_value", lambda name: True)
    assert instance_config.get_app_nav_pins_enabled() is True
