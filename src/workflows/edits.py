from __future__ import annotations

import copy
import re
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from src.workflows.dsl import (
    BINDING_KINDS,
    CONTROL_KEYS,
    MAX_CONTROL_DEPTH,
    MAX_DOCUMENT_DEPTH,
    NAME_PATTERN,
    RUN_VARIABLES,
    STEP_KIND_KEYS,
)
from src.workflows.validator import ValidationContext, _Walk

MAX_OPS = 500
MAX_SCOPE_NAMES = 5
INSERTABLE_KINDS = ("agent", "call", "human", "workflow", "by", "switch", "fork", "for", "rework", "do")
FIELD_PATTERN = r"^[A-Za-z0-9_-]{1,64}(\.[A-Za-z0-9_-]{1,64}){0,15}$"
LIST_PART_PATTERN = r"^(do|default|case:(0|[1-9][0-9]?))$"

_NAME = re.compile(NAME_PATTERN)
_FIELD = re.compile(FIELD_PATTERN)
_LIST_PART = re.compile(LIST_PART_PATTERN)
_NOT_SLUG = re.compile(r"[^a-z0-9]+")
_RESERVED = frozenset({"bindings", "run", "rework"})
_DEFAULT_NAMES = {
    "agent": "agent_step",
    "call": "action",
    "human": "person_step",
    "workflow": "nested_workflow",
    "by": "dedupe",
    "switch": "decision",
    "fork": "same_time",
    "for": "repeat",
    "rework": "rework_block",
    "do": "steps",
}
_STRUCTURE_KEYS = frozenset({"do", "fork"})
_KIND_KEYS = (*STEP_KIND_KEYS, *CONTROL_KEYS)
_KIND_KEY_REQUIRED = "a step keeps the key that says what it does; pick a value instead of clearing it"


def new_body(kind: str) -> dict[str, Any]:
    bodies: dict[str, dict[str, Any]] = {
        "agent": {"agent": "", "task": ""},
        "call": {"call": ""},
        "human": {"human": "", "task": ""},
        "workflow": {"workflow": "", "digest": ""},
        "by": {"by": ""},
        "switch": {"switch": [{"when": "", "do": []}, {"default": "end"}]},
        "fork": {"fork": {}},
        "for": {"for": {"in": "", "do": []}},
        "rework": {"rework": {"do": []}},
        "do": {"do": []},
    }
    return bodies[kind]


