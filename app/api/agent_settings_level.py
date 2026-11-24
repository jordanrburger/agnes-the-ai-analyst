from __future__ import annotations

from typing import Any

from app.chat import approval_level
from src.agent_chat_setup.check_before import check_before_of

SWITCH = "settings_follow_approval_level"
ASK_LEVEL = "ask_level"
ASK_DEFAULT = "ask_default"
ALWAYS = "always"
CRITICAL = "critical"
BROWSER_ONLY = "browser_only"
BROWSER_ONLY_FIELDS = ("triggers",)
SCHEDULE_TERMS = ("schedule", "timezone", "prompt")


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def level_for(owner: dict[str, Any], agent_id: str) -> str:
    if not approval_level.enabled():
        return approval_level.EXCEPT_CRITICAL
    return approval_level.effective_level(str(owner.get("email") or ""), agent_id)


def _deletes_agent(values: dict[str, Any], current: dict[str, Any]) -> bool:
    return values.get("lifecycle") == "delete"


def _raises_autonomy(values: dict[str, Any], current: dict[str, Any]) -> bool:
    from app.api.agent_settings_fields import _approval_widens

    if "my_approval_level" in values and _approval_widens(
        values["my_approval_level"], current.get("my_approval_level")
    ):
        return True
    return "unattended_tools" in values and bool(
        set(values["unattended_tools"] or []) - set(current.get("unattended_tools") or [])
    )


def _shares_with_everyone(values: dict[str, Any], current: dict[str, Any]) -> bool:
    added = set(values.get("sharing") or []) - set(current.get("sharing") or [])
    return any(approval_level.is_everyone_target(ref) for ref in added)


def _removes_all_limits(values: dict[str, Any], current: dict[str, Any]) -> bool:
    return "action_policy" in values and bool(current.get("action_policy")) and not values["action_policy"]


ALWAYS_ASK_RULES = (_deletes_agent, _raises_autonomy, _shares_with_everyone, _removes_all_limits)


def always_asks(values: dict[str, Any], current: dict[str, Any]) -> bool:
    return any(rule(values, current) for rule in ALWAYS_ASK_RULES)


def _widens_one(item: dict[str, Any], held: dict[str, Any] | None) -> bool:
    if held is None:
        return True
    if any(item.get(key) != held.get(key) for key in SCHEDULE_TERMS):
        return True
    return bool(item.get("enabled")) and not held.get("enabled")


def schedules_widen(values: dict[str, Any], current: dict[str, Any]) -> bool:
    if "schedules" not in values:
        return False
    held = {item["name"]: item for item in current.get("schedules") or []}
    return any(_widens_one(item, held.get(item["name"])) for item in values["schedules"] or [])


def check_before_changes(values: dict[str, Any], current: dict[str, Any]) -> bool:
    held = current.get("check_before")
    if held is None:
        return False
    if "check_before" in values:
        return values["check_before"] != held
    if "instructions" in values:
        return check_before_of(str(values["instructions"] or "")) != held
    return False


def critical(values: dict[str, Any], current: dict[str, Any]) -> bool:
    return schedules_widen(values, current) or check_before_changes(values, current) or always_asks(values, current)


def ask_mark(owner: dict[str, Any], agent_id: str) -> str:
    from src.agent_chat_setup.switch import opens_ready

    if opens_ready() and not approval_level.level_chosen(str(owner.get("email") or ""), agent_id):
        return ASK_DEFAULT
    return ASK_LEVEL


def waits(values: dict[str, Any], current: dict[str, Any], level: str, is_critical: bool) -> str | None:
    if always_asks(values, current):
        return ALWAYS
    if any(key in values for key in BROWSER_ONLY_FIELDS):
        return BROWSER_ONLY
    if level == approval_level.EVERYTHING:
        return None
    if level == approval_level.EXCEPT_CRITICAL:
        return CRITICAL if is_critical else None
    return ASK_LEVEL


__all__ = [
    "ALWAYS",
    "ASK_DEFAULT",
    "ASK_LEVEL",
    "BROWSER_ONLY",
    "BROWSER_ONLY_FIELDS",
    "CRITICAL",
    "SWITCH",
    "always_asks",
    "ask_mark",
    "check_before_changes",
    "critical",
    "enabled",
    "level_for",
    "schedules_widen",
    "waits",
]
