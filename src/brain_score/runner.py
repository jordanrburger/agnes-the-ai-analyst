from __future__ import annotations

import contextlib
import contextvars
import logging
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal
from typing import Any, Protocol

from app import instance_config
from app.auth import scoring_identity
from app.auth.scoring_identity import ScoringAuthorityLost, ScoringBinding
from app.chat.default_agent import default_agent_id
from app.switches import switch_value
from app.worker.claim_cancel import current_claim_lost_event
from src.brain_score import plan as planning
from src.brain_score import run_service
from src.brain_score.diagnosis import Diagnoser
from src.brain_score.drift import detect_drift
from src.brain_score.grading.answer import grade_answer
from src.brain_score.grading.judge import Judge, JudgeUnavailable, JudgeVerdict
from src.brain_score.grading.path import classify_path
from src.brain_score.grading.trace import build_trace, definition_keys, trace_summary
from src.brain_score.run_trace import (
    answer_prose,
    asked_back,
    current_definition_hashes,
    definition_name,
    final_answer,
)
from src.brain_score.score import NOT_GRADED, attempt_points
from src.brain_score.types import Checks, PathGrade, ToolResult
from src.observability import llm_context
from src.repositories import brain_score_repo
from src.repositories.brain_score_pg import CLAIM_LOST, OVER_BUDGET

logger = logging.getLogger(__name__)

ACTIVE = ("queued", "running")
SWITCH = "brain_score"
WORKLOAD = "brain_score"
CANCELLED_ERROR = "cancelled"
ATTEMPT_FAILED = "attempt_failed"
RUN_ENDED = "run_ended"
CAPACITY_ERRORS = frozenset({"sandbox_full", "concurrency_cap"})
CAPACITY_RETRIES = 3
CAPACITY_BACKOFF_S = 30.0
HOLD_WAIT_S = 5.0
_WAIT_FOR_HOLDS = ("waiting", "holds")
ERROR_MESSAGE_MAX = 500
BUDGET = "budget"
_MICRO = Decimal("0.000001")
_DIAGNOSED = frozenset({"wrong", "leak", "incomplete", "needs_review", "changed", "asked_back"})
_GRADING_PURPOSES = ("answer_judge", "diagnosis")
_STOP_STATUS = {
    BUDGET: "stopped_budget",
    "switched_off": "incomplete",
    "cancelled": "cancelled",
    ATTEMPT_FAILED: "incomplete",
}


@dataclass(frozen=True)
class AttemptOutcome:
    chat_id: str | None
    answer: str
    messages: list[dict]
    timed_out: bool
    error: str | None
    cost_usd: Decimal
    error_message: str | None = None


class AttemptExecutor(Protocol):
    def run(
        self,
        *,
        binding: ScoringBinding,
        agent_id: str,
        question: str,
        timeout_s: int,
        job_id: str,
        on_session_created: Callable[[str], None],
        should_stop: Callable[[], bool],
    ) -> AttemptOutcome: ...

    def kill(self, chat_id: str) -> None: ...


def session_cost_usd(chat_id: str | None) -> Decimal:
    if not chat_id:
        return Decimal(0)
    from app.chat.copilot_background_runs import session_spend

    try:
        return Decimal(str(session_spend(chat_id))).quantize(_MICRO, rounding=ROUND_CEILING)
    except Exception:
        logger.exception("brain score: reading the cost of session %s failed", chat_id)
        return Decimal(0)


def grading_cost_usd(attempt_id: str, since: datetime) -> Decimal:
    from src.repositories import llm_calls_repo

    try:
        spent = llm_calls_repo().cost_usd_since(
            workload=WORKLOAD, purposes=_GRADING_PURPOSES, since=since, subject_id=attempt_id
        )
        return Decimal(str(spent)).quantize(_MICRO, rounding=ROUND_CEILING)
    except Exception:
        logger.exception("brain score: reading the grading cost of attempt %s failed", attempt_id)
        return Decimal(0)


def attempt_cost_usd(slot: dict, chat_id: str | None, answered_usd: Decimal = Decimal(0)) -> Decimal:
    grading = grading_cost_usd(str(slot["id"]), slot["started_at"])
    return max(session_cost_usd(chat_id), answered_usd + grading)


