from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from typing import Any

from src.workflows.contracts import REGISTRY
from src.workflows.expressions import REFERENCE_PATTERN, Reference, parse_reference

MAX_FIELDS = 50
MAX_SOURCES = 20

Scopes = tuple[tuple[str, str], ...]


def _step_kind(body: Mapping[str, Any]) -> str:
    if "agent" in body:
        return "agent"
    if "call" in body or "action" in body:
        return "action"
    if "human" in body:
        return "person"
    if "workflow" in body:
        return "workflow"
    return "other"


def _is_call(body: Any) -> bool:
    return isinstance(body, Mapping) and ("call" in body or "action" in body)


def _call_name(body: Mapping[str, Any]) -> str | None:
    name = body.get("call") or body.get("action")
    return name if isinstance(name, str) else None


def _steps(items: Any, scopes: Scopes) -> Iterator[tuple[str, Mapping[str, Any], Scopes]]:
    if not isinstance(items, list):
        return
    for item in items:
        if not isinstance(item, Mapping):
            continue
        for name, body in item.items():
            if not isinstance(body, Mapping):
                continue
            yield name, body, scopes
            yield from _children(body, scopes)


def _children(body: Mapping[str, Any], scopes: Scopes) -> Iterator[tuple[str, Mapping[str, Any], Scopes]]:
    yield from _steps(body.get("do"), scopes)
    for case in body.get("switch") or []:
        if isinstance(case, Mapping):
            yield from _steps(case.get("do"), scopes)
            yield from _steps(case.get("default"), scopes)
    fork = body.get("fork")
    if isinstance(fork, Mapping):
        for branch_name, branch in fork.items():
            if isinstance(branch, Mapping):
                yield branch_name, branch, scopes
                yield from _children(branch, scopes)
    loop = body.get("for")
    if isinstance(loop, Mapping):
        declared = loop.get("as")
        alias = declared if isinstance(declared, str) else "item"
        kind = "item" if "in" in loop else "iteration"
        yield from _steps(loop.get("do"), (*scopes, (alias, kind)))
    block = body.get("rework")
    if isinstance(block, Mapping):
        yield from _steps(block.get("do"), (*scopes, ("", "rework")))


class _Index:
    def __init__(self, definition: Mapping[str, Any]):
        self.definition = definition
        self.steps = list(_steps(definition.get("do"), ()))
        self.bodies: dict[str, Mapping[str, Any]] = {}
        for name, body, _scopes in self.steps:
            self.bodies.setdefault(name, body)
        bindings = definition.get("bindings")
        self.bindings: Mapping[str, Any] = bindings if isinstance(bindings, Mapping) else {}

    def binding_kind(self, name: str) -> str | None:
        spec = self.bindings.get(name)
        if not isinstance(spec, Mapping):
            return None
        return next((k for k in spec if k != "owner"), None)

    def source_for(self, ref: Reference, scopes: Scopes) -> dict[str, Any]:
        path = list(ref.path)
        for alias, loop_kind in reversed(scopes):
            if alias and alias == ref.root:
                return {"kind": "loop", "alias": alias, "loop": loop_kind, "path": path}
        if ref.root == "bindings" and path:
            return {"kind": "binding", "binding": path[0], "binding_kind": self.binding_kind(path[0])}
        if ref.root == "run":
            if path and path[0] == "input":
                return {"kind": "run_input", "path": path[1:]}
            return {"kind": "run", "path": path}
        if ref.root == "rework" and any(kind == "rework" for _alias, kind in scopes):
            return {"kind": "rework", "path": path}
        if ref.root in self.bodies:
            return {"kind": "step", "step": ref.root, "path": path, "producer": _step_kind(self.bodies[ref.root])}
        return {"kind": "unknown", "root": ref.root}


def _add(found: list[dict[str, Any]], seen: set[str], source: dict[str, Any]) -> None:
    key = json.dumps(source, sort_keys=True)
    if key not in seen:
        seen.add(key)
        found.append(source)


