from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

MAX_SCHEDULE_TOOLS = 100

ALWAYS_ASKS = (
    "This action always asks a person, so a run nobody watches cannot do it.",
    "Leave this step out of the schedule, or do it yourself when the run's result arrives.",
)
UNKNOWN_TOOL = (
    "No connected tool or built-in tool of this agent has this name.",
    "Use the exact tool name from your tool list.",
)
CHECK_FAILED = (
    "The tools could not be checked right now.",
    "Try again in a moment.",
)


@dataclass
class ScheduleTools:
    grants: list[dict[str, Any]] = field(default_factory=list)
    blockers: list[dict[str, Any]] = field(default_factory=list)
    unchecked: bool = False

    @property
    def keys(self) -> list[str]:
        return sorted({grant["key"] for grant in self.grants})


def _bare(name: str) -> str:
    text = name.strip()
    if text.startswith("mcp__") and text.count("__") >= 2:
        return text.split("__", 2)[2]
    return text


def _blocker(name: str, source: str | None, code: str, text: tuple[str, str]) -> dict[str, Any]:
    return {"name": name, "source": source, "code": code, "message": text[0], "remedy": text[1]}


def _brand() -> str:
    from app.instance_config import get_instance_brand_short

    return get_instance_brand_short()


def _foundation(bare: str, result: ScheduleTools, requested: str) -> bool:
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES
    from app.chat import approval_level
    from app.chat.tool_approvals import approvable_native_foundation_tool_names

    if bare not in FOUNDATION_TOOL_NAMES:
        return False
    if approval_level.is_critical(bare, None):
        result.blockers.append(_blocker(requested, _brand(), "always_asks", ALWAYS_ASKS))
    elif bare in approvable_native_foundation_tool_names():
        result.grants.append({"key": f"agnes:{bare}", "name": bare, "source": _brand(), "mutating": True})
    return True


def _built_in(bare: str) -> bool:
    from app.chat.runner import ToolGate, classify_tool

    return "__" not in bare and "." not in bare and classify_tool(bare) is not ToolGate.UNKNOWN


def _passthrough(row: Any, result: ScheduleTools, requested: str) -> None:
    from app.chat import approval_level
    from src.agent_tool_preflight import toolset_text

    if row.status == "available" and not row.asks_approval:
        return
    if row.code == "approval_required":
        frame = f"mcp__agnes__{row.source_name}.{row.name}"
        if approval_level.is_critical(frame, None):
            result.blockers.append(_blocker(requested, row.source_name, "always_asks", ALWAYS_ASKS))
            return
        result.grants.append(
            {"key": f"tool:{row.tool_id}", "name": row.name, "source": row.source_name, "mutating": row.mutating}
        )
        return
    code = row.code or "unknown"
    message, remedy = (row.message, row.remedy) if row.message else toolset_text(code, row.source_name)
    result.blockers.append(_blocker(requested, row.source_name, code, (message, remedy or "")))


def check_schedule_tools(agent: dict[str, Any], owner_user_id: str, names: list[str]) -> ScheduleTools:
    from src.agent_tool_preflight import resolve_agent_toolset

    result = ScheduleTools()
    wanted = [name for name in dict.fromkeys(n.strip() for n in names if isinstance(n, str)) if name]
    if not wanted:
        return result
    toolset = resolve_agent_toolset(agent, evaluated_user_id=owner_user_id, surface="api", viewer="owner")
    if toolset.check != "ok":
        logger.warning("schedule tools: the tool check for agent %s answered %s", agent.get("id"), toolset.code)
        result.unchecked = True
        return result
    for requested in wanted:
        bare = _bare(requested)
        rows = [t for t in toolset.tools if bare in (t.name, f"{t.source_name}.{t.name}")]
        if rows:
            for row in rows:
                _passthrough(row, result, requested)
        elif not _foundation(bare, result, requested) and not _built_in(bare):
            result.blockers.append(_blocker(requested, None, "unknown_tool", UNKNOWN_TOOL))
    result.grants = list({grant["key"]: grant for grant in result.grants}.values())
    return result