def stop_status(reason: str) -> str:
    return _STOP_STATUS.get(reason, "stopped_authority")


class _Stop:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._event = threading.Event()
        self.status: str | None = None
        self.reason: str | None = None

    def set(self, status: str, reason: str) -> None:
        with self._lock:
            if self.status is None:
                self.status, self.reason = status, reason
        self._event.set()

    def wait(self, seconds: float) -> None:
        self._event.wait(seconds)

    def is_set(self) -> bool:
        return self._event.is_set()

    def halts_in_flight(self) -> bool:
        return self._event.is_set() and self.status != "stopped_budget"


@dataclass
class _Run:
    run: dict
    plan: planning.Plan
    executor: AttemptExecutor
    judge: Judge
    diagnoser: Diagnoser
    job_id: str | None
    lost: threading.Event | None = None
    stop: _Stop = field(default_factory=_Stop)
    personas: dict[str, dict] = field(default_factory=dict)
    questions: dict[str, dict] = field(default_factory=dict)
    capacity_retries: dict[str, int] = field(default_factory=dict)
    cool_until: float = 0.0

    @property
    def run_id(self) -> str:
        return str(self.run["id"])

    def lease_lost(self) -> bool:
        return self.lost is not None and self.lost.is_set()


@dataclass
class _Hold:
    usd: Decimal = Decimal(0)
    lost: bool = False
    chat_id: str | None = None


class _ClaimLost(Exception):
    pass


@dataclass(frozen=True)
class _Graded:
    status: str
    answer_grade: str
    path: PathGrade | None
    detail: dict
    drift: dict | None
    trace: list[ToolResult]
    answer: str


def _now() -> datetime:
    return datetime.now(UTC)


def _status(run_id: str) -> str | None:
    run = brain_score_repo().get_run(run_id)
    return None if run is None else str(run["status"])


def _result(run_id: str) -> dict:
    run = brain_score_repo().get_run(run_id)
    if run is None:
        return {"status": None, "coverage": None, "score": None}
    return {"status": run["status"], "coverage": run["coverage"], "score": run["score"]}


def _coverage(run_id: str, planned: int) -> dict:
    attempts = brain_score_repo().list_attempts(run_id)
    return {
        "done": sum(1 for a in attempts if a["status"] == "done"),
        "ended": sum(1 for a in attempts if a["status"] in ("done", "error", "skipped")),
        "planned": planned,
    }


def _recover_reclaim(ctx: _Run) -> None:
    repo = brain_score_repo()
    orphans = [a for a in repo.list_attempts(ctx.run_id) if a["status"] == "running" and a["answer_grade"] is None]
    for attempt in orphans:
        if attempt["chat_id"]:
            try:
                ctx.executor.kill(attempt["chat_id"])
            except Exception:
                logger.exception("brain score: closing the orphaned session %s failed", attempt["chat_id"])
        repo.release_slot(
            attempt["id"], claimed_at=attempt["started_at"], spent=attempt_cost_usd(attempt, attempt["chat_id"])
        )


def _expectation(ctx: _Run, question_id: str, persona_id: str) -> dict:
    version = ctx.plan.expectation_versions.get(planning.pair_key(question_id, persona_id))
    found = run_service.expectation_at(question_id, persona_id, version)
    if found is None:
        raise LookupError(f"no expectation at version {version}")
    return found


def _run_ended(ctx: _Run) -> tuple[str, str] | None:
    status = _status(ctx.run_id)
    if status == "cancelled":
        return "cancelled", "cancelled"
    if status != "running":
        return str(status), RUN_ENDED
    return None


def _blocked(ctx: _Run, slot: dict, binding: ScoringBinding, hold: _Hold) -> tuple[str, str] | None:
    if not switch_value(SWITCH):
        return "incomplete", "switched_off"
    ended = _run_ended(ctx)
    if ended is not None:
        return ended
    try:
        scoring_identity.revalidate(binding)
    except ScoringAuthorityLost as lost:
        return "stopped_authority", lost.reason
    first = ctx.plan.per_attempt_usd.quantize(_MICRO, rounding=ROUND_CEILING)
    repo = brain_score_repo()
    state = repo.reserve_for_attempt(slot["id"], claimed_at=slot["started_at"], usd=first)
    if state == OVER_BUDGET and _holds_in_flight(ctx):
        return _WAIT_FOR_HOLDS
    if state == OVER_BUDGET:
        state = repo.reserve_for_attempt(slot["id"], claimed_at=slot["started_at"], usd=first)
    if state == CLAIM_LOST:
        raise _ClaimLost(slot["id"])
    if state == OVER_BUDGET:
        return "stopped_budget", BUDGET
    hold.usd = first
    return None


