from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from src.repositories.workflow_dispatch_pg import NOT_SENT_BACKOFF_SECONDS, NOT_SENT_RETRIES, return_step_attempt_in
from src.repositories.workflow_engine_pg import (
    AlreadyNotified,
    EventsBusy,
    EventsPartial,
    claim_events_in,
    digest_of,
    merge_step_decision_in,
    settle_pending_in,
    step_key_sources,
)
from src.workflows import contracts as contract_registry
from src.workflows import rework as rework_rules
from src.workflows.approval_policy import parse_policy
from src.workflows.engine import status as S
from src.workflows.engine.evaluate import (
    EvaluationError,
    Expansion,
    Scope,
    evaluate,
    evaluates,
    json_schema_problems,
    output_problems,
    reject_unstorable,
    resolve,
    resolve_untrusted,
    stringify,
    truthy,
)
from src.workflows.engine.executors import (
    ActionBlocked,
    ApprovalSpec,
    AttemptRef,
    EffectPlan,
    SendResult,
    StepBlocked,
    StepContext,
    StepDone,
    StepFailed,
    StepWaiting,
)
from src.workflows.engine.status import Status
from src.workflows.errors import (
    ACTIVATION_REPLACED,
    ACTIVATION_REPLACED_REASON,
    AUTHORITY_UNAVAILABLE,
    BLOCKED_TOO_LONG,
    FEATURE_DISABLED,
    NOT_AUTHORIZED,
    NOT_SENT,
    WORKFLOW_PAUSED,
    ActivationInactive,
    ActivationReplaced,
    AlreadyCompleted,
    AlreadyInFlight,
    ApprovalNotValid,
    AttemptsExhausted,
    AuthorityRevoked,
    DryRunWrite,
    IterationRetired,
    OutcomeUnknown,
    PayloadConflict,
    RunCancelled,
    StepNotStored,
    WorkflowPaused,
)
from src.workflows.expressions import references_in
from src.workflows.fence import LeaseLost
from src.workflows.task_parts import task_parts

if TYPE_CHECKING:
    from src.workflows.engine.coordinator import Coordinator, RunInfo

logger = logging.getLogger(__name__)

LEAF_KEYS = ("agent", "call", "action", "human", "workflow", "by")
CONTROL_KEYS = ("switch", "fork", "for", "rework", "do")
WRITE_BACKOFF_SECONDS = 30
DISPATCH_PASSES = 4


@dataclass(frozen=True)
class ReworkRef:
    block: str
    step_run_id: str
    prefix: str


@dataclass(frozen=True)
class Ctx:
    branch: str = ""
    iteration: int = 0
    rework: ReworkRef | None = None


PLANNED_LIMIT_BYTES = 262144


def planned_view(plan: EffectPlan, payload_hash: str) -> dict[str, Any]:
    envelope = {"payload": plan.payload, "destination": plan.destination}
    text = json.dumps(envelope, ensure_ascii=False, sort_keys=True)
    size = len(text.encode("utf-8"))
    if size <= PLANNED_LIMIT_BYTES:
        return envelope
    return {"too_large": True, "bytes": size, "characters": len(text), "payload_hash": payload_hash}


