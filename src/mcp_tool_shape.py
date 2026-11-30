"""What an MCP tool's NAME and SCHEMA say about it, in one place.

An upstream MCP server is free to publish no annotations at all, so two
questions about a tool get answered from its name and its input schema rather
than from anything it declared:

  * **Is it write-shaped?** A leading verb like ``create_`` / ``delete_`` /
    ``deploy_``. A guess, and named as one — it is used to REFUSE a nomination
    (a lister that would be invoked automatically), never to grant a tool extra
    trust. ``readOnlyHint`` deliberately plays no part: it is a tri-state, most
    servers send nothing, and registration records that as ``mutating=True``,
    so trusting it would refuse every tool on exactly the servers these
    features exist for.

  * **Can it answer a no-argument call?** A schema with ``required`` entries
    cannot, and that is a fact rather than a guess.

The definition lives here because three callers need the same answer and no two
of them may drift: ``app/api/admin_mcp.py`` (refusing a bad lister
designation, #2154), ``scripts/repair_mcp_materialize_debris.py`` (finding the
rows the old heuristic left behind, #2251), and
``app/web/static/js/components/linked_apps_panel.js``, which cannot import
Python and carries the same list as ``WRITE_VERB`` — the client ranks with it
and the server refuses with it, so a UI that nominated what the endpoint then
rejected would be the drift this module exists to prevent.
``tests/test_mcp_tool_shape.py`` pins the two lists to each other.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any, Dict, List, Optional

#: Verbs that make a tool name write-shaped. Kept character-for-character in
#: step with ``WRITE_VERB`` in
#: ``app/web/static/js/components/linked_apps_panel.js``.
WRITE_VERB = re.compile(
    r"^(create|delete|remove|drop|deploy|modify|update|patch|set|add|put|post|write|"
    r"rename|move|copy|start|stop|restart|enable|disable|install|uninstall|run|"
    r"execute|trigger|publish|unpublish|share|revoke|grant|import|upload)(_|$)"
)


def is_write_shaped(name: str) -> bool:
    """Does ``name`` lead with a verb that changes things upstream?

    A judgment about a string, not a fact about the tool: a server may well
    publish a read-only ``run_report``. Use it to refuse an automatic
    invocation, never to permit one.
    """
    return bool(WRITE_VERB.match(str(name or "").lower()))


def required_arguments(input_schema: Optional[Dict[str, Any]]) -> List[str]:
    """The arguments ``input_schema`` demands, or ``[]``.

    Tolerant on purpose — the schema is upstream JSON that reached us through a
    registry column, so a non-dict schema or a ``required`` that is not a list
    of strings is treated as "demands nothing" rather than raised on.
    """
    if not isinstance(input_schema, dict):
        return []
    required = input_schema.get("required")
    if not isinstance(required, list):
        return []
    return [str(r) for r in required if isinstance(r, (str, int, float))]


def tool_name(tool: Optional[Dict[str, Any]]) -> str:
    """The upstream name of a ``tool_registry`` row, falling back to the
    exposed one. ``original_name`` is what the server was asked for, so it is
    what a name-shape question is about."""
    if not tool:
        return ""
    return str(tool.get("original_name") or tool.get("exposed_name") or "")


def input_schema_problem(schema: Any) -> Optional[str]:
    if not isinstance(schema, dict):
        return "input_schema must be a JSON object"
    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        return "input_schema `properties` must be an object"
    for name, spec in properties.items():
        if name.startswith("__"):
            return f"input_schema property {name!r} is reserved: names starting with '__' are not allowed"
        if not isinstance(spec, (dict, bool)):
            return f"input_schema property {name!r} must be an object"
    required = schema.get("required", [])
    if not isinstance(required, list) or not all(isinstance(r, str) for r in required):
        return "input_schema `required` must be a list of strings"
    missing = [r for r in required if r not in properties]
    if missing:
        return f"input_schema `required` names {', '.join(map(repr, missing))}, which is not in `properties`"
    return None


_PASSTHROUGH_NAME = re.compile(r"[A-Za-z0-9_-]+")
_NOT_IN_PASSTHROUGH_NAME = re.compile(r"[^A-Za-z0-9_-]")


def passthrough_name_problem(name: Any) -> Optional[str]:
    if isinstance(name, str) and _PASSTHROUGH_NAME.fullmatch(name):
        return None
    return (
        f"exposed_name {name!r} of a passthrough tool may only contain letters, digits, '_' and '-', "
        "because chat models do not accept other characters in a tool name"
    )


def passthrough_name(*parts: str) -> str:
    return "_".join(_NOT_IN_PASSTHROUGH_NAME.sub("_", part) for part in parts if part)


_TOOL_NAME_MAX = 64


def numbered_name(base: str, number: int) -> str:
    suffix = f"_{number}"
    return f"{base[: _TOOL_NAME_MAX - len(suffix)]}{suffix}"


def passthrough_renames(
    rows: Iterable[tuple[str, str]], is_reserved: Callable[[str], bool] = lambda _name: False
) -> Dict[str, str]:
    listed = list(rows)
    taken = {name for _tool_id, name in listed}
    renames: Dict[str, str] = {}
    for tool_id, name in listed:
        if passthrough_name_problem(name) is None:
            continue
        base = passthrough_name(name) or "tool"
        candidate, number = base, 2
        while candidate in taken or is_reserved(candidate):
            candidate, number = numbered_name(base, number), number + 1
        taken.add(candidate)
        renames[tool_id] = candidate
    return renames


OPEN_ARGUMENTS_SCHEMA: dict[str, Any] = {"type": "object", "additionalProperties": True}


def passthrough_schema_problem(schema: Any) -> Optional[str]:
    if schema is None:
        return None
    return input_schema_problem(schema)


def transport_schema_problem(schema: Any) -> Optional[str]:
    if schema is None:
        return None
    if not isinstance(schema, dict):
        return "input_schema must be a JSON object"
    properties = schema.get("properties")
    if properties is not None and not isinstance(properties, dict):
        return "input_schema `properties` must be an object"
    required = schema.get("required")
    if required is not None and not (isinstance(required, list) and all(isinstance(n, str) for n in required)):
        return "input_schema `required` must be a list of strings"
    return None


def transport_schema_code(schema: Any) -> Optional[str]:
    if transport_schema_problem(schema):
        return "schema_invalid"
    if not isinstance(schema, dict):
        return None
    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    if any(str(name).startswith("_") for name in properties):
        return "schema_unsupported"
    if any(name not in properties for name in required):
        return "schema_unsupported"
    return None