def _holds_in_flight(ctx: _Run) -> bool:
    run = brain_score_repo().get_run(ctx.run_id)
    return run is not None and Decimal(str(run["reserved_usd"] or 0)) > 0


def _covered(slot: dict, chat_id: str, hold: _Hold) -> str | None:
    spent = session_cost_usd(chat_id)
    if spent <= hold.usd:
        return None
    extra = (spent - hold.usd).quantize(_MICRO, rounding=ROUND_CEILING)
    state = brain_score_repo().reserve_for_attempt(slot["id"], claimed_at=slot["started_at"], usd=extra)
    if state == CLAIM_LOST:
        hold.lost = True
        return state
    if state == OVER_BUDGET:
        return state
    hold.usd += extra
    return None


def _answered(ctx: _Run, slot: dict, binding: ScoringBinding, question: str, hold: _Hold) -> AttemptOutcome:
    repo = brain_score_repo()
    created: list[str] = []

    def remember(chat_id: str) -> None:
        created.append(chat_id)
        hold.chat_id = chat_id
        repo.record_attempt(slot["id"], chat_id=chat_id)

    def should_stop() -> bool:
        if ctx.lease_lost() or ctx.stop.halts_in_flight():
            return True
        ended = _run_ended(ctx)
        if ended is not None:
            ctx.stop.set(*ended)
            return True
        refused = _covered(slot, created[0], hold) if created else None
        if refused == OVER_BUDGET:
            ctx.stop.set("stopped_budget", BUDGET)
        return refused is not None

    settings = instance_config.get_brain_score_settings()
    try:
        return ctx.executor.run(
            binding=binding,
            agent_id=default_agent_id(binding.acting_user_id),
            question=question,
            timeout_s=settings.attempt_timeout_s,
            job_id=ctx.job_id or "",
            on_session_created=remember,
            should_stop=should_stop,
        )
    except ScoringAuthorityLost as lost:
        ctx.stop.set("stopped_authority", lost.reason)
        chat_id = created[0] if created else None
        return AttemptOutcome(chat_id, "", [], False, lost.reason, Decimal(0))


def _over_budget(ctx: _Run, pending: Decimal = Decimal(0)) -> bool:
    run = brain_score_repo().get_run(ctx.run_id)
    if run is None:
        return False
    return Decimal(str(run["cost_usd"] or 0)) + pending >= Decimal(str(run["budget_usd"]))


def _stop_at_budget(ctx: _Run) -> None:
    ctx.stop.set(*(_run_ended(ctx) or ("stopped_budget", BUDGET)))


def _may_pay(ctx: _Run, slot: dict, outcome: AttemptOutcome) -> bool:
    if not _over_budget(ctx, attempt_cost_usd(slot, outcome.chat_id, outcome.cost_usd)):
        return True
    _stop_at_budget(ctx)
    return False


@dataclass(frozen=True)
class _BudgetedJudge:
    ctx: _Run
    slot: dict
    outcome: AttemptOutcome

    def compare(self, *, question: str, expected_text: str, answer: str, claims: Sequence[str] = ()) -> JudgeVerdict:
        if not _may_pay(self.ctx, self.slot, self.outcome):
            raise JudgeUnavailable(BUDGET)
        return self.ctx.judge.compare(question=question, expected_text=expected_text, answer=answer, claims=claims)


def _drift(ctx: _Run, slot: dict, trace: list[ToolResult], answer: str, checks: Checks) -> dict | None:
    last_right = brain_score_repo().last_right_attempt(slot["question_id"], slot["persona_id"])
    found = detect_drift(trace, answer, checks, last_right)
    if found is None:
        return None
    return {**found, "definition_name": definition_name(str(found["kind"]), str(found["id"]))}


def _stop_grade(ctx: _Run) -> str:
    if ctx.stop.status == "stopped_budget":
        return "skipped_budget"
    return "cancelled" if ctx.stop.reason == "cancelled" else "skipped"


