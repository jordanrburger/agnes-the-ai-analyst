from __future__ import annotations

from typing import Any

from src.agent_action_policy import InvalidActionPolicy, _same_value, validate_constraints
from src.repositories import tool_registry_repo

SCALAR_TYPES = ("string", "integer", "number", "boolean")


def tool_name(tool_id: str) -> str:
    tool = tool_registry_repo().get(tool_id)
    return str((tool or {}).get("exposed_name") or tool_id)


def grant_key_name(key: str) -> str:
    kind, _, ref = key.partition(":")
    if kind == "tool":
        return tool_name(ref)
    return ref or key


def _limit_shown(arg: str, rule: Any) -> str:
    if isinstance(rule, dict) and "fixed" in rule:
        return f"{arg} = {rule['fixed']}"
    if isinstance(rule, dict) and "allowed" in rule:
        return f"{arg} one of {', '.join(str(v) for v in rule['allowed'])}"
    return arg


def _entry(tool_id: str, rules: Any) -> str:
    limits = [_limit_shown(arg, rule) for arg, rule in sorted((rules or {}).items())]
    return f"{tool_name(tool_id)} ({'; '.join(limits)})" if limits else tool_name(tool_id)


def _allowed_of(rule: Any) -> list[Any] | None:
    if not isinstance(rule, dict):
        return None
    if "fixed" in rule:
        return [rule["fixed"]]
    return rule.get("allowed")


def _still_limited(old_rule: Any, new_rule: Any) -> bool:
    before, after = _allowed_of(old_rule), _allowed_of(new_rule)
    if before is None:
        return new_rule == old_rule
    return after is not None and all(any(_same_value(value, kept) for kept in before) for value in after)


def _loosened(tool_id: str, old_rules: Any, new_rules: Any) -> list[str]:
    new_rules = new_rules or {}
    return [
        f"{tool_name(tool_id)}: limit {_limit_shown(arg, rule)} {'removed' if arg not in new_rules else 'loosened'}"
        for arg, rule in sorted((old_rules or {}).items())
        if not _still_limited(rule, new_rules.get(arg))
    ]


def policy_row(label: str, old: Any, new: Any) -> dict[str, Any]:
    old, new = old or {}, new or {}
    removed = [tool_name(tool_id) for tool_id in old if tool_id not in new]
    for tool_id, rules in old.items():
        if tool_id in new:
            removed.extend(_loosened(tool_id, rules, new[tool_id]))
    return {
        "field": "action_policy",
        "label": label,
        "added": sorted(_entry(tool_id, rules) for tool_id, rules in new.items() if old.get(tool_id) != rules),
        "removed": sorted(removed),
    }


def _accepted_values(values: list[Any]) -> list[Any]:
    accepted = []
    for value in values:
        try:
            validate_constraints("", {"argument": {"allowed": [value]}})
        except InvalidActionPolicy:
            continue
        accepted.append(value)
    return accepted


def _arguments(schema: Any) -> dict[str, Any]:
    properties = (schema or {}).get("properties") if isinstance(schema, dict) else None
    out: dict[str, Any] = {}
    for name, spec in (properties or {}).items():
        spec = spec if isinstance(spec, dict) else {}
        if isinstance(spec.get("enum"), list):
            values = _accepted_values(spec["enum"])
            if values:
                out[name] = values
        elif spec.get("type") in SCALAR_TYPES:
            out[name] = spec["type"]
    return out


def action_tool_choices(agent: dict[str, Any]) -> list[dict[str, Any]]:
    from app.api.agents_admin import action_tools_of

    return [
        {
            "tool_id": tool["tool_id"],
            "name": tool["name"],
            "source": tool["source_name"],
            "changes_data": tool["mutating"],
            "usable": tool["usable_in_action_mode"],
            "arguments": _arguments(tool["input_schema"]),
        }
        for tool in action_tools_of(agent)
    ]