def _collect(value: Any, index: _Index, scopes: Scopes, found: list[dict[str, Any]], seen: set[str]) -> None:
    if isinstance(value, str):
        matches = list(REFERENCE_PATTERN.finditer(value))
        if not matches:
            _add(found, seen, {"kind": "fixed"})
            return
        if REFERENCE_PATTERN.fullmatch(value) is None:
            _add(found, seen, {"kind": "fixed"})
        for match in matches:
            _add(found, seen, index.source_for(parse_reference(match.group(0)), scopes))
    elif isinstance(value, Mapping):
        if not value:
            _add(found, seen, {"kind": "fixed"})
        for inner in value.values():
            _collect(inner, index, scopes, found, seen)
    elif isinstance(value, list):
        if not value:
            _add(found, seen, {"kind": "fixed"})
        for inner in value:
            _collect(inner, index, scopes, found, seen)
    else:
        _add(found, seen, {"kind": "fixed"})


def _entries(index: _Index, body: Mapping[str, Any], scopes: Scopes) -> list[dict[str, Any]]:
    given = body.get("input")
    if not isinstance(given, Mapping):
        return []
    contract = REGISTRY.get(_call_name(body) or "")
    ordered = [i.name for i in contract.inputs if i.name in given] if contract else []
    ordered += sorted(k for k in given if k not in ordered)
    entries: list[dict[str, Any]] = []
    for field in ordered:
        found: list[dict[str, Any]] = []
        _collect(given[field], index, scopes, found, set())
        entry: dict[str, Any] = {"field": field, "sources": found[:MAX_SOURCES]}
        if len(found) > MAX_SOURCES:
            entry["truncated"] = True
        entries.append(entry)
    return entries


def _cap(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(entries) <= MAX_FIELDS:
        return entries
    return [*entries[:MAX_FIELDS], {"field": "", "declared": False, "sources": [{"kind": "more_fields"}]}]


def declared_origins(definition: Mapping[str, Any], step_name: str) -> list[dict[str, Any]] | None:
    if not isinstance(definition, Mapping):
        return None
    index = _Index(definition)
    for name, body, scopes in index.steps:
        if name == step_name:
            return _cap(_entries(index, body, scopes)) if _is_call(body) else None
    return None


def console_origins(definition: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(definition, Mapping):
        return {}
    index = _Index(definition)
    found: dict[str, list[dict[str, Any]]] = {}
    for name, body, scopes in index.steps:
        if _is_call(body) and name not in found:
            found[name] = _cap(_entries(index, body, scopes))
    return found


def _added_by(key: str, in_destination: bool, sender_binding: str | None, connected: bool) -> str:
    if key == "sender" and sender_binding is not None and not in_destination:
        return "email_sender_binding"
    if key == "connection" and in_destination and connected:
        return "connection_binding"
    return "agnes"


def _connected(index: _Index, contract_name: str) -> bool:
    from src.workflows.actions.connected import PROVIDERS

    provider = PROVIDERS.get(contract_name)
    return provider is not None and index.binding_kind(provider) == "connection"


def approval_origins(
    definition: Mapping[str, Any], step_name: str, contract_name: str | None, content: Mapping[str, Any]
) -> list[dict[str, Any]] | None:
    if not isinstance(definition, Mapping) or not contract_name:
        return None
    index = _Index(definition)
    located = next(((b, s) for n, b, s in index.steps if n == step_name), None)
    if located is None or not _is_call(located[0]) or _call_name(located[0]) != contract_name:
        return None
    payload = content.get("payload")
    if not isinstance(payload, Mapping) or payload.get("contract") != contract_name:
        return None
    declared = _entries(index, located[0], located[1])
    given = payload.get("input")
    destination = content.get("destination")
    present = {
        *(given if isinstance(given, Mapping) else ()),
        *(destination if isinstance(destination, Mapping) else ()),
    }
    for entry in declared:
        entry["declared"] = True
        entry["sent"] = entry["field"] in present
    known = {e["field"] for e in declared}
    contract = REGISTRY.get(contract_name)
    sender_binding = contract.sender_binding if contract else None
    connected = _connected(index, contract_name)
    extra: list[dict[str, Any]] = []
    for key in sorted(given) if isinstance(given, Mapping) else []:
        if key not in known:
            known.add(key)
            by = _added_by(key, False, sender_binding, connected)
            extra.append({"field": key, "declared": False, "sources": [{"kind": "added", "by": by}]})
    for key in sorted(destination) if isinstance(destination, Mapping) else []:
        if key not in known:
            known.add(key)
            by = _added_by(key, True, sender_binding, connected)
            extra.append({"field": key, "declared": False, "sources": [{"kind": "added", "by": by}]})
    return _cap(declared + extra)
