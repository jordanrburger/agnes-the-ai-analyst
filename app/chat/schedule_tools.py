from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

MAX_SCHEDULE_TOOLS = 100
MAX_SCHEDULE_APPS = 20
APP_APPEND_TOOL = "data_app_table_append"
APP_GRANT_PREFIX = "app_append:"
APP_SOURCE = "Data app"

ALWAYS_ASKS = (
    "This action always asks a person, so a run nobody watches cannot do it.",
    "Leave this step out of the schedule, or do it yourself when the run's result arrives.",
)
UNKNOWN_TOOL = (
    "No connected tool or built-in tool of this agent has this name.",
    "Use the exact tool name from your tool list.",
)
LIVE_CHAT_ONLY = (
    "This tool works only while the person is chatting with the agent, so a run nobody watches cannot use it.",
    "Leave this step out of the schedule.",
)
AMBIGUOUS = (
    "More than one connected tool has this name, so it cannot be approved for runs nobody watches.",
    "Name the tool with its connection, as Connection.tool, or ask an admin to rename one of them.",
)
APP_UNKNOWN = (
    "No deployed hosted data app has this slug. Only a published app can take rows, not a draft or a linked app.",
    "Use the exact slug of the app, from the apps list.",
)
APP_SWITCH_OFF = (
    "Agent access to data apps is off on this instance, so a run nobody watches cannot write to an app's tables.",
    "Ask an admin to turn on Agent access to data apps, or leave this step out of the schedule.",
)
APP_HOSTED_OFF = (
    "Hosted data apps are off on this instance, so a run nobody watches cannot write to an app's tables.",
    "Ask an admin to turn on hosted data apps, or leave this step out of the schedule.",
)
APP_NOT_EDITABLE = (
    "You cannot edit this app, and only someone who can edit an app lets an agent write to its tables.",
    "Ask the app's owner to add you as a collaborator or to let this agent write to its tables, or leave this step out.",
)
LIVE_CHAT_ONLY_TOOLS = frozenset(
    {"agent_schedule_propose", "agent_schedule_list", "agent_runs", "agent_run_get", "agent_run_transcript"}
)


@dataclass
class ScheduleTools:
    names: list[str] = field(default_factory=list)
    grants: list[dict[str, Any]] = field(default_factory=list)
    blockers: list[dict[str, Any]] = field(default_factory=list)
    unchecked: bool = False
    apps: list[str] = field(default_factory=list)

    @property
    def keys(self) -> list[str]:
        return sorted({grant["key"] for grant in self.grants})


def _bare(name: str) -> str:
    text = name.strip()
    if text.startswith("mcp__") and text.count("__") >= 2:
        return text.split("__", 2)[2]
    return text


def _server(name: str) -> str | None:
    text = name.strip()
    if text.startswith("mcp__") and text.count("__") >= 2:
        return text.split("__", 2)[1]
    return None


def needs_apps(names: list[str]) -> bool:
    return any(isinstance(name, str) and _bare(name) == APP_APPEND_TOOL for name in names)


def clean_apps(apps: list[str] | None) -> list[str]:
    return list(dict.fromkeys(a.strip() for a in apps or [] if isinstance(a, str) and a.strip()))


def _frame(row: Any) -> str:
    return f"mcp__agnes__{row.source_name}.{row.name}"


def _grant(key: str, row: Any) -> dict[str, Any]:
    return {"key": key, "name": row.name, "source": row.source_name, "mutating": row.mutating}


def _blocker(name: str, source: str | None, code: str, text: tuple[str, str]) -> dict[str, Any]:
    return {"name": name, "source": source, "code": code, "message": text[0], "remedy": text[1]}


def _brand() -> str:
    from app.instance_config import get_instance_brand_short

    return get_instance_brand_short()


def _held(key: str, agent_id: str) -> bool:
    from app.chat.tool_approvals import _approved_keys

    try:
        return key in _approved_keys(agent_id)
    except Exception:
        logger.warning("schedule tools: the approval lookup for agent %s failed", agent_id, exc_info=True)
        return False


def _foundation(bare: str, result: ScheduleTools, requested: str, agent_id: str) -> bool:
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES
    from app.chat import approval_level
    from app.chat.tool_approvals import approvable_agnes_tool_names, approvable_native_foundation_tool_names

    stdio = approvable_agnes_tool_names(False)
    if bare not in FOUNDATION_TOOL_NAMES and bare not in stdio:
        return False
    if bare in LIVE_CHAT_ONLY_TOOLS:
        result.blockers.append(_blocker(requested, _brand(), "live_chat_only", LIVE_CHAT_ONLY))
    elif approval_level.is_critical(bare, None):
        result.blockers.append(_blocker(requested, _brand(), "always_asks", ALWAYS_ASKS))
    elif bare in approvable_native_foundation_tool_names() or bare in stdio:
        key = f"agnes:{bare}"
        grant = {"key": key, "name": bare, "source": _brand(), "mutating": True}
        if _held(key, agent_id):
            grant["standing"] = True
        result.grants.append(grant)
    return True


def _built_in(bare: str) -> bool:
    from app.chat.runner import ToolGate, classify_tool

    return "__" not in bare and "." not in bare and classify_tool(bare) is not ToolGate.UNKNOWN