def _stopped(ctx: _Run, outcome: AttemptOutcome) -> bool:
    return outcome.error == CANCELLED_ERROR or (ctx.stop.is_set() and outcome.error == ctx.stop.reason)


def _refusal(checks: Checks) -> bool:
    return checks.outcome == "refuse" or checks.kind == "refusal"


def _graded(ctx: _Run, slot: dict, outcome: AttemptOutcome, expectation: dict, question: dict) -> _Graded:
    trace = build_trace(outcome.messages)
    answer = final_answer(outcome.answer, outcome.messages)
    if outcome.error and _stopped(ctx, outcome):
        return _Graded("skipped", _stop_grade(ctx), None, {}, None, trace, answer)
    if outcome.error:
        return _Graded("error", "error", None, {}, None, trace, answer)
    checks = Checks.from_json(expectation["checks"])
    path = classify_path(
        trace, answer, checks, question.get("trusted_path"), current_definition_hashes(definition_keys(trace))
    )
    if outcome.timed_out:
        return _Graded("done", "incomplete", path, {}, None, trace, answer)
    asked = asked_back(outcome.messages)
    if asked and not _refusal(checks):
        return _Graded("done", "asked_back", path, {}, None, trace, answer)
    with llm_context(
        workload=WORKLOAD, purpose="answer_judge", session_id=outcome.chat_id, job_id=ctx.job_id, subject_id=slot["id"]
    ):
        grade = grade_answer(
            answer,
            checks,
            expectation["expected_text"],
            judge=_BudgetedJudge(ctx, slot, outcome),
            question=question["question"],
        )
    if asked and grade.grade != "leak":
        return _Graded("done", "asked_back", path, {}, None, trace, answer)
    drift = _drift(ctx, slot, trace, answer, checks) if grade.grade == "wrong" and path.grade == "trusted" else None
    return _Graded("done", "changed" if drift else grade.grade, path, grade.detail, drift, trace, answer)


def _diagnosis(
    ctx: _Run,
    slot: dict,
    graded: _Graded,
    outcome: AttemptOutcome,
    persona: dict,
    expectation: dict,
    question: dict,
) -> dict | None:
    path = graded.path.grade if graded.path else "none"
    if graded.answer_grade not in _DIAGNOSED or not _may_pay(ctx, slot, outcome):
        return None
    try:
        with llm_context(
            workload=WORKLOAD, purpose="diagnosis", session_id=outcome.chat_id, job_id=ctx.job_id, subject_id=slot["id"]
        ):
            return ctx.diagnoser.diagnose(
                question=question["question"],
                expected_text=expectation["expected_text"],
                answer=graded.answer,
                trace=graded.trace,
                answer_grade=graded.answer_grade,
                path_grade=path,
                persona_user_id=persona["user_id"],
            )
    except Exception:
        logger.exception("brain score: diagnosing attempt %s failed", outcome.chat_id)
        return None


def _error_reason(ctx: _Run, outcome: AttemptOutcome) -> str | None:
    if outcome.error == CANCELLED_ERROR and ctx.stop.reason:
        return ctx.stop.reason
    return outcome.error


def _error_message(outcome: AttemptOutcome) -> str | None:
    if not outcome.error_message:
        return None
    return outcome.error_message[:ERROR_MESSAGE_MAX]


def _capacity_refused(ctx: _Run, slot: dict, outcome: AttemptOutcome) -> bool:
    if outcome.error not in CAPACITY_ERRORS or outcome.messages:
        return False
    tries = ctx.capacity_retries.get(str(slot["id"]), 0)
    if tries >= CAPACITY_RETRIES:
        return False
    ctx.capacity_retries[str(slot["id"])] = tries + 1
    ctx.cool_until = max(ctx.cool_until, time.monotonic() + CAPACITY_BACKOFF_S)
    logger.info("brain score: no room for attempt %s (%s), asking again later", slot["id"], outcome.error)
    return True


def _write_coverage(ctx: _Run) -> None:
    try:
        brain_score_repo().transition_run(
            ctx.run_id, ("running",), "running", coverage=_coverage(ctx.run_id, len(ctx.plan.slots))
        )
    except Exception:
        logger.exception("brain score: writing the coverage of run %s failed", ctx.run_id)


