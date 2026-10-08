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


def test_list_forwards_agent_filters(monkeypatch):
    seen = {}

    def fake_get(path, **kw):
        seen.update(kw["params"])
        return _resp(200, {"data": [], "total": 0})

    monkeypatch.setattr("cli.commands.artifact.api_get", fake_get)
    result = CliRunner().invoke(app, ["artifact", "list", "--agent", "a1", "--made-by-agents", "--watching"])
    assert result.exit_code == 0, result.output
    assert seen["agent"] == "a1" and seen["made_by_agents"] is True and seen["watching"] is True


FACETS = {
    "status": {"draft": 2, "final": 1, "trashed": 0},
    "topics": [{"topic": "security", "count": 2}],
    "owners": [{"user_id": "u1", "name": "Alice", "count": 3}],
    "agents": [{"agent_id": "a1", "name": "Alice Bot", "count": 1}],
    "made_by_my_agents": 1,
    "my_labels": [{"tag": "board", "count": 1}],
    "total": 3,
}


def test_facets_json_prints_the_response(monkeypatch):
    seen = {}

    def fake_get(path, **kw):
        seen["path"], seen["params"] = path, kw.get("params")
        return _resp(200, FACETS)

    monkeypatch.setattr("cli.commands.artifact.api_get", fake_get)
    result = CliRunner().invoke(app, ["artifact", "facets", "--json", "--view", "mine", "--keyword", "security"])
    assert result.exit_code == 0, result.output
    assert seen["path"] == "/api/artifacts/facets"
    assert seen["params"] == {"view": "mine", "keyword": "security"}
    assert '"made_by_my_agents": 1' in result.output


def test_facets_table_lists_every_group(monkeypatch):
    monkeypatch.setattr("cli.commands.artifact.api_get", lambda path, **kw: _resp(200, FACETS))
    result = CliRunner().invoke(app, ["artifact", "facets"])
    assert result.exit_code == 0, result.output
    for needle in ("3 artifacts", "draft", "security", "Alice", "Alice Bot", "board"):
        assert needle in result.output
    assert "source: server" in result.output
