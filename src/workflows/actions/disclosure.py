from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from src.workflows import contracts as contract_registry
from src.workflows import data_sources
from src.workflows import definition_view as view
from src.workflows import web_sources
from src.workflows.actions.common import Destination
from src.workflows.actions.errors import ActionBlocked
from src.workflows.engine.executors import StepContext
from src.workflows.validator import (
    ValidationContext,
    _values_at,
    iter_steps,
    nested_references,
    supported_disclosure_pairs,
    validate_definition,
)


def _stored_side(entry: Any) -> tuple[Any, Any]:
    side: Mapping[str, Any] = entry if isinstance(entry, Mapping) else {}
    return side.get("kind"), side.get("value")


def _resolved_side(definition: Mapping[str, Any], entry: Any) -> tuple[Any, Any]:
    side: Mapping[str, Any] = entry if isinstance(entry, Mapping) else {}
    value = side.get("value")
    if side.get("binding"):
        found = view.binding_entry(dict(definition), f"$bindings.{side['binding']}")
        value = found[1] if found else value
    return side.get("kind"), value


def resolved_key(definition: Mapping[str, Any], pair: Mapping[str, Any]) -> tuple[Any, Any, Any, Any]:
    return (*_resolved_side(definition, pair.get("source")), *_resolved_side(definition, pair.get("destination")))


def acknowledged_keys(acknowledgements: Any) -> set[tuple[Any, Any, Any, Any]]:
    keys: set[tuple[Any, Any, Any, Any]] = set()
    for item in acknowledgements if isinstance(acknowledgements, list) else []:
        if not isinstance(item, Mapping):
            continue
        nested = item.get("pair")
        candidate = nested if isinstance(nested, Mapping) else item
        if "source" in candidate and "destination" in candidate:
            keys.add((*_stored_side(candidate["source"]), *_stored_side(candidate["destination"])))
    return keys


def pinned_definition(ctx: StepContext) -> tuple[dict[str, Any], list[Any]]:
    from src.repositories import workflow_activations_repo, workflows_repo

    activation = workflow_activations_repo().get(ctx.activation_id)
    if activation is None:
        raise ActionBlocked("the run's activation no longer exists", code="activation_inactive")
    version = workflows_repo().get_version_by_digest(ctx.artifact_id, activation["definition_digest"])
    if version is None or not isinstance(version.get("definition"), dict):
        raise ActionBlocked("the activated version cannot be read", code="activation_inactive")
    return version["definition"], list(activation.get("acknowledgements") or [])


MAX_CHILD_DEPTH = 3
MAX_CHILD_NODES = 50
_REF = re.compile(r"^\$bindings\.([a-z][a-z0-9_]*)$")


def child_sources(definition: Mapping[str, Any]) -> list[dict[str, Any]]:
    from src.repositories import workflows_repo

    found: list[dict[str, Any]] = []
    budget = [MAX_CHILD_NODES]

    def visit(current: Mapping[str, Any], depth: int) -> None:
        for ref, digest in nested_references(dict(current)):
            budget[0] -= 1
            if depth > MAX_CHILD_DEPTH or budget[0] < 0 or not ref or not digest:
                found.append({"kind": None, "value": None})
                continue
            row = workflows_repo().get_version_by_digest(ref, digest)
            child = row.get("definition") if row else None
            if not isinstance(child, dict):
                found.append({"kind": None, "value": None})
                continue
            checked = validate_definition(child, ValidationContext())
            if not checked.valid:
                found.append({"kind": None, "value": None})
                continue
            found.extend(read_sources_of(child))
            visit(child, depth + 1)

    visit(definition, 1)
    return found


_SEND_REF = re.compile(r"^\$([a-z][a-z0-9_]*)\.output$")


def _reply_input(step_bodies: Mapping[str, Any], body: Mapping[str, Any]) -> dict[str, Any] | None:
    ref = (body.get("input") or {}).get("send")
    match = _SEND_REF.match(ref) if isinstance(ref, str) else None
    sent = step_bodies.get(match.group(1)) if match else None
    if not isinstance(sent, Mapping) or (sent.get("call") or sent.get("action")) != "email.send":
        return None
    given = sent.get("input") or {}
    return {"from": [*(given.get("to") or []), *(given.get("cc") or [])]}


def agent_data_sources(body: Mapping[str, Any], bindings: Mapping[str, Any]) -> list[dict[str, Any]]:
    data = body.get("data")
    if not isinstance(data, Mapping):
        return []
    out: list[dict[str, Any]] = []
    for table in data.get("tables") or []:
        out.append({"kind": "agnes_table", "value": table if isinstance(table, str) else None})
    for raw in data.get("collections") or []:
        match = _REF.match(raw) if isinstance(raw, str) else None
        bound = bindings.get(match.group(1)) if match is not None else None
        value = bound.get("collection") if isinstance(bound, Mapping) else None
        out.append({"kind": "collection", "value": value if isinstance(value, str) else None})
    return out


