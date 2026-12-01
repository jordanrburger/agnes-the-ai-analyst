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
    binding: str | None = None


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


_BINDING_MENTION = re.compile(r"\$bindings\.([a-z][a-z0-9_]*)")


def referenced_bindings(definition: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    stack: list[Any] = [definition.get("do")]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            found.update(_BINDING_MENTION.findall(item))
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return found


def resolve_value(definition: dict[str, Any], value: Any) -> Any:
    if isinstance(value, str) and value.startswith("$bindings."):
        found = binding_entry(definition, value)
        return found[1] if found else None
    return value


_BINDING_NAME = re.compile(r"^\$bindings\.([a-z][a-z0-9_]*)$")
AGENT_TOOL = re.compile(r"^\$bindings\.([a-z][a-z0-9_]*)\.([A-Za-z0-9_.:-]{1,80})$")


def agent_tool_key(step: str, binding: str, tool: str) -> str:
    return f"{step}/{binding}.{tool}"


def agent_tool_reads(definition: dict[str, Any]) -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    for step, body in iter_steps(definition.get("do") or []):
        if not isinstance(body, dict) or "agent" not in body:
            continue
        for entry in body.get("tools") or []:
            match = AGENT_TOOL.match(entry) if isinstance(entry, str) else None
            if match is not None:
                out.append((step, match.group(1), match.group(2)))
    return out


_LOOP_ITEM = re.compile(r"^\$([a-z][a-z0-9_]*)\.(email|phone)$")
_RECIPIENTS_IN = re.compile(r"^\$([a-z][a-z0-9_]*)\.output\.recipients$")
DATA_DESTINATION_PREFIX = "data:"
RECIPIENTS_CONTRACT = "agnes.recipients"


def enclosing_loops(definition: dict[str, Any], step: str) -> list[dict[str, Any]] | None:
    return _loops_in_steps(definition.get("do") or [], step, [])


def _loops_in_steps(steps: Any, step: str, loops: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    for item in steps if isinstance(steps, list) else []:
        for name, body in item.items() if isinstance(item, dict) else ():
            found = _loops_in_body(name, body, step, loops)
            if found is not None:
                return found
    return None


def _loops_in_body(name: str, body: Any, step: str, loops: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    if name == step:
        return loops
    if not isinstance(body, dict):
        return None
    nested: list[tuple[Any, list[dict[str, Any]]]] = [(body.get("do"), loops)]
    for case in body.get("switch") or []:
        if isinstance(case, dict):
            nested += [(case.get("do"), loops), (case.get("default"), loops)]
    loop = body.get("for")
    if isinstance(loop, dict):
        nested.append((loop.get("do"), [*loops, loop]))
    block = body.get("rework")
    if isinstance(block, dict):
        nested.append((block.get("do"), loops))
    for steps, scope in nested:
        found = _loops_in_steps(steps, step, scope)
        if found is not None:
            return found
    branches = body.get("fork")
    for branch_name, branch in branches.items() if isinstance(branches, dict) else ():
        found = _loops_in_body(branch_name, branch, step, loops)
        if found is not None:
            return found
    return None


def data_recipient_step(definition: dict[str, Any], value: Any, field: str, step: str) -> str | None:
    match = _LOOP_ITEM.match(value) if isinstance(value, str) else None
    if match is None or match.group(2) != field:
        return None
    loops = [each for each in enclosing_loops(definition, step) or [] if each.get("as", "item") == match.group(1)]
    source_ref = loops[-1].get("in") if loops else None
    source = _RECIPIENTS_IN.match(source_ref) if isinstance(source_ref, str) else None
    if source is None:
        return None
    body = step_body(definition, source.group(1)) or {}
    return source.group(1) if (body.get("call") or body.get("action")) == RECIPIENTS_CONTRACT else None


def agent_steps(definition: dict[str, Any]) -> list[AgentStep]:
    out: list[AgentStep] = []
    for name, body in iter_steps(definition.get("do") or []):
        if not isinstance(body, dict) or "agent" not in body:
            continue
        ref = body["agent"]
        owner_ref = None
        binding = None
        if isinstance(ref, str) and ref.startswith("$"):
            found = binding_entry(definition, ref)
            slug = found[1] if found else ""
            owner_ref = found[2].get("owner") if found else None
            match = _BINDING_REF.match(ref)
            binding = match.group(1) if match else None
        else:
            slug = ref
        out.append(AgentStep(name, slug, owner_ref, body.get("profile"), body.get("sandbox"), binding))
    return out


SPENDING_CALLS = frozenset({"phone.call"})


def spending_steps(definition: dict[str, Any]) -> list[str]:
    from src.workflows.approval_policy import parse_policy

    out: list[str] = []
    for name, body in iter_steps(definition.get("do") or []):
        if not isinstance(body, dict):
            continue
        if (
            "agent" in body
            or "workflow" in body
            or str(body.get("call") or body.get("action") or "") in SPENDING_CALLS
            or any(stage.mode == "agent" for stage in parse_policy(body.get("approval")))
        ):
            out.append(name)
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


def tool_steps(definition: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    out: list[tuple[str, str, str, str]] = []
    for step, contract_name, call_input in call_steps(definition):
        if contract_name not in contract_registry.GENERIC_TOOLS:
            continue
        match = _BINDING_NAME.match(str(call_input.get("connection") or ""))
        tool = call_input.get("tool")
        if match is not None and isinstance(tool, str) and tool:
            out.append((step, match.group(1), tool, contract_name))
    return out


def effective_contract(definition: dict[str, Any], step: str | None, contract: Any) -> Any:
    from dataclasses import replace

    if contract is None or contract.name not in contract_registry.GENERIC_TOOLS or step is None:
        return contract
    for name, binding, tool, contract_name in tool_steps(definition):
        if name == step and contract_name == contract.name:
            return replace(contract, provider=binding, mcp_tool=tool)
    return contract


def used_operations_by_provider(definition: dict[str, Any]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for name in used_contracts(definition):
        contract = contract_registry.get_contract(name)
        if contract is None or contract.name in contract_registry.GENERIC_TOOLS:
            continue
        if contract.credential_source == "owner_connection":
            out.setdefault(contract.provider.lower(), set()).add(name)
    for _step, binding, _tool, contract_name in tool_steps(definition):
        out.setdefault(binding.lower(), set()).add(contract_name)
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
        if contract is None or contract.name in contract_registry.GENERIC_TOOLS:
            continue
        if contract.credential_source == "owner_connection":
            out[contract.provider] = connection_ref(definition, contract.provider)
    for _step, binding, _tool, _contract in tool_steps(definition):
        out[binding] = connection_ref(definition, binding)
    for _step, binding, _tool in agent_tool_reads(definition):
        out[binding] = connection_ref(definition, binding)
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
            data_step = data_recipient_step(definition, value, field_.binding_kinds[0], step)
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
