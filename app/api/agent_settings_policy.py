from __future__ import annotations

from typing import Any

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


def policy_row(label: str, old: Any, new: Any) -> dict[str, Any]:
    old, new = old or {}, new or {}
    return {
        "field": "action_policy",
        "label": label,
        "added": sorted(_entry(tool_id, rules) for tool_id, rules in new.items() if old.get(tool_id) != rules),
        "removed": sorted(tool_name(tool_id) for tool_id in old if tool_id not in new),
    }


def _arguments(schema: Any) -> dict[str, Any]:
    properties = (schema or {}).get("properties") if isinstance(schema, dict) else None
    out: dict[str, Any] = {}
    for name, spec in (properties or {}).items():
        spec = spec if isinstance(spec, dict) else {}
        if isinstance(spec.get("enum"), list):
            out[name] = spec["enum"]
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
