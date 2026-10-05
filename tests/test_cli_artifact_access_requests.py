from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from cli.main import app
from tests._cli import CliRunner


def _resp(status_code: int, body=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = lambda: body if body is not None else {}
    resp.text = ""
    return resp


@pytest.fixture(autouse=True)
def _no_share_lookup(monkeypatch):
    monkeypatch.setattr("cli.commands.artifact.api_get", lambda path, **kw: _resp(404))


def _item(**over):
    return {
        "id": "rq1",
        "artifact_id": "A1",
        "artifact_title": "Q3 plan",
        "requester": {"id": "u1", "name": "Rob", "email": "rob@example.com"},
        "message": "please",
        "status": "pending",
        "created_at": "2026-10-05T10:00:00+00:00",
        "decided_at": None,
        **over,
    }


def test_list_defaults_to_pending_for_all_artifacts(monkeypatch):
    seen = {}

    def get(path, **kw):
        seen.update(path=path, params=kw.get("params"))
        return _resp(200, {"items": [_item()]})

    monkeypatch.setattr("cli.commands.artifact_access.api_get", get)
    result = CliRunner().invoke(app, ["artifact", "access-requests", "list"])
    assert result.exit_code == 0, result.output
    assert seen == {"path": "/api/artifacts/access-requests", "params": {"status": "pending"}}
    assert "[rq1] pending — Rob <rob@example.com> → Q3 plan (2026-10-05)" in result.output
    assert "message: please" in result.output


def test_list_scopes_to_one_artifact_and_status(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        "cli.commands.artifact_access.api_get",
        lambda path, **kw: seen.update(params=kw.get("params")) or _resp(200, {"items": []}),
    )
    result = CliRunner().invoke(app, ["artifact", "access-requests", "list", "A1", "--status", "declined"])
    assert result.exit_code == 0, result.output
    assert seen["params"] == {"status": "declined", "artifact_id": "A1"}
    assert "No declined access requests." in result.output


def test_list_json(monkeypatch):
    body = {"items": [_item()]}
    monkeypatch.setattr("cli.commands.artifact_access.api_get", lambda path, **kw: _resp(200, body))
    result = CliRunner().invoke(app, ["artifact", "access-requests", "list", "--json"])
    assert json.loads(result.output) == body


@pytest.mark.parametrize(("verb", "status"), [("approve", "approved"), ("decline", "declined")])
def test_decide_posts_the_decision(monkeypatch, verb, status):
    seen = {}

    def post(path, **kw):
        seen["path"] = path
        seen["json"] = kw.get("json")
        return _resp(200, {"id": "rq1", "artifact_id": "A1", "status": status})

    monkeypatch.setattr("cli.commands.artifact_access.api_post", post)
    result = CliRunner().invoke(app, ["artifact", "access-requests", verb, "rq1"])
    assert result.exit_code == 0, result.output
    assert seen["path"] == "/api/artifacts/access-requests/rq1/decision"
    assert seen["json"] == {"decision": verb}
    assert f"Request rq1: {status}" in result.output


def test_error_is_rendered_with_exit_1(monkeypatch):
    monkeypatch.setattr(
        "cli.commands.artifact_access.api_post",
        lambda path, **kw: _resp(
            409, {"detail": {"error": "request_closed", "message": "this request was already answered"}}
        ),
    )
    result = CliRunner().invoke(app, ["artifact", "access-requests", "approve", "rq1"])
    assert result.exit_code == 1
    assert "this request was already answered (HTTP 409)" in result.output
