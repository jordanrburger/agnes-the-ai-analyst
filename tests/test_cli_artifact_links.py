from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from cli.main import app
from tests._cli import CliRunner


def _resp(status_code: int, body: dict | None = None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = lambda: body or {}
    return resp


@pytest.fixture(autouse=True)
def _no_share_lookup(monkeypatch):
    monkeypatch.setattr("cli.commands.artifact.api_get", lambda path, **kw: _resp(404))


def test_connections_lists_the_three_groups(monkeypatch):
    body = {
        "related": [{"id": "B", "title": "Related doc", "status": "draft"}],
        "references": [],
        "referenced_by": [{"id": "C", "title": "Cites it", "status": "final"}],
    }
    seen = {}

    def fake_get(path, **kw):
        seen["path"] = path
        return _resp(200, body) if path.endswith("/links") else _resp(404)

    monkeypatch.setattr("cli.commands.artifact.api_get", fake_get)
    result = CliRunner().invoke(app, ["artifact", "connections", "A"])
    assert result.exit_code == 0, result.output
    assert seen["path"] == "/api/artifacts/A/links"
    assert "Related:" in result.output and "Related doc" in result.output
    assert "Referenced by:" in result.output and "Cites it" in result.output
    assert "References:" not in result.output


def test_link_add_posts_the_target(monkeypatch):
    calls = {}

    def fake_post(path, json):
        calls["path"], calls["json"] = path, json
        return _resp(201, {"id": "B", "title": "Other", "created": True})

    monkeypatch.setattr("cli.commands.artifact.api_post", fake_post)
    result = CliRunner().invoke(app, ["artifact", "link", "add", "A", "B"])
    assert result.exit_code == 0, result.output
    assert calls == {"path": "/api/artifacts/A/related", "json": {"target": "B"}}
    assert "Linked B" in result.output


def test_link_remove_deletes_the_pair(monkeypatch):
    calls = {}

    def fake_delete(path, **kw):
        calls["path"] = path
        return _resp(204)

    monkeypatch.setattr("cli.commands.artifact.api_delete", fake_delete)
    result = CliRunner().invoke(app, ["artifact", "link", "remove", "A", "B"])
    assert result.exit_code == 0, result.output
    assert calls["path"] == "/api/artifacts/A/related/B"


def test_list_shows_the_search_snippet(monkeypatch):
    row = {
        "id": "A",
        "status": "draft",
        "title": "Plan",
        "owner_name": "Me",
        "updated_at": "2026-09-30",
        "search_snippet": "moves billing before the <mark>launch</mark> &amp; more",
    }
    monkeypatch.setattr("cli.commands.artifact.api_get", lambda path, **kw: _resp(200, {"data": [row], "total": 1}))
    result = CliRunner().invoke(app, ["artifact", "list", "launch"])
    assert result.exit_code == 0, result.output
    assert "before the [launch] & more" in result.output
