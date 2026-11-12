from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


def _resp(status_code, body):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = body
    resp.text = str(body)
    return resp


class TestSize:
    def test_set_size_sends_the_class(self):
        fake = _resp(
            200,
            {
                "slug": "a",
                "size": "large",
                "resources": {"memory": "4g", "cpus": 4.0},
                "redeploy_required": True,
                "redeploy_required_fields": ["size"],
            },
        )
        with patch("cli.commands.data_apps.api_patch", return_value=fake) as m:
            result = runner.invoke(app, ["app", "set", "a", "--size", "large"])
        assert result.exit_code == 0, result.output
        assert m.call_args.kwargs["json"] == {"size": "large"}
        assert "Size:         large (4g, 4 CPUs)" in result.stdout
        assert "Redeploy required" in result.stdout

    def test_unknown_size_is_refused_locally(self):
        with patch("cli.commands.data_apps.api_patch") as m:
            result = runner.invoke(app, ["app", "set", "a", "--size", "gigantic"])
        assert result.exit_code != 0
        m.assert_not_called()
        assert "xsmall" in result.output

    @pytest.mark.parametrize("flag", ["--mem-limit", "--cpus"])
    def test_raw_limit_flags_are_gone(self, flag):
        with patch("cli.commands.data_apps.api_patch") as m:
            result = runner.invoke(app, ["app", "set", "a", flag, "2"])
        assert result.exit_code != 0
        m.assert_not_called()

    def test_non_admin_gets_a_plain_sentence(self):
        fake = _resp(403, {"detail": "admin_required_for_app_size"})
        with patch("cli.commands.data_apps.api_patch", return_value=fake):
            result = runner.invoke(app, ["app", "set", "a", "--size", "large"])
        assert result.exit_code == 1
        assert "Only an Admin can set an app's size" in result.output

    def test_show_prints_the_size_line(self):
        fake = _resp(
            200,
            {"slug": "a", "name": "A", "state": "running", "url": "/x", "size": "small", "resources": {"memory": "1g", "cpus": 1.0}},
        )
        with patch("cli.commands.data_apps.api_get", return_value=fake):
            result = runner.invoke(app, ["app", "show", "a"])
        assert result.exit_code == 0, result.output
        assert "Size:        small (1g, 1 CPU)" in result.stdout

    def test_show_prints_a_custom_size(self):
        fake = _resp(
            200,
            {"slug": "a", "name": "A", "state": "running", "url": "/x", "size": "custom", "resources": {"memory": "3g", "cpus": 1.5}},
        )
        with patch("cli.commands.data_apps.api_get", return_value=fake):
            result = runner.invoke(app, ["app", "show", "a"])
        assert "Size:        custom (3g, 1.5 CPUs)" in result.stdout

    def test_create_sends_the_size(self):
        fake = _resp(201, {"slug": "a", "git_url": "/g"})
        with patch("cli.commands.data_apps.api_post", return_value=fake) as m:
            result = runner.invoke(app, ["app", "create", "a", "A", "--size", "medium"])
        assert result.exit_code == 0, result.output
        assert m.call_args.kwargs["json"]["size"] == "medium"

    def test_create_without_size_omits_it(self):
        fake = _resp(201, {"slug": "a", "git_url": "/g"})
        with patch("cli.commands.data_apps.api_post", return_value=fake) as m:
            runner.invoke(app, ["app", "create", "a", "A"])
        assert "size" not in m.call_args.kwargs["json"]


class TestSet:
    def test_sends_only_given_fields(self):
        fake = _resp(200, {"slug": "a", "idle_timeout_s": 900, "sleep_mode": "pause", "redeploy_required": False})
        with patch("cli.commands.data_apps.api_patch", return_value=fake) as m:
            result = runner.invoke(app, ["app", "set", "a", "--idle-timeout", "900", "--sleep-mode", "pause"])
        assert result.exit_code == 0, result.output
        assert m.call_args.args[0] == "/api/data-apps/a"
        assert m.call_args.kwargs["json"] == {"idle_timeout_s": 900, "sleep_mode": "pause"}

    def test_env_pairs_and_unset(self):
        fake = _resp(200, {"slug": "a", "env": "{}", "redeploy_required": True, "redeploy_required_fields": ["env"]})
        with patch("cli.commands.data_apps.api_patch", return_value=fake) as m:
            result = runner.invoke(app, ["app", "set", "a", "--env", "K=v=w", "--env", "L=1", "--unset-env", "OLD"])
        assert result.exit_code == 0, result.output
        assert m.call_args.kwargs["json"] == {"env": {"K": "v=w", "L": "1"}, "unset_env": ["OLD"]}
        assert "Redeploy required" in result.stdout

    def test_malformed_env_pair(self):
        with patch("cli.commands.data_apps.api_patch") as m:
            result = runner.invoke(app, ["app", "set", "a", "--env", "NOEQUALS"])
        assert result.exit_code == 1
        m.assert_not_called()

    def test_nothing_to_change(self):
        with patch("cli.commands.data_apps.api_patch") as m:
            result = runner.invoke(app, ["app", "set", "a"])
        assert result.exit_code == 1
        m.assert_not_called()

    def test_json_output(self):
        fake = _resp(200, {"slug": "a", "idle_timeout_s": 900})
        with patch("cli.commands.data_apps.api_patch", return_value=fake):
            result = runner.invoke(app, ["app", "set", "a", "--idle-timeout", "900", "--json"])
        assert json.loads(result.stdout)["idle_timeout_s"] == 900

    def test_server_refusal_is_friendly(self):
        fake = _resp(422, {"detail": "reserved_env_name"})
        with patch("cli.commands.data_apps.api_patch", return_value=fake):
            result = runner.invoke(app, ["app", "set", "a", "--env", "AGNES_X=1"])
        assert result.exit_code == 1
        assert "reserved" in result.output.lower()

    def test_existing_set_description_unchanged(self):
        fake = _resp(200, {"effective_description": "d"})
        with patch("cli.commands.data_apps.api_patch", return_value=fake) as m:
            result = runner.invoke(app, ["app", "set-description", "a", "d"])
        assert result.exit_code == 0
        assert m.call_args.kwargs["json"] == {"description": "d"}


