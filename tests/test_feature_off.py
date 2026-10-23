from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.web import feature_off as off_module
from app.web import spa
from tests.test_spa_shell import ADMIN_USER, PLAIN_USER, _shell_client

DECISIONS = spa.SpaRoute(path="/decisions", spa=True, chrome="app", admin=False, guard="company_decisions")
ADMIN_STUDIO = spa.SpaRoute(path="/admin/studio", spa=True, chrome="app", admin=False, guard="studio")
WALLET = spa.SpaRoute(path="/wallet", spa=True, chrome="app", admin=False, access="wallet")


def _bootstrap(body: str) -> dict:
    return json.loads(body.split("|")[2])


def _client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: spa.SpaRoute, user: dict) -> TestClient:
    client = _shell_client(tmp_path, monkeypatch, [route])
    client.app.dependency_overrides[spa.get_current_user] = lambda: user
    return client


def _decisions_switch(monkeypatch: pytest.MonkeyPatch, *, on: bool) -> None:
    feature = dataclasses.replace(off_module.FEATURES["company_decisions"], switched_on=lambda: on)
    monkeypatch.setitem(off_module.FEATURES, "company_decisions", feature)


@pytest.fixture
def switches_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(off_module, "_switch_on", lambda name: False)
    _decisions_switch(monkeypatch, on=False)
    monkeypatch.setitem(spa.GUARDS, "company_decisions", lambda: False)
    monkeypatch.setitem(spa.GUARDS, "studio", lambda: False)
    monkeypatch.setitem(spa.ACCESS, "wallet", lambda user: False)
    monkeypatch.setattr(spa, "look_next", lambda request: True)


@pytest.mark.usefixtures("switches_off")
def test_today_look_keeps_the_redirect_and_the_forbidden_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(spa, "look_next", lambda request: False)
    r = _client(tmp_path, monkeypatch, WALLET, PLAIN_USER).get("/wallet", follow_redirects=False)
    assert r.status_code == 403
    assert "feature_off" not in r.text


@pytest.mark.usefixtures("switches_off")
def test_a_member_gets_the_calm_page_without_the_switch_link(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _client(tmp_path, monkeypatch, DECISIONS, PLAIN_USER).get("/decisions", follow_redirects=False)
    assert r.status_code == 404
    assert _bootstrap(r.text)["feature_off"] == {
        "name": "Decisions",
        "what": off_module.FEATURES["company_decisions"].what,
        "setting_href": None,
    }


@pytest.mark.usefixtures("switches_off")
def test_an_admin_gets_a_deep_link_to_the_exact_switch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _client(tmp_path, monkeypatch, DECISIONS, ADMIN_USER).get("/decisions", follow_redirects=False)
    assert r.status_code == 404
    assert (
        _bootstrap(r.text)["feature_off"]["setting_href"]
        == "/admin/server-config/knowledge#setting-company-decisions-enabled"
    )


@pytest.mark.usefixtures("switches_off")
def test_a_member_never_learns_about_an_admin_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _client(tmp_path, monkeypatch, ADMIN_STUDIO, PLAIN_USER).get("/admin/studio", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/"
    assert "feature_off" not in r.text


@pytest.mark.usefixtures("switches_off")
def test_wallet_off_reads_as_off_not_as_forbidden(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _client(tmp_path, monkeypatch, WALLET, PLAIN_USER).get("/wallet", follow_redirects=False)
    assert r.status_code == 404
    assert _bootstrap(r.text)["feature_off"]["name"] == "Wallet"


def test_a_switch_that_is_on_keeps_the_old_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(off_module, "_switch_on", lambda name: True)
    _decisions_switch(monkeypatch, on=True)
    monkeypatch.setitem(spa.GUARDS, "company_decisions", lambda: False)
    monkeypatch.setitem(spa.ACCESS, "wallet", lambda user: False)
    assert _client(tmp_path, monkeypatch, DECISIONS, PLAIN_USER).get("/decisions").status_code == 404
    wallet_dir = tmp_path / "w"
    wallet_dir.mkdir()
    assert "feature_off" not in _client(wallet_dir, monkeypatch, WALLET, PLAIN_USER).get("/wallet").text


def test_a_switch_that_is_on_but_cannot_run_keeps_the_old_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(spa, "look_next", lambda request: True)
    monkeypatch.setattr(off_module, "_switch_on", lambda name: name == "issue_reports")
    monkeypatch.setitem(spa.GUARDS, "issue_reports", lambda: False)
    route = spa.SpaRoute(path="/reports", spa=True, chrome="app", admin=False, guard="issue_reports")
    r = _client(tmp_path, monkeypatch, route, ADMIN_USER).get("/reports", follow_redirects=False)
    assert "feature_off" not in r.text


def test_every_off_feature_names_a_switch_with_a_server_config_row() -> None:
    for guard, feature in off_module.FEATURES.items():
        assert off_module.setting_href(feature), guard
        assert guard in spa.GUARDS or guard == "wallet"
