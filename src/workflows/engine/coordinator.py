from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from src.repositories.workflow_engine_pg import CancelPending, merge_step_decision_in, settle_pending_in
from src.workflows import contracts as contract_registry
from src.workflows.dsl import BINDING_KINDS
from src.workflows.engine import status as S
from src.workflows.engine.evaluate import EvaluationError, Scope, output_problems, resolve
from src.workflows.engine.executors import (
    ExecutorRegistry,
    StepBlocked,
    StepContext,
    StepDone,
    StepFailed,
    StepOutcome,
    StepWaiting,
    registry,
)
from src.workflows.engine.recovery import Recovery, recovered_result
from src.workflows.engine.walk import Ctx, Walk
from src.workflows.errors import (
    ACTIVATION_REPLACED,
    ACTIVATION_REPLACED_REASON,
    BLOCKED_TOO_LONG,
    FEATURE_DISABLED,
    NESTED_VERSION_MOVED,
    RUN_TIME_LIMIT,
    SWITCH_OFF_ERROR,
    TICKS_LOST,
    WORKFLOW_PAUSED,
    ActivationInactive,
    NestingTooDeep,
    RunCancelled,
    WorkflowPaused,
)
from src.workflows.fence import Fence, LeaseLost
from src.workflows.locks import activation_runs
from src.workflows.run_record import record_finished_run

logger = logging.getLogger(__name__)

RETRIED_BY_THE_SWEEP = (LeaseLost, OperationalError, InterfaceError, PoolTimeout, ConnectionError, TimeoutError)

STOP_UNCONFIRMED = "job_stop_unconfirmed"
OPEN_STATES = ("queued", "running", "waiting_for_approval", "blocked", "outcome_unknown")
TERMINAL_STATES = ("rejected", "failed", "cancelled", "succeeded")
RESUMABLE_STATES = ("queued", "blocked", "waiting_for_approval", "outcome_unknown")
INPUT_STEP = "__input"
FROM_PREFIX = "from:"
LOST_TICK_LIMIT = 3
DEFAULT_BLOCKED_MAX_MINUTES = 1440
BLOCKED_MAX_MINUTES_LIMIT = 43200
BLOCKS_WITHOUT_TIME_LIMIT = (WORKFLOW_PAUSED, FEATURE_DISABLED)
BLOCKED_BACKOFF = ((timedelta(minutes=10), 60), (timedelta(hours=2), 300))
BLOCKED_SLOWEST_SECONDS = 900


def blocked_max_age() -> timedelta:
    from app.instance_config import get_value

    try:
        minutes = int(get_value("workflows", "blocked_run_max_minutes", default=DEFAULT_BLOCKED_MAX_MINUTES))
    except (TypeError, ValueError):
        minutes = DEFAULT_BLOCKED_MAX_MINUTES
    return timedelta(minutes=min(max(minutes, 1), BLOCKED_MAX_MINUTES_LIMIT))


