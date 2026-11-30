from __future__ import annotations

import re
from pathlib import Path

import pytest
import typer

from app.api.agent_settings_changes import PLACE_FIELDS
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
    "parent_agent": "parent_agent_id",
    "unit": "unit_path",
    "backup": "backup_user_id",
}

CLI_ONLY = {
    "create": {"as_json"},
    "update": {
        "as_json",
        "clear_model",
        "clear_parent_agent",
        "clear_unit",
        "clear_backup",
        "clear_leads_unit",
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
    **{
        field: "an agent's place is set from chat with agent_settings_update, a Settings Change with Undo"
        for field in PLACE_FIELDS
    },
    "computer": "from chat the computer is chosen with agent_settings_update, a Settings Change with Undo",
    "responsibilities": "an agent's Responsibilities are proposed from chat with agent_settings_update, a Settings Change",
}

NOT_ON_CLI = {
    "created_via": "marks a web builder create",
    "sign_in_modes": "agnes agent sign-ins",
    "action_policy": "agnes agent action-policy",
    **{
        field: "set from the agent page or from chat as a Settings Change; agnes directory reads where an agent sits"
        for field in PLACE_FIELDS
    },
    "computer": "agnes agent computer assign",
    "responsibilities": "set from the agent page or from chat as a Settings Change; agnes directory reads them",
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
    "instructions_artifact": "PUT /api/v1/agents/{agent_id}/instruction-artifact",
    "channels_allowed": "PUT /api/v1/agents/{agent_slug}/allow-in-channels",
    "execution_profile": "PUT /api/v1/agents/{agent_id}/execution-profile",
    "voice": "PUT /api/v1/agents/{agent_id}/voice-settings",
    "paused": "POST /api/v1/agents/{agent_id}/pause and /resume",
    "unattended_tools": "PUT /api/v1/agents/{agent_id}/tool-approvals",
    "sharing": "PUT /api/sharing/agent/{agent_id}",
    "spending": "/api/v1/wallet/mandates, the agent's standing budget",
    "triggers": "/api/v1/agents/{slug}/triggers",
    "my_approval_level": "PUT /api/me/preferences/approval-level/agents/{agent_id}",
    "lifecycle": "duplicate, save as template and delete",
    "template_name": "names the template `lifecycle: save_as_template` saves",
    "template_description": "describes the template `lifecycle: save_as_template` saves",
    "capabilities": "POST /api/directory/me/capabilities; chat proposes them and the owner applies the Settings Change",
}

NOT_IN_CHAT = {
    "slug": "never changes after creation",
    "description": "the role line is what chat sets",
    "system_prompt": "the same column as instructions, which chat takes",
    "model": "spend control: web app or a full-surface token",
    "graph_mode": "the builder does not edit it",
    "plugins_mode": "scope modes are derived from the lists chat sets",
    "connections_mode": "scope modes are derived from the lists chat sets",
    "tables_mode": "scope modes are derived from the lists chat sets",
    "memory_mode": "scope modes are derived from the lists chat sets",
    "memory_write_mode": "a memory policy the builder does not edit",
}


def test_chat_settings_take_the_same_fields_as_the_agent_update():
    from app.api.agent_settings_changes import AGENT_FIELDS, AgentSettingsPatch
    from app.api.agent_settings_fields import SETTINGS

    chat = set(AgentSettingsPatch.model_fields)
    rest = set(UpdateAgentRequest.model_fields)
    assert chat - rest - set(CHAT_ONLY) == set(), "chat sends a field the agent update does not accept"
    assert rest - chat - set(NOT_IN_CHAT) == set(), "an agent field has no chat parameter and no recorded reason"
    assert set(AGENT_FIELDS) | set(PLACE_FIELDS) | {"responsibilities"} == chat & rest - set(SETTINGS), (
        "chat applies a field outside the agent update path or the agent's place"
    )
    assert _mcp_fields("agent_settings_update") == chat, "the MCP tool and the REST patch drifted"


BUILDER_SOURCES = ("web/src/features/agent-builder", "web/src/features/agents-list/api.ts")
BUILDER_WRITE = re.compile(r"api\.(PUT|POST|PATCH|DELETE)\(\s*['\"`]([^'\"`]+)['\"`]")

CHAT_PATH_OF_BUILDER_WRITE = {
    "PUT /api/v1/agents/{agent_id}": ("agent_settings_update", None),
    "POST /api/v1/agents": ("create_agent_from_conversation", None),
    "PUT /api/v1/agents/{agent_id}/instruction-artifact": ("agent_settings_update", "instructions_artifact"),
    "DELETE /api/v1/agents/{agent_id}/instruction-artifact": ("agent_settings_update", "instructions_artifact"),
    "POST /api/v1/agents/{agent_id}/instruction-revisions/{revision_id}/restore": (
        "agent_settings_update",
        "instructions",
    ),
    "PUT /api/v1/agents/{agent_slug}/allow-in-channels": ("agent_settings_update", "channels_allowed"),
    "PUT /api/v1/agents/{agent_id}/execution-profile": ("agent_settings_update", "execution_profile"),
    "PUT /api/v1/agents/{agent_id}/voice-settings": ("agent_settings_update", "voice"),
    "POST /api/v1/agents/{slug}/schedules": ("agent_settings_update", "schedules"),
    "PATCH /api/v1/agents/{slug}/schedules/{schedule_id}": ("agent_settings_update", "schedules"),
    "DELETE /api/v1/agents/{slug}/schedules/{schedule_id}": ("agent_settings_update", "schedules"),
    "PUT /api/v1/agents/{agent_id}/tool-approvals": ("agent_settings_update", "unattended_tools"),
    "PUT /api/sharing/{resource_type}/{resource_id}": ("agent_settings_update", "sharing"),
    "POST /api/v1/wallet/mandates": ("agent_settings_update", "spending"),
    "PATCH /api/v1/wallet/mandates/{mandate_id}": ("agent_settings_update", "spending"),
    "DELETE /api/v1/wallet/mandates/{mandate_id}": ("agent_settings_update", "spending"),
    "POST /api/v1/agents/{slug}/triggers": ("agent_settings_update", "triggers"),
    "PATCH /api/v1/agents/{slug}/triggers/{trigger_id}": ("agent_settings_update", "triggers"),
    "DELETE /api/v1/agents/{slug}/triggers/{trigger_id}": ("agent_settings_update", "triggers"),
    "POST /api/v1/agents/{slug}/triggers/{trigger_id}/rotate-secret": ("agent_secret_offer", "kind"),
    "PUT /api/me/preferences/approval-level/agents/{agent_id}": ("agent_settings_update", "my_approval_level"),
    "POST /api/v1/agents/{agent_id}/duplicate": ("agent_settings_update", "lifecycle"),
    "POST /api/v1/agents/{agent_id}/template": ("agent_settings_update", "lifecycle"),
    "DELETE /api/v1/agents/{agent_id}": ("agent_settings_update", "lifecycle"),
    "PUT /api/v1/agents/{agent_id}/credentials/{kind}/{ref}": ("agent_secret_offer", "kind"),
    "DELETE /api/v1/agents/{agent_id}/credentials/{kind}/{ref}": ("agent_secret_offer", "kind"),
    "POST /api/v1/agents/{agent_id}/tokens": ("agent_secret_offer", "kind"),
}

NOT_A_SETTING = {
    "POST /api/agents/{agent_id}/builder/engine-reply": "the builder's own conversation",
    "POST /api/agents/{agent_id}/builder/turn": "the builder's own conversation",
    "POST /api/chat/sessions": "the builder's preview chat",
    "DELETE /api/chat/sessions/{chat_id}": "the builder's preview chat",
    "POST /api/chat/uploads": "the builder's preview chat",
    "POST /api/v1/agent-runs/{run_id}/cancel": "stops one run",
    "POST /api/v1/agents/{slug}/runs/{run_id}/acknowledge": "dismisses one run",
    "POST /api/v1/agents/{slug}/schedules/{schedule_id}/runs": "starts one run of a routine",
    "PUT /api/v1/agents/{agent_id}/avatar": "the agents list, not the builder",
    "DELETE /api/v1/agents/{agent_id}/avatar": "the agents list, not the builder",
    "PUT /api/v1/agents/{agent_id}/listing": "the reader's own agents list, not a setting of the agent",
    "PATCH /api/v1/agent-templates/{template_id}": "edits a template, not an agent",
    "POST /api/v1/agent-templates/{template_id}/update-from-agent": "edits a template, not an agent",
    "DELETE /api/v1/agent-templates/{template_id}": "edits a template, not an agent",
}


def _builder_writes() -> set[str]:
    root = Path(__file__).resolve().parents[1]
    writes: set[str] = set()
    for source in BUILDER_SOURCES:
        path = root / source
        files = [path] if path.is_file() else [f for f in path.rglob("*.ts*") if ".test." not in f.name]
        for file in files:
            writes |= {f"{verb} {route}" for verb, route in BUILDER_WRITE.findall(file.read_text())}
    return writes


def test_every_builder_write_has_a_chat_path():
    writes = _builder_writes()
    assert writes, "no builder writes found; the source paths moved"
    unmapped = writes - set(CHAT_PATH_OF_BUILDER_WRITE) - set(NOT_A_SETTING)
    assert unmapped == set(), "the builder changes a setting that chat cannot change"
    for tool, field in CHAT_PATH_OF_BUILDER_WRITE.values():
        params = _mcp_fields(tool)
        assert field is None or field in params, f"{tool} has no {field} parameter"
