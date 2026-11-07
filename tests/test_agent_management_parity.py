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


CHAT_ONLY = {
    "schedules": "routines live beside the agent row; the web and CLI manage them with `agnes agent schedule`",
    "timezone": "reads the clock times of `schedules`",
    "check_before": "the setup answer, saved as a line of the instructions",
}

NOT_IN_CHAT = {
    "slug": "never changes after creation",
    "description": "the role line is what chat sets",
    "system_prompt": "the same column as instructions, which chat takes",
    "status": "a chat-made agent is ready; drafts belong to the web builder",
    "model": "spend control: web app or a full-surface token",
    "token_budget_monthly": "spend control: web app or a full-surface token",
    "run_review": "review policy: web app or a full-surface token",
    "graph_mode": "an execution setting, not part of setting up an agent in chat",
    "runtime": "an execution setting, not part of setting up an agent in chat",
    "plugins_mode": "scope modes are derived from the lists chat sets",
    "connections_mode": "scope modes are derived from the lists chat sets",
    "tables_mode": "scope modes are derived from the lists chat sets",
    "memory_mode": "scope modes are derived from the lists chat sets",
    "memory_write_mode": "a memory policy, not part of setting up an agent in chat",
}


def test_chat_settings_take_the_same_fields_as_the_agent_update():
    from app.api.agent_settings_changes import AGENT_FIELDS, AgentSettingsPatch

    chat = set(AgentSettingsPatch.model_fields)
    rest = set(UpdateAgentRequest.model_fields)
    assert chat - rest - set(CHAT_ONLY) == set(), "chat sends a field the agent update does not accept"
    assert rest - chat - set(NOT_IN_CHAT) == set(), "an agent field has no chat parameter and no recorded reason"
    assert set(AGENT_FIELDS) == chat & rest, "chat applies a field outside the agent update path"
    assert _mcp_fields("agent_settings_update") == chat, "the MCP tool and the REST patch drifted"