def _span(limit: timedelta) -> str:
    minutes = int(limit.total_seconds() // 60)
    if minutes % 60 == 0:
        hours = minutes // 60
        return f"{hours} hour" if hours == 1 else f"{hours} hours"
    return f"{minutes} minute" if minutes == 1 else f"{minutes} minutes"


def blocked_recheck_seconds(age: timedelta) -> int:
    for under, seconds in BLOCKED_BACKOFF:
        if age < under:
            return seconds
    return BLOCKED_SLOWEST_SECONDS


@dataclass(frozen=True)
class TickResult:
    done: bool
    wake: datetime | None
    state: str


@dataclass
class RunInfo:
    run: dict[str, Any]
    definition: dict[str, Any]
    contract_fingerprints: dict[str, str]
    execution_snapshot: dict[str, Any]
    bindings: dict[str, dict[str, str]]
    binding_values: dict[str, str]
    input_value: Any = None
    start_step: str | None = None
    replay_tree: bool = False
    replay_context: dict[str, Any] | None = None
    step_bodies: dict[str, dict[str, Any]] = field(default_factory=dict)


class RunBudget:
    def __init__(self, repo: Any, root_run_id: str, run_id: str, fence: Fence | None = None):
        self.root_run_id = root_run_id
        self._repo = repo
        self._fence = fence
        self._run_id = run_id
        self.opened: list[str] = []

    def reserve(self, kind: str, bound_usd: Decimal, invocation_id: str | None = None) -> str | None:
        reservation = self._repo.reserve(
            root_run_id=self.root_run_id,
            run_id=self._run_id,
            invocation_id=invocation_id,
            kind=kind,
            bound_usd=bound_usd,
            fence=self._fence,
        )
        if reservation is not None:
            self.opened.append(reservation)
        return reservation

    def settle(self, reservation_id: str, actual_usd: Decimal) -> bool:
        return bool(self._repo.settle(reservation_id, actual_usd, fence=self._fence))

    def mark_unknown(self, reservation_id: str) -> bool:
        return bool(self._repo.mark_unknown(reservation_id, fence=self._fence))

    def release(self, reservation_id: str) -> bool:
        return bool(self._repo.release(reservation_id, fence=self._fence))


RERUN_CHAIN_LIMIT = 100
UNKNOWN_SEND_KEYS = ("receipt_id", "unknown_output")


def _settled_output(step: dict[str, Any], receipt: dict[str, Any]) -> dict[str, Any]:
    from src.workflows.actions.email import recorded_output

    decision = step["decision"] or {}
    output = dict(decision.get("unknown_output") or {}) if decision.get("receipt_id") == receipt["id"] else {}
    if receipt.get("provider_ref"):
        output.setdefault("ref", receipt["provider_ref"])
    for key, value in recorded_output(decision.get("send_record")).items():
        output.setdefault(key, value)
    return output


def rerun_source_steps(
    source_run_id: str, steps: list[dict[str, Any]], invocations: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    accepted = {
        invocation["step_run_id"]: invocation["receipts"][-1]
        for invocation in invocations
        if invocation["state"] == "succeeded"
        and invocation["receipts"]
        and invocation["receipts"][-1]["state"] == "reconciled_accepted"
        and contract_registry.in_flight_contract(str(invocation["contract_name"])) is None
    }
    result: list[dict[str, Any]] = []
    for step in steps:
        if step["run_id"] != source_run_id:
            continue
        receipt = accepted.get(step["id"])
        closed_by_the_run = step["state"] == "failed" and bool((step["decision"] or {}).get("cancelled"))
        if closed_by_the_run and receipt is not None:
            step = step | {"state": "succeeded", "output": _settled_output(step, receipt)}
        result.append(step)
    return result


def parse_start_step(trigger_key: str | None) -> str | None:
    if trigger_key and trigger_key.startswith(FROM_PREFIX):
        parts = trigger_key.split(":", 2)
        return parts[1] if len(parts) >= 2 and parts[1] else None
    return None


def rerun_key(step_name: str, client_key: str) -> str:
    return f"{FROM_PREFIX}{step_name}:{client_key}"


def step_names(definition: dict[str, Any]) -> list[str]:
    from src.workflows.validator import iter_steps

    return [name for name, _ in iter_steps(definition.get("do") or [])]


def _bodies(items: list[dict[str, Any]], out: dict[str, dict[str, Any]]) -> None:
    for item in items:
        for name, body in item.items():
            out[name] = body
            if isinstance(body.get("do"), list):
                _bodies(body["do"], out)
            for case in body.get("switch") or []:
                for key in ("do", "default"):
                    if isinstance(case.get(key), list):
                        _bodies(case[key], out)
            for branch_name, branch in (body.get("fork") or {}).items():
                _bodies([{branch_name: branch}], out)
            loop = body.get("for")
            if isinstance(loop, dict) and isinstance(loop.get("do"), list):
                _bodies(loop["do"], out)
            block = body.get("rework")
            if isinstance(block, dict) and isinstance(block.get("do"), list):
                _bodies(block["do"], out)


def _legacy_problem(bodies: dict[str, dict[str, Any]], visited: set[tuple[str, str]] | None = None) -> str | None:
    from src.repositories import workflows_repo

    seen = visited if visited is not None else set()
    for name, body in bodies.items():
        pinned = (body.get("workflow"), body.get("digest"))
        if isinstance(pinned[0], str) and isinstance(pinned[1], str) and pinned not in seen:
            seen.add((pinned[0], pinned[1]))
            version = workflows_repo().get_version_by_digest(pinned[0], pinned[1])
            if version is not None:
                child_bodies: dict[str, dict[str, Any]] = {}
                _bodies((version["definition"] or {}).get("do") or [], child_bodies)
                found = _legacy_problem(child_bodies, seen)
                if found is not None:
                    return f"nested workflow {name}: {found}"
        if (body.get("call") or body.get("action")) and body.get("checks"):
            return (
                f"step {name}: a call step does not run checks, so this definition cannot be trusted; "
                "remove the checks from this step in the workflow designer"
            )
        loop = body.get("for")
        if isinstance(loop, dict) and "in" in loop and "while" in loop:
            return (
                f"step {name}: this loop declares both 'in' and 'while' and only one can apply; "
                "keep one of them in the workflow designer"
            )
    return None


class Coordinator:
    def __init__(
        self,
        *,
        fence: Fence | None = None,
        clock: Callable[[], datetime] | None = None,
        executors: ExecutorRegistry | None = None,
        engine: Any = None,
        runs: Any = None,
        dispatcher: Any = None,
        approvals: Any = None,
        budgets: Any = None,
        events: Any = None,
        activations: Any = None,
        switch: Callable[[], bool] | None = None,
    ):
        self.fence = fence
        self._clock = clock or (lambda: datetime.now(UTC))
        self._executors = executors
        self._engine = engine
        self._runs = runs
        self._dispatcher = dispatcher
        self._approvals = approvals
        self._human_tasks: Any = None
        self._budgets = budgets
        self._events = events
        self._activations = activations
        self._switch = switch
        self.last_output: dict[str, Any] = {}
        self.run_deadline: datetime | None = None
        self.run_expired: str | None = None
        self.known_steps: dict[tuple[str, str, str, int], dict[str, Any]] = {}

    @property
    def engine(self) -> Any:
        if self._engine is None:
            from src.repositories import workflow_engine_repo

            self._engine = workflow_engine_repo()
        return self._engine

    @property
    def runs(self) -> Any:
        if self._runs is None:
            from src.repositories import workflow_runs_repo

            self._runs = workflow_runs_repo()
        return self._runs

    @property
    def dispatcher(self) -> Any:
        if self._dispatcher is None:
            from src.repositories import workflow_dispatch_repo

            self._dispatcher = workflow_dispatch_repo()
        return self._dispatcher

    @property
    def human_tasks(self) -> Any:
        if self._human_tasks is None:
            from src.repositories import workflow_human_tasks_repo

            self._human_tasks = workflow_human_tasks_repo()
        return self._human_tasks

    @property
    def approvals(self) -> Any:
        if self._approvals is None:
            from src.repositories import workflow_approvals_repo

            self._approvals = workflow_approvals_repo()
        return self._approvals

    @property
    def budgets(self) -> Any:
        if self._budgets is None:
            from src.repositories import workflow_budget_repo

            self._budgets = workflow_budget_repo()
        return self._budgets

    @property
    def events(self) -> Any:
        if self._events is None:
            from src.repositories import workflow_events_repo

            self._events = workflow_events_repo()
        return self._events

    @property
    def activations(self) -> Any:
        if self._activations is None:
            from src.repositories import workflow_activations_repo

            self._activations = workflow_activations_repo()
        return self._activations

    @property
    def registry(self) -> ExecutorRegistry:
        return self._executors or registry()

    @property
    def worker(self) -> str:
        return self.fence.worker if self.fence else "inline"

    def now(self) -> datetime:
        return self._clock()

    def after(self, seconds: float) -> datetime:
        return self.now() + timedelta(seconds=seconds)

    def switch_on(self) -> bool:
        if self._switch is not None:
            return self._switch()
        from app.instance_config import get_agent_workflows_works

        return get_agent_workflows_works()

    def budget_port(self, run: dict[str, Any]) -> RunBudget:
        return RunBudget(self.budgets, run["root_run_id"], run["id"], self.fence)

    def settle_reservations(self, budget: Any, outcome: StepOutcome) -> None:
        if isinstance(outcome, StepWaiting):
            return
        for reservation in budget.opened:
            if self.engine.reservation_state(reservation) != "reserved":
                continue
            if isinstance(outcome, StepDone) and outcome.cost_usd is not None and len(budget.opened) == 1:
                budget.settle(reservation, outcome.cost_usd)
            elif isinstance(outcome, (StepFailed, StepBlocked)) and not outcome.__dict__.get("retryable", False):
                budget.mark_unknown(reservation)
            else:
                budget.mark_unknown(reservation)

    def seed_outputs(self, run: dict[str, Any]) -> dict[str, Any]:
        from src.workflows.grants import SeedGrant

        grant = SeedGrant(
            reader_user_id=run["initiator_user_id"] or run["owner_user_id"], artifact_id=run["artifact_id"]
        )
        return self.runs.seed_outputs(run["id"], grant=grant)

    def seed_states(self, run: dict[str, Any]) -> dict[str, str]:
        source = self.engine.get_run(run["seeded_from_run_id"])
        if source is None:
            return {}
        return {
            step["invocation_key"]: step["state"]
            for step in self.engine.steps_for_root(source["root_run_id"])
            if step["run_id"] == source["id"]
        }

    def rerun_source(self, run: dict[str, Any]) -> dict[str, Any] | None:
        if run["parent_run_id"] is not None or not run.get("rerun_of_run_id"):
            return None
        return self.engine.get_run(run["rerun_of_run_id"])

    def rerun_steps(self, run: dict[str, Any]) -> dict[str, dict[str, Any]]:
        source = self.rerun_source(run)
        if source is None:
            return {}
        root_id = source["root_run_id"]
        steps = rerun_source_steps(
            source["id"], self.engine.steps_for_root(root_id), self.engine.invocations_for_root(root_id)
        )
        return {step["invocation_key"]: step for step in steps}

    def rerun_origin(self, run: dict[str, Any]) -> dict[str, Any] | None:
        origin = self.rerun_source(run)
        for _ in range(RERUN_CHAIN_LIMIT):
            if origin is None or not origin.get("rerun_of_run_id"):
                return origin
            origin = self.engine.get_run(origin["rerun_of_run_id"])
        return origin

    def load_info(self, run: dict[str, Any]) -> RunInfo | S.Status:
        if (
            run["parent_run_id"] is None
            and run.get("mode") == "live"
            and run["trigger_kind"] == "rerun"
            and self.rerun_source(run) is None
        ):
            return S.failed("the failed run this one continues no longer exists")
        row = self.engine.definition_for(run["activation_id"])
        if row is None:
            return S.failed("the activation of this run no longer exists")
        if row["version_digest"] != row["definition_digest"]:
            return S.failed("the saved definition no longer matches the activation's digest")
        if row["paused_at"] is not None:
            return S.blocked(
                f"the workflow is paused ({row['paused_reason']})",
                self.after(S.BLOCKED_RECHECK_SECONDS),
                WORKFLOW_PAUSED,
            )
        if row["activation_epoch"] != row["current_epoch"] or run["authority_epoch"] != row["current_epoch"]:
            return S.failed("the activation was replaced or its authority changed")
        if not activation_runs(row["activation_state"], run.get("mode")):
            return S.failed(ACTIVATION_REPLACED_REASON, ACTIVATION_REPLACED)
        definition = row["definition"]
        bodies: dict[str, dict[str, Any]] = {}
        _bodies(definition.get("do") or [], bodies)
        legacy = _legacy_problem(bodies)
        if legacy is not None:
            return S.failed(legacy)
        bindings: dict[str, dict[str, str]] = {}
        values: dict[str, str] = {}
        for name, spec in (definition.get("bindings") or {}).items():
            kind = next((k for k in spec if k in BINDING_KINDS), None)
            if kind is not None:
                bindings[name] = {"kind": kind, "value": spec[kind]}
                if kind == "agent" and isinstance(spec.get("owner"), str):
                    bindings[name]["owner"] = spec["owner"]
                values[name] = spec[kind]
        info = RunInfo(
            run=run,
            definition=definition,
            contract_fingerprints=row["contract_fingerprints"] or {},
            execution_snapshot=row["execution_snapshot"] or {},
            bindings=bindings,
            binding_values=values,
            start_step=parse_start_step(run["trigger_key"]) if run["seeded_from_run_id"] else None,
            step_bodies=bodies,
        )
        root = run if run["parent_run_id"] is None else self.engine.get_run(run["root_run_id"])
        info.replay_context = root.get("replay_context") if root else None
        info.replay_tree = info.replay_context is not None
        if run["parent_run_id"] is not None:
            marker = self.engine.ensure_step(run["root_run_id"], run["id"], INPUT_STEP, "", 0, 1, fence=self.fence)
            info.input_value = marker["output"]
        else:
            info.input_value = self.engine.root_input(run["id"])
        return info

    def tick(self, root_run_id: str) -> TickResult:
        lost = self.engine.begin_tick(root_run_id, fence=self.fence)
        try:
            result = self.guarded_tick(root_run_id, lost)
        except Exception:
            self.end_tick(root_run_id, completed=False)
            raise
        self.end_tick(root_run_id, completed=True)
        return result

    def guarded_tick(self, root_run_id: str, lost: int) -> TickResult:
        try:
            try:
                if lost >= LOST_TICK_LIMIT:
                    return self.fail_lost_ticks(root_run_id, lost)
                return self.run_tick(root_run_id)
            except (CancelPending, *RETRIED_BY_THE_SWEEP):
                raise
            except Exception as exc:
                logger.exception("workflow run %s: the tick raised, the run is failed", root_run_id)
                return self.fail_unprocessable(root_run_id, exc)
        except CancelPending:
            self.finalize_cancel(root_run_id)
            return TickResult(True, None, "cancelled")

    def end_tick(self, root_run_id: str, *, completed: bool) -> None:
        try:
            self.engine.end_tick(root_run_id, completed=completed, fence=self.fence)
        except Exception:
            logger.warning("workflow run %s: the end of the tick could not be recorded", root_run_id, exc_info=True)

    def fail_lost_ticks(self, root_run_id: str, lost: int) -> TickResult:
        run = self.engine.get_run(root_run_id)
        if run is None:
            return TickResult(True, None, "missing")
        if run["state"] in TERMINAL_STATES:
            return TickResult(True, None, run["state"])
        logger.error("workflow run %s: %s ticks in a row stopped their worker, the run is failed", root_run_id, lost)
        reason = (
            f"the engine stopped while working on this run {lost} times in a row, "
            "so the run was ended to keep the worker safe"
        )
        return self.conclude(root_run_id, run, S.failed(reason, TICKS_LOST))

    def fail_unprocessable(self, root_run_id: str, exc: Exception) -> TickResult:
        run = self.engine.get_run(root_run_id)
        if run is None:
            return TickResult(True, None, "missing")
        if run["state"] in TERMINAL_STATES:
            return TickResult(True, None, run["state"])
        reason = f"the engine could not process this run: {type(exc).__name__}: {str(exc)[:200]}"
        return self.conclude(root_run_id, run, S.failed(reason))

    def run_tick(self, root_run_id: str) -> TickResult:
        run = self.engine.get_run(root_run_id)
        if run is None or run["parent_run_id"] is not None:
            return TickResult(True, None, "missing")
        if run["state"] in TERMINAL_STATES:
            return TickResult(True, None, run["state"])
        if run["cancel_requested_at"] is not None:
            self.finalize_cancel(root_run_id)
            return TickResult(True, None, "cancelled")
        if not self.switch_on():
            self.engine.set_run_state(
                root_run_id,
                root_run_id,
                OPEN_STATES,
                "blocked",
                error=SWITCH_OFF_ERROR,
                error_code=FEATURE_DISABLED,
                fence=self.fence,
            )
            return TickResult(False, self.after(S.SWITCH_OFF_RECHECK_SECONDS), "blocked")
        self.resolve_orphans(root_run_id)
        run = self.engine.get_run(root_run_id) or run
        info = self.load_info(run)
        if isinstance(info, S.Status):
            return self.conclude(root_run_id, run, info)
        problem = self.access_problem(run)
        if problem is not None:
            return self.conclude(root_run_id, run, S.failed(problem))
        if run["state"] != "running":
            self.engine.set_run_state(
                root_run_id,
                root_run_id,
                RESUMABLE_STATES,
                "running",
                clear_error=True,
                fence=self.fence,
            )
            run = self.engine.get_run(root_run_id) or run
            if run["cancel_requested_at"] is not None:
                self.finalize_cancel(root_run_id)
                return TickResult(True, None, "cancelled")
            info.run = run
        exhausted = self.time_budget_problem(info)
        if exhausted:
            if not self.settle_open_steps(root_run_id):
                return self.conclude(root_run_id, run, S.failed(exhausted, RUN_TIME_LIMIT))
            self.run_expired = exhausted
            self.known_steps = {
                (s["run_id"], s["step_path"], s["branch"], s["iteration"]): s
                for s in self.engine.steps_for_root(root_run_id)
            }
        self.run_deadline = self.time_budget_deadline(info)
        result = Walk(self, info).execute()
        return self.conclude(root_run_id, run, result)

    @staticmethod
    def time_budget_deadline(info: RunInfo) -> datetime | None:
        return S.deadline_after(info.run["started_at"], (info.definition.get("budget") or {}).get("minutes"))

    def time_budget_problem(self, info: RunInfo) -> str | None:
        deadline = self.time_budget_deadline(info)
        if deadline is not None and self.now() > deadline:
            return f"the run used its {(info.definition.get('budget') or {}).get('minutes')} minute budget"
        return None

    def access_problem(self, run: dict[str, Any]) -> str | None:
        if run["seeded_from_run_id"] is None and run["trigger_kind"] != "replay":
            return None
        from app.artifacts.access import at_least, effective_level
        from src.repositories import artifacts_repo

        initiator = run["initiator_user_id"]
        artifact = artifacts_repo().get(run["artifact_id"])
        level = effective_level({"id": initiator}, artifact) if initiator and artifact else None
        if not at_least(level, "manage"):
            return "the person who started this test run can no longer open the workflow as an Editor"
        return None

    def apply(self, root_run_id: str, run_id: str, result: S.Status) -> bool:
        kind = result.kind
        target = {
            "done": "succeeded",
            "ended": "succeeded",
            "failed": "failed",
            "rejected": "rejected",
            "approval": "waiting_for_approval",
            "wait": "running",
            "blocked": "blocked",
            "unknown": "outcome_unknown",
        }.get(kind)
        if target is None:
            return False
        return self.engine.set_run_state(
            root_run_id,
            run_id,
            OPEN_STATES,
            target,
            error=result.reason if target in ("failed", "rejected", "blocked", "outcome_unknown") else None,
            error_code=result.code if target in ("failed", "blocked") else None,
            clear_error=target in ("running", "waiting_for_approval"),
            fence=self.fence,
        )

    def blocked_too_long(self, run: dict[str, Any], result: S.Status) -> S.Status:
        since = run.get("blocked_since")
        if result.kind != "blocked" or result.code in BLOCKS_WITHOUT_TIME_LIMIT or since is None:
            return result
        if run.get("blocked_code") != result.code:
            return result
        limit = blocked_max_age()
        if self.now() - since < limit:
            return result
        return S.failed(f"the run was blocked for more than {_span(limit)}: {result.reason}", BLOCKED_TOO_LONG)

    def blocked_wake(self, run: dict[str, Any], result: S.Status) -> datetime:
        wake = result.wake or self.after(S.BLOCKED_RECHECK_SECONDS)
        since = run.get("blocked_since")
        if result.code in BLOCKS_WITHOUT_TIME_LIMIT or since is None:
            return wake
        now = self.now()
        slower = max(wake, now + timedelta(seconds=blocked_recheck_seconds(now - since)))
        return max(min(slower, since + blocked_max_age()), now + timedelta(seconds=S.BLOCKED_RECHECK_SECONDS))

    def conclude(self, root_run_id: str, run: dict[str, Any], result: S.Status) -> TickResult:
        if result.kind == "cancel":
            self.finalize_cancel(root_run_id)
            return TickResult(True, None, "cancelled")
        result = self.blocked_too_long(run, result)
        if result.kind in ("failed", "rejected"):
            self.resolve_orphans(root_run_id, failing=True)
            if self.stop_open_work(root_run_id, result.kind) and result.kind == "failed":
                result = S.failed(result.reason, STOP_UNCONFIRMED)
            self.reconcile_agent_costs(root_run_id)
        applied = self.apply(root_run_id, root_run_id, result)
        if applied and (result.kind in ("failed", "rejected") or result.finished):
            record_finished_run(root_run_id)
        fresh = self.engine.get_run(root_run_id) or run
        if fresh["cancel_requested_at"] is not None and fresh["state"] not in TERMINAL_STATES:
            self.finalize_cancel(root_run_id)
            return TickResult(True, None, "cancelled")
        if result.kind in ("failed", "rejected"):
            if result.kind == "failed" and applied:
                self.count_failure(run["artifact_id"])
            return TickResult(True, None, result.kind)
        if result.finished:
            self.release_leftovers(root_run_id, confirmed=True)
            return TickResult(True, None, "succeeded" if applied or fresh["state"] == "succeeded" else fresh["state"])
        if result.kind == "unknown":
            if applied:
                self.count_failure(run["artifact_id"])
            return TickResult(True, None, "outcome_unknown")
        if result.kind == "blocked" and applied and (run["state"], run.get("error_code")) != ("blocked", result.code):
            self.count_failure(run["artifact_id"])
        if result.kind == "blocked":
            return TickResult(False, self.blocked_wake(fresh, result), "blocked")
        wake = result.wake or self.after(S.POLL_HUMAN_SECONDS)
        return TickResult(False, wake, "blocked" if result.kind == "blocked" else "running")

    @staticmethod
    def count_failure(artifact_id: str) -> None:
        from src.workflows import watcher

        try:
            watcher.check_streak(artifact_id)
        except Exception:
            logger.warning(
                "the failure counter of workflow %s will be retried by the sweep", artifact_id, exc_info=True
            )

    def resolve_orphans(self, root_run_id: str, *, failing: bool = False) -> None:
        for attempt in self.engine.inflight_attempts(root_run_id):
            write = attempt["effect"] == "write"
            recovered = recovered_result(
                self.registry.action_executor(str(attempt["contract_name"])), root_run_id, attempt
            )
            if recovered is not None:
                self.record_recovered(attempt, recovered)
                continue
            if attempt["state"] == "sent" and write and failing:
                outcome, why = (
                    "unknown",
                    "the run failed before the result of this attempt was saved; check the destination, then settle it",
                )
            elif attempt["state"] == "sent" and write:
                outcome, why = "unknown", "the worker that held this attempt was lost while sending"
            elif attempt["state"] == "claimed" and write and attempt["retry"] == "once":
                outcome, why = (
                    "unknown",
                    (
                        "claimed but not sent: the worker was lost before sending, and this action cannot be "
                        "resent safely; check the destination, then reconcile"
                    ),
                )
            elif attempt["state"] == "sent":
                outcome, why = "rejected", "the worker that held this read was lost while it waited for the answer"
            else:
                outcome, why = "rejected", "the worker that held this attempt was lost before it sent anything"
            release = outcome == "rejected"
            self.dispatcher.record_result(
                attempt["id"],
                outcome,
                error=why,
                fence=self.fence,
                in_txn=(lambda conn, receipt, owner=attempt["invocation_id"]: settle_pending_in(conn, owner, False))
                if release
                else None,
            )

    def record_recovered(self, attempt: dict[str, Any], recovered: Recovery) -> None:
        accepted = recovered.outcome == "accepted"

        def in_txn(conn: Any, receipt: dict[str, Any]) -> None:
            settle_pending_in(conn, attempt["invocation_id"], accepted)
            if recovered.code and attempt.get("step_run_id"):
                merge_step_decision_in(
                    conn,
                    attempt["step_run_id"],
                    {"last_error": recovered.why, "last_error_code": recovered.code, "permanent": True},
                )

        self.dispatcher.record_result(
            attempt["id"],
            recovered.outcome,
            provider_ref=recovered.provider_ref,
            error=None if accepted else recovered.why,
            fence=self.fence,
            in_txn=in_txn,
        )

    def async_action_executor(self, body: dict[str, Any]) -> Any:
        name = body.get("call") or body.get("action")
        if not isinstance(name, str) or contract_registry.in_flight_contract(name) is None:
            return None
        return self.registry.action_executor(name)

    def cancel_async_action(self, info: RunInfo, name: str, body: dict[str, Any], sr: dict[str, Any]) -> bool:
        executor = self.async_action_executor(body)
        if executor is None:
            return True
        cancel = getattr(executor, "cancel", None)
        if cancel is None:
            return False
        context = Walk(self, info).context(name, body, "call", Ctx(sr["branch"], sr["iteration"]), sr, {})
        try:
            return bool(cancel(context))
        except LeaseLost:
            raise
        except Exception:
            logger.warning("workflow step %s: the action could not be cancelled", sr["step_path"], exc_info=True)
            return False

    def cancel_step(
        self, info: RunInfo, name: str, body: dict[str, Any], kind: str, sr: dict[str, Any], scope: Scope
    ) -> bool:
        if kind == "call":
            return self.cancel_async_action(info, name, body, sr)
        executor = self.registry.step_executor(kind) if kind in ("agent", "human") else None
        if executor is None:
            return kind not in ("agent", "human")
        walk = Walk(self, info)
        context = walk.context(name, body, kind, Ctx(sr["branch"], sr["iteration"]), sr, {})
        try:
            executor.cancel(context)
        except Exception:
            logger.warning("workflow step %s: the executor could not cancel it", sr["step_path"], exc_info=True)
            return False
        return True

    def cleanup(self, root_run_id: str) -> bool:
        confirmed = True
        for step in self.engine.open_step_runs(root_run_id):
            stopped = self.cancel_open_step(step)
            if not stopped:
                self.engine.update_step(
                    root_run_id,
                    step["id"],
                    fence=self.fence,
                    decision={**(step["decision"] or {}), "stop_unconfirmed": True},
                )
            confirmed = stopped and confirmed
        confirmed = confirmed and not self.engine.unconfirmed_stops(root_run_id)
        self.approvals.cancel_open_for_root(root_run_id, fence=self.fence)
        self.human_tasks.cancel_open_for_root(root_run_id, fence=self.fence)
        self.release_leftovers(root_run_id, confirmed=confirmed)
        return confirmed

    def stop_open_work(self, root_run_id: str, reason: str) -> bool:
        self.cleanup(root_run_id)
        any_unconfirmed = False
        for step in self.engine.open_step_runs(root_run_id):
            decision = step.get("decision") or {}
            unconfirmed = bool(decision.get("stop_unconfirmed"))
            any_unconfirmed = any_unconfirmed or unconfirmed
            self.engine.finish_step(
                root_run_id,
                step["id"],
                "failed",
                {key: decision[key] for key in UNKNOWN_SEND_KEYS if key in decision}
                | {"cancelled": True, "error": f"the run {reason}"}
                | ({"stop_unconfirmed": True, "error_code": STOP_UNCONFIRMED} if unconfirmed else {}),
                None,
                fence=self.fence,
                respect_cancel=False,
            )
        for run in self.engine.tree(root_run_id):
            if run["state"] not in TERMINAL_STATES and run["id"] != root_run_id:
                self.engine.set_run_state(
                    root_run_id, run["id"], OPEN_STATES, "failed", error=f"the root run {reason}", fence=self.fence
                )
        self.engine.cancel_planned_invocations(root_run_id, fence=self.fence)
        return any_unconfirmed

    def reconcile_agent_costs(self, root_run_id: str) -> None:
        try:
            from src.workflows.agent_steps import reconcile_unknown_costs

            reconcile_unknown_costs(
                root_run_id, lambda reservation, actual: self.budgets.settle(reservation, actual, fence=self.fence)
            )
        except LeaseLost:
            raise
        except Exception:
            logger.warning("workflow run %s: unknown agent costs could not be reconciled", root_run_id, exc_info=True)

    def release_leftovers(self, root_run_id: str, *, confirmed: bool) -> None:
        self.reconcile_agent_costs(root_run_id)
        for reservation in self.engine.open_reservations(root_run_id):
            if confirmed:
                self.budgets.release(reservation, fence=self.fence)
            else:
                self.budgets.mark_unknown(reservation, fence=self.fence)

    def finalize_cancel(self, root_run_id: str) -> None:
        self.resolve_orphans(root_run_id)
        self.cleanup(root_run_id)
        if root_run_id in self.engine.finalize_cancel(root_run_id, fence=self.fence):
            record_finished_run(root_run_id)

    def cancel_open_step(self, step: dict[str, Any]) -> bool:
        try:
            info = self.load_for_cancel(step)
            body = info.step_bodies.get(step["step_path"]) if info else None
            kind = _kind_of(body or {})
            if body is None:
                return True
            if kind == "other":
                if info is None:
                    return False
                return self.cancel_async_action(info, step["step_path"], body, step)
            if kind not in ("agent", "human"):
                return True
            executor = self.registry.step_executor(kind)
            if info is None or executor is None:
                return False
            context = Walk(self, info).context(
                step["step_path"], body, kind, Ctx(step["branch"], step["iteration"]), step, {}
            )
            executor.cancel(context)
            return True
        except Exception:
            logger.warning("workflow step %s: the executor could not cancel it", step["step_path"], exc_info=True)
            return False

    def settle_open_steps(self, root_run_id: str) -> bool:
        settled = False
        for step in self.engine.open_step_runs(root_run_id):
            outcome = self.settled_outcome(step)
            if outcome is None:
                continue
            decision = {**(step["decision"] or {}), "settled_after_deadline": True}
            output = dict(outcome.output or {})
            settled = (
                self.engine.finish_step(root_run_id, step["id"], "succeeded", decision, output, fence=self.fence)
                or settled
            )
        return settled

    def settled_outcome(self, step: dict[str, Any]) -> StepDone | None:
        try:
            info = self.load_for_cancel(step)
            body = info.step_bodies.get(step["step_path"]) if info else None
            if info is None or body is None or _kind_of(body) != "human":
                return None
            settled = getattr(self.registry.step_executor("human"), "settled", None)
            if settled is None:
                return None
            context = Walk(self, info).context(
                step["step_path"], body, "human", Ctx(step["branch"], step["iteration"]), step, {}
            )
            outcome = settled(context)
        except LeaseLost:
            raise
        except Exception:
            logger.warning("workflow step %s: could not check whether it was settled", step["step_path"], exc_info=True)
            return None
        return outcome if isinstance(outcome, StepDone) else None

    def open_step_stopped(self, step: dict[str, Any]) -> bool:
        try:
            info = self.load_for_cancel(step)
            body = info.step_bodies.get(step["step_path"]) if info else None
            kind = _kind_of(body or {})
            if info is not None and body is not None and kind == "other":
                action = self.async_action_executor(body)
                confirm_action = getattr(action, "confirm_stopped", None)
                if confirm_action is None:
                    return True
                context = Walk(self, info).context(
                    step["step_path"], body, "call", Ctx(step["branch"], step["iteration"]), step, {}
                )
                return bool(confirm_action(context))
            if info is None or body is None or kind not in ("agent", "human"):
                return True
            executor = self.registry.step_executor(kind)
            confirm = getattr(executor, "confirm_stopped", None)
            if confirm is None:
                return True
            context = Walk(self, info).context(
                step["step_path"], body, kind, Ctx(step["branch"], step["iteration"]), step, {}
            )
            return bool(confirm(context))
        except Exception:
            logger.warning("workflow step %s: the stop could not be confirmed", step["step_path"], exc_info=True)
            return False

    def seed_decision(self, run: dict[str, Any], name: str, branch: str, iteration: int) -> dict[str, Any]:
        source = self.engine.get_run(run["seeded_from_run_id"])
        if source is None:
            return {}
        for step in self.engine.steps_for_root(source["root_run_id"]):
            if (
                step["run_id"] == source["id"]
                and step["step_path"] == name
                and step["branch"] == branch
                and step["iteration"] == iteration
            ):
                return dict(step["decision"] or {})
        return {}

    def load_for_cancel(self, step: dict[str, Any]) -> RunInfo | None:
        row = self.engine.definition_for(step["activation_id"])
        if row is None:
            return None
        bodies: dict[str, dict[str, Any]] = {}
        _bodies(row["definition"].get("do") or [], bodies)
        run = self.engine.get_run(step["run_id"])
        if run is None:
            return None
        return RunInfo(
            run=run,
            definition=row["definition"],
            contract_fingerprints=row["contract_fingerprints"] or {},
            execution_snapshot=row["execution_snapshot"] or {},
            bindings={},
            binding_values={},
            step_bodies=bodies,
        )

    def nested_step(self, walk: Walk, name: str, body: dict[str, Any], sr: dict[str, Any], scope: Scope) -> S.Status:
        activation = self.activations.get_active(body["workflow"])
        if activation is None or activation["definition_digest"] != body["digest"]:
            return walk.fail_step(
                sr,
                "the nested workflow is no longer active at the version this workflow was activated with; "
                "activate this workflow again to use its current version",
                code=NESTED_VERSION_MOVED,
            )
        try:
            resolved_input = resolve(body.get("input") or {}, scope)
        except EvaluationError as exc:
            return walk.fail_step(sr, str(exc))
        try:
            child, _ = self.runs.create_child_run(
                parent_run_id=walk.run["id"],
                parent_invocation_key=walk.full_key(sr),
                activation_id=activation["id"],
                fence=self.fence,
            )
        except NestingTooDeep as exc:
            return walk.fail_step(sr, exc.message)
        except RunCancelled:
            return S.CANCEL
        except WorkflowPaused:
            return S.blocked("the nested workflow is paused", self.after(S.BLOCKED_RECHECK_SECONDS))
        except ActivationInactive as exc:
            return S.blocked(exc.message, self.after(S.BLOCKED_RECHECK_SECONDS))
        root = walk.root_id
        marker = self.engine.ensure_step(root, child["id"], INPUT_STEP, "", 0, 1, fence=self.fence)
        if marker["finished_at"] is None:
            self.engine.finish_step(
                root,
                marker["id"],
                "succeeded",
                None,
                resolved_input if isinstance(resolved_input, dict) else {"value": resolved_input},
                fence=self.fence,
            )
        self.engine.set_run_state(root, child["id"], RESUMABLE_STATES, "running", clear_error=True, fence=self.fence)
        child = self.engine.get_run(child["id"]) or child
        info = self.load_info(child)
        if isinstance(info, S.Status):
            result = info
            outputs: dict[str, Any] = {}
        else:
            sub = Walk(self, info)
            result = sub.execute()
            outputs = sub.outputs
        self.apply(root, child["id"], result)
        if result.finished:
            if "output_schema" in body:
                problems = output_problems(body["output_schema"], outputs)
                if problems:
                    return walk.fail_step(sr, "invalid output: " + "; ".join(problems[:3]))
            probe = scope.child()
            probe.steps[name] = {"output": outputs, "state": "succeeded"}
            failed_checks = Walk.check_problems(body, probe)
            if failed_checks:
                return walk.fail_step(sr, "; ".join(failed_checks[:3]))
            walk.finish(sr, "succeeded", {"child_run_id": child["id"]}, outputs)
            walk.record_step(scope, name, "succeeded", outputs)
            return S.DONE
        if result.kind in ("failed", "rejected"):
            walk.finish(
                sr,
                "failed",
                {
                    "child_run_id": child["id"],
                    "error": result.reason,
                    "error_code": result.code,
                    "rejected": result.kind == "rejected",
                },
            )
            return result
        return result


def _kind_of(body: dict[str, Any]) -> str:
    for key in ("agent", "human"):
        if key in body:
            return key
    return "other"


_ = StepContext
