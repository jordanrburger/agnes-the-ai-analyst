from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, Protocol, runtime_checkable

STEP_KINDS: tuple[str, ...] = ("agent", "call", "human", "workflow")
EXECUTOR_STEP_KINDS: tuple[str, ...] = ("agent", "human")
WAIT_REASONS: tuple[str, ...] = ("agent_run", "human", "approval", "external")
SEND_OUTCOMES: tuple[str, ...] = ("accepted", "rejected", "unknown", "not_sent")

StepKind = Literal["agent", "call", "human", "workflow"]
WaitReason = Literal["agent_run", "human", "approval", "external"]
SendOutcome = Literal["accepted", "rejected", "unknown", "not_sent"]


class BudgetPort(Protocol):
    root_run_id: str

    def reserve(self, kind: str, bound_usd: Decimal, invocation_id: str | None = None) -> str | None: ...

    def settle(self, reservation_id: str, actual_usd: Decimal) -> bool: ...

    def mark_unknown(self, reservation_id: str) -> bool: ...

    def release(self, reservation_id: str) -> bool: ...


@dataclass(frozen=True)
class StepContext:
    run_id: str
    root_run_id: str
    depth: int
    artifact_id: str
    activation_id: str
    owner_user_id: str
    initiator_user_id: str | None
    mode: Literal["live", "test"]
    authority_epoch: int
    step_run_id: str
    step_name: str
    step_path: str
    branch: str
    iteration: int
    attempt: int
    max_attempts: int
    invocation_key: str
    kind: StepKind
    body: Mapping[str, Any]
    resolved: Mapping[str, Any]
    bindings: Mapping[str, Mapping[str, str]]
    execution_snapshot: Mapping[str, Any]
    worker: str
    budget: BudgetPort
    agent_run_id: str | None = None
    deadline_at: datetime | None = None
    credential_subject_user_id: str | None = None
    fence: Any = None
    run_deadline_at: datetime | None = None

    @property
    def dry_run(self) -> bool:
        return self.mode == "test"


@dataclass(frozen=True)
class StepDone:
    output: Mapping[str, Any] | None = None
    cost_usd: Decimal | None = None
    agent_run_id: str | None = None
    in_txn: Callable[[Any], None] | None = None
    after_commit: Callable[[], None] | None = None


@dataclass(frozen=True)
class StepFailed:
    error: str
    retryable: bool = False
    agent_run_id: str | None = None
    error_code: str | None = None
    detail: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class StepWaiting:
    reason: WaitReason
    resume_at: datetime | None = None
    agent_run_id: str | None = None
    detail: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class StepBlocked:
    reason: str
    error_code: str | None = None


StepOutcome = StepDone | StepFailed | StepWaiting | StepBlocked


class ActionBlocked(Exception):
    pass


@dataclass(frozen=True)
class AuthorityVerdict:
    allowed: bool
    message: str = ""
    credential_subject_user_id: str | None = None
    consent_id: str | None = None
    limits: Mapping[str, Any] = field(default_factory=dict)
    code: str | None = None


@runtime_checkable
class StepExecutor(Protocol):
    def authorize(self, ctx: StepContext) -> AuthorityVerdict: ...

    def run(self, ctx: StepContext) -> StepOutcome: ...

    def cancel(self, ctx: StepContext) -> None: ...


@dataclass(frozen=True)
class ApprovalSpec:
    policy: Literal["agent", "person"]
    approver_binding: str | None = None
    escalate_person: bool = False
    escalate_binding: str | None = None
    offer_escalation: bool = False


@dataclass(frozen=True)
class EffectPlan:
    contract_name: str
    effect: Literal["read", "write"]
    retry: Literal["safe", "keyed", "once"]
    payload: Mapping[str, Any]
    destination: Mapping[str, Any]
    credential_subject_user_id: str | None = None
    consent_id: str | None = None
    business_event_key: str | None = None
    approvals: tuple[ApprovalSpec, ...] = ()
    evidence: Mapping[str, Any] | None = None
    policy: Mapping[str, Any] | None = None
    recovery_output: Mapping[str, Any] | None = None

    def recovered(self, output: Mapping[str, Any]) -> dict[str, Any]:
        merged = dict(output)
        for key, value in (self.recovery_output or {}).items():
            merged.setdefault(key, value)
        return merged


@dataclass(frozen=True)
class AttemptRef:
    invocation_id: str
    attempt_id: str
    attempt_no: int
    keyed: bool


@dataclass(frozen=True)
class SendResult:
    outcome: SendOutcome
    output: Mapping[str, Any] | None = None
    provider_ref: str | None = None
    response_digest: str | None = None
    error: str | None = None
    cost_usd: Decimal | None = None
    permanent: bool = False
    error_code: str | None = None


@dataclass(frozen=True)
class AsyncObservation:
    status: Literal["pending", "done", "failed"]
    output: Mapping[str, Any] | None = None
    error: str | None = None
    resume_at: datetime | None = None
    detail: Mapping[str, Any] | None = None
    error_code: str | None = None


class AsyncActionExecutor(Protocol):
    def observe(self, ctx: StepContext, plan: EffectPlan) -> AsyncObservation: ...

    def cancel(self, ctx: StepContext) -> bool: ...

    def confirm_stopped(self, ctx: StepContext) -> bool: ...


@runtime_checkable
class ActionExecutor(Protocol):
    def plan(self, ctx: StepContext) -> EffectPlan: ...

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> AuthorityVerdict: ...

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult: ...

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class ApprovalState:
    status: Literal["not_required", "pending", "ready", "denied", "expired"]
    approval_ids: tuple[str, ...] = ()
    detail: Mapping[str, Any] | None = None


@runtime_checkable
class ApprovalGate(Protocol):
    def evaluate(self, ctx: StepContext, invocation: Mapping[str, Any], plan: EffectPlan) -> ApprovalState: ...


class FailClosedGate:
    def evaluate(self, ctx: StepContext, invocation: Mapping[str, Any], plan: EffectPlan) -> ApprovalState:
        if not plan.approvals:
            return ApprovalState("not_required")
        return ApprovalState("pending", detail={"reason": "no approval gate is installed"})


@dataclass
class ExecutorRegistry:
    steps: dict[str, StepExecutor] = field(default_factory=dict)
    actions: dict[str, ActionExecutor] = field(default_factory=dict)
    gate: ApprovalGate = field(default_factory=FailClosedGate)

    def register_step(self, kind: str, executor: StepExecutor) -> None:
        if kind not in EXECUTOR_STEP_KINDS:
            raise ValueError(f"the engine runs {kind!r} steps itself; executors exist for {EXECUTOR_STEP_KINDS}")
        self.steps[kind] = executor

    def register_action(self, contract_name: str, executor: ActionExecutor) -> None:
        self.actions[contract_name] = executor

    def set_gate(self, gate: ApprovalGate) -> None:
        self.gate = gate

    def step_executor(self, kind: str) -> StepExecutor | None:
        return self.steps.get(kind)

    def action_executor(self, contract_name: str) -> ActionExecutor | None:
        return self.actions.get(contract_name)


_lock = threading.Lock()
_registry = ExecutorRegistry()


def registry() -> ExecutorRegistry:
    return _registry


@contextmanager
def use_registry(replacement: ExecutorRegistry) -> Iterator[ExecutorRegistry]:
    global _registry
    with _lock:
        previous = _registry
        _registry = replacement
    try:
        yield replacement
    finally:
        with _lock:
            _registry = previous