class _Skip(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class _Place:
    container: Any
    key: Any
    name: str
    body: Any
    depth: int
    case: dict[str, Any] | None = None


@dataclass
class _ListAt:
    items: list[Any] | None
    create: Callable[[], list[Any]]
    depth: int
    anchor: Any
    case: dict[str, Any] | None = None
    names: list[str] = field(default_factory=list)


def _step_lists(body: dict[str, Any]) -> Iterator[tuple[list[Any], dict[str, Any] | None]]:
    if isinstance(body.get("do"), list):
        yield body["do"], None
    switch = body.get("switch")
    if isinstance(switch, list):
        for case in switch:
            if not isinstance(case, dict):
                continue
            if isinstance(case.get("do"), list):
                yield case["do"], None
            if isinstance(case.get("default"), list):
                yield case["default"], case
    for key in ("for", "rework"):
        block = body.get(key)
        if isinstance(block, dict) and isinstance(block.get("do"), list):
            yield block["do"], None


def _walk_list(items: list[Any], depth: int, case: dict[str, Any] | None) -> Iterator[_Place]:
    for index, item in enumerate(items):
        if not isinstance(item, dict) or len(item) != 1:
            continue
        ((name, body),) = item.items()
        yield _Place(items, index, name, body, depth, case)
        yield from _walk_body(body, depth)


def _walk_body(body: Any, depth: int) -> Iterator[_Place]:
    if not isinstance(body, dict):
        return
    for items, case in _step_lists(body):
        yield from _walk_list(items, depth + 1, case)
    fork = body.get("fork")
    if isinstance(fork, dict):
        for name, branch in fork.items():
            yield _Place(fork, name, name, branch, depth + 1)
            yield from _walk_body(branch, depth + 1)


def _places(definition: dict[str, Any]) -> Iterator[_Place]:
    root = definition.get("do")
    if isinstance(root, list):
        yield from _walk_list(root, 0, None)


def step_names(definition: Any) -> list[str]:
    if not isinstance(definition, dict):
        return []
    return [place.name for place in _places(definition)]


def _find(definition: dict[str, Any], name: str) -> _Place:
    for place in _places(definition):
        if place.name == name:
            return place
    raise _Skip(f"there is no step named {name}")


def _step_body(definition: dict[str, Any], name: str) -> dict[str, Any]:
    body = _find(definition, name).body
    if not isinstance(body, dict):
        raise _Skip(f"the step {name} is not an object")
    return body


def _depth(value: Any) -> int:
    deepest = 0
    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        item, level = stack.pop()
        deepest = max(deepest, level)
        if deepest > MAX_DOCUMENT_DEPTH:
            return deepest
        if isinstance(item, dict):
            stack.extend((child, level + 1) for child in item.values())
        elif isinstance(item, list):
            stack.extend((child, level + 1) for child in item)
    return deepest


def too_deep(value: Any) -> bool:
    return _depth(value) > MAX_DOCUMENT_DEPTH


def _height(body: Any) -> int:
    return max((place.depth for place in _walk_body(body, 0)), default=0)


def _ids_within(value: Any) -> set[int]:
    found: set[int] = set()
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            found.add(id(item))
            stack.extend(item.values())
        elif isinstance(item, list):
            found.add(id(item))
            stack.extend(item)
    return found


def _taken(definition: dict[str, Any]) -> set[str]:
    taken = set(_RESERVED)
    bindings = definition.get("bindings")
    if isinstance(bindings, dict):
        taken.update(str(name) for name in bindings)
    for place in _places(definition):
        taken.add(str(place.name))
        loop = place.body.get("for") if isinstance(place.body, dict) else None
        if isinstance(loop, dict):
            variable = loop.get("as", "item")
            if isinstance(variable, str):
                taken.add(variable)
    return taken


def _slug(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = _NOT_SLUG.sub("_", folded.lower()).strip("_")
    if slug and not slug[0].isalpha():
        slug = f"step_{slug}"
    return slug[:32].rstrip("_")


def _unique(base: str, taken: set[str]) -> str:
    if base not in taken:
        return base
    number = 2
    while True:
        suffix = f"_{number}"
        candidate = base[: 32 - len(suffix)].rstrip("_") + suffix
        if candidate not in taken:
            return candidate
        number += 1


def _name_arg(op: dict[str, Any], key: str) -> str:
    value = op.get(key)
    if not isinstance(value, str) or not _NAME.match(value):
        raise _Skip(f"{key} is not a step name: lower-case letters, digits and underscores, starting with a letter")
    return value


def _optional_name(op: dict[str, Any], key: str) -> str | None:
    return None if op.get(key) is None else _name_arg(op, key)


def _kind_arg(op: dict[str, Any], key: str, default: str | None = None) -> str:
    kind = op.get(key)
    if kind is None:
        kind = default
    if kind not in INSERTABLE_KINDS:
        raise _Skip(f"{kind!r} is not a step kind: {', '.join(INSERTABLE_KINDS)}")
    return str(kind)


def _fixed_list(items: list[Any], depth: int, case: dict[str, Any] | None = None) -> _ListAt:
    return _ListAt(items, lambda: items, depth, items, case)


def _steps_of(holder: dict[str, Any]) -> list[Any]:
    if holder.get("do") is None:
        holder["do"] = []
    steps: list[Any] = holder["do"]
    return steps


def _keyed_list(holder: dict[str, Any], depth: int) -> _ListAt:
    return _ListAt(holder.get("do"), lambda: _steps_of(holder), depth, holder)


def _own_list(body: dict[str, Any], owner: str, depth: int) -> _ListAt:
    if isinstance(body.get("do"), list):
        return _fixed_list(body["do"], depth)
    for key in ("for", "rework"):
        block = body.get(key)
        if isinstance(block, dict) and (block.get("do") is None or isinstance(block.get("do"), list)):
            return _keyed_list(block, depth)
    raise _Skip(f"the step {owner} holds no steps of its own")


def _default_list(switch: list[Any], depth: int) -> _ListAt:
    found = next((case for case in switch if isinstance(case, dict) and "default" in case), None)
    if found is not None and isinstance(found["default"], list):
        return _fixed_list(found["default"], depth, found)
    case: dict[str, Any] = found if found is not None else {}

    def materialize() -> list[Any]:
        case["default"] = []
        if found is None:
            switch.append(case)
        return case["default"]

    return _ListAt(None, materialize, depth, switch, case)


def _case_list(switch: list[Any], number: int, owner: str, depth: int) -> _ListAt:
    if number >= len(switch) or not isinstance(switch[number], dict) or "default" in switch[number]:
        raise _Skip(f"the decision {owner} has no case {number}")
    case = switch[number]
    if case.get("do") is not None and not isinstance(case.get("do"), list):
        raise _Skip(f"case {number} of {owner} holds no list of steps")
    return _keyed_list(case, depth)


def _resolve_list(definition: dict[str, Any], ref: Any) -> _ListAt:
    if not isinstance(ref, dict):
        raise _Skip("a list is an object with owner and part")
    part = ref.get("part", "do")
    if not isinstance(part, str) or not _LIST_PART.match(part):
        raise _Skip("a list part is do, default or case:<number>")
    if ref.get("owner") is None:
        if part != "do":
            raise _Skip("the workflow's own steps are the list do")
        root = definition.get("do")
        if root is not None and not isinstance(root, list):
            raise _Skip("the workflow's steps are not a list")
        return _ListAt(root, lambda: _steps_of(definition), 0, definition)
    owner = _name_arg(ref, "owner")
    place = _find(definition, owner)
    if not isinstance(place.body, dict):
        raise _Skip(f"the step {owner} is not an object")
    depth = place.depth + 1
    if part == "do":
        return _own_list(place.body, owner, depth)
    switch = place.body.get("switch")
    if not isinstance(switch, list):
        raise _Skip(f"the step {owner} is not a decision")
    if part == "default":
        return _default_list(switch, depth)
    return _case_list(switch, int(part.split(":", 1)[1]), owner, depth)


def _slot(definition: dict[str, Any], slot: Any) -> tuple[_ListAt, str | None]:
    if not isinstance(slot, dict):
        raise _Skip("a slot is an object with list and after")
    target = _resolve_list(definition, slot.get("list"))
    after = _optional_name(slot, "after")
    target.names = [next(iter(item)) for item in target.items or [] if isinstance(item, dict) and len(item) == 1]
    if after is not None and after not in target.names:
        raise _Skip(f"the step {after} is not in that list")
    if target.depth > MAX_CONTROL_DEPTH:
        raise _Skip(f"steps nest at most {MAX_CONTROL_DEPTH} levels")
    return target, after


def _place_in(target: _ListAt, after: str | None, item: dict[str, Any]) -> None:
    items = target.items if target.items is not None else target.create()
    index = 0
    if after is not None:
        found = [i for i, entry in enumerate(items) if isinstance(entry, dict) and after in entry]
        index = found[0] + 1 if found else len(items)
    items.insert(index, item)


def _remove(place: _Place) -> None:
    del place.container[place.key]


def _settle(place: _Place) -> None:
    if place.case is not None and place.case.get("default") == []:
        place.case["default"] = "end"


def _field_path(op: dict[str, Any]) -> list[str]:
    value = op.get("field")
    if not isinstance(value, str) or not _FIELD.match(value):
        raise _Skip("field is a dotted path of keys such as input.channel")
    return value.split(".")


def _structural(path: list[str]) -> bool:
    head = path[0]
    if head in _STRUCTURE_KEYS:
        return True
    if head == "switch":
        return len(path) < 3 or path[2] in ("do", "default")
    if head in ("for", "rework"):
        return len(path) < 2 or path[1] == "do"
    return False


def _index(segment: str, items: list[Any], where: str) -> int:
    if not segment.isdigit() or int(segment) >= len(items):
        raise _Skip(f"{where} has no item {segment}")
    return int(segment)


def _assign(target: dict[str, Any], path: list[str], value: Any) -> None:
    node: Any = target
    trail: list[tuple[Any, Any]] = []
    for position, segment in enumerate(path[:-1]):
        if isinstance(node, list):
            index = _index(segment, node, ".".join(path[:position]))
            trail.append((node, index))
            node = node[index]
        else:
            if node.get(segment) is None:
                if value is None:
                    return
                node[segment] = {}
            trail.append((node, segment))
            node = node[segment]
        if not isinstance(node, dict | list):
            raise _Skip(f"{'.'.join(path[: position + 1])} is not an object")
    last = path[-1]
    if isinstance(node, list):
        index = _index(last, node, ".".join(path[:-1]))
        if value is None:
            del node[index]
        else:
            node[index] = value
        return
    if value is not None:
        node[last] = value
        return
    node.pop(last, None)
    for parent, key in reversed(trail):
        child = parent[key]
        if isinstance(parent, list) or not isinstance(child, dict) or child:
            break
        del parent[key]


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _keeps_kind(body: dict[str, Any], path: list[str], value: Any) -> bool:
    kinds = [key for key in _KIND_KEYS if key in body]
    if path[0] not in kinds:
        return True
    probe = {path[0]: copy.deepcopy(body[path[0]])}
    _assign(probe, path, copy.deepcopy(value))
    return not _blank(probe.get(path[0])) or any(key != path[0] and not _blank(body[key]) for key in kinds)


def _op_set(definition: dict[str, Any], op: dict[str, Any]) -> None:
    path = _field_path(op)
    step = _optional_name(op, "step")
    value = op.get("value")
    if value is not None and too_deep(value):
        raise _Skip("the value nests too deeply")
    if step is None:
        if path[0] == "do":
            raise _Skip("the workflow's steps are changed with insert, move and delete")
        _assign(definition, path, copy.deepcopy(value))
        return
    body = _step_body(definition, step)
    if _structural(path):
        raise _Skip("the steps of a step are changed with insert, move and delete")
    if not _keeps_kind(body, path, value):
        raise _Skip(_KIND_KEY_REQUIRED)
    _assign(body, path, copy.deepcopy(value))


def _op_set_binding(definition: dict[str, Any], op: dict[str, Any]) -> None:
    name = _name_arg(op, "name")
    value = op.get("value")
    if not isinstance(value, dict) or not value:
        raise _Skip("a binding is an object such as {person: name@example.com}")
    if too_deep(value):
        raise _Skip("the value nests too deeply")
    if "role" in value:
        from src.people import roles

        problem = roles.syntax_problem(value["role"])
        if problem:
            raise _Skip(
                f"{problem}. If no such role exists, bind a person ({{person: name@example.com}}) or ask who it is"
            )
    bindings = definition.get("bindings")
    if bindings is None:
        bindings = definition["bindings"] = {}
    if not isinstance(bindings, dict):
        raise _Skip("the bindings are not an object")
    bindings[name] = copy.deepcopy(value)


def _op_remove_binding(definition: dict[str, Any], op: dict[str, Any]) -> None:
    name = _name_arg(op, "name")
    bindings = definition.get("bindings")
    if not isinstance(bindings, dict) or name not in bindings:
        raise _Skip(f"there is no binding named {name}")
    del bindings[name]


def _op_insert(definition: dict[str, Any], op: dict[str, Any]) -> str:
    kind = _kind_arg(op, "kind")
    title = op.get("title")
    if title is not None and not isinstance(title, str):
        raise _Skip("a title is text")
    text = title.strip() if isinstance(title, str) else ""
    target, after = _slot(definition, op.get("slot"))
    taken = _taken(definition)
    name = _optional_name(op, "name")
    if name is not None and name in taken:
        raise _Skip(f"the name {name} is taken")
    if name is None:
        name = _unique(_slug(text) or _DEFAULT_NAMES[kind], taken | set(BINDING_KINDS))
    body = new_body(kind)
    if text:
        body = {"title": text, **body}
    _place_in(target, after, {name: body})
    return name


def _op_move(definition: dict[str, Any], op: dict[str, Any]) -> None:
    step = _name_arg(op, "step")
    place = _find(definition, step)
    target, after = _slot(definition, op.get("slot"))
    if id(target.anchor) in _ids_within(place.body):
        raise _Skip("a step cannot move into itself")
    if after == step:
        raise _Skip("a step cannot be placed after itself")
    if target.depth + _height(place.body) > MAX_CONTROL_DEPTH:
        raise _Skip(f"steps nest at most {MAX_CONTROL_DEPTH} levels")
    _remove(place)
    _place_in(target, after, {step: place.body})
    _settle(place)


def _op_delete(definition: dict[str, Any], op: dict[str, Any]) -> None:
    place = _find(definition, _name_arg(op, "step"))
    _remove(place)
    _settle(place)


def _switch_of(definition: dict[str, Any], step: str) -> list[Any]:
    switch = _step_body(definition, step).get("switch")
    if not isinstance(switch, list):
        raise _Skip(f"the step {step} is not a decision")
    return switch


def _op_add_case(definition: dict[str, Any], op: dict[str, Any]) -> None:
    switch = _switch_of(definition, _name_arg(op, "step"))
    default_at = next((i for i, case in enumerate(switch) if isinstance(case, dict) and "default" in case), len(switch))
    at = op.get("at")
    if at is None:
        at = default_at
    if not isinstance(at, int) or isinstance(at, bool) or not 0 <= at <= default_at:
        raise _Skip(f"a new case goes at a position from 0 to {default_at}")
    when = op.get("when")
    if when is not None and not isinstance(when, str | bool):
        raise _Skip("a condition is text, true or false")
    switch.insert(at, {"when": "" if when is None else when, "do": []})


def _op_remove_case(definition: dict[str, Any], op: dict[str, Any]) -> None:
    step = _name_arg(op, "step")
    switch = _switch_of(definition, step)
    index = op.get("index")
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(switch):
        raise _Skip(f"the decision {step} has no case {index}")
    del switch[index]


def _fork_of(definition: dict[str, Any], step: str) -> tuple[_Place, dict[str, Any]]:
    place = _find(definition, step)
    fork = place.body.get("fork") if isinstance(place.body, dict) else None
    if not isinstance(fork, dict):
        raise _Skip(f"the step {step} has no branches that run at the same time")
    return place, fork


def _op_add_branch(definition: dict[str, Any], op: dict[str, Any]) -> None:
    place, fork = _fork_of(definition, _name_arg(op, "step"))
    branch = _name_arg(op, "branch")
    kind = _kind_arg(op, "kind", "do")
    if branch in _taken(definition):
        raise _Skip(f"the name {branch} is taken")
    if place.depth + 1 > MAX_CONTROL_DEPTH:
        raise _Skip(f"steps nest at most {MAX_CONTROL_DEPTH} levels")
    fork[branch] = new_body(kind)


def _op_remove_branch(definition: dict[str, Any], op: dict[str, Any]) -> None:
    step = _name_arg(op, "step")
    _, fork = _fork_of(definition, step)
    branch = _name_arg(op, "branch")
    if branch not in fork:
        raise _Skip(f"the step {step} has no branch {branch}")
    del fork[branch]


_HANDLERS: dict[str, Callable[[dict[str, Any], dict[str, Any]], str | None]] = {
    "set": _op_set,
    "set_binding": _op_set_binding,
    "remove_binding": _op_remove_binding,
    "insert": _op_insert,
    "move": _op_move,
    "delete": _op_delete,
    "add_case": _op_add_case,
    "remove_case": _op_remove_case,
    "add_branch": _op_add_branch,
    "remove_branch": _op_remove_branch,
}
OPERATIONS = tuple(_HANDLERS)

SLOT_GUIDE = (
    'A slot is {"list": {"owner": <step name or null for the workflow>, "part": "do", "case:<N>" or "default"}, '
    '"after": <step name or null>}; after null puts the step first in that list.'
)
OPERATION_GUIDE: tuple[dict[str, Any], ...] = (
    {
        "op": "set",
        "fields": ["step", "field", "value"],
        "description": "Set one field of a step, or of the workflow when step is null. field is a dotted path such as "
        "title, input.channel, budget.usd or switch.0.when; value null clears it. Setting title renames a step; its "
        "name never changes.",
    },
    {
        "op": "set_binding",
        "fields": ["name", "value"],
        "description": 'Add or replace a binding; value is an object such as {"agent": "default"}, {"person": '
        '"name@example.com"} or a role address {"role": "lead:Finance"}, {"role": "manager:name@example.com"} or '
        '{"role": "responsible:<topic>"}. A role is only one of those three forms, never a job title such as CFO: '
        "when no such role exists, bind a person or ask who it is.",
    },
    {"op": "remove_binding", "fields": ["name"], "description": "Remove a binding."},
    {
        "op": "insert",
        "fields": ["slot", "kind", "title", "name"],
        "description": "Add an empty step of a kind (agent, call, human, workflow, by, switch, fork, for, rework or do) "
        "at a slot, then fill it with set. title and name are optional; a name is made from the title otherwise.",
    },
    {"op": "move", "fields": ["step", "slot"], "description": "Move a step, with everything inside it, to a slot."},
    {"op": "delete", "fields": ["step"], "description": "Remove a step and everything inside it."},
    {
        "op": "add_case",
        "fields": ["step", "when", "at"],
        "description": "Add a case to a decision; at is its position, before the default when omitted.",
    },
    {"op": "remove_case", "fields": ["step", "index"], "description": "Remove a decision's case by its position."},
    {
        "op": "add_branch",
        "fields": ["step", "branch", "kind"],
        "description": "Add a branch to a step that runs branches at the same time; kind is do when omitted.",
    },
    {"op": "remove_branch", "fields": ["step", "branch"], "description": "Remove a branch of such a step."},
)


def _apply_one(definition: Any, op: Any) -> str | None:
    if not isinstance(definition, dict):
        raise _Skip("the definition is not an object")
    if not isinstance(op, dict):
        raise _Skip("an operation is an object with op")
    name = op.get("op")
    handler = _HANDLERS.get(name) if isinstance(name, str) else None
    if handler is None:
        raise _Skip(f"unknown operation {name!r}")
    return handler(definition, op)


def case_lists(definition: Any) -> dict[str, list[Any]]:
    if not isinstance(definition, dict):
        return {}
    found: dict[str, list[Any]] = {}
    for place in _places(definition):
        switch = place.body.get("switch") if isinstance(place.body, dict) else None
        if isinstance(switch, list):
            found[place.name] = [case.get("when") if isinstance(case, dict) else None for case in switch]
    return found


def _case_owner(op: Any) -> str | None:
    if not isinstance(op, dict):
        return None
    kind = op.get("op")
    if kind in ("add_case", "remove_case") or (kind == "set" and str(op.get("field", "")).startswith("switch.")):
        step = op.get("step")
        return step if isinstance(step, str) else None
    if kind in ("insert", "move"):
        slot = op.get("slot")
        ref = slot.get("list") if isinstance(slot, dict) else None
        part = ref.get("part") if isinstance(ref, dict) else None
        owner = ref.get("owner") if isinstance(ref, dict) else None
        if isinstance(part, str) and part.startswith("case:") and isinstance(owner, str):
            return owner
    return None


def apply_edits(
    definition: Any, ops: list[Any], *, moved_cases: frozenset[str] = frozenset(), checked: int = 0
) -> tuple[Any, list[dict[str, Any]]]:
    current = copy.deepcopy(definition)
    results: list[dict[str, Any]] = []
    for index, op in enumerate(ops):
        try:
            owner = _case_owner(op) if index < checked else None
            if owner is not None and owner in moved_cases:
                raise _Skip(f"the cases of {owner} changed in a newer version; make this change again")
            name = _apply_one(current, op)
        except _Skip as skipped:
            results.append({"index": index, "applied": False, "reason": skipped.reason})
            continue
        except RecursionError:
            results.append({"index": index, "applied": False, "reason": "the definition nests too deeply"})
            continue
        entry: dict[str, Any] = {"index": index, "applied": True}
        if name is not None:
            entry["name"] = name
        results.append(entry)
    return current, results


def _fields(schema: Any) -> list[str]:
    if isinstance(schema, dict) and schema.get("type") == "object" and isinstance(schema.get("properties"), dict):
        return [str(key) for key in schema["properties"]]
    return []


class _ScopeWalk(_Walk):
    def __init__(self, definition: dict[str, Any], ctx: ValidationContext, wanted: set[str]):
        super().__init__(definition, ctx)
        self.wanted = wanted
        self.seen: dict[str, dict[str, Any]] = {}
        self.order = list(dict.fromkeys(step_names(definition)))

    def body(
        self, name: str, body: dict[str, Any], path: str, scope: set[str], control_depth: int, loop_depth: int
    ) -> dict[str, Any]:
        if name in self.wanted and name not in self.seen:
            self.seen[name] = self.snapshot(scope)
        return super().body(name, body, path, scope, control_depth, loop_depth)

    def snapshot(self, scope: set[str]) -> dict[str, Any]:
        run_input = _fields(self.run_input_schema)
        return {
            "bindings": [{"name": name, "kind": kind} for name, kind in self.bindings.items()],
            "run": [{"name": name, "fields": run_input if name == "input" else []} for name in RUN_VARIABLES],
            "steps": [
                {"name": name, "fields": _fields(self.step_schemas.get(name))}
                for name in self.order
                if name in scope and name not in self.loop_vars and name != "rework"
            ],
            "loop": [
                {"name": name, "fields": _fields(self.loop_schemas.get(name))}
                for name in sorted(scope & self.loop_vars)
            ],
            "rework": "rework" in scope,
        }


_WALK_ERRORS = (KeyError, TypeError, ValueError, AttributeError, IndexError, RecursionError)


def scopes_at(
    definition: Any, names: list[str], ctx: ValidationContext | None = None
) -> dict[str, dict[str, Any] | None]:
    wanted = {name for name in names if isinstance(name, str)}
    if not wanted or not isinstance(definition, dict) or too_deep(definition):
        return dict.fromkeys(names)
    walk = _ScopeWalk(definition, ctx or ValidationContext(), wanted)
    try:
        walk.declare_bindings(definition.get("bindings") or {})
    except _WALK_ERRORS:
        walk.bindings = {}
    trigger = definition.get("trigger")
    try:
        walk.trigger({"manual": True} if trigger == "manual" else trigger)
    except _WALK_ERRORS:
        walk.run_input_schema = None
    root = definition.get("do")
    if isinstance(root, list):
        try:
            walk.steps(root, "do", set(), 0, 0)
        except _WALK_ERRORS:
            walk.wanted = set()
    return {name: walk.seen.get(name) for name in names}


def scope_at(definition: Any, step_name: str, ctx: ValidationContext | None = None) -> dict[str, Any] | None:
    return scopes_at(definition, [step_name], ctx)[step_name]
