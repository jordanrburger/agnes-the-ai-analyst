from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any

from src.workflows import contracts as contract_registry
from src.workflows import definition_view as view
from src.workflows.actions import disclosure
from src.workflows.actions.common import (
    authorize_plan,
    build_plan,
    contract_for,
    digest_of,
    reauthorize,
    rendered_input,
    require_switch,
    validate_input,
    verify_destinations,
)
from src.workflows.actions.data_reads import activation_pins
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.actions.mcp import MAX_REPLY_BYTES, NotSent, call_connected_tool
from src.workflows.engine.executors import AttemptRef, EffectPlan, SendResult, StepContext

MAX_ARGUMENT_BYTES = 64 * 1024
MAX_TEXT_CHARS = 20000


def schema_digest(schema: Any) -> str:
    return digest_of(schema if isinstance(schema, Mapping) else {})


def tool_pin(source_id: str, tool: str, row: Mapping[str, Any]) -> dict[str, Any]:
    from src.workflows.rights import marked_read_only

    return {
        "source_id": source_id,
        "tool": tool,
        "schema_digest": schema_digest(row.get("input_schema")),
        "mutating": not marked_read_only(row),
    }


def current_tool(source_id: str, tool: str) -> dict[str, Any]:
    from src.repositories import workflows_repo
    from src.workflows import rights

    with workflows_repo().engine.connect() as conn:
        row, problem = rights.registered_tool(conn, source_id, tool)
    if row is None:
        raise ActionBlocked(problem or f"tool {tool} is not available", code="tool_unavailable")
    return row


def _check_arguments(arguments: Mapping[str, Any], schema: Any) -> None:
    from src.schema_evaluation import EvaluatorUnavailable, evaluate

    size = len(json.dumps(arguments, separators=(",", ":"), default=str).encode("utf-8"))
    if size > MAX_ARGUMENT_BYTES:
        raise ActionRefused(f"the tool's arguments are over {MAX_ARGUMENT_BYTES} bytes", code="invalid_input")
    if not isinstance(schema, Mapping) or not schema:
        return
    try:
        verdict = evaluate(dict(arguments), dict(schema))
    except EvaluatorUnavailable as exc:
        raise ActionBlocked(
            f"the tool's input could not be checked against its schema now: {exc}", code="schema_check_unavailable"
        ) from None
    if verdict.kind == "mismatch":
        raise ActionRefused(f"the tool's input does not fit its schema: {verdict.message[:300]}", code="invalid_input")
    if verdict.kind == "unevaluable":
        raise ActionRefused(
            f"the tool's input schema cannot be checked: {verdict.message[:300]}", code="tool_schema_unevaluable"
        )


def _source_and_pin(ctx: StepContext, binding: str, tool: str) -> tuple[dict[str, Any], dict[str, Any]]:
    from src.repositories import mcp_sources_repo
    from src.workflows import rights

    pins = activation_pins(ctx)
    pinned = (pins.get("tools") or {}).get(ctx.step_name)
    source_id = (pins.get("connections") or {}).get(rights.norm_connection(binding))
    if not isinstance(pinned, Mapping) or source_id is None or pinned.get("source_id") != source_id:
        raise ActionRefused(
            f"step {ctx.step_name} has no tool pinned by the activation; activate the workflow again",
            code="tool_not_pinned",
        )
    if pinned.get("tool") != tool:
        raise ActionRefused("the tool is not the one pinned when the workflow was activated", code="tool_changed")
    source = mcp_sources_repo().get(source_id)
    if source is None:
        raise ActionBlocked("the pinned connection no longer exists", code="connection_missing")
    if source.get("enabled") is False:
        raise ActionBlocked("the connection is switched off", code="connection_disabled")
    return dict(source), dict(pinned)


def _plan(ctx: StepContext) -> tuple[EffectPlan, dict[str, Any], str]:
    require_switch()
    contract = contract_for(ctx)
    if contract.name not in contract_registry.GENERIC_TOOLS:
        raise ActionRefused(f"{contract.name} is not a connected-tool action", code="unknown_contract")
    rendered = rendered_input(ctx)
    content = validate_input(contract, rendered, limits={"tool": 128})
    declared = ctx.body.get("input") or {}
    if declared.get("tool") != content["tool"]:
        raise ActionRefused("the tool must be written in the workflow definition", code="tool_not_fixed")
    destinations = verify_destinations(contract, ctx, content)
    binding = destinations[0].binding or ""
    source, pinned = _source_and_pin(ctx, binding, content["tool"])
    row = current_tool(str(source["id"]), content["tool"])
    if tool_pin(str(source["id"]), content["tool"], row) != pinned:
        raise ActionBlocked(
            f"tool {content['tool']} changed since the workflow was activated (its inputs or whether it changes "
            "things); check it and activate the workflow again",
            code="tool_changed",
        )
    if contract.name == contract_registry.TOOL_READ and pinned.get("mutating"):
        raise ActionRefused(f"tool {content['tool']} is not marked read-only by an admin", code="tool_not_readable")
    arguments = dict(content.get("arguments") or {})
    _check_arguments(arguments, row.get("input_schema"))
    disclosure.enforce(ctx, contract, destinations)
    content = {**content, "arguments": arguments}
    destination = {"connection": destinations[0].value, "tool": content["tool"], "source_id": str(source["id"])}
    return build_plan(ctx, contract, content=content, destination=destination), source, binding


