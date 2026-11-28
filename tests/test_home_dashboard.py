from __future__ import annotations

import json
import re

import pytest

_BOOTSTRAP_SCRIPT = re.compile(r'<script id="agnes-bootstrap" type="application/json">(.*?)</script>', re.DOTALL)


@pytest.fixture
def home_env(seeded_app, monkeypatch):
    monkeypatch.delenv("AGNES_HOME_ROUTE", raising=False)
    return seeded_app


def _switch_home_on(monkeypatch) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "home_dashboard" or real(name))


def _get(app: dict, path: str, token: str | None = None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return app["client"].get(path, headers=headers, follow_redirects=False)


def test_dashboard_redirects_while_home_is_off(home_env):
    resp = _get(home_env, "/dashboard", home_env["analyst_token"])

    assert resp.status_code == 302
    assert resp.headers["location"] == "/library"


def test_dashboard_is_the_home_page_when_switched_on(home_env, monkeypatch):
    _switch_home_on(monkeypatch)

    resp = _get(home_env, "/dashboard", home_env["analyst_token"])

    assert resp.status_code == 200
    match = _BOOTSTRAP_SCRIPT.search(resp.text)
    assert match is not None
    bootstrap = json.loads(match.group(1))
    assert bootstrap["route"] == "/dashboard"
    assert set(_get(home_env, "/api/page-data/home", home_env["analyst_token"]).json()) == {
        "artifacts",
        "agents",
        "guided_add",
        "monitored_indicators",
        "focus",
    }


def test_one_column_home_follows_its_switch(home_env, monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: name in ("home_dashboard", "home_focus_layout") or real(name)
    )
    assert _get(home_env, "/api/page-data/home", home_env["analyst_token"]).json()["focus"] is True

    from app import instance_config
    from src import repositories

    class _Members:
        def list_group_names_for_user(self, user_id):
            return ["Home Pilots"]

    monkeypatch.setattr(repositories, "user_group_members_repo", lambda: _Members())
    real_value = instance_config.get_value

    def groups(names):
        monkeypatch.setattr(
            instance_config,
            "get_value",
            lambda *keys, **kw: names if keys == ("features", "home_focus_layout_groups") else real_value(*keys, **kw),
        )
        return _get(home_env, "/api/page-data/home", home_env["analyst_token"]).json()["focus"]

    assert groups(["home pilots"]) is True
    assert groups(["Finance"]) is False


def test_dashboard_still_requires_sign_in_when_switched_on(home_env, monkeypatch):
    _switch_home_on(monkeypatch)

    resp = _get(home_env, "/dashboard")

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