@dataclass
class Walk:
    co: Coordinator
    info: RunInfo
    reached: bool = False
    seed_cache: dict[str, Any] | None = None
    seed_states: dict[str, str] | None = None
    rerun_cache: dict[str, dict[str, Any]] | None = None
    outputs: dict[str, Any] = field(default_factory=dict)

    @property
    def run(self) -> dict[str, Any]:
        return self.info.run

    @property
    def root_id(self) -> str:
        return self.run["root_run_id"]

    @property
    def repo(self) -> Any:
        return self.co.engine

    def now(self) -> datetime:
        return self.co.now()

    def execute(self) -> Status:
        scope = self.base_scope()
        result = self.steps(self.info.definition["do"], Ctx(), scope)
        seeded_root = self.run["seeded_from_run_id"] is not None and self.run["depth"] == 0
        if result.finished and seeded_root and (self.info.start_step is None or not self.reached):
            return S.failed("the step this test run should start at was not reached")
        if result.finished:
            self.outputs = {name: value["output"] for name, value in scope.steps.items() if "output" in value}
        return result

    def base_scope(self) -> Scope:
        run = self.run
        origin = self.co.rerun_origin(run) if self.rerunning() else None
        if origin is not None:
            started = origin["started_at"] or origin["created_at"]
            earlier = self.previous_success(origin, started)
            origin_vars = {
                "id": run["id"],
                "trigger_kind": origin["trigger_kind"],
                "started_at": started.isoformat(),
                "previous_success": earlier.isoformat() if earlier else None,
                "input": self.info.input_value,
            }
            return Scope(bindings=self.info.binding_values, run=origin_vars)
        context = replay_event_context(run.get("replay_context"))
        if context is not None:
            run_vars: dict[str, Any] = {"id": run["id"], **context, "input": self.info.input_value}
            return Scope(bindings=self.info.binding_values, run=run_vars)
        snapshot = replay_event_context(self.info.replay_context) if run["parent_run_id"] is not None else None
        cutoff = parse_time(snapshot["started_at"]) if snapshot else None
        if snapshot is not None and cutoff is not None:
            earlier = self.repo.previous_success_at(run["artifact_id"], cutoff, run["root_run_id"])
            run_vars = {
                "id": run["id"],
                "trigger_kind": run["trigger_kind"],
                "started_at": snapshot["started_at"],
                "previous_success": earlier.isoformat() if earlier else None,
                "input": self.info.input_value,
            }
            return Scope(bindings=self.info.binding_values, run=run_vars)
        previous = self.previous_success(run, run["started_at"])
        run_vars = {
            "id": run["id"],
            "trigger_kind": run["trigger_kind"],
            "started_at": run["started_at"].isoformat() if run["started_at"] else None,
            "previous_success": previous.isoformat() if previous else None,
            "input": self.info.input_value,
        }
        return Scope(bindings=self.info.binding_values, run=run_vars)

    def previous_success(self, run: dict[str, Any], started: datetime | None) -> datetime | None:
        if run.get("previous_success_recorded"):
            return run.get("previous_success_at")
        return self.repo.previous_success_at(run["artifact_id"], started, run["root_run_id"])

    def steps(self, items: list[dict[str, Any]], ctx: Ctx, scope: Scope) -> Status:
        for item in items:
            ((name, body),) = item.items()
            result = self.body(name, body, ctx, scope)
            if result.kind != "done":
                return result
        return S.DONE

    def body(self, name: str, body: dict[str, Any], ctx: Ctx, scope: Scope) -> Status:
        if self.info.start_step is not None and name == self.info.start_step:
            self.reached = True
        control = next((key for key in CONTROL_KEYS if key in body), None)
        if control is not None:
            return getattr(self, f"control_{control}")(name, body, ctx, scope)
        leaf = next((key for key in LEAF_KEYS if key in body), None)
        if leaf is None:
            return S.failed(f"step {name} has no kind")
        return self.leaf(name, body, ctx, scope, "call" if leaf == "action" else leaf)

    def ensure(self, name: str, ctx: Ctx, max_attempts: int = 1) -> dict[str, Any]:
        return self.repo.ensure_step(
            self.root_id,
            self.run["id"],
            name,
            ctx.branch,
            ctx.iteration,
            max_attempts,
            fence=self.co.fence,
        )

    def guard(self) -> Status | None:
        if not self.co.switch_on():
            return S.blocked(
                "workflows are switched off", self.co.after(S.SWITCH_OFF_RECHECK_SECONDS), FEATURE_DISABLED
            )
        problem = self.repo.proceed_problem(self.root_id, self.run["id"], fence=self.co.fence)
        if problem == "cancel":
            return S.CANCEL
        if problem == "paused":
            return S.blocked("the workflow is paused", self.co.after(S.BLOCKED_RECHECK_SECONDS), WORKFLOW_PAUSED)
        if problem == "replaced":
            return S.failed(ACTIVATION_REPLACED_REASON, ACTIVATION_REPLACED)
        if problem == "authority":
            return S.failed("the activation was replaced or its authority changed")
        return None

    def verdict(self, call: Any, *args: Any) -> Any:
        unavailable = S.blocked(
            "authority_unavailable: the executor gave no authority decision",
            self.co.after(S.BLOCKED_RECHECK_SECONDS),
            AUTHORITY_UNAVAILABLE,
        )
        if call is None:
            return unavailable
        try:
            decision = call(*args)
        except LeaseLost:
            raise
        except Exception as exc:
            if is_action_blocked(exc):
                return self.blocked_by(exc)
            logger.warning("workflow run %s: the authority check raised", self.run["id"], exc_info=True)
            return S.blocked(
                f"authority_unavailable: {type(exc).__name__}",
                self.co.after(S.BLOCKED_RECHECK_SECONDS),
                AUTHORITY_UNAVAILABLE,
            )
        if decision is None:
            return unavailable
        if not decision.allowed:
            return S.blocked(
                f"not authorized: {decision.message}",
                self.co.after(S.BLOCKED_RECHECK_SECONDS),
                getattr(decision, "code", None) or NOT_AUTHORIZED,
            )
        return decision

    def full_key(self, sr: dict[str, Any]) -> str:
        parent = self.run.get("parent_invocation_key")
        return f"{parent}/{sr['invocation_key']}" if parent else sr["invocation_key"]

    def finish(
        self, sr: dict[str, Any], state: str, decision: dict[str, Any] | None, output: Any = None, in_txn: Any = None
    ) -> bool:
        hook = {"in_txn": in_txn} if in_txn is not None else {}
        return self.repo.finish_step(self.root_id, sr["id"], state, decision, output, fence=self.co.fence, **hook)

    def blocked_by(self, exc: BaseException) -> Status:
        return S.blocked(str(exc), self.co.after(S.BLOCKED_RECHECK_SECONDS), getattr(exc, "code", None))

    def fail_step(
        self, sr: dict[str, Any], reason: str, extra: dict[str, Any] | None = None, code: str | None = None
    ) -> Status:
        self.finish(sr, "failed", {"error": reason, "error_code": code, **(extra or {})})
        return S.failed(f"step {sr['step_path']}: {reason}", code)

    def record_step(self, scope: Scope, name: str, sr_state: str, output: Any) -> None:
        scope.steps[name] = {"output": output, "state": sr_state}

    def replay(self, name: str, sr: dict[str, Any], scope: Scope) -> Status:
        if sr["state"] == "succeeded":
            self.record_step(scope, name, "succeeded", sr["output"])
            return S.ENDED if (sr["decision"] or {}).get("ended") else S.DONE
        if sr["state"] == "skipped":
            return S.DONE
        reason = (sr["decision"] or {}).get("error") or "the step failed"
        if (sr["decision"] or {}).get("rejected"):
            return S.rejected(reason, (sr["decision"] or {}).get("rework"))
        return S.failed(f"step {sr['step_path']}: {reason}", (sr["decision"] or {}).get("error_code"))

    def seeds(self) -> dict[str, Any]:
        if self.seed_cache is None:
            self.seed_cache = self.co.seed_outputs(self.run)
            self.seed_states = self.co.seed_states(self.run)
        return self.seed_cache

    def seeded_before_start(self) -> bool:
        return (
            self.run["seeded_from_run_id"] is not None
            and self.info.start_step is not None
            and not self.reached
            and self.run["depth"] == 0
        )

    def seed_step(self, name: str, sr: dict[str, Any], scope: Scope, body: dict[str, Any]) -> Status:
        outputs = self.seeds()
        states = self.seed_states or {}
        key = sr["invocation_key"]
        if key in outputs:
            decision: dict[str, Any] = {"seeded": True, "from_run": self.run["seeded_from_run_id"]}
            if "by" in body:
                decision |= {"dry_run": True, "source": body.get("source") or "workflow"}
            self.finish(sr, "succeeded", decision, outputs[key])
            self.record_step(scope, name, "succeeded", outputs[key])
            return S.DONE
        if states.get(key) == "skipped":
            self.finish(sr, "skipped", {"seeded": True, "from_run": self.run["seeded_from_run_id"]})
            return S.DONE
        return self.fail_step(sr, "the saved run has no output for this step", {"seeded": True})

    def rerunning(self) -> bool:
        return self.run["depth"] == 0 and bool(self.run.get("rerun_of_run_id"))

    def source_step(self, sr: dict[str, Any]) -> dict[str, Any] | None:
        if not self.rerunning():
            return None
        if self.rerun_cache is None:
            self.rerun_cache = self.co.rerun_steps(self.run)
        return self.rerun_cache.get(sr["invocation_key"])

    def source_decision(self, sr: dict[str, Any]) -> dict[str, Any]:
        source = self.source_step(sr)
        return dict(source["decision"] or {}) if source else {}

    def take_over(self, name: str, sr: dict[str, Any], scope: Scope, source: dict[str, Any]) -> Status:
        saved = source["decision"] or {}
        ended = bool(saved.get("ended"))
        decision: dict[str, Any] = {"taken_over": True, "from_run": self.run["rerun_of_run_id"]}
        if ended:
            decision["ended"] = True
        if "send_record" in saved:
            decision["send_record"] = saved["send_record"]
        self.finish(sr, "succeeded", decision, source["output"])
        self.record_step(scope, name, "succeeded", source["output"])
        return S.ENDED if ended else S.DONE

    def leaf(self, name: str, body: dict[str, Any], ctx: Ctx, scope: Scope, kind: str) -> Status:
        sr = self.ensure(name, ctx, self.max_attempts(body, kind))
        if sr["finished_at"] is not None:
            return self.replay(name, sr, scope)
        if self.seeded_before_start():
            return self.seed_step(name, sr, scope, body)
        source = self.source_step(sr)
        if source is not None and source["state"] == "succeeded":
            return self.take_over(name, sr, scope, source)
        deadline = self.step_deadline(sr)
        if deadline is not None and self.now() >= deadline:
            stopped = self.co.cancel_step(self.info, name, body, kind, sr, scope)
            extra = {"stop_unconfirmed": not stopped}
            blocked = (sr["decision"] or {}).get("blocked") if sr["state"] == "blocked" else None
            if blocked:
                return self.fail_step(
                    sr, f"the step was blocked until its time budget ran out: {blocked}", extra, BLOCKED_TOO_LONG
                )
            return self.fail_step(sr, "the step ran past its time budget", extra)
        if kind == "by":
            return self.do_by(name, body, sr, scope)
        if kind == "workflow":
            return self.do_nested(name, body, sr, scope)
        if kind == "call":
            return self.do_call(name, body, ctx, sr, scope)
        return self.do_executor(name, body, ctx, sr, scope, kind)

    @staticmethod
    def max_attempts(body: dict[str, Any], kind: str) -> int:
        if kind == "call":
            contract = contract_registry.get_contract(body.get("call") or body.get("action") or "")
            if contract is not None and contract.effect == "write":
                return 3 if contract.retry == "keyed" else 1
        if kind in ("agent", "call"):
            return int((body.get("retry") or {}).get("max_attempts", 1))
        return 1

    @staticmethod
    def step_deadline(sr: dict[str, Any]) -> datetime | None:
        return sr["deadline_at"]

    def backoff_seconds(self, body: dict[str, Any], default: int = 0) -> int:
        return int((body.get("retry") or {}).get("backoff_seconds", default))

    def context(
        self, name: str, body: dict[str, Any], kind: str, ctx: Ctx, sr: dict[str, Any], resolved: dict[str, Any]
    ) -> StepContext:
        run = self.run
        return StepContext(
            run_id=run["id"],
            root_run_id=run["root_run_id"],
            depth=run["depth"],
            artifact_id=run["artifact_id"],
            activation_id=run["activation_id"],
            owner_user_id=run["owner_user_id"],
            initiator_user_id=run["initiator_user_id"],
            mode=run["mode"],
            authority_epoch=run["authority_epoch"],
            step_run_id=sr["id"],
            step_name=name,
            step_path=sr["step_path"],
            branch=ctx.branch,
            iteration=ctx.iteration,
            attempt=max(int(sr["attempts"]), 1),
            max_attempts=int(sr["max_attempts"]),
            invocation_key=self.full_key(sr),
            kind=kind,  # type: ignore[arg-type]
            body=body,
            resolved=resolved,
            bindings=self.info.bindings,
            execution_snapshot=self.info.execution_snapshot,
            worker=self.co.worker,
            budget=self.co.budget_port(run),
            agent_run_id=sr["agent_run_id"],
            deadline_at=sr["deadline_at"],
            fence=self.co.fence,
            run_deadline_at=self.co.run_deadline,
        )

    def do_by(self, name: str, body: dict[str, Any], sr: dict[str, Any], scope: Scope) -> Status:
        reference = body["by"]
        keys = event_keys(resolve(reference, scope))
        source = body.get("source") or "workflow"
        artifact = self.run["artifact_id"]
        fresh: list[str] = []
        unchanged: list[str] = []
        if self.run["mode"] != "test":
            output = self.repo.observe_and_finish(
                self.root_id,
                sr["id"],
                artifact_id=artifact,
                source=source,
                keys=keys,
                run_id=self.root_id,
                fence=self.co.fence,
            )
            self.record_step(scope, name, "succeeded", output)
            return S.DONE
        reported = self.replay_reported(sr, source) if self.info.replay_tree else None
        for key in keys:
            if reported is not None:
                seen = key in reported
            else:
                seen = self.repo.event_status(artifact, source, key, "")["seen"]
            (unchanged if seen else fresh).append(key)
            if reported is not None:
                reported.add(key)
        output = {"keys": keys, "new": fresh, "unchanged": unchanged}
        self.finish(sr, "succeeded", {"observed": len(keys), "dry_run": True, "source": source}, output)
        self.record_step(scope, name, "succeeded", output)
        return S.DONE

    def replay_reported(self, sr: dict[str, Any], source: str) -> set[str]:
        reported: set[str] = set()
        artifacts = {r["id"]: r["artifact_id"] for r in self.repo.tree(self.root_id)}
        for step in self.repo.steps_for_root(self.root_id):
            decision = step.get("decision") or {}
            output = step.get("output") or {}
            if (
                artifacts.get(step["run_id"]) == self.run["artifact_id"]
                and step["id"] != sr["id"]
                and step["state"] == "succeeded"
                and decision.get("dry_run")
                and decision.get("source") == source
            ):
                reported.update(output.get("new") or [])
                reported.update(output.get("unchanged") or [])
        return reported

    def do_nested(self, name: str, body: dict[str, Any], sr: dict[str, Any], scope: Scope) -> Status:
        return self.co.nested_step(self, name, body, sr, scope)

    def do_executor(
        self, name: str, body: dict[str, Any], ctx: Ctx, sr: dict[str, Any], scope: Scope, kind: str
    ) -> Status:
        executor = self.co.registry.step_executor(kind)
        if executor is None:
            return S.blocked(f"no executor is installed for {kind} steps", self.co.after(S.BLOCKED_RECHECK_SECONDS))
        decision = dict(sr["decision"] or {})
        now = self.now()
        retry_after = parse_time(decision.get("retry_after"))
        if retry_after is not None and now < retry_after:
            return S.waiting("retry backoff", retry_after)
        stopped = self.guard()
        if stopped is not None:
            return stopped
        if decision.get("open_attempt") is None:
            deadline = self.deadline_for(body, now)
            updated = self.repo.update_step(
                self.root_id,
                sr["id"],
                fence=self.co.fence,
                state="running",
                decision={**decision, "open_attempt": int(sr["attempts"]) + 1, "retry_after": None},
                deadline_at=deadline,
                set_deadline=deadline is not None,
                attempts_delta=1,
            )
            if updated is None:
                return self.fail_step(sr, decision.get("last_error") or "no attempts are left")
            sr = updated
            decision = dict(sr["decision"] or {})
        expansion = Expansion(scope)
        task_values: list[str] | None = None
        try:
            if kind == "agent":
                task, task_values = resolve_untrusted(body.get("task"), scope, expansion)
            else:
                task = resolve(body.get("task"), scope, expansion)
            resolved = {"task": task, "input": resolve(body.get("input") or {}, scope, expansion)}
        except EvaluationError as exc:
            return self.fail_step(sr, str(exc))
        if kind == "human":
            resolved["task_parts"] = task_parts(body.get("task"), scope)
        if task_values is not None:
            resolved["task_values"] = task_values
            resolved["human_sources"] = sorted(
                {
                    ref.root
                    for ref in references_in([body.get("task"), body.get("input")])
                    if "human" in self.info.step_bodies.get(ref.root, {})
                }
            )
        sctx = self.context(name, body, kind, ctx, sr, resolved)
        budget = sctx.budget
        if kind == "agent":
            granted = self.verdict(getattr(executor, "authorize", None), sctx)
            if isinstance(granted, Status):
                if granted.kind == "blocked":
                    self.repo.update_step(
                        self.root_id,
                        sr["id"],
                        fence=self.co.fence,
                        state="blocked",
                        decision={**decision, "blocked": granted.reason},
                    )
                return granted
            resolved["limits"] = dict(getattr(granted, "limits", None) or {})
            sctx = replace(sctx, credential_subject_user_id=getattr(granted, "credential_subject_user_id", None))
            stopped = self.guard()
            if stopped is not None:
                return stopped
        try:
            outcome = executor.run(sctx)
        except LeaseLost:
            raise
        except Exception as exc:
            if is_action_blocked(exc):
                outcome = StepBlocked(str(exc), getattr(exc, "code", None))
                self.co.settle_reservations(budget, outcome)
                self.repo.update_step(
                    self.root_id,
                    sr["id"],
                    fence=self.co.fence,
                    state="blocked",
                    decision={**decision, "blocked": str(exc)},
                )
                return self.blocked_by(exc)
            logger.warning("workflow step %s: executor raised", sr["step_path"], exc_info=True)
            outcome = StepFailed(error=f"{type(exc).__name__}: {exc}", retryable=True)
        self.co.settle_reservations(budget, outcome)
        handle = getattr(outcome, "agent_run_id", None)
        if handle and handle != sr["agent_run_id"]:
            self.repo.update_step(self.root_id, sr["id"], fence=self.co.fence, keep_decision=True, agent_run_id=handle)
        late = self.guard()
        if late is not None:
            return late
        if isinstance(outcome, StepDone):
            return self.executor_done(name, body, sr, scope, outcome, decision)
        if isinstance(outcome, StepFailed):
            return self.executor_failed(body, sr, outcome, decision)
        if isinstance(outcome, StepWaiting):
            return self.executor_waiting(sr, outcome, decision)
        if isinstance(outcome, StepBlocked):
            self.repo.update_step(
                self.root_id,
                sr["id"],
                fence=self.co.fence,
                state="blocked",
                decision={**decision, "blocked": outcome.reason},
            )
            return S.blocked(outcome.reason, self.co.after(S.BLOCKED_RECHECK_SECONDS), outcome.error_code)
        return self.fail_step(sr, "the executor returned an unknown result")

    def deadline_for(self, body: dict[str, Any], now: datetime) -> datetime | None:
        return S.deadline_after(now, (body.get("budget") or {}).get("minutes"))

    def executor_done(
        self,
        name: str,
        body: dict[str, Any],
        sr: dict[str, Any],
        scope: Scope,
        outcome: StepDone,
        decision: dict[str, Any],
    ) -> Status:
        output = dict(outcome.output) if outcome.output is not None else {}
        problems = self.output_problems(body, output)
        if not problems:
            probe = scope.child()
            probe.steps[name] = {"output": output, "state": "succeeded"}
            problems = self.check_problems(body, probe)
        if problems:
            return self.executor_failed(
                body,
                sr,
                StepFailed(
                    error="invalid output: " + "; ".join(problems[:3]),
                    retryable=True,
                    agent_run_id=outcome.agent_run_id,
                ),
                decision,
            )
        done_decision = {
            "attempts": int(sr["attempts"]),
            "agent_run_id": outcome.agent_run_id or sr["agent_run_id"],
            "cost_usd": str(outcome.cost_usd) if outcome.cost_usd is not None else None,
            "unverified_checks": self.unverified_checks(body),
        }
        try:
            finished = self.finish(sr, "succeeded", done_decision, output, outcome.in_txn)
        except StepNotStored as exc:
            return self.fail_step(sr, exc.message)
        if finished and outcome.after_commit is not None:
            outcome.after_commit()
        self.record_step(scope, name, "succeeded", output)
        return S.DONE

    @staticmethod
    def output_problems(body: dict[str, Any], output: Any) -> list[str]:
        problem = reject_unstorable(output)
        if problem:
            return [problem]
        if "output_schema" in body:
            return output_problems(body["output_schema"], output)
        return []

    @staticmethod
    def check_problems(body: dict[str, Any], probe: Scope) -> list[str]:
        problems = []
        for check in body.get("checks") or []:
            expression = check["validate"]
            if evaluates(expression) and not truthy(expression, probe):
                problems.append(f"check failed: {expression}")
        return problems

    @staticmethod
    def unverified_checks(body: dict[str, Any]) -> list[str]:
        return [c["validate"] for c in body.get("checks") or [] if not evaluates(c["validate"])]

    def executor_failed(
        self, body: dict[str, Any], sr: dict[str, Any], outcome: StepFailed, decision: dict[str, Any]
    ) -> Status:
        attempts = int(sr["attempts"])
        if outcome.retryable and attempts < int(sr["max_attempts"]):
            retry_at = self.now() + timedelta(seconds=self.backoff_seconds(body))
            self.repo.update_step(
                self.root_id,
                sr["id"],
                fence=self.co.fence,
                state="running",
                agent_run_id=outcome.agent_run_id,
                decision={
                    **decision,
                    "open_attempt": None,
                    "retry_after": retry_at.isoformat(),
                    "last_error": outcome.error,
                    "last_error_code": outcome.error_code,
                },
            )
            return S.waiting("retry backoff", retry_at)
        return self.fail_step(sr, outcome.error, {"attempts": attempts, **(outcome.detail or {})}, outcome.error_code)

    def executor_waiting(self, sr: dict[str, Any], outcome: StepWaiting, decision: dict[str, Any]) -> Status:
        is_approval = outcome.reason == "approval"
        if outcome.reason == "agent_run":
            default = S.POLL_AGENT_SECONDS
        elif outcome.reason in S.PERSON_WAITS:
            default = S.person_wait_seconds()
        else:
            default = S.POLL_HUMAN_SECONDS
        wake = min(moment for moment in (outcome.resume_at, self.co.after(default)) if moment is not None)
        self.repo.update_step(
            self.root_id,
            sr["id"],
            fence=self.co.fence,
            state="waiting_for_approval" if is_approval else "running",
            agent_run_id=outcome.agent_run_id,
            decision={**decision, "waiting": outcome.reason, "detail": dict(outcome.detail or {})},
        )
        return S.waiting(outcome.reason, wake, approval=is_approval)

    def do_call(self, name: str, body: dict[str, Any], ctx: Ctx, sr: dict[str, Any], scope: Scope) -> Status:
        tool = body.get("call") or body.get("action")
        contract = contract_registry.get_contract(tool or "")
        if contract is None:
            held = contract_registry.in_flight_contract(tool or "")
            if held is not None and self.repo.invocation_exists(self.root_id, self.full_key(sr)):
                contract = held
        if contract is None:
            if contract_registry.REGISTRY.get(tool or "") is not None and self.repo.invocation_exists(
                self.root_id, self.full_key(sr)
            ):
                return S.blocked(
                    f"{tool} is switched off on this instance",
                    self.co.after(S.BLOCKED_RECHECK_SECONDS),
                    FEATURE_DISABLED,
                )
            return self.fail_step(sr, f"{tool} has no action contract")
        pinned = (self.info.contract_fingerprints or {}).get(contract.name)
        if pinned is not None and not contract.pin_matches(pinned):
            return S.blocked(
                f"the contract {contract.name} changed since this version was saved",
                self.co.after(S.BLOCKED_RECHECK_SECONDS),
            )
        executor = self.co.registry.action_executor(contract.name)
        if executor is None:
            return S.blocked(f"no executor is installed for {contract.name}", self.co.after(S.BLOCKED_RECHECK_SECONDS))
        try:
            resolved = {"input": resolve(body.get("input") or {}, scope)}
        except EvaluationError as exc:
            return self.fail_step(sr, str(exc))
        keys: list[str] = []
        if "dedupe_by" in body:
            try:
                keys = event_keys(evaluate_value(body["dedupe_by"], scope))
            except EvaluationError as exc:
                return self.fail_step(sr, f"dedupe_by: {exc}")
        sctx = self.context(name, body, "call", ctx, sr, resolved)
        try:
            plan = executor.plan(sctx)
        except LeaseLost:
            raise
        except Exception as exc:
            if is_action_blocked(exc):
                return self.blocked_by(exc)
            refusal = refusal_text(exc)
            if refusal is not None:
                return self.fail_step(sr, refusal, code=getattr(exc, "code", None))
            logger.warning("workflow step %s: planning raised", sr["step_path"], exc_info=True)
            return self.fail_step(sr, f"planning failed: {type(exc).__name__}: {exc}", code=getattr(exc, "code", None))
        problem = self.plan_problem(contract, plan)
        if problem:
            return self.fail_step(sr, problem)
        plan = replace(
            plan,
            approvals=approval_specs(body.get("approval"), rework_rules.in_rework_branch(ctx.branch)),
            business_event_key=plan.business_event_key or (",".join(sorted(keys)) if keys else None),
        )
        if contract.effect == "write" and self.run["mode"] == "test":
            return self.simulate(name, sr, scope, executor, sctx, plan)
        if contract.effect == "write" and ctx.rework is not None and ctx.iteration > 0:
            carried = self.carry_forward(name, ctx, sr, scope, contract, plan)
            if carried is not None:
                return carried
        if (
            keys
            and not self.info.replay_tree
            and not self.repo.invocation_exists(self.root_id, self.full_key(sr))
            and self.all_notified(name, keys)
        ):
            self.finish(sr, "skipped", {"deduped": True, "keys": keys})
            return S.DONE
        return self.dispatch(name, body, sr, scope, executor, sctx, plan, contract, keys)

    @staticmethod
    def plan_problem(contract: contract_registry.ActionContract, plan: EffectPlan) -> str | None:
        if plan.contract_name != contract.name or plan.effect != contract.effect or plan.retry != contract.retry:
            return "the executor's plan does not match the action contract"
        for label, value in (("payload", plan.payload), ("destination", plan.destination)):
            found = reject_unstorable(value)
            if found:
                return f"the plan's {label} cannot be stored: {found}"
        return None

    def all_notified(self, step: str, keys: list[str]) -> bool:
        artifact = self.run["artifact_id"]
        source, also = step_key_sources(step)
        return all(
            any(self.repo.event_status(artifact, s, key, "")["notified"] for s in (source, *also)) for key in keys
        )

    def simulate(
        self, name: str, sr: dict[str, Any], scope: Scope, executor: Any, sctx: StepContext, plan: EffectPlan
    ) -> Status:
        try:
            produced = dict(executor.simulate(sctx, plan))
        except LeaseLost:
            raise
        except Exception as exc:
            logger.warning("workflow step %s: simulation raised", sr["step_path"], exc_info=True)
            return self.fail_step(sr, f"simulation failed: {type(exc).__name__}: {exc}")
        if reject_unstorable(produced):
            produced = {}
        receipt = {
            "label": "simulated",
            "contract": plan.contract_name,
            "payload_hash": digest_of(plan.payload),
            "destination_digest": digest_of(plan.destination),
            "business_event_key": plan.business_event_key,
        }
        output = {**produced, "simulated": True}
        decision = {"simulated": True, "receipt": receipt, "planned": planned_view(plan, receipt["payload_hash"])}
        self.finish(sr, "succeeded", decision, output)
        self.record_step(scope, name, "succeeded", output)
        return S.DONE

    def dispatch(
        self,
        name: str,
        body: dict[str, Any],
        sr: dict[str, Any],
        scope: Scope,
        executor: Any,
        sctx: StepContext,
        plan: EffectPlan,
        contract: contract_registry.ActionContract,
        keys: list[str],
    ) -> Status:
        payload_hash = digest_of(plan.payload)
        evidence = digest_of(plan.evidence) if plan.evidence is not None else None
        policy = digest_of(plan.policy) if plan.policy is not None else None
        if plan.approvals and (evidence is None or policy is None):
            return self.fail_step(sr, "an action that needs approval must supply its evidence and policy")
        stopped = self.guard()
        if stopped is not None:
            return stopped
        recovered = self.recover_committed(name, sr, scope, executor, sctx, plan)
        if recovered is not None:
            return recovered
        granted = self.verdict(getattr(executor, "authorize", None), plan, sctx)
        if isinstance(granted, Status):
            return granted
        sctx = replace(sctx, credential_subject_user_id=getattr(granted, "credential_subject_user_id", None))
        try:
            invocation, _ = self.co.dispatcher.plan_invocation(
                root_run_id=self.root_id,
                run_id=self.run["id"],
                invocation_key=self.full_key(sr),
                contract_name=contract.name,
                effect=contract.effect,
                retry=contract.retry,
                payload_hash=payload_hash,
                destination_digest=digest_of(plan.destination),
                credential_subject_user_id=getattr(granted, "credential_subject_user_id", None),
                consent_id=getattr(granted, "consent_id", None),
                business_event_key=plan.business_event_key,
                approvals_required=len(plan.approvals),
                evidence_digest=evidence,
                policy_digest=policy,
                step_run_id=sr["id"],
                fence=self.co.fence,
            )
        except PayloadConflict as exc:
            return self.fail_step(sr, str(exc))
        bound_subject = invocation.get("credential_subject_user_id")
        bound_consent = invocation.get("consent_id")
        if (getattr(granted, "credential_subject_user_id", None), getattr(granted, "consent_id", None)) != (
            bound_subject,
            bound_consent,
        ):
            return S.blocked(
                "authority now names another credential subject or consent than this invocation was planned with",
                self.co.after(S.BLOCKED_RECHECK_SECONDS),
            )
        sctx = replace(sctx, credential_subject_user_id=bound_subject)
        for _ in range(DISPATCH_PASSES):
            invocation = self.co.dispatcher.get_invocation(invocation["id"])
            assert invocation is not None
            state = invocation["state"]
            current = self.repo.get_step(sr["id"]) or sr
            if current["finished_at"] is not None:
                return self.replay(name, current, scope)
            if state == "succeeded":
                if getattr(contract, "asynchronous", False):
                    return self.observe_async(name, current, scope, executor, sctx, plan, contract, invocation)
                return self.finish_recorded(name, current, scope, invocation, plan, executor, sctx)
            if state == "outcome_unknown":
                self.repo.update_step(
                    self.root_id,
                    sr["id"],
                    fence=self.co.fence,
                    state="blocked",
                    decision={**(current["decision"] or {}), "outcome_unknown": True},
                )
                return S.unknown(f"the outcome of {contract.name} is unknown; reconcile it")
            if state == "cancelled":
                return S.CANCEL
            if state in ("claimed", "sent"):
                return S.waiting("an attempt is in flight", self.co.after(S.CLAIM_CONTENTION_SECONDS))
            decision = dict(current["decision"] or {})
            if state == "failed":
                self.repo.settle_pending(invocation["id"], False, fence=self.co.fence)
                if self.marked_not_sent(invocation):
                    return self.fail_step(sr, "a person marked it as not sent")
                if int(current["attempts"]) >= int(current["max_attempts"]) or decision.get("permanent"):
                    return self.fail_step(
                        sr, decision.get("last_error") or "the action was refused", code=decision.get("last_error_code")
                    )
                retry_after = parse_time(decision.get("retry_after"))
                if retry_after is not None and self.now() < retry_after:
                    return S.waiting("retry backoff", retry_after)
            elif int(current["attempts"]) >= int(current["max_attempts"]):
                return self.fail_step(sr, "no attempts are left")
            approval_ids: tuple[str, ...] = ()
            if plan.approvals:
                gate = self.co.registry.gate.evaluate(sctx, invocation, plan)
                if gate.status == "pending":
                    self.repo.update_step(
                        self.root_id,
                        sr["id"],
                        fence=self.co.fence,
                        state="waiting_for_approval",
                        decision={**decision, "waiting": "approval", "detail": dict(gate.detail or {})},
                    )
                    expires = parse_time((gate.detail or {}).get("expires_at"))
                    wake = self.co.after(S.person_wait_seconds())
                    return S.waiting("approval", min(wake, expires) if expires else wake, approval=True)
                if gate.status in ("denied", "expired"):
                    feedback = self.denial_feedback(name, sctx, gate, plan) if gate.status == "denied" else None
                    reason = (gate.detail or {}).get("reason")
                    because = f": {reason}" if isinstance(reason, str) and reason else ""
                    rejected = {"error": f"approval {gate.status}{because}", "rejected": True}
                    if feedback is not None:
                        rejected["rework"] = feedback
                    self.finish(sr, "failed", rejected)
                    shown = "" if self.run["parent_run_id"] is not None else because
                    return S.rejected(f"approval {gate.status} for step {sr['step_path']}{shown}", feedback)
                approval_ids = gate.approval_ids
            stopped = self.guard()
            if stopped is not None:
                return stopped
            again = self.verdict(getattr(executor, "authorize", None), plan, sctx)
            if isinstance(again, Status):
                return again
            if (getattr(again, "credential_subject_user_id", None), getattr(again, "consent_id", None)) != (
                bound_subject,
                bound_consent,
            ):
                return S.blocked(
                    "authority now names another credential subject or consent than this invocation was planned with",
                    self.co.after(S.BLOCKED_RECHECK_SECONDS),
                )
            outcome = self.attempt(body, sr, contract, executor, sctx, plan, invocation, approval_ids, decision, keys)
            if outcome is not None:
                return outcome
        return S.waiting("dispatch in progress", self.co.after(S.CLAIM_CONTENTION_SECONDS))

    def observe_async(
        self,
        name: str,
        sr: dict[str, Any],
        scope: Scope,
        executor: Any,
        sctx: StepContext,
        plan: EffectPlan,
        contract: contract_registry.ActionContract,
        invocation: dict[str, Any],
    ) -> Status:
        observe = getattr(executor, "observe", None)
        if observe is None:
            return S.blocked(f"{contract.name} has no observer installed", self.co.after(S.BLOCKED_RECHECK_SECONDS))
        try:
            observation = observe(sctx, plan)
        except LeaseLost:
            raise
        except Exception as exc:
            if is_action_blocked(exc):
                return self.blocked_by(exc)
            logger.warning("workflow step %s: observing the operation raised", sr["step_path"], exc_info=True)
            return S.waiting("external", self.co.after(S.POLL_AGENT_SECONDS))
        late = self.guard()
        if late is not None:
            return late
        if observation.status == "pending":
            decision = dict(sr["decision"] or {})
            self.repo.update_step(
                self.root_id,
                sr["id"],
                fence=self.co.fence,
                state="running",
                decision={**decision, "waiting": "external", "detail": dict(observation.detail or {})},
            )
            return S.waiting("external", observation.resume_at or self.co.after(S.POLL_AGENT_SECONDS))
        if observation.status == "failed":
            self.repo.settle_pending(invocation["id"], True, fence=self.co.fence)
            return self.fail_step(sr, observation.error or "the operation failed", code=observation.error_code)
        output = dict(observation.output) if observation.output is not None else {}
        problems = self.read_problems({}, contract, output)
        if not problems:
            problems = self.output_problems(dict(sctx.body), output)
        if problems:
            return self.fail_step(sr, "invalid output: " + "; ".join(problems[:3]))
        self.repo.settle_pending(invocation["id"], True, fence=self.co.fence)
        self.finish(sr, "succeeded", {"asynchronous": True, "invocation_id": invocation["id"]}, output)
        self.record_step(scope, name, "succeeded", output)
        return S.DONE

    @staticmethod
    def denial_feedback(name: str, sctx: StepContext, gate: Any, plan: EffectPlan) -> dict[str, Any] | None:
        detail = dict(gate.detail or {})
        if not rework_rules.in_rework_branch(sctx.branch):
            return None
        if not detail.get("approval_id") or detail.get("code") in rework_rules.NON_REPEATING_CODES:
            return None
        return {
            "step": name,
            "reason": rework_rules.clean_reason(detail.get("reason")),
            "payload": rework_rules.bounded_payload(dict(plan.payload)),
            "approval_id": detail["approval_id"],
        }

    def carry_forward(
        self,
        name: str,
        ctx: Ctx,
        sr: dict[str, Any],
        scope: Scope,
        contract: contract_registry.ActionContract,
        plan: EffectPlan,
    ) -> Status | None:
        if rework_rules.is_repeatable(contract.name) or ctx.rework is None:
            return None
        prior = self.repo.accepted_write_before(self.root_id, self.run["id"], name, ctx.rework.prefix, ctx.iteration)
        if prior is None:
            return None
        if prior["payload_hash"] != digest_of(plan.payload):
            return self.fail_step(
                sr,
                f"accepted_write_changed: {name} was already sent in round {prior['iteration'] + 1} "
                "and this round would send something else",
                {"code": "accepted_write_changed", "from_iteration": prior["iteration"]},
            )
        output = dict(prior["output"] or {})
        self.finish(
            sr,
            "succeeded",
            {"carried_forward": True, "from_iteration": prior["iteration"], "invocation_id": prior["invocation_id"]},
            output,
        )
        self.record_step(scope, name, "succeeded", output)
        return S.DONE

    def recover_committed(
        self, name: str, sr: dict[str, Any], scope: Scope, executor: Any, sctx: StepContext, plan: EffectPlan
    ) -> Status | None:
        committed = getattr(executor, "committed_output", None)
        if plan.effect != "write" or committed is None:
            return None
        key = self.full_key(sr)
        found = next(
            (i for i in self.repo.invocations_for_root(self.root_id) if i["invocation_key"] == key),
            None,
        )
        if found is None or found["state"] != "succeeded" or not committed(sctx, plan, found["id"]):
            return None
        return self.finish_recorded(name, self.repo.get_step(sr["id"]) or sr, scope, found, plan, executor, sctx)

    def finish_recorded(
        self,
        name: str,
        sr: dict[str, Any],
        scope: Scope,
        invocation: dict[str, Any],
        plan: EffectPlan,
        executor: Any,
        sctx: StepContext,
    ) -> Status:
        receipt = next((r for r in self.repo.invocations_for_root(self.root_id) if r["id"] == invocation["id"]), None)
        provider_ref = None
        if receipt and receipt["receipts"]:
            provider_ref = receipt["receipts"][-1].get("provider_ref")
        decision = sr["decision"] or {}
        last_receipt = receipt["receipts"][-1]["id"] if receipt and receipt["receipts"] else None
        bound = decision.get("receipt_id") is not None and decision.get("receipt_id") == last_receipt
        output = dict(decision.get("unknown_output") or {}) if bound else {}
        if plan.effect == "write" and provider_ref and "ref" not in output:
            output["ref"] = provider_ref
        output = plan.recovered(output)
        committed = getattr(executor, "committed_output", None)
        if plan.effect == "write" and committed is not None:
            for key, value in (committed(sctx, plan, invocation["id"]) or {}).items():
                output.setdefault(key, value)
        if plan.effect == "read":
            contract = contract_registry.get_contract(plan.contract_name)
            problems = self.read_problems({}, contract, output) if contract else ["the contract is gone"]
            if problems:
                return self.fail_step(
                    sr,
                    "the answer of this read was lost before it was saved; run the step again",
                    {"lost_output": True},
                )
        self.repo.settle_pending(invocation["id"], True, fence=self.co.fence)
        self.finish(sr, "succeeded", {"recovered": True, "invocation_id": invocation["id"]}, output)
        self.record_step(scope, name, "succeeded", output)
        return S.DONE

    def attempt(
        self,
        body: dict[str, Any],
        sr: dict[str, Any],
        contract: contract_registry.ActionContract,
        executor: Any,
        sctx: StepContext,
        plan: EffectPlan,
        invocation: dict[str, Any],
        approval_ids: tuple[str, ...],
        decision: dict[str, Any],
        keys: list[str],
    ) -> Status | None:
        artifact = self.run["artifact_id"]
        live = self.run["mode"] == "live"

        def in_claim(conn: Any, inv: dict[str, Any]) -> None:
            if keys and live:
                source, also = step_key_sources(sctx.step_name)
                claim_events_in(conn, artifact, source, keys, inv["id"], also)

        try:
            claimed = self.co.dispatcher.claim_attempt(
                invocation["id"],
                worker=self.co.worker,
                approval_ids=approval_ids,
                fence=self.co.fence,
                in_claim=in_claim,
            )
        except AlreadyNotified:
            self.finish(sr, "skipped", {"deduped": True, "keys": keys})
            return S.DONE
        except EventsBusy:
            return S.waiting("another run is notifying the same events", self.co.after(S.CLAIM_CONTENTION_SECONDS))
        except EventsPartial as exc:
            return self.fail_step(sr, f"{exc.message}; the rest of this payload was not sent", {"keys": keys})
        except RunCancelled:
            return S.CANCEL
        except IterationRetired:
            return S.waiting("the round is being retired", self.co.after(S.CLAIM_CONTENTION_SECONDS))
        except WorkflowPaused:
            return S.blocked("the workflow is paused", self.co.after(S.BLOCKED_RECHECK_SECONDS), WORKFLOW_PAUSED)
        except ActivationReplaced:
            return S.failed(ACTIVATION_REPLACED_REASON, ACTIVATION_REPLACED)
        except ActivationInactive as exc:
            return S.failed(f"authority changed: {exc.message}")
        except DryRunWrite:
            return self.fail_step(sr, "a test run sends nothing")
        except AlreadyInFlight:
            return S.waiting("an attempt is in flight", self.co.after(S.CLAIM_CONTENTION_SECONDS))
        except AlreadyCompleted:
            return None
        except OutcomeUnknown:
            return S.unknown(f"the outcome of {contract.name} is unknown; reconcile it")
        except AttemptsExhausted:
            return self.fail_step(
                sr, decision.get("last_error") or "no attempts are left", code=decision.get("last_error_code")
            )
        except ApprovalNotValid as exc:
            return self.fail_step(sr, f"the approval is no longer valid: {exc.message}")
        except AuthorityRevoked as exc:
            return S.blocked(f"not authorized: {exc.message}", self.co.after(S.BLOCKED_RECHECK_SECONDS), exc.code)
        bumped = self.repo.update_step(
            self.root_id, sr["id"], fence=self.co.fence, state="running", keep_decision=True, attempts_delta=1
        )
        number = int(bumped["attempts"]) if bumped else int(sr["attempts"]) + 1
        if not self.co.dispatcher.mark_sent(claimed["id"], fence=self.co.fence):
            return S.waiting("the attempt was closed", self.co.after(S.CLAIM_CONTENTION_SECONDS))
        reference = AttemptRef(
            invocation_id=invocation["id"],
            attempt_id=claimed["id"],
            attempt_no=int(claimed["attempt_no"]),
            keyed=contract.retry == "keyed",
        )
        try:
            result = executor.send(sctx, plan, reference)
        except LeaseLost:
            raise
        except Exception as exc:
            if is_action_blocked(exc):
                self.repo.withdraw_attempt(self.root_id, claimed["id"], fence=self.co.fence)
                return self.blocked_by(exc)
            logger.warning("workflow step %s: send raised", sr["step_path"], exc_info=True)
            result = SendResult(
                "unknown" if contract.effect == "write" else "rejected",
                error=f"{type(exc).__name__}: {exc}",
            )
        return self.record(body, sr, contract, plan, claimed, result, number)

    def record(
        self,
        body: dict[str, Any],
        sr: dict[str, Any],
        contract: contract_registry.ActionContract,
        plan: EffectPlan,
        claimed: dict[str, Any],
        result: SendResult,
        number: int,
    ) -> Status | None:
        outcome = result.outcome
        error = result.error
        output: dict[str, Any] = dict(result.output) if result.output is not None else {}
        if outcome == "accepted":
            if contract.effect == "read":
                problems = self.read_problems(body, contract, output)
                if problems:
                    outcome, error = "rejected", "invalid output: " + "; ".join(problems[:3])
            elif reject_unstorable(output):
                output = {}
            if outcome == "accepted" and result.provider_ref and contract.effect == "write" and "ref" not in output:
                output = {**output, "ref": result.provider_ref}
        elif outcome not in ("rejected", "unknown", "not_sent"):
            outcome, error = "unknown", f"the executor returned an unknown outcome {result.outcome!r}"
        not_sent = 0
        code = result.error_code
        if outcome == "not_sent":
            before = self.repo.get_step(sr["id"]) or sr
            not_sent = int((before["decision"] or {}).get("not_sent") or 0) + 1
            code = NOT_SENT
            error = f"not sent: {error or 'nothing left this instance'}"
        live = self.run["mode"] == "live"
        finished_here: list[bool] = []

        def hook(conn: Any, receipt: dict[str, Any]) -> None:
            if live and outcome in ("rejected", "accepted", "not_sent"):
                settle_pending_in(conn, claimed["invocation_id"], outcome == "accepted")
            if outcome in ("rejected", "not_sent"):
                merge_step_decision_in(conn, sr["id"], {"last_error": error, "last_error_code": code})
            if outcome == "not_sent":
                return_step_attempt_in(conn, sr["id"])
            if outcome == "accepted" and not getattr(contract, "asynchronous", False):
                finished_here.append(self.repo_finish_in(conn, sr["id"], number, claimed, receipt, output))

        receipt = self.co.dispatcher.record_result(
            claimed["id"],
            outcome,
            provider_ref=result.provider_ref,
            response_digest=result.response_digest,
            error=error,
            fence=self.co.fence,
            in_txn=hook,
        )
        if any(finished_here):
            self.repo.step_spans([sr["id"]])
        if outcome == "accepted":
            if getattr(contract, "asynchronous", False):
                self.repo.merge_step_decision(
                    self.root_id, sr["id"], {"asynchronous": True, "operation": output}, fence=self.co.fence
                )
            else:
                self.co.last_output[sr["id"]] = output
            return None
        if outcome == "unknown":
            current = self.repo.get_step(sr["id"]) or sr
            self.repo.update_step(
                self.root_id,
                sr["id"],
                fence=self.co.fence,
                state="blocked",
                decision={
                    **(current["decision"] or {}),
                    "outcome_unknown": True,
                    "last_error": error,
                    "receipt_id": receipt["id"],
                    "unknown_output": output if not reject_unstorable(output) else {},
                },
            )
            return S.unknown(f"the outcome of {contract.name} is unknown; reconcile it")
        if not_sent:
            self.retry_not_sent(sr, error, not_sent)
            return None
        retry_at = self.now() + timedelta(
            seconds=self.backoff_seconds(body, WRITE_BACKOFF_SECONDS if contract.effect == "write" else 0)
        )
        current = self.repo.get_step(sr["id"]) or sr
        self.repo.update_step(
            self.root_id,
            sr["id"],
            fence=self.co.fence,
            decision={
                **(current["decision"] or {}),
                "last_error": error,
                "last_error_code": result.error_code,
                "retry_after": retry_at.isoformat(),
                "permanent": bool(result.permanent),
            },
        )
        return None

    def retry_not_sent(self, sr: dict[str, Any], error: str | None, count: int) -> None:
        current = self.repo.get_step(sr["id"]) or sr
        decision = {**(current["decision"] or {}), "not_sent": count, "last_error_code": NOT_SENT}
        if count > NOT_SENT_RETRIES:
            decision |= {
                "last_error": f"{error} (tried {count} times)",
                "retry_after": None,
                "permanent": True,
            }
        else:
            retry_at = self.now() + timedelta(seconds=NOT_SENT_BACKOFF_SECONDS[count - 1])
            decision |= {"last_error": error, "retry_after": retry_at.isoformat(), "permanent": False}
        self.repo.update_step(self.root_id, sr["id"], fence=self.co.fence, decision=decision)

    def marked_not_sent(self, invocation: dict[str, Any]) -> bool:
        dispatcher = self.co.dispatcher
        latest = dispatcher.latest_receipt(invocation["id"])
        if latest is None or latest["state"] != "reconciled_not_sent":
            return False
        counted = [a for a in dispatcher.list_attempts(invocation["id"]) if a["state"] != "not_sent"]
        return len(counted) >= int(invocation["max_attempts"])

    def read_problems(self, body: dict[str, Any], contract: contract_registry.ActionContract, output: Any) -> list[str]:
        problem = reject_unstorable(output)
        if problem:
            return [problem]
        problems = json_schema_problems(contract.output_schema, output)
        if not problems and "output_schema" in body:
            problems = output_problems(body["output_schema"], output)
        return problems

    def repo_finish_in(
        self, conn: Any, step_run_id: str, number: int, claimed: dict[str, Any], receipt: dict[str, Any], output: Any
    ) -> bool:
        from src.repositories.workflow_engine_pg import finish_step_in

        return finish_step_in(
            conn,
            step_run_id,
            "succeeded",
            {"attempts": number, "invocation_id": claimed["invocation_id"], "receipt_id": receipt["id"]},
            output,
        )

    def control_do(self, name: str, body: dict[str, Any], ctx: Ctx, scope: Scope) -> Status:
        sr = self.ensure(name, ctx)
        result = self.steps(body["do"], ctx, scope)
        return self.close_control(name, sr, result, scope, {})

    def close_control(
        self, name: str, sr: dict[str, Any], result: Status, scope: Scope, decision: dict[str, Any]
    ) -> Status:
        if result.finished and sr["finished_at"] is None:
            ended = result.kind == "ended"
            merged = {**decision, "ended": True} if ended else decision
            self.finish(sr, "succeeded", merged or None, None)
        return result

    def control_switch(self, name: str, body: dict[str, Any], ctx: Ctx, scope: Scope) -> Status:
        sr = self.ensure(name, ctx)
        decision = dict(sr["decision"] or {})
        cases = body["switch"]
        if "case" not in decision and self.seeded_before_start() and rework_rules.in_rework_branch(ctx.branch):
            saved = self.co.seed_decision(self.run, name, ctx.branch, ctx.iteration)
            if "case" in saved:
                decision = {"case": saved["case"]}
        if "case" not in decision and "case" in self.source_decision(sr):
            decision = {"case": self.source_decision(sr)["case"]}
            self.repo.update_step(self.root_id, sr["id"], fence=self.co.fence, state="running", decision=decision)
        if "case" not in decision:
            decision = {"case": self.pick_case(cases, scope)}
            self.repo.update_step(self.root_id, sr["id"], fence=self.co.fence, state="running", decision=decision)
        chosen = decision["case"]
        if chosen == "none":
            return self.close_control(name, sr, S.ENDED, scope, decision)
        case = cases[chosen]
        branch = case.get("do") if "do" in case else case.get("default")
        if branch == "end":
            return self.close_control(name, sr, S.ENDED, scope, decision)
        result = self.steps(branch, ctx, scope)
        return self.close_control(name, sr, result, scope, decision)

    @staticmethod
    def pick_case(cases: list[dict[str, Any]], scope: Scope) -> int | str:
        default = None
        for index, case in enumerate(cases):
            if "default" in case:
                default = index
                continue
            if truthy(case["when"], scope):
                return index
        return default if default is not None else "none"

    def mark_started(self, sr: dict[str, Any]) -> dict[str, Any]:
        if sr.get("started_at") is not None or sr.get("finished_at") is not None:
            return sr
        return (
            self.repo.update_step(self.root_id, sr["id"], fence=self.co.fence, state="running", keep_decision=True)
            or sr
        )

    def control_fork(self, name: str, body: dict[str, Any], ctx: Ctx, scope: Scope) -> Status:
        sr = self.mark_started(self.ensure(name, ctx))
        aggregate = S.DONE
        ended = False
        for branch_name, branch in body["fork"].items():
            if aggregate.kind in ("failed", "rejected", "cancel"):
                break
            result = self.body(branch_name, branch, ctx, scope)
            if result.kind == "ended":
                ended = True
                continue
            aggregate = S.worst(aggregate, result)
        if aggregate.kind != "done":
            return aggregate
        output = {branch: scope.steps.get(branch, {}).get("output") for branch in body["fork"]}
        if sr["finished_at"] is None:
            self.finish(sr, "succeeded", {"branches": list(body["fork"]), "ended": ended} if ended else None, output)
        self.record_step(scope, name, "succeeded", output)
        return S.ENDED if ended else S.DONE

    def control_rework(self, name: str, body: dict[str, Any], ctx: Ctx, scope: Scope) -> Status:
        block = body["rework"]
        limit = int(block["max_repeats"])
        sr = self.mark_started(self.ensure(name, ctx))
        decision = dict(sr["decision"] or {})
        if self.seeded_before_start() and "iteration" not in decision:
            saved = self.co.seed_decision(self.run, name, ctx.branch, ctx.iteration)
            decision = {
                "iteration": int(saved.get("iteration", 0)),
                "phase": "running",
                "feedback": saved.get("feedback"),
            }
        elif "iteration" not in decision and "iteration" in self.source_decision(sr):
            saved = self.source_decision(sr)
            decision = {"iteration": int(saved["iteration"]), "phase": "running", "feedback": saved.get("feedback")}
        while True:
            iteration = int(decision.get("iteration", 0))
            if decision.get("phase") == "retiring":
                waiting = self.drain_iteration(name, ctx, iteration)
                if waiting is not None:
                    return waiting
                decision = {"iteration": iteration + 1, "phase": "running", "feedback": decision.get("feedback")}
                self.repo.advance_iteration(self.root_id, sr["id"], decision, fence=self.co.fence)
                continue
            ref = ReworkRef(name, sr["id"], f"{ctx.branch}{name}{rework_rules.BRANCH_MARK}")
            inner = scope.child()
            inner.variables["rework"] = rework_rules.feedback_variable(decision.get("feedback"), iteration, limit)
            inner_ctx = Ctx(rework_rules.iteration_branch(ctx.branch, name, iteration), iteration, ref)
            result = self.steps(block["do"], inner_ctx, inner)
            if result.kind == "rejected" and result.feedback is not None:
                if iteration >= limit:
                    return S.rejected(f"{result.reason}; the rework block {name} used its {limit} repeats")
                stopped = self.guard()
                if stopped is not None:
                    return stopped
                decision = {"iteration": iteration, "phase": "retiring", "feedback": result.feedback}
                self.repo.start_retirement(
                    self.root_id,
                    self.run["id"],
                    sr["id"],
                    decision,
                    rework_rules.iteration_branch(ctx.branch, name, iteration),
                    fence=self.co.fence,
                )
                continue
            if result.finished:
                scope.steps.update(inner.steps)
            return self.close_control(name, sr, result, scope, decision)

    def drain_iteration(self, name: str, ctx: Ctx, iteration: int) -> Status | None:
        stopped = self.guard()
        if stopped is not None:
            return stopped
        prefix = rework_rules.iteration_branch(ctx.branch, name, iteration)
        found = self.repo.retire_iteration(self.root_id, self.run["id"], prefix, fence=self.co.fence)
        agents = [step for step in found["open_steps"] if {"agent", "human"} & set(self.co_body(step))]
        cancelled = [self.co.cancel_open_step(step) for step in agents]
        if not all(cancelled) or [step for step in agents if not self.co.open_step_stopped(step)]:
            return S.waiting(
                f"round {iteration + 1} of {name} is still stopping", self.co.after(S.BLOCKED_RECHECK_SECONDS)
            )
        if found["unknown"]:
            return S.unknown(f"a send of round {iteration + 1} of {name} has an unknown outcome; settle it first")
        if found["inflight"]:
            return S.waiting(
                f"round {iteration + 1} of {name} is still finishing", self.co.after(S.CLAIM_CONTENTION_SECONDS)
            )
        for step in found["open_steps"]:
            if step.get("accepted_invocation_id"):
                recovered = {"ref": step["accepted_ref"]} if step.get("accepted_ref") else {}
                recovered.update(dict((step["decision"] or {}).get("unknown_output") or {}))
                self.repo.finish_step(
                    self.root_id,
                    step["id"],
                    "succeeded",
                    {"recovered": True, "invocation_id": step["accepted_invocation_id"]},
                    recovered,
                    fence=self.co.fence,
                    during_retirement=True,
                )
            else:
                self.repo.finish_step(
                    self.root_id,
                    step["id"],
                    "failed",
                    {"retired": True, "iteration": iteration},
                    None,
                    fence=self.co.fence,
                    during_retirement=True,
                )
        return self.guard()

    def co_body(self, step: dict[str, Any]) -> dict[str, Any]:
        return self.info.step_bodies.get(step["step_path"]) or {}

    def control_for(self, name: str, body: dict[str, Any], ctx: Ctx, scope: Scope) -> Status:
        loop = body["for"]
        sr = self.ensure(name, ctx)
        decision = dict(sr["decision"] or {})
        limit = int(loop["max_iterations"])
        items: list[Any] | None = None
        if "in" in loop:
            if "items" not in decision and "items" in self.source_decision(sr):
                decision = {"items": self.source_decision(sr)["items"]}
                self.repo.update_step(self.root_id, sr["id"], fence=self.co.fence, state="running", decision=decision)
            if "items" not in decision:
                found = resolve(loop["in"], scope)
                if not isinstance(found, list):
                    return self.fail_step(sr, f"{loop['in']} is not a list")
                if len(found) > limit:
                    return self.fail_step(sr, f"{len(found)} items exceed max_iterations {limit}")
                problem = reject_unstorable(found)
                if problem:
                    return self.fail_step(sr, problem)
                decision = {"items": found}
                self.repo.update_step(self.root_id, sr["id"], fence=self.co.fence, state="running", decision=decision)
            items = decision["items"]
        variable = loop.get("as", "item")
        count = 0
        for index in range(limit):
            if items is not None:
                if index >= len(items):
                    break
                value: Any = items[index]
            else:
                value = index
                gate = self.repo.ensure_step(
                    self.root_id, self.run["id"], f"{name}:iter", ctx.branch, index, 1, fence=self.co.fence
                )
                gate_decision = dict(gate["decision"] or {})
                if "continue" not in gate_decision:
                    saved = self.source_decision(gate)
                    probe = scope.child()
                    probe.variables[variable] = index
                    gate_decision = (
                        {"continue": saved["continue"]}
                        if "continue" in saved
                        else {"continue": truthy(loop["while"], probe)}
                    )
                    self.repo.finish_step(
                        self.root_id, gate["id"], "succeeded", gate_decision, None, fence=self.co.fence
                    )
                if not gate_decision["continue"]:
                    break
            inner = scope.child()
            inner.variables[variable] = value
            result = self.steps(loop["do"], Ctx(f"{ctx.branch}{name}[{index}]/", index), inner)
            if result.kind == "ended":
                return self.close_control(name, sr, result, scope, decision)
            scope.steps.update({k: v for k, v in inner.steps.items() if k not in scope.steps or v != scope.steps[k]})
            if result.kind != "done":
                return result
            count += 1
        output = {"iterations": count}
        if sr["finished_at"] is None:
            self.finish(sr, "succeeded", {**decision, "iterations": count}, output)
        self.record_step(scope, name, "succeeded", output)
        return S.DONE