def _record(ctx: _Run, slot: dict, persona: dict, outcome: AttemptOutcome) -> None:
    key = planning.pair_key(slot["question_id"], slot["persona_id"])
    question = ctx.questions[slot["question_id"]]
    try:
        expectation = _expectation(ctx, slot["question_id"], slot["persona_id"])
        graded = _graded(ctx, slot, outcome, expectation, question)
        diagnosis = _diagnosis(ctx, slot, graded, outcome, persona, expectation, question)
    except Exception:
        logger.exception("brain score: grading attempt %s failed", slot["id"])
        graded = _Graded("error", "error", None, {}, None, build_trace(outcome.messages), answer_prose(outcome.answer))
        outcome = AttemptOutcome(
            outcome.chat_id, outcome.answer, outcome.messages, False, ATTEMPT_FAILED, outcome.cost_usd
        )
        diagnosis = None
    path_grade = graded.path.grade if graded.path else None
    brain_score_repo().finish_attempt(
        slot["id"],
        claimed_at=slot["started_at"],
        actual=attempt_cost_usd(slot, outcome.chat_id, outcome.cost_usd),
        status=graded.status,
        answer=graded.answer,
        answer_grade=graded.answer_grade,
        original_answer_grade=graded.answer_grade,
        answer_detail=graded.detail,
        path_grade=path_grade,
        points=attempt_points(ctx.plan.outcomes[key], graded.answer_grade, path_grade or "none", ctx.plan.weights),
        leak=graded.answer_grade == "leak",
        steps=len(graded.trace),
        tools=trace_summary(graded.trace),
        drift=graded.drift,
        drift_state="open" if graded.drift else None,
        diagnosis=diagnosis,
        error=None
        if graded.status == "done" or graded.answer_grade == "skipped_budget"
        else _error_reason(ctx, outcome),
        error_message=_error_message(outcome) if graded.status == "error" else None,
        finished_at=_now(),
    )
    if _over_budget(ctx):
        _stop_at_budget(ctx)
    _write_coverage(ctx)


def _fail_attempt(ctx: _Run, slot: dict, message: str | None = None) -> None:
    repo = brain_score_repo()
    try:
        chat_id = (repo.get_attempt(slot["id"]) or {}).get("chat_id")
        if chat_id:
            ctx.executor.kill(chat_id)
        recorded = repo.finish_attempt(
            slot["id"],
            claimed_at=slot["started_at"],
            actual=attempt_cost_usd(slot, chat_id),
            status="error",
            answer_grade="error",
            original_answer_grade="error",
            error=ATTEMPT_FAILED,
            error_message=message[:ERROR_MESSAGE_MAX] if message else None,
            finished_at=_now(),
        )
        if not recorded:
            logger.warning("brain score: the failed attempt %s was no longer held by this job", slot["id"])
    except Exception:
        logger.exception("brain score: recording the failed attempt %s failed", slot["id"])


def _release_own(ctx: _Run, slot: dict, chat_id: str | None) -> None:
    try:
        if chat_id:
            ctx.executor.kill(chat_id)
        brain_score_repo().release_slot(
            slot["id"], claimed_at=slot["started_at"], spent=attempt_cost_usd(slot, chat_id)
        )
    except Exception:
        logger.exception("brain score: releasing attempt %s after losing it failed", slot["id"])


def _attempt(ctx: _Run, persona: dict, slot: dict) -> None:
    binding = ScoringBinding(
        run_id=ctx.run_id,
        attempt_id=str(slot["id"]),
        initiator_user_id=str(ctx.run["started_by"]),
        acting_user_id=str(persona["user_id"]),
    )
    hold = _Hold()
    try:
        blocked = _blocked(ctx, slot, binding, hold)
        if blocked == _WAIT_FOR_HOLDS:
            brain_score_repo().release_slot(slot["id"], claimed_at=slot["started_at"])
            ctx.stop.wait(HOLD_WAIT_S)
            return
        if blocked is not None:
            ctx.stop.set(*blocked)
            brain_score_repo().release_slot(slot["id"], claimed_at=slot["started_at"])
            return
        outcome = _answered(ctx, slot, binding, ctx.questions[slot["question_id"]]["question"], hold)
        if outcome.chat_id and not hold.lost and _covered(slot, outcome.chat_id, hold) == OVER_BUDGET:
            ctx.stop.set("stopped_budget", BUDGET)
        if ctx.lease_lost() or hold.lost or _capacity_refused(ctx, slot, outcome):
            _release_own(ctx, slot, outcome.chat_id)
            return
        _record(ctx, slot, persona, outcome)
    except _ClaimLost:
        logger.info("brain score: attempt %s is no longer held by this job", slot["id"])
    except Exception as exc:
        logger.exception("brain score: attempt %s failed", slot["id"])
        if ctx.lease_lost():
            _release_own(ctx, slot, hold.chat_id)
            return
        ctx.stop.set("incomplete", ATTEMPT_FAILED)
        _fail_attempt(ctx, slot, type(exc).__name__)


