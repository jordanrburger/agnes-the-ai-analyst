from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from src.workflows import contracts as contract_registry
from src.workflows.validator import _values_at, iter_steps

_BINDING_REF = re.compile(r"^\$bindings\.([a-z][a-z0-9_]*)$")


@dataclass(frozen=True)
class AgentStep:
    name: str
    slug: str
    owner_ref: str | None
    profile: dict[str, Any] | None
    sandbox: dict[str, Any] | None


def binding_entry(definition: dict[str, Any], ref: str) -> tuple[str, str, dict[str, Any]] | None:
    match = _BINDING_REF.match(ref) if isinstance(ref, str) else None
    if match is None:
        return None
    entry = (definition.get("bindings") or {}).get(match.group(1))
    if not isinstance(entry, dict):
        return None
    for kind, value in entry.items():
        if kind != "owner":
            return kind, value, entry
    return None


def resolve_value(definition: dict[str, Any], value: Any) -> Any:
    if isinstance(value, str) and value.startswith("$bindings."):
        found = binding_entry(definition, value)
        return found[1] if found else None
    return value


_LOOP_ITEM = re.compile(r"^\$([a-z][a-z0-9_]*)\.(email|phone)$")
_RECIPIENTS_IN = re.compile(r"^\$([a-z][a-z0-9_]*)\.output\.recipients$")
DATA_DESTINATION_PREFIX = "data:"
RECIPIENTS_CONTRACT = "agnes.recipients"


def data_recipient_step(definition: dict[str, Any], value: Any, field: str) -> str | None:
    match = _LOOP_ITEM.match(value) if isinstance(value, str) else None
    if match is None or match.group(2) != field:
        return None
    found: str | None = None
    for _name, body in iter_steps(definition.get("do") or []):
        loop = body.get("for") if isinstance(body, dict) else None
        if not isinstance(loop, dict) or loop.get("as", "item") != match.group(1):
            continue
        source = _RECIPIENTS_IN.match(loop.get("in")) if isinstance(loop.get("in"), str) else None
        if source is None or (found is not None and found != source.group(1)):
            return None
        found = source.group(1)
    if found is None:
        return None
    body = step_body(definition, found) or {}
    return found if (body.get("call") or body.get("action")) == RECIPIENTS_CONTRACT else None


def agent_steps(definition: dict[str, Any]) -> list[AgentStep]:
    out: list[AgentStep] = []
    for name, body in iter_steps(definition.get("do") or []):
        if not isinstance(body, dict) or "agent" not in body:
            continue
        ref = body["agent"]
        owner_ref = None
        if isinstance(ref, str) and ref.startswith("$"):
            found = binding_entry(definition, ref)
            slug = found[1] if found else ""
            owner_ref = found[2].get("owner") if found else None
        else:
            slug = ref
        out.append(AgentStep(name, slug, owner_ref, body.get("profile"), body.get("sandbox")))
    return out


def call_steps(definition: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    out: list[tuple[str, str, dict[str, Any]]] = []
    for name, body in iter_steps(definition.get("do") or []):
        if isinstance(body, dict) and (body.get("call") or body.get("action")):
            out.append((name, str(body.get("call") or body.get("action")), body.get("input") or {}))
    return out


def read_tools(definition: dict[str, Any]) -> set[str]:
    tools: set[str] = set()
    for _name, body in iter_steps(definition.get("do") or []):
        if isinstance(body, dict) and "agent" in body:
            tools.update(body.get("tools") or [])
    return tools


def used_contracts(definition: dict[str, Any]) -> set[str]:
    names = {contract for _step, contract, _input in call_steps(definition)} | read_tools(definition)
    if agent_steps(definition):
        names.add("agent.start")
    return {n for n in names if contract_registry.get_contract(n) is not None}


def used_operations_by_provider(definition: dict[str, Any]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for name in used_contracts(definition):
        contract = contract_registry.get_contract(name)
        if contract is not None and contract.credential_source == "owner_connection":
            out.setdefault(contract.provider.lower(), set()).add(name)
    return out


def connection_ref(definition: dict[str, Any], provider: str) -> str:
    entry = (definition.get("bindings") or {}).get(provider)
    bound = entry.get("connection") if isinstance(entry, dict) else None
    return bound_connection_ref(bound, provider)


def bound_connection_ref(bound: Any, provider: str) -> str:
    return bound if isinstance(bound, str) and bound else provider


def owner_connections(definition: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for name in used_contracts(definition):
        contract = contract_registry.get_contract(name)
        if contract is not None and contract.credential_source == "owner_connection":
            out[contract.provider] = connection_ref(definition, contract.provider)
    return out


def step_body(definition: dict[str, Any], step: str) -> dict[str, Any] | None:
    for name, body in iter_steps(definition.get("do") or []):
        if name == step and isinstance(body, dict):
            return body
    return None


def step_contracts(definition: dict[str, Any], step: str) -> set[str]:
    body = step_body(definition, step)
    if body is None:
        return set()
    if "agent" in body:
        return {"agent.start", *(body.get("tools") or [])}
    if body.get("call") or body.get("action"):
        return {str(body.get("call") or body.get("action"))}
    return set()


def step_destinations(definition: dict[str, Any], step: str, contract_name: str) -> set[str] | None:
    body = step_body(definition, step)
    contract = contract_registry.get_contract(contract_name)
    if body is None or contract is None:
        return None
    call_input = body.get("input") or {}
    found: set[str] = set()
    for field_ in contract.destinations:
        for value in _values_at(call_input, field_.path) or []:
            data_step = data_recipient_step(definition, value, field_.binding_kinds[0])
            if data_step is not None:
                found.add(f"{DATA_DESTINATION_PREFIX}{data_step}")
                continue
            resolved = resolve_value(definition, value)
            if isinstance(resolved, str):
                found.add(resolved.strip().lower() if field_.binding_kinds == ("email",) else resolved)
    return found


def fixed_outputs_for_connection(
    definition: dict[str, Any], provider: str, operations: tuple[str, ...] | None = None
) -> dict[str, set[str]]:
    from fnmatch import fnmatchcase

    found: dict[str, set[str]] = {}
    for name, _body in iter_steps(definition.get("do") or []):
        body = step_body(definition, name) or {}
        for contract_name in step_contracts(definition, name):
            contract = contract_registry.get_contract(contract_name)
            if contract is None or contract.provider.lower() != provider.lower():
                continue
            if operations is not None and not any(fnmatchcase(contract_name, p) for p in operations):
                continue
            for field_ in contract.destinations:
                for value in _values_at(body.get("input") or {}, field_.path) or []:
                    resolved = resolve_value(definition, value)
                    if isinstance(resolved, str):
                        found.setdefault(field_.path, set()).add(resolved)
    return found


def destinations_for_connection(
    definition: dict[str, Any], provider: str, operations: tuple[str, ...] | None = None
) -> set[str]:
    from fnmatch import fnmatchcase

    found: set[str] = set()
    for name, _body in iter_steps(definition.get("do") or []):
        for contract_name in step_contracts(definition, name):
            contract = contract_registry.get_contract(contract_name)
            if operations is not None and not any(fnmatchcase(contract_name, p) for p in operations):
                continue
            if contract is not None and contract.provider.lower() == provider.lower():
                found |= step_destinations(definition, name, contract_name) or set()
    return found


def nested_steps(definition: dict[str, Any]) -> list[tuple[str, str, str]]:
    out = []
    for name, body in iter_steps(definition.get("do") or []):
        if isinstance(body, dict) and "workflow" in body:
            out.append((name, body["workflow"], body.get("digest", "")))
    return out
