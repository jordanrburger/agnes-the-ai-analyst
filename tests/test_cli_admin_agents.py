from __future__ import annotations

from unittest.mock import MagicMock

from cli.commands import admin_agents
from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


def _resp(status_code: int, json_body=None) -> MagicMock:
    m = MagicMock()
    m.status_code = status_code
    m.json.return_value = json_body if json_body is not None else {}
    m.text = ""
    return m


_DONE = {
    "agent_id": "ag1",
    "owner_id": "u-cy",
    "owner_name": "Cy",
    "slug": "reviewer",
    "previous_owner_id": "u-bo",
    "revoked_tokens": 2,
    "shared_groups": 1,
}


def test_transfer_posts_the_new_owner_id(monkeypatch):
    posts = []
    monkeypatch.setattr(admin_agents, "api_post", lambda path, json: posts.append((path, json)) or _resp(200, _DONE))
    result = runner.invoke(app, ["admin", "agents", "transfer", "ag1", "--to", "u-cy"])
    assert result.exit_code == 0, result.output
    assert posts == [("/api/admin/agents/ag1/transfer-ownership", {"new_owner_user_id": "u-cy"})]
    assert "now owned by Cy" in result.output
    assert "Revoked 2 agent token(s)" in result.output


def test_transfer_resolves_an_email_to_the_users_id(monkeypatch):
    posts = []
    monkeypatch.setattr(
        admin_agents,
        "api_get",
        lambda path, params: _resp(200, [{"id": "u-cyd", "email": "cyd@x.com"}, {"id": "u-cy", "email": "cy@x.com"}]),
    )
    monkeypatch.setattr(admin_agents, "api_post", lambda path, json: posts.append(json) or _resp(200, _DONE))
    result = runner.invoke(app, ["admin", "agents", "transfer", "ag1", "--to", "CY@x.com"])
    assert result.exit_code == 0, result.output
    assert posts == [{"new_owner_user_id": "u-cy"}]
