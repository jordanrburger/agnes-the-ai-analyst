from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from src.workflows import contracts as contract_registry
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.canonical import canonical_json
from src.workflows.engine.executors import EffectPlan, StepContext
from src.workflows.engine.status import deadline_after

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
    from app.instance_config import get_agent_workflows_works

    if not get_agent_workflows_works():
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
        value = rendered.get(name)
        if not spec.required and (value is None or (isinstance(value, str) and value.strip() == "")):
            continue
        if name not in rendered or value is None:
            raise ActionRefused(f"{contract.name} needs {name!r}", code="invalid_input")
        if spec.schema == "integer":
            cap = (limits or {}).get(name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1 or (cap is not None and value > cap):
                bound = f" between 1 and {cap}" if cap is not None else " of at least 1"
                raise ActionRefused(f"{name!r} must be a whole number{bound}", code="invalid_input")
            out[name] = value
            continue
        if spec.schema == "object":
            if not isinstance(value, Mapping):
                raise ActionRefused(f"{name!r} must be an object", code="invalid_input")
            out[name] = dict(value)
            continue
        if spec.schema == "string_list":
            cap = (limits or {}).get(name)
            if (
                not isinstance(value, list)
                or not value
                or (cap is not None and len(value) > cap)
                or not all(isinstance(item, str) and item.strip() and "\x00" not in item for item in value)
            ):
                bound = f" of at most {cap}" if cap is not None else ""
                raise ActionRefused(f"{name!r} must be a list{bound} of text values", code="invalid_input")
            out[name] = list(value)
            continue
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


def data_recipient(ctx: StepContext, raw: Any, field: str, value: str) -> str | None:
    if not isinstance(raw, str) or not raw.startswith("$"):
        return None
    from src.workflows.actions.recipients import approved_addresses

    found = approved_addresses(ctx, raw, field)
    if found is None:
        return None
    step, addresses = found
    if value.strip().lower() not in {a.lower() for a in addresses}:
        raise ActionRefused(
            f"{value} is not on the recipient list a person approved in step {step}", code="recipient_not_approved"
        )
    return step


def binding_value(bindings: Mapping[str, Mapping[str, str]], name: str, kinds: tuple[str, ...]) -> str | None:
    body = bindings.get(name)
    if not isinstance(body, Mapping) or body.get("kind") not in kinds:
        return None
    value = body.get("value")
    return value if isinstance(value, str) and value else None


@dataclass(frozen=True)
class Destination:
    path: str
    value: str
    binding: str | None
    kind: str
    source_step: str | None = None

    @property
    def disclosed_as(self) -> str:
        return f"data:{self.source_step}" if self.source_step else self.value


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
            bound = binding_value(ctx.bindings, name, field.binding_kinds)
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
        approved = data_recipient(ctx, raw, field.binding_kinds[0], value)
        if approved is not None:
            out.append(Destination(field.path, value, None, field.binding_kinds[0], source_step=approved))
            continue
        raise ActionRefused(
            f"the {field.path} must be fixed in the workflow or taken from a binding, never from a step's output",
            code="destination_not_fixed",
        )
    return out


def _pinned_connection_id(ctx: StepContext, provider: str) -> str | None:
    activation_id = getattr(ctx, "activation_id", None)
    if not activation_id:
        return None
    from src.workflows.agent_steps import pinned_connections

    return pinned_connections(activation_id).get(provider) or None


def find_connection(ctx: StepContext, provider: str) -> dict[str, Any]:
    from src.workflows.definition_view import bound_connection_ref
    from src.workflows.rights import norm_connection, resolve_connection

    pinned = _pinned_connection_id(ctx, norm_connection(provider))
    if pinned is not None:
        from src.repositories import mcp_sources_repo

        source = mcp_sources_repo().get(pinned)
        if source is None:
            raise ActionBlocked(f"the pinned {provider} connection no longer exists", code="connection_missing")
    else:
        value = bound_connection_ref(binding_value(ctx.bindings, provider, ("connection",)), provider)
        source = resolve_connection(value)
        if source is None:
            raise ActionBlocked(f"the {provider} connection {value!r} does not exist", code="connection_missing")
    if not source.get("enabled", True):
        raise ActionBlocked(f"the {provider} connection is switched off", code="connection_disabled")
    return dict(source)


def authorize_plan(plan: EffectPlan, ctx: StepContext, *, connection: str | None) -> Any:
    from src.workflows.authority import Operation, authorize_operation

    contract = contract_registry.get_contract(plan.contract_name)
    if contract is None:
        raise ActionRefused(f"{plan.contract_name} has no action contract", code="unknown_contract")
    content = plan.payload.get("input") if isinstance(plan.payload, Mapping) else None
    destination_fields = {d.path for d in contract.destinations}
    outputs = (
        {name: (value,) for name, value in content.items() if name not in destination_fields}
        if isinstance(content, Mapping) and contract.effect == "write"
        else None
    )
    resources = tuple(str(plan.destination[d.path]) for d in contract.destinations if d.path in plan.destination)
    return authorize_operation(
        Operation(
            run_id=ctx.run_id,
            contract=contract.name,
            operation=contract.name,
            connection=connection,
            resources=resources,
            outputs=outputs,
            step=ctx.step_name,
        )
    )


def authorize_resources(
    plan: EffectPlan, ctx: StepContext, *, connection: str | None, resources: tuple[str, ...]
) -> Any:
    from src.workflows.authority import Operation, authorize_operation

    return authorize_operation(
        Operation(
            run_id=ctx.run_id,
            contract=plan.contract_name,
            operation=plan.contract_name,
            connection=connection,
            resources=resources,
            outputs=None,
            step=ctx.step_name,
        )
    )


def reauthorize(plan: EffectPlan, ctx: StepContext, decision: Any) -> str:
    if not decision.allowed:
        raise ActionBlocked(decision.message or decision.code, code=decision.code)
    subject = decision.credential_subject_user_id
    if plan.credential_subject_user_id and plan.credential_subject_user_id != subject:
        raise ActionBlocked("the credential subject changed since the action was planned", code="plan_changed")
    if not subject:
        raise ActionBlocked("no credential subject was named", code="no_subject")
    return str(subject)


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
) -> EffectPlan:
    from src.workflows.approvals import approval_policy_descriptor
    from src.workflows.rework import in_rework_branch

    payload = {"contract": contract.name, "input": dict(content)}
    return EffectPlan(
        contract_name=contract.name,
        effect=contract.effect,
        retry=contract.retry,
        payload=payload,
        destination=dict(destination),
        evidence=evidence_for(ctx, contract, content, destination),
        policy=approval_policy_descriptor(ctx.body.get("approval"), in_rework_branch(ctx.branch)),
    )


def remaining_seconds(ctx: StepContext) -> int | None:
    from src.repositories import workflow_engine_repo
    from src.workflows.actions import disclosure

    now = datetime.now(UTC)
    limits: list[float] = []
    if ctx.deadline_at is not None:
        limits.append((ctx.deadline_at - now).total_seconds())
    definition, _ = disclosure.pinned_definition(ctx)
    minutes = (definition.get("budget") or {}).get("minutes")
    root = workflow_engine_repo().get_run(ctx.root_run_id)
    run_deadline = deadline_after((root or {}).get("started_at"), minutes)
    if run_deadline is not None:
        limits.append((run_deadline - now).total_seconds())
    return int(min(limits)) if limits else None