def _cool_down(ctx: _Run) -> None:
    remaining = ctx.cool_until - time.monotonic()
    if remaining > 0:
        ctx.stop.wait(remaining)


def _worker(ctx: _Run) -> None:
    repo = brain_score_repo()
    while not ctx.stop.is_set() and not ctx.lease_lost():
        _cool_down(ctx)
        if ctx.stop.is_set() or ctx.lease_lost():
            return
        try:
            slot = repo.claim_next_slot(ctx.run_id)
        except Exception:
            logger.exception("brain score: claiming the next answer of run %s failed", ctx.run_id)
            ctx.stop.set("incomplete", ATTEMPT_FAILED)
            return
        if slot is None:
            return
        persona_id = str(slot["persona_id"])
        _attempt(ctx, ctx.personas.get(persona_id) or {"id": persona_id, "user_id": "", "label": ""}, slot)


def _dispatch(ctx: _Run) -> None:
    workers = max(1, min(instance_config.get_brain_score_settings().parallel_attempts, len(ctx.plan.slots)))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="brain-score") as pool:
        for future in [pool.submit(contextvars.copy_context().run, _worker, ctx) for _ in range(workers)]:
            future.result()


def _budget_covers(run_id: str, usd: Decimal) -> bool:
    run = brain_score_repo().get_run(run_id) or {}
    spent = Decimal(str(run.get("cost_usd") or 0)) + Decimal(str(run.get("reserved_usd") or 0))
    return spent + usd <= Decimal(str(run.get("budget_usd") or 0))


def _story_guard(ctx: _Run) -> Callable[[str | None, Decimal], tuple[str, str] | None]:
    def guard(persona_user_id: str | None, usd: Decimal) -> tuple[str, str] | None:
        if not switch_value(SWITCH):
            return "incomplete", "switched_off"
        ended = _run_ended(ctx)
        if ended is not None:
            return ended
        if persona_user_id is not None:
            binding = ScoringBinding(
                run_id=ctx.run_id,
                attempt_id=f"story:{ctx.run_id}",
                initiator_user_id=str(ctx.run["started_by"]),
                acting_user_id=persona_user_id,
            )
            try:
                scoring_identity.revalidate(binding)
            except ScoringAuthorityLost as lost:
                return "stopped_authority", lost.reason
        if usd and not _budget_covers(ctx.run_id, usd):
            return "stopped_budget", BUDGET
        return None

    return guard


def _play_story(ctx: _Run) -> None:
    from src.brain_score import story_phase

    if not ctx.plan.story:
        return
    stop = story_phase.play(
        ctx.run_id, ctx.plan.story, set_id=str(ctx.run["set_id"]), job_id=ctx.job_id, guard=_story_guard(ctx)
    )
    if stop is not None:
        ctx.stop.set(*stop)
    elif _over_budget(ctx):
        _stop_at_budget(ctx)


def _answers(ctx: _Run) -> contextlib.AbstractContextManager[Any]:
    from src.brain_testing.context import bind_test_run

    return bind_test_run(ctx.run_id) if ctx.plan.story else contextlib.nullcontext()


def _skip_rest(ctx: _Run) -> None:
    repo = brain_score_repo()
    grade = _stop_grade(ctx)
    budget = grade == "skipped_budget"
    while (slot := repo.claim_next_slot(ctx.run_id)) is not None:
        repo.record_attempt(
            slot["id"],
            status="skipped",
            answer_grade=grade,
            original_answer_grade=grade,
            error=None if budget else ctx.stop.reason,
            finished_at=_now(),
        )


