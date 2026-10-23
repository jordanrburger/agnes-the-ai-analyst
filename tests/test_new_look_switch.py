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
