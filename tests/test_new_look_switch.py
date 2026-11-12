from __future__ import annotations

from types import SimpleNamespace

import pytest


def _set_switches(monkeypatch, **values) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: values[name] if name in values else real(name))


def _request(query: str | None = None, cookie: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        query_params={"look": query} if query else {},
        cookies={"agnes_look": cookie} if cookie else {},
    )


@pytest.mark.parametrize(
    ("mode", "query", "cookie", "expected"),
    [
        ("off", "next", "next", False),
        ("preview", None, None, False),
        ("preview", "next", None, True),
        ("preview", None, "next", True),
        ("on", None, None, True),
        ("on", None, "current", False),
    ],
)
def test_effective_look_follows_the_switch_and_the_browser_choice(monkeypatch, mode, query, cookie, expected):
    from app.web.look import look_next

    _set_switches(monkeypatch, new_look=mode)

    assert look_next(_request(query, cookie)) is expected


@pytest.mark.parametrize(("raw", "expected"), [(True, "on"), (False, "off"), ("preview", "preview"), ("x", "off")])
def test_unquoted_yaml_on_and_off_read_as_options(monkeypatch, raw, expected):
    from app.switches import switch_value

    monkeypatch.setattr("app.instance_config.get_value", lambda *k, default=None: raw)

    assert switch_value("new_look") == expected


@pytest.mark.parametrize(
    ("mode", "home", "query", "expected"),
    [
        ("off", None, None, False),
        ("off", True, None, True),
        ("preview", None, None, False),
        ("preview", None, "next", True),
        ("preview", False, "next", False),
        ("on", None, None, True),
        ("on", None, "current", False),
        ("on", False, None, False),
    ],
)
def test_home_follows_the_new_look_unless_set_explicitly(monkeypatch, mode, home, query, expected):
    from app.instance_config import get_home_dashboard_enabled

    _set_config(monkeypatch, mode, home)

    assert get_home_dashboard_enabled(_request(query)) is expected


@pytest.mark.parametrize(("mode", "expected"), [("off", False), ("preview", True), ("on", True)])
def test_home_without_a_request_is_reachable_once_the_new_look_is(monkeypatch, mode, expected):
    from app.instance_config import get_home_dashboard_enabled

    _set_config(monkeypatch, mode, None)

    assert get_home_dashboard_enabled() is expected


def _set_config(monkeypatch, mode: str, home: bool | None) -> None:
    config = {("features", "new_look"): mode}
    if home is not None:
        config["features", "home_dashboard_enabled"] = home
    monkeypatch.setattr("app.instance_config.get_value", lambda *k, default=None: config.get(k, default))


@pytest.mark.parametrize(
    ("mode", "home", "expected"), [("on", None, True), ("preview", None, False), ("on", False, False)]
)
def test_admin_settings_show_the_home_value_the_new_look_gives_everyone(monkeypatch, mode, home, expected):
    from app.api.admin import _feature_flags_inventory

    _set_config(monkeypatch, mode, home)

    row = next(r for r in _feature_flags_inventory() if r["name"] == "home_dashboard")
    assert row["effective"] is expected