def read_sources_of(definition: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw_bindings = definition.get("bindings")
    bindings: Mapping[str, Any] = raw_bindings if isinstance(raw_bindings, Mapping) else {}
    steps = [(n, b) for n, b in iter_steps(list(definition.get("do") or [])) if isinstance(b, dict)]
    step_bodies = dict(steps)
    out: list[dict[str, Any]] = []
    for _name, body in steps:
        if "agent" in body:
            hosts = (body.get("profile") or {}).get("egress_allow") if isinstance(body.get("profile"), dict) else None
            for host in hosts if isinstance(hosts, list) else []:
                out.append({"kind": web_sources.SOURCE_KIND, "value": host if isinstance(host, str) else None})
            out.extend(agent_data_sources(body, bindings))
        names = [body.get("call") or body.get("action")] if ("call" in body or "action" in body) else []
        names += list(body.get("tools") or []) if isinstance(body.get("tools"), list) else []
        for tool in names:
            contract = contract_registry.get_contract(tool) if isinstance(tool, str) else None
            if contract is None:
                out.append({"kind": None, "value": None})
                continue
            if contract.effect != "read" or contract.source_label is None:
                continue
            if contract.name in data_sources.SQL_CONTRACTS:
                sql = (body.get("input") or {}).get("sql")
                out.extend({"kind": src["kind"], "value": src["value"]} for src in data_sources.query_sources(sql))
                continue
            field = contract.destinations[0] if contract.destinations else None
            given = _reply_input(step_bodies, body) if contract.derived_sources else body.get("input") or {}
            values = _values_at(given, field.path) if field is not None and given is not None else None
            if not values:
                out.append({"kind": contract.source_label, "value": None})
                continue
            for raw in values:
                match = _REF.match(raw) if isinstance(raw, str) else None
                value = None
                if match is not None:
                    bound = bindings.get(match.group(1))
                    if isinstance(bound, Mapping) and field is not None:
                        value = next((bound[k] for k in field.binding_kinds if k in bound), None)
                elif isinstance(raw, str) and not raw.startswith("$"):
                    value = raw
                out.append({"kind": contract.source_label, "value": value if isinstance(value, str) else None})
    return out


def enforce(ctx: StepContext, contract: contract_registry.ActionContract, destinations: list[Destination]) -> None:
    if contract.effect != "write" or contract.audience_kind is None:
        return
    definition, acknowledgements = pinned_definition(ctx)
    result = validate_definition(
        definition, ValidationContext(owner_user_id=ctx.owner_user_id, artifact_id=ctx.artifact_id)
    )
    if not result.valid:
        raise ActionBlocked("the activated definition no longer passes validation", code="disclosure_unverifiable")
    extra = child_sources(definition)
    unknown = [e for e in extra if e["kind"] is None or e["value"] is None]
    if unknown:
        raise ActionBlocked(
            "a nested workflow reads a source that cannot be identified, so what this destination may see is unknown",
            code="disclosure_blocked",
        )
    targets = {(contract.audience_kind, d.disclosed_as) for d in destinations}
    acknowledged = acknowledged_keys(acknowledgements)
    for pair in result.disclosure.get("blocked", []):
        if _resolved_side(definition, pair.get("destination")) in targets:
            raise ActionBlocked(
                "this destination would show data from a source that has no supported disclosure rule",
                code="disclosure_blocked",
            )
    for pair in result.disclosure.get("acknowledgements_required", []):
        if (
            _resolved_side(definition, pair.get("destination")) in targets
            and resolved_key(definition, pair) not in acknowledged
        ):
            raise ActionBlocked(
                "the owner has not acknowledged that this destination may see data from the source it reads",
                code="disclosure_not_acknowledged",
            )
    acknowledged_children = acknowledged
    for source in extra:
        for target in targets:
            allowed = (source["kind"], target[0]) in supported_disclosure_pairs()
            if not allowed:
                raise ActionBlocked(
                    "a nested workflow reads a source whose data this destination may not see",
                    code="disclosure_blocked",
                )
            key = (source["kind"], source["value"], target[0], target[1])
            if key not in acknowledged_children:
                raise ActionBlocked(
                    "the owner has not acknowledged that this destination may see data a nested workflow reads",
                    code="disclosure_not_acknowledged",
                )