def _reconcile(run_id: str) -> None:
    repo = brain_score_repo()
    for attempt in repo.list_attempts(run_id):
        if not attempt["chat_id"]:
            continue
        stored = Decimal(str(attempt["cost_usd"] or 0))
        current = attempt_cost_usd(attempt, attempt["chat_id"])
        if current > stored:
            repo.record_attempt(attempt["id"], cost_usd=current)
            repo.settle(run_id, Decimal(0), current - stored)


def _graded_slot(attempt: dict) -> bool:
    return attempt["status"] != "skipped" and attempt["answer_grade"] not in (None, *NOT_GRADED)


def _final_status(ctx: _Run) -> str:
    if ctx.stop.status is not None:
        return ctx.stop.status
    attempts = brain_score_repo().list_attempts(ctx.run_id)
    if len(attempts) < len(ctx.plan.slots) or not all(_graded_slot(a) for a in attempts):
        return "incomplete"
    return "finished"


def _finish(ctx: _Run) -> dict:
    repo = brain_score_repo()
    _reconcile(ctx.run_id)
    if _over_budget(ctx):
        _stop_at_budget(ctx)
    final = _final_status(ctx)
    coverage = _coverage(ctx.run_id, len(ctx.plan.slots))
    with repo.run_lock(ctx.run_id):
        current = repo.get_run(ctx.run_id) or ctx.run
        breakdown = run_service.scored_breakdown({**current, "status": final})
        fields: dict[str, Any] = {
            "coverage": coverage,
            "breakdown": run_service.breakdown_to_json(breakdown),
            "score": breakdown.score if final == "finished" else None,
        }
        ended = repo.transition_run(
            ctx.run_id, ("running",), final, stop_reason=ctx.stop.reason, finished_at=_now(), **fields
        )
        if not ended and _status(ctx.run_id) == "cancelled":
            repo.set_run_status(ctx.run_id, "cancelled", **{**fields, "score": None})
    return _result(ctx.run_id)


def _context(
    run: dict,
    executor: AttemptExecutor,
    judge: Judge,
    diagnoser: Diagnoser,
    job_id: str | None,
    lost: threading.Event | None,
) -> _Run:
    repo = brain_score_repo()
    plan = planning.Plan.from_json(run["plan"])
    ctx = _Run(run=run, plan=plan, executor=executor, judge=judge, diagnoser=diagnoser, job_id=job_id, lost=lost)
    for question_id, persona_id, _repeat in plan.slots:
        if persona_id not in ctx.personas:
            ctx.personas[persona_id] = repo.get_persona(persona_id) or {"id": persona_id, "user_id": "", "label": ""}
        if question_id not in ctx.questions:
            asked = plan.questions.get(question_id)
            stored = {"id": question_id, **asked} if asked is not None else repo.get_question(question_id)
            ctx.questions[question_id] = stored or {"id": question_id, "question": ""}
    return ctx


def run_brain_score(
    run_id: str,
    *,
    executor: AttemptExecutor,
    judge: Judge,
    diagnoser: Diagnoser,
    job_id: str | None = None,
) -> dict:
    repo = brain_score_repo()
    run = repo.get_run(run_id)
    if run is None or run["status"] not in ACTIVE:
        return _result(run_id)
    repo.transition_run(run_id, ("queued",), "running", started_at=_now())
    run = repo.get_run(run_id)
    if run is None or run["status"] != "running":
        return _result(run_id)
    ctx = _context(run, executor, judge, diagnoser, job_id, current_claim_lost_event())
    _recover_reclaim(ctx)
    if run.get("stop_reason"):
        ctx.stop.set(stop_status(str(run["stop_reason"])), str(run["stop_reason"]))
    else:
        try:
            _play_story(ctx)
            if not ctx.stop.is_set():
                with _answers(ctx):
                    _dispatch(ctx)
        except Exception:
            logger.exception("brain score: run %s failed while answering", run_id)
            ctx.stop.set("incomplete", ATTEMPT_FAILED)
    if ctx.lease_lost():
        return _result(run_id)
    if ctx.stop.is_set() and ctx.stop.reason is not None:
        repo.transition_run(run_id, ("running",), "running", stop_reason=ctx.stop.reason)
        _skip_rest(ctx)
    return _finish(ctx)
