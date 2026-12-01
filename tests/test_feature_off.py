from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from app.web import feature_off as off_module
from app.web import spa
from tests.test_spa_shell import ADMIN_USER, PLAIN_USER, _shell_client

DECISIONS = spa.SpaRoute(path="/decisions", spa=True, chrome="app", admin=False, guard="company_decisions")


def _flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, user: dict) -> dict:
    client = _shell_client(tmp_path, monkeypatch, [DECISIONS])
    client.app.dependency_overrides[spa.get_optional_user] = lambda: user
    r = client.get("/decisions", follow_redirects=False)
    assert r.status_code == 200
    return json.loads(r.text.split("|")[2])["flags"]


def _decisions_switch(monkeypatch: pytest.MonkeyPatch, *, on: bool) -> None:
    feature = dataclasses.replace(off_module.FEATURES["company_decisions"], switched_on=lambda: on)
    monkeypatch.setitem(off_module.FEATURES, "company_decisions", feature)


@pytest.fixture
def switches_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(off_module, "_switch_on", lambda name: False)
    _decisions_switch(monkeypatch, on=False)
    monkeypatch.setattr(off_module, "_wallet_available", lambda: False)
    monkeypatch.setattr(spa, "look_next", lambda request: True)


@pytest.mark.parametrize("wallet_available", [False, True, None], ids=["off", "available", "lookup-failed"])
@pytest.mark.usefixtures("switches_off")
def test_today_look_names_only_the_unavailable_wallet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wallet_available: bool | None
) -> None:
    def wallet_check() -> bool:
        if wallet_available is None:
            raise RuntimeError("Wallet lookup failed")
        return wallet_available

    monkeypatch.setattr(spa, "look_next", lambda request: False)
    monkeypatch.setattr(off_module, "_wallet_available", wallet_check)
    flags = _flags(tmp_path, monkeypatch, PLAIN_USER)
    if wallet_available is not False:
        assert "off" not in flags
    else:
        assert flags["off"] == {
            "wallet": {
                "name": "Agent Wallet",
                "what": off_module.FEATURES["wallet"].what,
                "setting_href": None,
            }
        }


@pytest.mark.parametrize(
    ("user", "setting_href"),
    [
        pytest.param(PLAIN_USER, None, id="member-gets-no-switch-link"),
        pytest.param(
            ADMIN_USER, "/admin/server-config/knowledge#setting-company-decisions-enabled", id="admin-gets-deep-link"
        ),
    ],
)
@pytest.mark.usefixtures("switches_off")
def test_an_off_feature_is_named_for_the_calm_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, user: dict, setting_href: str | None
) -> None:
    assert _flags(tmp_path, monkeypatch, user)["off"]["company_decisions"] == {
        "name": "Decisions",
        "what": off_module.FEATURES["company_decisions"].what,
        "setting_href": setting_href,
    }


def test_a_switch_that_is_on_names_no_off_feature(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spa, "look_next", lambda request: True)
    monkeypatch.setattr(off_module, "_switch_on", lambda name: True)
    _decisions_switch(monkeypatch, on=True)
    off = _flags(tmp_path, monkeypatch, PLAIN_USER)["off"]
    assert "company_decisions" not in off and "issue_reports" not in off


def test_every_off_feature_names_a_switch_with_a_server_config_row() -> None:
    for guard, feature in off_module.FEATURES.items():
        assert off_module.setting_href(feature), guard
        assert guard in spa.GUARDS or guard == "wallet"


@pytest.mark.usefixtures("switches_off")
def test_the_admin_directory_page_names_the_directory_switch_when_it_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    off = _flags(tmp_path, monkeypatch, ADMIN_USER)["off"]["directory"]
    assert off["name"] == "Directory"
    assert off["setting_href"] == "/admin/server-config/privacy#setting-features-directory"