class TestReadiness:
    def test_human_and_json(self):
        fake = _resp(200, {"state": "running", "ready": True})
        with patch("cli.commands.data_apps.api_get", return_value=fake) as m:
            result = runner.invoke(app, ["app", "readiness", "a"])
        assert m.call_args.args[0] == "/api/data-apps/a/readiness"
        assert "running" in result.stdout and "yes" in result.stdout
        with patch("cli.commands.data_apps.api_get", return_value=fake):
            result = runner.invoke(app, ["app", "readiness", "a", "--json"])
        assert json.loads(result.stdout) == {"state": "running", "ready": True}

    def test_not_found_hints(self):
        with patch("cli.commands.data_apps.api_get", return_value=_resp(404, {"detail": "data_app_not_found"})):
            result = runner.invoke(app, ["app", "readiness", "a"])
        assert result.exit_code == 1
        assert "agnes app list" in result.output


class TestSecrets:
    def test_ls_shows_names_only(self):
        fake = _resp(200, {"secrets": [{"name": "API_KEY", "updated_at": "2026-10-04T00:00:00+00:00"}]})
        with patch("cli.commands.data_apps.api_get", return_value=fake):
            result = runner.invoke(app, ["app", "secrets", "ls", "a"])
        assert "API_KEY" in result.stdout

    def test_ls_json(self):
        fake = _resp(200, {"secrets": []})
        with patch("cli.commands.data_apps.api_get", return_value=fake):
            result = runner.invoke(app, ["app", "secrets", "ls", "a", "--json"])
        assert json.loads(result.stdout) == {"secrets": []}

    def test_set_from_stdin_never_on_argv(self):
        fake = _resp(200, {"name": "API_KEY", "updated_at": "x", "redeploy_required": True})
        with patch("cli.commands.data_apps.api_put", return_value=fake) as m:
            result = runner.invoke(app, ["app", "secrets", "set", "a", "API_KEY", "--from-stdin"], input="s3cret\n")
        assert result.exit_code == 0, result.output
        assert m.call_args.args[0] == "/api/data-apps/a/secrets/API_KEY"
        assert m.call_args.kwargs["json"] == {"value": "s3cret"}
        assert "s3cret" not in result.output
        assert "agnes app deploy a" in result.stdout

    def test_set_hidden_prompt(self):
        fake = _resp(200, {"name": "K", "updated_at": "x", "redeploy_required": False})
        with patch("cli.commands.data_apps.api_put", return_value=fake) as m:
            result = runner.invoke(app, ["app", "secrets", "set", "a", "K"], input="typed-value\n")
        assert result.exit_code == 0, result.output
        assert m.call_args.kwargs["json"] == {"value": "typed-value"}
        assert "typed-value" not in result.output

    def test_set_has_no_value_option(self):
        result = runner.invoke(app, ["app", "secrets", "set", "a", "K", "--value", "x"])
        assert result.exit_code != 0

    def test_set_empty_value_refused(self):
        with patch("cli.commands.data_apps.api_put") as m:
            result = runner.invoke(app, ["app", "secrets", "set", "a", "K", "--from-stdin"], input="")
        assert result.exit_code == 1
        m.assert_not_called()

    def test_set_reserved_name_message(self):
        with patch("cli.commands.data_apps.api_put", return_value=_resp(422, {"detail": "reserved_secret_name"})):
            result = runner.invoke(app, ["app", "secrets", "set", "a", "AGNES_TOKEN", "--from-stdin"], input="x")
        assert result.exit_code == 1
        assert "AGNES_" in result.output

    def test_unset_confirms(self):
        fake = _resp(200, {"name": "K", "removed": True, "redeploy_required": False})
        with patch("cli.commands.data_apps.api_delete", return_value=fake) as m:
            result = runner.invoke(app, ["app", "secrets", "unset", "a", "K"], input="n\n")
            assert m.call_count == 0
            result = runner.invoke(app, ["app", "secrets", "unset", "a", "K", "--yes"])
        assert result.exit_code == 0, result.output
        assert m.call_args.args[0] == "/api/data-apps/a/secrets/K"

    def test_unset_unknown_secret_is_not_an_app_404(self):
        fake = _resp(404, {"detail": "secret_not_found"})
        with patch("cli.commands.data_apps.api_delete", return_value=fake):
            result = runner.invoke(app, ["app", "secrets", "unset", "a", "K", "--yes"])
        assert result.exit_code == 1
        assert "secrets ls" in result.output
