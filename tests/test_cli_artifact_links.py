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


FACETS = {
    "status": {"draft": 2, "final": 1, "trashed": 0},
    "topics": [{"topic": "security", "count": 2}],
    "owners": [{"user_id": "u1", "name": "Alice", "count": 3}],
    "agents": [{"agent_id": "a1", "name": "Alice Bot", "count": 1}],
    "made_by_my_agents": 1,
    "my_labels": [{"tag": "board", "count": 1}],
    "total": 3,
}


def test_facets_table_lists_every_group(monkeypatch):
    monkeypatch.setattr("cli.commands.artifact.api_get", lambda path, **kw: _resp(200, FACETS))
    result = CliRunner().invoke(app, ["artifact", "facets"])
    assert result.exit_code == 0, result.output
    for needle in ("3 artifacts", "draft", "security", "Alice", "Alice Bot", "board"):
        assert needle in result.output
    assert "source: server" in result.output