def is_action_blocked(exc: BaseException) -> bool:
    return isinstance(exc, ActionBlocked) or type(exc).__name__ == "ActionBlocked"


def refusal_text(exc: BaseException) -> str | None:
    from src.workflows.actions.errors import ActionRefused

    if not isinstance(exc, ActionRefused) or not exc.message or exc.message == exc.code:
        return None
    return exc.message[:1].upper() + exc.message[1:]


def parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def evaluate_value(expression: Any, scope: Scope) -> Any:
    if isinstance(expression, str) and evaluates(expression):
        return evaluate(expression, scope)
    return resolve(expression, scope)


def replay_event_context(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    out: dict[str, Any] = {}
    for key in ("trigger_kind", "started_at", "previous_success"):
        item = value.get(key)
        if item is not None and not isinstance(item, str):
            return None
        out[key] = item
    if out["trigger_kind"] is None:
        return None
    return out


def event_keys(value: Any) -> list[str]:
    if value is None:
        return []
    items = value if isinstance(value, list) else [value]
    keys = [stringify(item) for item in items if item is not None and stringify(item) != ""]
    return sorted(set(keys))


def approval_specs(raw: Any, in_rework: bool = False) -> tuple[ApprovalSpec, ...]:
    if raw is None:
        return ()
    stages = parse_policy(raw)
    specs: list[ApprovalSpec] = []
    for index, stage in enumerate(stages):
        later = next((s for s in stages[index + 1 :] if s.mode == "person"), None)
        escalating = stage.mode == "agent" and (stage.or_person or in_rework)
        hands_over = stage.or_person or (in_rework and stage.mode == "agent" and later is not None)
        specs.append(
            ApprovalSpec(
                policy=stage.mode,  # type: ignore[arg-type]
                approver_binding=stage.binding,
                escalate_person=hands_over,
                escalate_binding=stage.or_binding if stage.or_person else (later.binding if later else None),
                offer_escalation=escalating,
            )
        )
    return tuple(specs)
