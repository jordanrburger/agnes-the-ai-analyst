"""`agnes agent profile show|set` — CLI over
`GET|PUT /api/v1/agents/{agent_id}/execution-profile` (agent execution profile,
§E of docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md).

`set` MERGES the given flags onto the current profile before the PUT (the
route replaces), so `agnes agent profile set x --max-turns 20` does not wipe
a budget set yesterday; `--clear` starts from empty instead.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

_AGENT = {"id": "ag_1", "slug": "research", "name": "Research"}
_POLICY = {
    "allowed_templates": ["python-heavy"],
    "allowed_egress_hosts": ["github.com"],
    "max_turns_ceiling": 200,
    "tool_timeout_s_ceiling": 3600,
    "run_budget_usd_ceiling": 50.0,
}


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


def _resp(status_code=200, json_data=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = json.dumps(json_data or {})
    return r


def _profile_body(profile):
    return {"agent_id": "ag_1", "profile": profile, "effective": profile, "policy": _POLICY}


_EXISTING = {
    "sandbox_template": None,
    "egress_allow": ["github.com"],
    "max_turns": 10,
    "tool_timeout_s": None,
    "run_budget_usd": 2.0,
    "updated_by": "u1",
    "updated_at": "2026-09-23T00:00:00+00:00",
}


def _get_router(profile):
    def _get(path, **kw):
        if path == "/api/v1/agents":
            return _resp(200, {"data": [_AGENT]})
        assert path == "/api/v1/agents/ag_1/execution-profile"
        return _resp(200, _profile_body(profile))

    return _get


def test_show_renders_the_profile_and_the_ceilings():
    with patch("cli.commands.agent_profile.api_get", side_effect=_get_router(_EXISTING)):
        result = runner.invoke(app, ["agent", "profile", "show", "research"])
    assert result.exit_code == 0, result.output
    assert "max_turns" in result.output and "10" in result.output
    assert "200" in result.output  # the ceiling is shown next to the field


def test_show_without_a_profile_says_so():
    with patch("cli.commands.agent_profile.api_get", side_effect=_get_router(None)):
        result = runner.invoke(app, ["agent", "profile", "show", "research"])
    assert result.exit_code == 0, result.output
    assert "instance defaults" in result.output


def test_show_json_passes_the_body_through():
    with patch("cli.commands.agent_profile.api_get", side_effect=_get_router(_EXISTING)):
        result = runner.invoke(app, ["agent", "profile", "show", "research", "--json"])
    assert json.loads(result.output)["profile"]["max_turns"] == 10


def _show_output(policy_overrides):
    body = _profile_body(_EXISTING)
    body["policy"] = {**_POLICY, **policy_overrides}

    def _get(path, **kw):
        if path == "/api/v1/agents":
            return _resp(200, {"data": [_AGENT]})
        return _resp(200, body)

    with patch("cli.commands.agent_profile.api_get", side_effect=_get):
        return runner.invoke(app, ["agent", "profile", "show", "research"])


def test_show_explains_where_an_empty_egress_ceiling_comes_from():
    result = _show_output({"allowed_egress_hosts": []})
    assert result.exit_code == 0, result.output
    assert "instance ceiling" in result.output
    assert "agents.execution.allowed_egress_hosts" in result.output
    assert "instance.yaml" in result.output
    assert "empty" in result.output


def test_show_names_the_source_of_a_non_empty_egress_ceiling():
    result = _show_output({})
    assert "agents.execution.allowed_egress_hosts" in result.output
    assert "instance.yaml" in result.output
    assert "empty" not in result.output
    assert "github.com" in result.output


def test_show_prints_egress_pattern_warnings():
    result = _show_output({"egress_warnings": ["'10.0.0.1' looks like an IP address"]})
    assert "warning" in result.output.lower()
    assert "'10.0.0.1' looks like an IP address" in result.output


def test_set_merges_onto_the_current_profile():
    with (
        patch("cli.commands.agent_profile.api_get", side_effect=_get_router(_EXISTING)),
        patch("cli.commands.agent_profile.api_put", return_value=_resp(200, _profile_body(_EXISTING))) as put,
    ):
        result = runner.invoke(
            app, ["agent", "profile", "set", "research", "--max-turns", "20", "--tool-timeout", "300"]
        )
    assert result.exit_code == 0, result.output
    path = put.call_args.args[0]
    body = put.call_args.kwargs["json"]
    assert path == "/api/v1/agents/ag_1/execution-profile"
    # Given flags win; everything else is carried over, so nothing is wiped.
    assert body == {
        "sandbox_template": None,
        "egress_allow": ["github.com"],
        "max_turns": 20,
        "tool_timeout_s": 300,
        "run_budget_usd": 2.0,
    }


def test_repeated_egress_hosts_replace_the_list():
    with (
        patch("cli.commands.agent_profile.api_get", side_effect=_get_router(_EXISTING)),
        patch("cli.commands.agent_profile.api_put", return_value=_resp(200, _profile_body(_EXISTING))) as put,
    ):
        result = runner.invoke(
            app,
            [
                "agent", "profile", "set", "research",
                "--egress-host", "api.github.com", "--egress-host", "uploads.github.com",
                "--template", "python-heavy", "--run-budget-usd", "5",
            ],
        )  # fmt: skip
    assert result.exit_code == 0, result.output
    body = put.call_args.kwargs["json"]
    assert body["egress_allow"] == ["api.github.com", "uploads.github.com"]
    assert body["sandbox_template"] == "python-heavy"
    assert body["run_budget_usd"] == 5.0


def test_clear_sends_an_empty_profile():
    with (
        patch("cli.commands.agent_profile.api_get", side_effect=_get_router(_EXISTING)),
        patch("cli.commands.agent_profile.api_put", return_value=_resp(200, _profile_body(None))) as put,
    ):
        result = runner.invoke(app, ["agent", "profile", "set", "research", "--clear"])
    assert result.exit_code == 0, result.output
    assert put.call_args.kwargs["json"] == {
        "sandbox_template": None,
        "egress_allow": [],
        "max_turns": None,
        "tool_timeout_s": None,
        "run_budget_usd": None,
    }
    assert "instance defaults" in result.output


def test_a_ceiling_refusal_is_rendered_and_exits_non_zero():
    err = {"detail": {"code": "max_turns_above_ceiling", "message": "max_turns 500 exceeds ... 200"}}
    with (
        patch("cli.commands.agent_profile.api_get", side_effect=_get_router(_EXISTING)),
        patch("cli.commands.agent_profile.api_put", return_value=_resp(422, err)),
    ):
        result = runner.invoke(app, ["agent", "profile", "set", "research", "--max-turns", "500"])
    assert result.exit_code == 1
    assert "max_turns_above_ceiling" in result.output


def test_set_with_nothing_to_change_is_refused_locally():
    with patch("cli.commands.agent_profile.api_get", side_effect=_get_router(_EXISTING)):
        result = runner.invoke(app, ["agent", "profile", "set", "research"])
    assert result.exit_code == 2


def test_an_unknown_slug_points_at_agent_list():
    with patch("cli.commands.agent_profile.api_get", return_value=_resp(200, {"data": []})):
        result = runner.invoke(app, ["agent", "profile", "show", "nope"])
    assert result.exit_code == 1
    assert "agnes agent list" in result.output
