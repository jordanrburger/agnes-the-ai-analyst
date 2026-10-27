from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from src.workflows import contracts as contract_registry
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.canonical import canonical_json
from src.workflows.engine.executors import EffectPlan, StepContext

BINDING_REF = re.compile(r"^\$bindings\.([a-z][a-z0-9_]*)$")


def digest_of(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def contract_for(ctx: StepContext) -> contract_registry.ActionContract:
    name = ctx.body.get("call") or ctx.body.get("action") or ""
    contract = contract_registry.get_contract(name)
    if contract is None:
        raise ActionRefused(f"{name or 'this step'} has no action contract", code="unknown_contract")
    return contract


def require_switch() -> None:
    from app.instance_config import get_agent_workflows_enabled

    if not get_agent_workflows_enabled():
        raise ActionBlocked("workflows are switched off", code="feature_disabled")


def rendered_input(ctx: StepContext) -> dict[str, Any]:
    value = ctx.resolved.get("input") if isinstance(ctx.resolved, Mapping) else None
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ActionRefused("the call input must be an object", code="invalid_input")
    return dict(value)


def validate_input(
    contract: contract_registry.ActionContract,
    rendered: Mapping[str, Any],
    *,
    limits: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    known = {f.name: f for f in contract.inputs}
    unknown = sorted(set(rendered) - set(known))
    if unknown:
        raise ActionRefused(f"{contract.name} takes no input {unknown[0]!r}", code="invalid_input")
    out: dict[str, Any] = {}
    for name, spec in known.items():
        if name not in rendered or (rendered[name] is None and not spec.required):
            if spec.required:
                raise ActionRefused(f"{contract.name} needs {name!r}", code="invalid_input")
            continue
        value = rendered[name]
        if not isinstance(value, str):
            raise ActionRefused(f"{name!r} must be text", code="invalid_input")
        if "\x00" in value:
            raise ActionRefused(f"{name!r} holds a NUL character", code="invalid_input")
        if value.strip() == "":
            raise ActionRefused(f"{name!r} must not be empty", code="invalid_input")
        cap = (limits or {}).get(name)
        if cap is not None and len(value) > cap:
            raise ActionRefused(f"{name!r} is over {cap} characters", code="invalid_input")
        out[name] = value
    return out


def binding_values(bindings: Mapping[str, Mapping[str, str]], kinds: tuple[str, ...]) -> dict[str, str]:
    found: dict[str, str] = {}
    for name, body in bindings.items():
        if not isinstance(body, Mapping):
            continue
        for kind in kinds:
            value = body.get(kind)
            if isinstance(value, str) and value:
                found[name] = value
    return found


@dataclass(frozen=True)
class Destination:
    path: str
    value: str
    binding: str | None
    kind: str


def verify_destinations(
    contract: contract_registry.ActionContract, ctx: StepContext, rendered: Mapping[str, Any]
) -> list[Destination]:
    declared = ctx.body.get("input")
    raw_input: Mapping[str, Any] = declared if isinstance(declared, Mapping) else {}
    out: list[Destination] = []
    for field in contract.destinations:
        value = rendered.get(field.path)
        if not isinstance(value, str) or not value:
            raise ActionRefused(f"{contract.name} needs a {field.path}", code="destination_missing")
        raw = raw_input.get(field.path)
        match = BINDING_REF.match(raw) if isinstance(raw, str) else None
        if match is not None:
            name = match.group(1)
            bound = binding_values(ctx.bindings, field.binding_kinds).get(name)
            if bound is None or bound != value:
                raise ActionRefused(
                    f"the {field.path} no longer matches the binding {name!r} fixed at activation",
                    code="destination_changed",
                )
            out.append(Destination(field.path, value, name, field.binding_kinds[0]))
            continue
        if isinstance(raw, str) and field.allow_literal and not raw.startswith("$") and raw == value:
            out.append(Destination(field.path, value, None, field.binding_kinds[0]))
            continue
        raise ActionRefused(
            f"the {field.path} must be fixed in the workflow or taken from a binding, never from a step's output",
            code="destination_not_fixed",
        )
    return out


def find_connection(ctx: StepContext, provider: str) -> dict[str, Any]:
    from src.repositories import mcp_sources_repo

    repo = mcp_sources_repo()
    candidates: list[tuple[int, str]] = []
    for name, body in ctx.bindings.items():
        value = body.get("connection") if isinstance(body, Mapping) else None
        if isinstance(value, str) and value:
            candidates.append((0 if name == provider else 1, value))
    for _rank, value in sorted(candidates):
        source = repo.get(value) or repo.get_by_name(value)
        if source is None:
            continue
        haystack = f"{source.get('id', '')} {source.get('name', '')}".lower()
        if provider in haystack:
            if not source.get("enabled", True):
                raise ActionBlocked(f"the {provider} connection is switched off", code="connection_disabled")
            return dict(source)
    raise ActionBlocked(f"the workflow has no {provider} connection binding", code="connection_missing")


def authorize(
    ctx: StepContext,
    contract: contract_registry.ActionContract,
    *,
    operation: str | None,
    connection: str | None,
    resources: tuple[str, ...],
    content: Mapping[str, Any] | None = None,
) -> Any:
    from src.workflows.authority import Operation, authorize_operation

    destination_fields = {d.path for d in contract.destinations}
    outputs = (
        {name: (value,) for name, value in content.items() if name not in destination_fields}
        if content is not None and contract.effect == "write"
        else None
    )

    decision = authorize_operation(
        Operation(
            run_id=ctx.run_id,
            contract=contract.name,
            operation=operation,
            connection=connection,
            resources=resources,
            outputs=outputs,
            step=ctx.step_name,
        )
    )
    if not decision.allowed:
        raise ActionBlocked(decision.message or decision.code, code=decision.code)
    return decision


def evidence_for(
    ctx: StepContext,
    contract: contract_registry.ActionContract,
    content: Mapping[str, Any],
    destination: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "contract": contract.name,
        "contract_fingerprint": contract.fingerprint(),
        "activation_id": ctx.activation_id,
        "authority_epoch": ctx.authority_epoch,
        "destination": dict(destination),
        "fields": {name: digest_of(value) for name, value in sorted(content.items())},
    }


def build_plan(
    ctx: StepContext,
    contract: contract_registry.ActionContract,
    *,
    content: Mapping[str, Any],
    destination: Mapping[str, Any],
    decision: Any,
) -> EffectPlan:
    from src.workflows.approvals import approval_policy_descriptor

    payload = {"contract": contract.name, "input": dict(content)}
    return EffectPlan(
        contract_name=contract.name,
        effect=contract.effect,
        retry=contract.retry,
        payload=payload,
        destination=dict(destination),
        credential_subject_user_id=decision.credential_subject_user_id,
        consent_id=decision.consent_id,
        evidence=evidence_for(ctx, contract, content, destination),
        policy=approval_policy_descriptor(ctx.body.get("approval")),
    )
