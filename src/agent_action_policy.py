from __future__ import annotations

from collections.abc import Mapping
from typing import Any

MAX_TOOLS = 20
MAX_CONSTRAINTS_PER_TOOL = 10
MAX_ALLOWED_VALUES = 50
MAX_ARGUMENT_NAME = 64
MAX_STRING_VALUE = 512
MAX_SAFE_INTEGER = 2**53 - 1

ACTION_MODE_PROFILE = "agent-action"
WORKFLOW_STEP_PROFILE = "workflow-step"
CONFINED_PROFILES = (ACTION_MODE_PROFILE, WORKFLOW_STEP_PROFILE)

FIXED = "fixed"
ALLOWED = "allowed"


class InvalidActionPolicy(ValueError):
    pass


def is_action_mode_session(session: Any) -> bool:
    return getattr(session, "profile", None) in CONFINED_PROFILES


def is_workflow_step_session(session: Any) -> bool:
    return getattr(session, "profile", None) == WORKFLOW_STEP_PROFILE


def _is_scalar(value: Any) -> bool:
    if isinstance(value, bool):
        return True
    if isinstance(value, str):
        return 0 < len(value) <= MAX_STRING_VALUE
    return isinstance(value, (int, float))


def _unsafe_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and abs(value) > MAX_SAFE_INTEGER


def validate_constraints(tool_id: str, raw: Any) -> dict[str, dict[str, Any]]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise InvalidActionPolicy(f"constraints of {tool_id!r} must be an object")
    if len(raw) > MAX_CONSTRAINTS_PER_TOOL:
        raise InvalidActionPolicy(f"{tool_id!r} has more than {MAX_CONSTRAINTS_PER_TOOL} argument constraints")
    cleaned: dict[str, dict[str, Any]] = {}
    for name, rule in raw.items():
        if not isinstance(name, str) or not name or len(name) > MAX_ARGUMENT_NAME:
            raise InvalidActionPolicy(f"invalid argument name in constraints of {tool_id!r}")
        if not isinstance(rule, Mapping) or set(rule) not in ({FIXED}, {ALLOWED}):
            raise InvalidActionPolicy(
                f"constraint on {name!r} of {tool_id!r} must be exactly one of {{'{FIXED}': value}} or "
                f"{{'{ALLOWED}': [values]}}"
            )
        if FIXED in rule:
            if not _is_scalar(rule[FIXED]):
                raise InvalidActionPolicy(f"fixed value of {name!r} on {tool_id!r} must be a string, number or boolean")
            if _unsafe_integer(rule[FIXED]):
                raise InvalidActionPolicy(
                    f"fixed value of {name!r} on {tool_id!r} is an integer beyond +/-{MAX_SAFE_INTEGER}"
                )
            cleaned[name] = {FIXED: rule[FIXED]}
            continue
        values = rule[ALLOWED]
        if not isinstance(values, list) or not values or len(values) > MAX_ALLOWED_VALUES:
            raise InvalidActionPolicy(
                f"allowed values of {name!r} on {tool_id!r} must be a list of 1 to {MAX_ALLOWED_VALUES} values"
            )
        if not all(_is_scalar(v) for v in values):
            raise InvalidActionPolicy(f"allowed values of {name!r} on {tool_id!r} must be strings, numbers or booleans")
        if any(_unsafe_integer(v) for v in values):
            raise InvalidActionPolicy(
                f"allowed values of {name!r} on {tool_id!r} include an integer beyond +/-{MAX_SAFE_INTEGER}"
            )
        cleaned[name] = {ALLOWED: list(values)}
    return cleaned


def validate_policy(raw: Any) -> dict[str, dict[str, dict[str, Any]]]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise InvalidActionPolicy("action_policy must map tool ids to their argument constraints")
    if len(raw) > MAX_TOOLS:
        raise InvalidActionPolicy(f"an action policy lists at most {MAX_TOOLS} tools")
    cleaned: dict[str, dict[str, dict[str, Any]]] = {}
    for tool_id, constraints in raw.items():
        if not isinstance(tool_id, str) or not tool_id.strip():
            raise InvalidActionPolicy("tool ids must be non-empty strings")
        cleaned[tool_id] = validate_constraints(tool_id, constraints)
    return cleaned


def _same_value(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    return type(left) is type(right) and left == right


def _describe(rule: Mapping[str, Any]) -> str:
    if FIXED in rule:
        return f"must be {rule[FIXED]!r}"
    return "must be one of " + ", ".join(repr(v) for v in rule[ALLOWED])


_JSON_TYPES = {
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "integer": lambda v: (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, float) and v.is_integer()),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
}


def schema_mismatch(name: str, schema: Any, constraint: Mapping[str, Any]) -> str | None:
    if not isinstance(schema, Mapping):
        return None
    values = [constraint[FIXED]] if FIXED in constraint else list(constraint[ALLOWED])
    declared = schema.get("type")
    types = [declared] if isinstance(declared, str) else [t for t in declared or [] if isinstance(t, str)]
    if types:
        checks = [_JSON_TYPES[t] for t in types if t in _JSON_TYPES]
        if not checks:
            return f"argument {name!r} has type {'/'.join(types)} and cannot be constrained to a single value"
        for value in values:
            if not any(check(value) for check in checks):
                return f"argument {name!r} expects {'/'.join(types)}, got {value!r}"
    enum = schema.get("enum")
    if isinstance(enum, list):
        for value in values:
            if not any(_same_value(value, option) for option in enum):
                return f"argument {name!r} accepts only {', '.join(repr(o) for o in enum)}, got {value!r}"
    return None


def argument_violation(constraints: Mapping[str, Mapping[str, Any]], arguments: Mapping[str, Any]) -> str | None:
    for name, rule in constraints.items():
        if name not in arguments:
            return f"argument {name!r} is required by this agent's action policy and {_describe(rule)}"
        value = arguments[name]
        if FIXED in rule:
            if not _same_value(value, rule[FIXED]):
                return f"argument {name!r} {_describe(rule)}"
        elif not any(_same_value(value, allowed) for allowed in rule[ALLOWED]):
            return f"argument {name!r} {_describe(rule)}"
    return None
