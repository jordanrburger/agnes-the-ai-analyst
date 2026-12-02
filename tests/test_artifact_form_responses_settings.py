from __future__ import annotations

from unittest.mock import MagicMock

from cli.main import app
from tests._cli import CliRunner
from tests.test_artifacts_api import (  # noqa: F401
    auth_headers,
    client,
    created_pub,
    fake_comments_repo,
    fake_config,
    fake_repo,
    fake_service,
    other_user_headers,
)


def _resp(status_code: int, body: dict | None = None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = lambda: body or {}
    return resp


def test_patch_settings_form_responses(client, auth_headers, created_pub, other_user_headers):  # noqa: F811
    assert created_pub.get("form_responses") is False
    r = client.patch(f"/api/artifacts/{created_pub['id']}", json={"form_responses": True}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["form_responses"] is True
    got = client.get(f"/api/artifacts/{created_pub['id']}", headers=auth_headers)
    assert got.json()["form_responses"] is True
    denied = client.patch(
        f"/api/artifacts/{created_pub['id']}", json={"form_responses": False}, headers=other_user_headers
    )
    assert denied.status_code in (403, 404)


def test_list_comments_origin_filter(client, auth_headers, created_pub, fake_service):  # noqa: F811
    from src.artifacts.pages import home_page_id

    home = home_page_id(created_pub["id"])
    fake_service.comments.create_thread(
        artifact_id=created_pub["id"], version_number=1, selector=None, body="plain", origin="comment", page_id=home
    )
    fake_service.comments.create_thread(
        artifact_id=created_pub["id"], version_number=1, selector=None, body="answer", origin="form", page_id=home
    )
    url = f"/api/artifacts/{created_pub['id']}/comments"
    both = client.get(url, headers=auth_headers).json()["data"]
    assert {t["origin"] for t in both} == {"comment", "form"}
    only = client.get(f"{url}?origin=form", headers=auth_headers).json()["data"]
    assert [t["body"] for t in only] == ["answer"]
    assert only[0]["origin"] == "form"


def test_list_comments_origin_invalid(client, auth_headers, created_pub):  # noqa: F811
    url = f"/api/artifacts/{created_pub['id']}/comments"
    kind_status = client.get(f"{url}?kind=x", headers=auth_headers).status_code
    assert client.get(f"{url}?origin=x", headers=auth_headers).status_code == kind_status == 422


def test_cli_settings_form_responses_flag(monkeypatch):
    seen = {}

    def fake_patch(path, json):
        seen["path"], seen["json"] = path, json
        return _resp(200, {"id": "A", "form_responses": True})

    monkeypatch.setattr("cli.commands.artifact.api_patch", fake_patch)
    monkeypatch.setattr("cli.commands.artifact.api_get", lambda path, **kw: _resp(404))
    result = CliRunner().invoke(app, ["artifact", "settings", "A", "--form-responses"])
    assert result.exit_code == 0, result.output
    assert seen["json"] == {"form_responses": True}
    result = CliRunner().invoke(app, ["artifact", "settings", "A", "--no-form-responses"])
    assert seen["json"] == {"form_responses": False}


def test_cli_settings_open_as_flag(monkeypatch):
    seen = {}

    def fake_patch(path, json):
        seen["json"] = json
        return _resp(200, {"id": "A", "open_as": json["open_as"]})

    monkeypatch.setattr("cli.commands.artifact.api_patch", fake_patch)
    monkeypatch.setattr("cli.commands.artifact.api_get", lambda path, **kw: _resp(404))
    result = CliRunner().invoke(app, ["artifact", "settings", "A", "--open-as", "full-page"])
    assert result.exit_code == 0, result.output
    assert seen["json"] == {"open_as": "full_page"}
    assert "open_as" in result.output
    result = CliRunner().invoke(app, ["artifact", "settings", "A", "--open-as", "viewer"])
    assert seen["json"] == {"open_as": "viewer"}
    result = CliRunner().invoke(app, ["artifact", "settings", "A", "--open-as", "sideways"])
    assert result.exit_code == 2


def test_cli_comments_origin_filter(monkeypatch):
    seen = {}

    def fake_get(path, **kw):
        seen["params"] = kw.get("params")
        return _resp(200, {"data": [], "scope": "all"}) if path.endswith("/comments") else _resp(404)

    monkeypatch.setattr("cli.commands.artifact.api_get", fake_get)
    result = CliRunner().invoke(app, ["artifact", "comments", "A", "--origin", "form"])
    assert result.exit_code == 0, result.output
    assert seen["params"] == {"origin": "form"}
