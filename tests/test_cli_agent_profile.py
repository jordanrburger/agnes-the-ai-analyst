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
