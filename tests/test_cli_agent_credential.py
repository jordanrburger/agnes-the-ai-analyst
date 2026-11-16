"""CLI tests for `agnes agent credential` — the agent credential vault (§A).

Same HTTP-mocking shape as ``tests/test_cli_agent.py``: patch
``cli.commands.agent.api_*`` and assert method/path/payload + rendering. The
value must travel in the request body only — never echoed back.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

_SECRET = "tok-value-never-echoed"


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


def _resp(status_code=200, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = text
    return r


def _agents():
    return _resp(200, {"data": [{"id": "ag_1", "slug": "coder", "name": "Coder"}]})


_ROWS = [
    {
        "kind": "mcp_source",
        "ref": "src_lin",
        "label": "tickets",
        "config": {},
        "updated_at": "2026-09-23T10:00:00+00:00",
        "updated_by": "u1",
    },
    {
        "kind": "git",
        "ref": "github.com",
        "label": "github.com",
        "config": {"allowed_repos": ["acme/app"]},
        "updated_at": "2026-09-23T11:00:00+00:00",
        "updated_by": "u1",
    },
]


class TestList:
    def test_text(self):
        with patch("cli.commands.agent.api_get", side_effect=[_agents(), _resp(200, {"data": _ROWS})]) as m:
            result = runner.invoke(app, ["agent", "credential", "list", "coder"])
        assert result.exit_code == 0, result.output
        assert m.call_args_list[1].args[0] == "/api/v1/agents/ag_1/credentials"
        assert "src_lin" in result.output and "tickets" in result.output
        assert "github.com" in result.output and "acme/app" in result.output

    def test_json(self):
        with patch("cli.commands.agent.api_get", side_effect=[_agents(), _resp(200, {"data": _ROWS})]):
            result = runner.invoke(app, ["agent", "credential", "list", "coder", "--json"])
        assert result.exit_code == 0
        assert json.loads(result.output)[1]["config"] == {"allowed_repos": ["acme/app"]}

    def test_empty(self):
        with patch("cli.commands.agent.api_get", side_effect=[_agents(), _resp(200, {"data": []})]):
            result = runner.invoke(app, ["agent", "credential", "list", "coder"])
        assert result.exit_code == 0
        assert "agnes agent credential set" in result.output


class TestSet:
    def test_mcp_source_from_stdin(self):
        with (
            patch("cli.commands.agent.api_get", return_value=_agents()),
            patch("cli.commands.agent.api_put", return_value=_resp(204)) as put,
        ):
            result = runner.invoke(
                app, ["agent", "credential", "set", "coder", "--mcp-source", "src_lin"], input=_SECRET + "\n"
            )
        assert result.exit_code == 0, result.output
        assert put.call_args.args[0] == "/api/v1/agents/ag_1/credentials/mcp_source/src_lin"
        assert put.call_args.kwargs["json"] == {"value": _SECRET}
        assert _SECRET not in result.output

    def test_git_host_with_repos(self):
        with (
            patch("cli.commands.agent.api_get", return_value=_agents()),
            patch("cli.commands.agent.api_put", return_value=_resp(204)) as put,
        ):
            result = runner.invoke(
                app,
                [
                    "agent",
                    "credential",
                    "set",
                    "coder",
                    "--git-host",
                    "github.com",
                    "--allow-repo",
                    "acme/app",
                    "--allow-repo",
                    "acme/*",
                    "--value",
                    _SECRET,
                ],
            )
        assert result.exit_code == 0, result.output
        assert put.call_args.args[0] == "/api/v1/agents/ag_1/credentials/git/github.com"
        assert put.call_args.kwargs["json"] == {
            "value": _SECRET,
            "config": {"allowed_repos": ["acme/app", "acme/*"]},
        }
        assert _SECRET not in result.output

    def test_git_host_as_github_app_reads_the_key_file(self, tmp_path):
        key = tmp_path / "app.pem"
        key.write_text(_SECRET)
        base = ["agent", "credential", "set", "coder", "--git-host", "github.com", "--allow-repo", "acme/app"]
        app_args = ["--github-app-id", "123456", "--github-app-installation-id", "789", "--private-key-file", str(key)]
        with (
            patch("cli.commands.agent.api_get", return_value=_agents()),
            patch("cli.commands.agent.api_put", return_value=_resp(204)) as put,
        ):
            result = runner.invoke(app, base + app_args)
            partial = runner.invoke(app, base + app_args[:2])
        assert result.exit_code == 0, result.output
        assert put.call_count == 1
        assert put.call_args.kwargs["json"] == {
            "value": _SECRET,
            "config": {"allowed_repos": ["acme/app"], "github_app": {"app_id": "123456", "installation_id": 789}},
        }
        assert _SECRET not in result.output
        assert partial.exit_code == 2

    @pytest.mark.parametrize(
        "args",
        [
            ["--value", "x"],  # no target
            ["--mcp-source", "s", "--git-host", "github.com", "--value", "x"],  # two targets
            ["--git-host", "github.com", "--value", "x"],  # git without repos
            ["--mcp-source", "s", "--allow-repo", "a/b", "--value", "x"],  # repos on an mcp binding
        ],
    )
    def test_bad_flag_combinations_exit_2_without_calling(self, args):
        with (
            patch("cli.commands.agent.api_get", return_value=_agents()),
            patch("cli.commands.agent.api_put") as put,
        ):
            result = runner.invoke(app, ["agent", "credential", "set", "coder", *args])
        assert result.exit_code == 2, result.output
        put.assert_not_called()

    def test_empty_value_is_refused(self):
        with (
            patch("cli.commands.agent.api_get", return_value=_agents()),
            patch("cli.commands.agent.api_put") as put,
        ):
            result = runner.invoke(app, ["agent", "credential", "set", "coder", "--mcp-source", "s"], input="\n")
        assert result.exit_code == 2
        put.assert_not_called()

    def test_server_error_renders(self):
        body = {"detail": {"code": "oauth_source_not_supported", "message": "nope"}}
        with (
            patch("cli.commands.agent.api_get", return_value=_agents()),
            patch("cli.commands.agent.api_put", return_value=_resp(409, body)),
        ):
            result = runner.invoke(
                app, ["agent", "credential", "set", "coder", "--mcp-source", "s", "--value", _SECRET]
            )
        assert result.exit_code == 1
        assert "oauth_source_not_supported" in result.output


class TestRemove:
    def test_mcp_source(self):
        with (
            patch("cli.commands.agent.api_get", return_value=_agents()),
            patch("cli.commands.agent.api_delete", return_value=_resp(204)) as d,
        ):
            result = runner.invoke(app, ["agent", "credential", "remove", "coder", "--mcp-source", "src_lin", "-y"])
        assert result.exit_code == 0, result.output
        assert d.call_args.args[0] == "/api/v1/agents/ag_1/credentials/mcp_source/src_lin"

    def test_git_host(self):
        with (
            patch("cli.commands.agent.api_get", return_value=_agents()),
            patch("cli.commands.agent.api_delete", return_value=_resp(204)) as d,
        ):
            result = runner.invoke(app, ["agent", "credential", "remove", "coder", "--git-host", "github.com", "-y"])
        assert result.exit_code == 0, result.output
        assert d.call_args.args[0] == "/api/v1/agents/ag_1/credentials/git/github.com"

    def test_needs_exactly_one_target(self):
        with patch("cli.commands.agent.api_delete") as d:
            result = runner.invoke(app, ["agent", "credential", "remove", "coder", "-y"])
        assert result.exit_code == 2
        d.assert_not_called()