def _connection_reads(tools: list[Any], sources: set[str], result: ScheduleTools) -> None:
    from app.chat import approval_level

    for row in tools:
        if row.source_id not in sources or row.mutating or row.code != "approval_required":
            continue
        if approval_level.is_critical(_frame(row), None):
            continue
        result.grants.append({**_grant(f"tool:{row.tool_id}", row), "implied": True, "source_id": row.source_id})


def _passthrough(row: Any, result: ScheduleTools, requested: str, agent_id: str) -> None:
    from app.chat import approval_level
    from app.chat.tool_approvals import approved_grant_key_for_frame
    from src.agent_tool_preflight import toolset_text

    if row.status == "available" and not row.asks_approval:
        standing = approved_grant_key_for_frame(_frame(row), agent_id)
        if standing is not None:
            result.grants.append({**_grant(standing, row), "standing": True})
        return
    if row.code == "approval_required":
        if approval_level.is_critical(_frame(row), None):
            result.blockers.append(_blocker(requested, row.source_name, "always_asks", ALWAYS_ASKS))
            return
        result.grants.append(_grant(f"tool:{row.tool_id}", row))
        return
    code = row.code or "unknown"
    message, remedy = (row.message, row.remedy) if row.message else toolset_text(code, row.source_name)
    result.blockers.append(_blocker(requested, row.source_name, code, (message, remedy or "")))


def _check_apps(agent_id: str, owner_user_id: str, apps: list[str], result: ScheduleTools) -> None:
    from app.auth.data_app_viewer import can_edit_data_app, can_view_data_app
    from app.instance_config import feature_enabled
    from src.data_apps import views_service
    from src.repositories import data_app_agent_access_repo, data_apps_repo

    result.apps = apps
    for slug in apps:
        if not views_service.switch_enabled():
            result.blockers.append(_blocker(slug, APP_SOURCE, "app_switch_off", APP_SWITCH_OFF))
            continue
        if not feature_enabled("data_apps", "enabled", env_var="AGNES_DATA_APPS_ENABLED", default=False):
            result.blockers.append(_blocker(slug, APP_SOURCE, "app_switch_off", APP_HOSTED_OFF))
            continue
        row = data_apps_repo().get_by_slug(slug)
        if row is None or not can_view_data_app(owner_user_id, row):
            result.blockers.append(_blocker(slug, APP_SOURCE, "app_not_found", APP_UNKNOWN))
            continue
        if views_service.unsupported_row(row) or not row.get("deployed_sha"):
            result.blockers.append(_blocker(slug, APP_SOURCE, "app_not_found", APP_UNKNOWN))
            continue
        if not can_edit_data_app(owner_user_id, row):
            result.blockers.append(_blocker(slug, APP_SOURCE, "app_not_editable", APP_NOT_EDITABLE))
            continue
        grant = {"key": f"{APP_GRANT_PREFIX}{row['id']}", "name": slug, "source": APP_SOURCE, "mutating": True}
        stored = data_app_agent_access_repo().get(str(row["id"])) or {}
        if agent_id in (stored.get("append_agent_ids") or []):
            grant["standing"] = True
        result.grants.append(grant)


def check_schedule_tools(
    agent: dict[str, Any], owner_user_id: str, names: list[str], apps: list[str] | None = None
) -> ScheduleTools:
    from app.chat.tool_approvals import (
        AGNES_MCP_SERVER,
        agnes_passthrough_matches,
        agnes_passthrough_names,
        stdio_tool_name,
    )
    from src.agent_tool_preflight import resolve_agent_toolset

    wanted = [name for name in dict.fromkeys(n.strip() for n in names if isinstance(n, str)) if name]
    result = ScheduleTools(names=wanted)
    if not wanted:
        return result
    toolset = resolve_agent_toolset(agent, evaluated_user_id=owner_user_id, surface="api", viewer="owner")
    if toolset.check != "ok":
        logger.warning("schedule tools: the tool check for agent %s answered %s", agent.get("id"), toolset.code)
        result.unchecked = True
        return result
    agent_id = str(agent["id"])
    used: set[str] = set()
    for requested in wanted:
        bare = _bare(requested)
        ambiguous = False
        if "." in bare:
            rows = [t for t in toolset.tools if bare == f"{t.source_name}.{t.name}"]
        else:
            rows = [t for t in toolset.tools if bare == t.name]
            if not rows and _server(requested) in (None, AGNES_MCP_SERVER) and not stdio_tool_name(bare):
                rows = [t for t in toolset.tools if bare in agnes_passthrough_names(t.source_name, t.name)]
                ambiguous = bool(rows) and len(agnes_passthrough_matches(bare)) > 1
        if len(rows) > 1 or ambiguous:
            result.blockers.append(_blocker(requested, None, "approval_ambiguous", AMBIGUOUS))
        elif rows:
            used.add(rows[0].source_id)
            _passthrough(rows[0], result, requested, agent_id)
        elif not _foundation(bare, result, requested, agent_id) and not _built_in(bare):
            result.blockers.append(_blocker(requested, None, "unknown_tool", UNKNOWN_TOOL))
    _connection_reads(toolset.tools, used, result)
    _check_apps(agent_id, owner_user_id, clean_apps(apps), result)
    result.grants = list({grant["key"]: grant for grant in reversed(result.grants)}.values())[::-1]
    return result