def _reply_output(reply: Any) -> dict[str, Any]:
    text = (reply.text or "")[:MAX_TEXT_CHARS]
    data = reply.data if reply.data is not None else None
    return {"data": data, "text": text}


def _shaped(ctx: StepContext, output: dict[str, Any]) -> dict[str, Any]:
    declared = ctx.body.get("output_schema")
    if not isinstance(declared, Mapping):
        return output
    from jsonschema import Draft202012Validator

    from src.workflows.shorthand import compile_shorthand

    data = output.get("data")
    if not isinstance(data, Mapping):
        raise ActionRefused("the tool's answer is not an object, so it cannot match output_schema", code="output_shape")
    errors = sorted(Draft202012Validator(compile_shorthand(dict(declared))).iter_errors(dict(data)), key=str)
    if errors:
        raise ActionRefused(f"the tool's answer does not match output_schema: {errors[0].message}", code="output_shape")
    return dict(data)


def _too_large(plan: EffectPlan, reply: Any) -> SendResult:
    if plan.effect == "write":
        return SendResult(
            "accepted",
            output={"data": None, "text": "", "too_large": True, "ref": reply.digest},
            provider_ref=reply.digest,
            response_digest=reply.digest,
            cost_usd=Decimal(0),
        )
    return SendResult(
        "rejected",
        error=f"the tool's answer is {reply.response_bytes} bytes, more than the {MAX_REPLY_BYTES} bytes a workflow keeps",
        response_digest=reply.digest,
        permanent=True,
    )


class ConnectedTool:
    def plan(self, ctx: StepContext) -> EffectPlan:
        return _plan(ctx)[0]

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> Any:
        from src.workflows.actions.disclosure import pinned_definition

        definition, _ = pinned_definition(ctx)
        binding = next((b for name, b, _t, _c in view.tool_steps(definition) if name == ctx.step_name), None)
        return authorize_plan(plan, ctx, connection=binding)

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        return {"ref": "simulated:" + digest_of(plan.payload)[7:19], "data": None, "text": ""}

    def _prepare(self, ctx: StepContext, plan: EffectPlan) -> tuple[dict[str, Any], str]:
        fresh, source, _binding = _plan(ctx)
        if digest_of(fresh.payload) != digest_of(plan.payload) or digest_of(fresh.destination) != digest_of(
            plan.destination
        ):
            raise ActionBlocked("the action changed between planning and sending", code="plan_changed")
        subject = reauthorize(plan, ctx, self.authorize(plan, ctx))
        return source, subject

    def _recheck(self, ctx: StepContext, plan: EffectPlan, subject: str, attempt: AttemptRef) -> Callable[[], None]:
        def check() -> None:
            from src.workflows import approvals

            try:
                _, current = self._prepare(ctx, plan)
                if current != subject:
                    raise ActionBlocked(
                        "the credential subject changed since the action was planned", code="plan_changed"
                    )
                problem = approvals.approver_problem(ctx, attempt.invocation_id, plan)
                if problem:
                    raise ActionBlocked(problem, code="approver_unavailable")
            except ActionBlocked:
                raise
            except ActionRefused as exc:
                raise ActionBlocked(exc.message, code=exc.code) from None
            except Exception as exc:  # noqa: BLE001
                raise ActionBlocked(f"the action could not be rechecked: {type(exc).__name__}") from None

        return check

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            source, subject = self._prepare(ctx, plan)
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        content = plan.payload["input"]
        try:
            reply = call_connected_tool(
                source,
                content["tool"],
                dict(content.get("arguments") or {}),
                subject_user_id=subject,
                recheck=self._recheck(ctx, plan, subject, attempt),
                max_reply_bytes=MAX_REPLY_BYTES,
            )
        except NotSent as exc:
            return SendResult(exc.outcome, error=str(exc))
        if reply.is_error:
            error = (reply.error_text or "the tool reported an error")[:300]
            return SendResult("rejected", error=error, response_digest=reply.digest)
        if reply.too_large:
            return _too_large(plan, reply)
        output = _reply_output(reply)
        if plan.effect == "write":
            return SendResult(
                "accepted",
                output={**output, "ref": reply.digest},
                provider_ref=reply.digest,
                response_digest=reply.digest,
                cost_usd=Decimal(0),
            )
        try:
            shaped = _shaped(ctx, output)
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message, response_digest=reply.digest)
        return SendResult("accepted", output=shaped, response_digest=reply.digest)


def executors() -> dict[str, Any]:
    tool = ConnectedTool()
    return {contract_registry.TOOL_READ: tool, contract_registry.TOOL_WRITE: tool}
