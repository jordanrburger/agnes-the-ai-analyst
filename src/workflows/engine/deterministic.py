from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from src.workflows import contracts as contract_registry
from src.workflows.engine.executors import (
    ActionExecutor,
    ApprovalState,
    AttemptRef,
    AuthorityVerdict,
    EffectPlan,
    ExecutorRegistry,
    SendResult,
    StepContext,
    StepDone,
    StepExecutor,
    StepOutcome,
)


class SimulatedCrash(BaseException):
    pass


@dataclass
class Scripted:
    steps: dict[str, list[Any]] = field(default_factory=dict)
    sends: dict[str, list[Any]] = field(default_factory=dict)
    outputs: dict[str, Mapping[str, Any]] = field(default_factory=dict)
    calls: list[tuple[str, str, int]] = field(default_factory=list)
    delivered: list[tuple[str, str]] = field(default_factory=list)
    cancelled: list[str] = field(default_factory=list)
    denied: dict[str, str] = field(default_factory=dict)
    subjects: list[str | None] = field(default_factory=list)
    subject_queue: dict[str, list[str]] = field(default_factory=dict)
    verdicts: list[tuple[str, str]] = field(default_factory=list)

    def authorize(self, *args: Any) -> AuthorityVerdict:
        ctx = args[-1]
        self.verdicts.append(("authorize", ctx.step_name))
        if ctx.step_name in self.denied:
            return AuthorityVerdict(False, self.denied[ctx.step_name])
        queued = self.subject_queue.get(ctx.step_name)
        subject = queued.pop(0) if queued else ctx.owner_user_id
        return AuthorityVerdict(True, credential_subject_user_id=subject)

    def run(self, ctx: StepContext) -> StepOutcome:
        self.calls.append(("run", ctx.step_name, ctx.attempt))
        queue = self.steps.get(ctx.step_name)
        if queue:
            item = queue.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item
        return StepDone(output=dict(self.outputs.get(ctx.step_name, {})))

    def cancel(self, ctx: StepContext) -> None:
        self.cancelled.append(ctx.step_name)

    def plan(self, ctx: StepContext) -> EffectPlan:
        self.calls.append(("plan", ctx.step_name, ctx.attempt))
        name = ctx.body.get("call") or ctx.body.get("action") or ""
        contract = contract_registry.get_contract(name) or contract_registry.in_flight_contract(name)
        assert contract is not None
        payload = dict(ctx.resolved.get("input") or {})
        return EffectPlan(
            contract_name=contract.name,
            effect=contract.effect,
            retry=contract.retry,
            payload=payload,
            destination={d.path: payload.get(d.path) for d in contract.destinations},
            evidence={"inputs": payload},
            policy={"approval": ctx.body.get("approval")},
        )

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        self.calls.append(("send", ctx.step_name, attempt.attempt_no))
        self.subjects.append(ctx.credential_subject_user_id)
        queue = self.sends.get(ctx.step_name)
        if queue:
            item = queue.pop(0)
            if isinstance(item, BaseException):
                raise item
            if isinstance(item, SendResult):
                if item.outcome == "accepted":
                    self.delivered.append((ctx.step_name, attempt.invocation_id))
                return item
        self.delivered.append((ctx.step_name, attempt.invocation_id))
        return SendResult("accepted", output=dict(self.outputs.get(ctx.step_name, {"ref": f"ref-{ctx.step_name}"})))

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        self.calls.append(("simulate", ctx.step_name, ctx.attempt))
        return {"ref": f"simulated-{ctx.step_name}"}


@dataclass
class ScriptedGate:
    states: dict[str, ApprovalState] = field(default_factory=dict)
    by_iteration: dict[tuple[str, int], ApprovalState] = field(default_factory=dict)

    def evaluate(self, ctx: StepContext, invocation: Mapping[str, Any], plan: EffectPlan) -> ApprovalState:
        if not plan.approvals:
            return ApprovalState("not_required")
        keyed = self.by_iteration.get((ctx.step_name, ctx.iteration))
        return keyed or self.states.get(ctx.step_name, ApprovalState("pending"))


def scripted_registry(executor: Scripted, gate: ScriptedGate | None = None) -> ExecutorRegistry:
    result = ExecutorRegistry()
    step: StepExecutor = executor
    result.register_step("agent", step)
    result.register_step("human", step)
    action: ActionExecutor = executor
    for contract in contract_registry.list_contracts():
        result.register_action(contract.name, action)
    if gate is not None:
        result.set_gate(gate)
    return result
