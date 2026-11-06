from __future__ import annotations

import pytest
import typer

from app.api.agents_admin import CreateAgentRequest, UpdateAgentRequest
from app.auth.agent_management import CONTROL_FIELDS

MCP_WIRE = {"job": "instructions"}

CLI_WIRE = {
    "prompt_file": "system_prompt",
    "budget": "token_budget_monthly",
    "template": "template_entity_id",
    "plugin": "plugins",
    "connection": "connections",
    "surface": "surfaces",
}

CLI_ONLY = {
    "create": {"as_json"},
    "update": {
        "as_json",
        "clear_model",
        "clear_budget",
        "clear_knowledge",
        "clear_plugins",
        "clear_connections",
        "slug",
    },
}

NOT_ON_MCP = {
    "slug": "derived from the name; a person never types an address",
    "system_prompt": "the same column as instructions, which MCP takes",
    "status": "a new agent is ready; drafts belong to the web builder",
    "created_via": "marks a web builder create",
    **{field: "needs a full-surface credential; the connector token is stack-surface" for field in CONTROL_FIELDS},
}

NOT_ON_CLI = {
    "created_via": "marks a web builder create",
    "sign_in_modes": "agnes agent sign-ins",
    "action_policy": "agnes agent action-policy",
}

NOT_SETTABLE = {"update": {"slug"}, "create": set()}


def _mcp_fields(tool_name: str) -> set[str]:
    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http

    params = set(mcp_http.mcp._tool_manager.get_tool(tool_name).parameters["properties"])
    return {MCP_WIRE.get(name, name) for name in params} - {"agent_id"}


def _cli_fields(command: str) -> set[str]:
    from cli.commands.agent import agent_app

    params = {param.name for param in typer.main.get_command(agent_app).commands[command].params}
    return {CLI_WIRE.get(name, name) for name in params - CLI_ONLY[command]}


@pytest.mark.parametrize(
    ("model", "tool", "command"),
    [
        (CreateAgentRequest, "agent_create", "create"),
        (UpdateAgentRequest, "agent_update", "update"),
    ],
    ids=["create", "update"],
)
def test_every_agent_field_reaches_mcp_and_the_cli(model, tool, command):
    rest = set(model.model_fields) - NOT_SETTABLE[command]
    mcp = _mcp_fields(tool)
    cli = _cli_fields(command)
    assert mcp - rest == set(), "MCP sends a field the REST model does not accept"
    assert cli - rest == set(), "the CLI sends a field the REST model does not accept"
    assert rest - mcp - set(NOT_ON_MCP) == set(), "a REST field has no MCP parameter and no recorded reason"
    assert rest - cli - set(NOT_ON_CLI) == set(), "a REST field has no CLI option and no recorded reason"
    assert mcp & CONTROL_FIELDS == set(), "MCP offers a field its connector token can never set"
