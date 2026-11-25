from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import contextvars
import hashlib
import logging
import threading
import time
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import IntegrityError

from app.auth.system_users import MEMORY_CHECK_RUNNER_USER_EMAIL
from app.instance_config import get_memory_config
from app.switches import switch_value
from connectors.llm.exceptions import LLMRateLimitError, LLMTimeoutError, LLMUnsupportedError
from src.corporate_memory.check_actor import CHECK_RUNNER_ACTOR
from src.company_decisions.memory_conflicts import file_for_proposal
from src.corporate_memory.check_budget import CHECK_DRAFT_PURPOSE, CHECK_WORKLOAD, LEDGER_LAG, CheckBudget, next_reset
from src.corporate_memory.check_drafting import draft_checks
from src.corporate_memory.check_expect import ExpectError, parse_expect
from src.corporate_memory.check_grading import grade_attempt, shown_answer
from src.corporate_memory.check_judge import ClaimJudge, Judge, JudgeError
from src.corporate_memory.check_recovery import NEEDS_GROUP, flag_for_person, recover, recovery_on
from src.corporate_memory.checks import request_item_rechecks, requeue_budget_waiting, requeue_now_checkable
from src.corporate_memory.check_scoring import (
    ARM_BASELINE,
    ARM_CANDIDATE,
    ROLE_PROPOSAL,
    ROLE_REGRESSION,
    STATUS_UNVERIFIED,
    STATUS_VERIFIED,
    ArmResult,
    Verdict,
    both_arms_failed,
    cannot_verify,
    futile_verdict,
    proven_verdict,
    required_attempts,
    run_verdict,
    score_evaluation,
)
from src.corporate_memory.check_sessions import (
    AUDIENCE_GROUP_UNAVAILABLE,
    check_audience,
    not_checkable_reason,
    runner_domain_ids,
)
from src.corporate_memory.delivery import memory_items_rows_for, select_items
from src.corporate_memory.neighbour_checks import FAIR_SCORED, SKIPPED_UNRELIABLE, unstable_checks
from src.corporate_memory.improvement_decision import ACCOUNT_LEVEL_LLM_ERRORS
from src.corporate_memory.policy import fair_scoring, redrafts_unproven, settles_unproven
from src.corporate_memory.review import (
    auto_apply_if_allowed,
    close_already_known,
    close_evidence_withdrawn,
    sweep_verified,
)
from src.corporate_memory.search import rank_items
from src.repositories import improvement_proposals_repo, llm_calls_repo, memory_checks_repo, memory_items_repo
from src.repositories.improvement_proposals_pg import CHECKABLE_TARGET_KINDS, STATUS_EVALUATING
from src.repositories.memory_checks_pg import CONCURRENCY_CAP, REMATERIALISED_MISMATCH, SANDBOX_FULL, STOPPED_EARLY
from src.repository_errors import RequiresPostgresBackend
from src.session_analysis.skill_checks import (
    arm_skill,
    arms_carrying_skill,
    checked_target_kinds,
    draft_skill_checks,
)
from src.session_analysis.skill_proposals import TARGET_KIND_SKILL
from src.tool_call_capture import MalformedTranscript, extract_tool_calls, extract_tool_results

logger = logging.getLogger(__name__)

ATTEMPT_TIMEOUT_S = 180
ATTEMPT_MARGIN_S = 30
LEASE_SECONDS = 2 * ATTEMPT_TIMEOUT_S + 60
MAX_REGRESSION_CHECKS = 2
MAX_PROPOSALS_PER_TICK = 3
STALE_AFTER = timedelta(hours=2)
COST_SETTLE_WINDOW = timedelta(days=7)
MAX_EVALUATIONS_PER_PROPOSAL = 2
BUDGET_WAIT_S = 5.0
SANDBOX_WAIT_S = 15.0
CHECK_RUN_LOCK = "corporate-memory-check"
RUN_IN_PROGRESS = {"status": "skipped", "reason": "another check run is in progress"}

NEAREST_ITEMS = 3
MAX_ERRORS_PER_POSITION = 2
ARMS = (ARM_BASELINE, ARM_CANDIDATE)
RESULT_STATUSES = frozenset({"passed", "failed"})
LEASE_LOST_REASON = "lease_lost"
_UNCOUNTED_REASONS = frozenset({LEASE_LOST_REASON, SANDBOX_FULL})
EVALUATION_ABANDONED = "abandoned"
REASON_DECIDED = "decided"
FINISHED = "finished"
PAUSED = "paused"
WAITING = "waiting"
STALLED = "stalled"
EXHAUSTED = "exhausted"
FAILED = "failed"
REASON_DIRECTIVE = "directive_flagged"
REASON_NO_LIFT = "no_lift"
REASON_REDRAFTED = "checks_redrafted"
REASON_UNPROVEN = "unproven"
_LOST = "lost"
_ERROR = "error"
_UNRECORDED = "unrecorded"
_NO_SANDBOX = "no_sandbox"
_BUDGET = "budget_exhausted"
_DECIDED = "decided"
_DEADLINE = "deadline"
_FUTILE = "futile"
_POSITION_FAILED = "position_failed"
_STOP_PRECEDENCE = (_LOST, _DECIDED, _BUDGET, _ERROR, _DEADLINE)


@dataclass(frozen=True)
class Catalog:
    tables: frozenset[str]
    metrics: frozenset[str]


Step = tuple[dict, str, int, str]
Gate = Callable[[], str | None]


def _time_left(deadline: float) -> float:
    return deadline - time.monotonic()


def _room_for_an_attempt(deadline: float) -> bool:
    return _time_left(deadline) >= ATTEMPT_TIMEOUT_S + ATTEMPT_MARGIN_S


def _drafting_cost(evaluation: Mapping) -> float:
    started_at = evaluation.get("started_at") or (memory_checks_repo().get_evaluation(evaluation["id"], reader=MemoryReader.organisation()) or {}).get(
        "started_at"
    )
    if started_at is None:
        return 0.0
    try:
        return llm_calls_repo().cost_usd_since(
            workload=CHECK_WORKLOAD,
            purposes=(CHECK_DRAFT_PURPOSE,),
            since=started_at,
            subject_id=str(evaluation["proposal_id"]),
        )
    except Exception:
        logger.exception("memory checks: reading the drafting cost of evaluation %s failed", evaluation["id"])
        return 0.0


def _evaluation_cost(evaluation: Mapping) -> float:
    repo = memory_checks_repo()
    attempts = sum(
        float(a.get("cost_usd") or 0.0)
        for run in repo.runs_for_evaluation(evaluation["id"], reader=MemoryReader.organisation())
        for a in repo.attempts_for_run(run["id"], reader=MemoryReader.organisation())
    )
    return attempts + _drafting_cost(evaluation)


def _session_cost(session_id: str) -> float:
    try:
        return float(llm_calls_repo().session_cost_usd(session_id))
    except Exception:
        logger.exception("memory checks: reading the cost of session %s failed", session_id)
        return 0.0


def _settle_costs(now: datetime) -> int:
    try:
        return memory_checks_repo().settle_costs_from_ledger(
            finished_since=now - COST_SETTLE_WINDOW, finished_before=now - LEDGER_LAG
        )
    except Exception:
        logger.exception("memory checks: settling check costs against the ledger failed")
        return 0


def _settle(
    evaluation: Mapping,
    proposal_id: str,
    status: str,
    reason: str,
    rates: tuple[float | None, float | None],
    cost: float,
    *,
    redraft: bool = False,
) -> bool:
    baseline_rate, candidate_rate = rates
    checks, proposals = memory_checks_repo(), improvement_proposals_repo()
    with memory_items_repo().transaction() as conn:
        locked = proposals.lock(proposal_id, conn=conn)
        if locked is not None and locked["status"] == STATUS_EVALUATING:
            closed = checks.close_evaluation(
                evaluation["id"],
                status=status,
                reason=reason,
                baseline_rate=baseline_rate,
                candidate_rate=candidate_rate,
                cost_usd=cost,
                conn=conn,
            )
            if closed and redraft:
                checks.retire_checks(proposal_id=proposal_id, created_by=CHECK_RUNNER_ACTOR, conn=conn)
                return proposals.requeue_for_evaluation(proposal_id, conn=conn)
            return closed and proposals.finish_evaluation(proposal_id, status=status, conn=conn)
        checks.close_evaluation(
            evaluation["id"],
            status=EVALUATION_ABANDONED,
            reason=REASON_DECIDED,
            baseline_rate=baseline_rate,
            candidate_rate=candidate_rate,
            cost_usd=cost,
            conn=conn,
        )
        return False


def _finish(evaluation: Mapping, proposal_id: str, reason: str) -> str:
    if _settle(evaluation, proposal_id, STATUS_UNVERIFIED, reason, (None, None), _evaluation_cost(evaluation)):
        file_for_proposal(proposal_id)
    return FINISHED


def _not_checkable(evaluation: Mapping, proposal_id: str, reason: str) -> str:
    finished = _finish(evaluation, proposal_id, reason)
    if reason == AUDIENCE_GROUP_UNAVAILABLE:
        flag_for_person(proposal_id, NEEDS_GROUP)
    return finished


def _exhaust(evaluation: Mapping, proposal_id: str) -> str:
    _finish(evaluation, proposal_id, _BUDGET)
    return EXHAUSTED


def _retry_or_file(proposal_id: str) -> None:
    if memory_checks_repo().evaluation_count(proposal_id, reader=MemoryReader.organisation()) < MAX_EVALUATIONS_PER_PROPOSAL:
        improvement_proposals_repo().requeue_for_evaluation(proposal_id, target_kinds=CHECKABLE_TARGET_KINDS)
    else:
        file_for_proposal(proposal_id)


def _retry_after_error(evaluation: Mapping, proposal_id: str) -> str:
    if _settle(evaluation, proposal_id, STATUS_UNVERIFIED, "error", (None, None), _evaluation_cost(evaluation)):
        _retry_or_file(proposal_id)
    return FINISHED


def _abandon(evaluation: Mapping) -> str:
    memory_checks_repo().close_evaluation(
        evaluation["id"],
        status=EVALUATION_ABANDONED,
        reason=REASON_DECIDED,
        baseline_rate=None,
        candidate_rate=None,
        cost_usd=_evaluation_cost(evaluation),
    )
    return FINISHED


def _sweep_stale(now: datetime, owner: str) -> int:
    checks = memory_checks_repo()
    swept = 0
    for evaluation in checks.stale_evaluations(idle_before=now - STALE_AFTER, reader=MemoryReader.organisation()):
        if not checks.lease_evaluation(evaluation["id"], owner=owner, seconds=LEASE_SECONDS):
            continue
        checks.abandon_running_attempts(evaluation["id"])
        proposal_id = evaluation["proposal_id"]
        if _settle(evaluation, proposal_id, STATUS_UNVERIFIED, "stale", (None, None), _evaluation_cost(evaluation)):
            _retry_or_file(proposal_id)
        swept += 1
    return swept


def _close_decided_waits() -> int:
    closed = 0
    for evaluation in memory_checks_repo().budget_waiting_evaluations(reader=MemoryReader.organisation()):
        proposal = improvement_proposals_repo().get(evaluation["proposal_id"], reader=MemoryReader.organisation())
        if proposal is None or proposal["status"] != STATUS_EVALUATING:
            _abandon(evaluation)
            closed += 1
    return closed


def _requeue_orphans(now: datetime) -> int:
    requeued = improvement_proposals_repo().requeue_orphaned_evaluations(updated_before=now - STALE_AFTER)
    for proposal_id in requeued:
        logger.info("memory checks: %s was evaluating with no evaluation; requeued", proposal_id)
    return len(requeued)


def _leasable_for(proposal_ids: Sequence[str] | None) -> list[dict]:
    checks = memory_checks_repo()
    if proposal_ids is None:
        return checks.leasable_evaluations(limit=MAX_PROPOSALS_PER_TICK, reader=MemoryReader.organisation())
    return checks.leasable_evaluations(limit=len(proposal_ids), proposal_ids=proposal_ids, reader=MemoryReader.organisation())


def _open_or_resume(
    config: Mapping,
    owner: str,
    stats: dict,
    proposal_ids: Sequence[str] | None,
    budget: CheckBudget,
    moment: datetime,
) -> list[tuple[dict, dict]]:
    checks, proposals = memory_checks_repo(), improvement_proposals_repo()
    recovering = proposal_ids is None and recovery_on()
    if recovering:
        stats.update(recover(budget, config, now=moment, idle_before=moment - STALE_AFTER))
    work: list[tuple[dict, dict]] = []
    for evaluation in _leasable_for(proposal_ids):
        if not checks.lease_evaluation(evaluation["id"], owner=owner, seconds=LEASE_SECONDS):
            continue
        checks.abandon_running_attempts(evaluation["id"])
        proposal = proposals.get(evaluation["proposal_id"], reader=MemoryReader.organisation())
        if proposal is None:
            _abandon(evaluation)
            continue
        if (proposal.get("target_kind") or "memory") not in checked_target_kinds():
            checks.release_evaluation(evaluation["id"], owner=owner)
            continue
        work.append((proposal, checks.get_evaluation(evaluation["id"], reader=MemoryReader.organisation()) or evaluation))
        stats["resumed"] += 1
    if work:
        return work
    room = MAX_PROPOSALS_PER_TICK if proposal_ids is None else len(proposal_ids)
    if proposal_ids is None:
        stats["requeued"] = len(requeue_now_checkable(room, max_evaluations=MAX_EVALUATIONS_PER_PROPOSAL))
    if budget.spent():
        return work
    if proposal_ids is None and not recovering:
        stats["requeued"] += len(requeue_budget_waiting(room))
    for proposal in proposals.claim_for_evaluation(
        limit=room, proposal_ids=proposal_ids, target_kinds=checked_target_kinds()
    ):
        try:
            evaluation = checks.open_evaluation(
                proposal_id=proposal["id"],
                trigger="proposal",
                runs_per_arm=int(config["check_runs_per_arm"]),
                margin=float(config["check_margin"]),
                leased_by=owner,
                lease_seconds=LEASE_SECONDS,
                attempt_count=checks.evaluation_count(proposal["id"], reader=MemoryReader.organisation()) + 1,
            )
        except IntegrityError:
            logger.info("memory checks: %s already has a running evaluation; it resumes when free", proposal["id"])
            continue
        work.append((proposal, evaluation))
        stats["claimed"] += 1
    return work


def _await_room(budget: CheckBudget, deadline: float) -> None:
    while _time_left(deadline) >= ATTEMPT_MARGIN_S + BUDGET_WAIT_S and not budget.has_room():
        if budget.spent():
            return
        time.sleep(BUDGET_WAIT_S)


def _draft_timeout(deadline: float) -> float:
    return max(1.0, min(float(ATTEMPT_TIMEOUT_S), _time_left(deadline) - ATTEMPT_MARGIN_S))


def _drafted_without_a_claim(checks: Sequence[Mapping]) -> bool:
    return all(
        check.get("created_by") == CHECK_RUNNER_ACTOR
        and not (check.get("expectations") or {}).get("must_state")
        and not (check.get("expectations") or {}).get("rubric")
        for check in checks
    )


def _ensure_checks(
    proposal: Mapping, evaluation: Mapping, extractor, catalog: Catalog, *, runs_per_check: int, deadline: float
) -> list[dict] | None:
    repo = memory_checks_repo()
    existing = repo.list_checks(proposal_id=proposal["id"], reader=MemoryReader.organisation())
    redraft = bool(existing) and _drafted_without_a_claim(existing) and not repo.runs_for_evaluation(evaluation["id"], reader=MemoryReader.organisation())
    if existing and not redraft:
        return existing
    drafted = _draft(proposal, extractor, catalog, deadline=deadline)
    with memory_items_repo().transaction() as conn:
        locked = improvement_proposals_repo().lock(proposal["id"], conn=conn)
        if locked is None or locked["status"] != STATUS_EVALUATING:
            return None
        if redraft and not drafted:
            return existing
        if redraft:
            repo.retire_checks(proposal_id=proposal["id"], conn=conn)
        return [
            repo.create_check(
                question=draft.question,
                expectations=draft.expectations,
                runs_per_check=runs_per_check,
                created_by=CHECK_RUNNER_ACTOR,
                proposal_id=proposal["id"],
                title=draft.title,
                source_ref=draft.replaces,
                conn=conn,
            )
            for draft in drafted
        ]


def _draft(proposal: Mapping, extractor, catalog: Catalog, *, deadline: float) -> list:
    if proposal.get("target_kind") == TARGET_KIND_SKILL:
        return draft_skill_checks(proposal, extractor, timeout_s=_draft_timeout(deadline))
    payload = proposal.get("payload") or {}
    replaced = [proposal.get("target_id"), *(payload.get("conflict_item_ids") or [])]
    return draft_checks(
        proposal,
        extractor,
        current=memory_items_rows_for(replaced),
        revisable=_target_checks(proposal),
        known_tables=catalog.tables,
        known_metrics=catalog.metrics,
        timeout_s=_draft_timeout(deadline),
        fair=fair_scoring(get_memory_config()),
    )


def _unique(checks: Sequence[dict]) -> list[dict]:
    seen: set[str] = set()
    unique: list[dict] = []
    for check in checks:
        if check["id"] not in seen:
            seen.add(check["id"])
            unique.append(check)
    return unique


def _target_checks(proposal: Mapping) -> list[dict]:
    target = proposal.get("target_id")
    if proposal.get("target_kind") == TARGET_KIND_SKILL:
        return []
    if proposal.get("action") not in ("update", "resolve_conflict") or not target:
        return []
    return memory_checks_repo().active_checks_for_items(
        [target], limit=MAX_REGRESSION_CHECKS, reader=MemoryReader.organisation()
    )


def _regression_checks(proposal: Mapping, own: Sequence[Mapping]) -> list[dict]:
    repo = memory_checks_repo()
    payload = proposal.get("payload") or {}
    removed = {proposal.get("target_id"), *(payload.get("conflict_item_ids") or [])}
    revised = {check.get("source_ref") for check in own if check.get("source_ref")}
    chosen = [check for check in _target_checks(proposal) if check["id"] not in revised]
    audience = check_audience(payload, domain_ids=runner_domain_ids())
    query = f"{proposal.get('subject') or ''} {payload.get('statement') or ''}"
    hits = rank_items(select_items(audience), query, k=NEAREST_ITEMS) if audience is not None else []
    nearest = [hit["id"] for hit in hits if hit["id"] not in removed]
    by_item: dict[str, dict] = {}
    for check in repo.active_checks_for_items(nearest, limit=1, reader=MemoryReader.organisation()):
        by_item.setdefault(check["item_id"], check)
    chosen.extend(by_item[item_id] for item_id in nearest if item_id in by_item)
    return _unique(chosen)[:MAX_REGRESSION_CHECKS]


def _regression_for(proposal: Mapping, evaluation: Mapping, own: Sequence[Mapping]) -> list[dict]:
    repo = memory_checks_repo()
    if repo.runs_for_evaluation(evaluation["id"], reader=MemoryReader.organisation()):
        current = repo.get_evaluation(evaluation["id"], reader=MemoryReader.organisation()) or evaluation
        stored = [repo.get_check(check_id, reader=MemoryReader.organisation()) for check_id in current.get("regression_check_ids") or []]
        return [check for check in stored if check is not None]
    chosen = _regression_checks(proposal, own)
    repo.set_regression_checks(evaluation["id"], [check["id"] for check in chosen])
    return chosen


def _plan(checks: Sequence[dict], regression: Sequence[dict], k: int) -> list[Step]:
    own = {check["id"] for check in checks}
    roles = [(check, ROLE_PROPOSAL) for check in checks] + [
        (check, ROLE_REGRESSION) for check in regression if check["id"] not in own
    ]
    return [(check, role, ordinal, arm) for check, role in roles for ordinal in range(k) for arm in ARMS]


def _ensure_runs(evaluation_id: str, proposal_id: str, plan: Sequence[Step]) -> dict[tuple[str, str], dict]:
    repo = memory_checks_repo()
    runs: dict[tuple[str, str], dict] = {}
    for check, role, _, arm in plan:
        key = (check["id"], arm)
        if key not in runs:
            runs[key] = repo.ensure_run(
                evaluation_id=evaluation_id,
                check_id=check["id"],
                arm=arm,
                role=role,
                overlay=[proposal_id] if arm == ARM_CANDIDATE else None,
            )
    return runs


def _counts_as_error(attempt: Mapping) -> bool:
    return attempt["status"] == _ERROR and (attempt.get("detail") or {}).get("reason") not in _UNCOUNTED_REASONS


def _run_errors(attempts: Sequence[Mapping]) -> int:
    return sum(1 for a in attempts if a["status"] == _ERROR and (a.get("detail") or {}).get("reason") != SANDBOX_FULL)


def _hold_lease(evaluation: Mapping, owner: str) -> bool:
    return memory_checks_repo().lease_evaluation(evaluation["id"], owner=owner, seconds=LEASE_SECONDS)


def _gate(evaluation: Mapping, proposal_id: str, config: Mapping, deadline: float, owner: str) -> str | None:
    if not _hold_lease(evaluation, owner):
        return _LOST
    if not _room_for_an_attempt(deadline):
        return _DEADLINE
    proposal = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation())
    if proposal is None or proposal["status"] != STATUS_EVALUATING:
        return _DECIDED
    return None


def _attempt_problem(outcome, attempt: Mapping, carrying: Collection[str] = (ARM_CANDIDATE,)) -> str | None:
    if outcome.error:
        return str(outcome.error)
    if not attempt.get("rules_fingerprint"):
        return "rules_not_materialised"
    if attempt["arm"] in carrying and not attempt.get("overlay_fingerprint"):
        return "overlay_not_applied"
    if (attempt.get("detail") or {}).get(REMATERIALISED_MISMATCH):
        return REMATERIALISED_MISMATCH
    return None


def _run_attempt(
    executor, check: Mapping, run: Mapping, ordinal: int, arm: str, proposal_id: str | None, judge: Judge | None
) -> str:
    repo = memory_checks_repo()
    lost: list[str] = []

    def register(session_id: str) -> None:
        try:
            repo.add_attempt(
                session_id=session_id,
                run_id=run["id"],
                evaluation_id=run["evaluation_id"],
                check_id=check["id"],
                arm=arm,
                ordinal=ordinal,
                proposal_ids=[proposal_id] if arm == ARM_CANDIDATE else [],
            )
        except IntegrityError:
            lost.append(session_id)
            raise

    try:
        outcome = executor.run(question=check["question"], on_session_created=register, timeout_s=ATTEMPT_TIMEOUT_S)
    except Exception:
        if lost:
            return _LOST
        raise
    if lost:
        return _LOST
    if outcome.session_id is None and outcome.error == CONCURRENCY_CAP:
        logger.warning(
            "memory checks: the session cap refused a turn for %s before a session existed "
            "(check %s, %s arm, position %d); waiting for room",
            MEMORY_CHECK_RUNNER_USER_EMAIL,
            check["id"],
            arm,
            ordinal,
        )
        return _NO_SANDBOX
    attempt = repo.attempt_for_session(outcome.session_id, reader=MemoryReader.organisation()) if outcome.session_id else None
    if attempt is None:
        return _UNRECORDED
    subject = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation()) if proposal_id else None
    problem = _attempt_problem(outcome, attempt, arms_carrying_skill(subject or {}))
    if problem is not None:
        cost = _session_cost(outcome.session_id)
        repo.finish_attempt(outcome.session_id, status=_ERROR, detail={"reason": problem}, cost_usd=cost)
        return _NO_SANDBOX if problem == SANDBOX_FULL else _ERROR
    try:
        grade = grade_attempt(
            parse_expect(check["expectations"]),
            answer=outcome.answer,
            tool_calls=extract_tool_calls(outcome.messages),
            tool_results=extract_tool_results(outcome.messages),
            delivered_ids=(attempt.get("detail") or {}).get("delivered_ids") or [],
            question=check["question"],
            judge=judge,
            session_id=outcome.session_id,
        )
    except (ExpectError, MalformedTranscript, JudgeError) as exc:
        cost = _session_cost(outcome.session_id)
        repo.finish_attempt(outcome.session_id, status=_ERROR, detail={"reason": f"ungradable:{exc}"}, cost_usd=cost)
        return _ERROR
    status = "passed" if grade.passed else "failed"
    cost = _session_cost(outcome.session_id)
    repo.finish_attempt(
        outcome.session_id,
        status=status,
        detail={
            "matched": grade.matched,
            "missed": grade.missed,
            "grounded": grade.grounded,
            "literal": grade.literal,
            "answer": shown_answer(outcome.answer),
        },
        cost_usd=cost,
    )
    return status


def _knowledge_fingerprint(attempts: Sequence[Mapping]) -> str | None:
    if not attempts:
        return None
    joined = "\n".join(str(a.get("rules_fingerprint") or "") for a in attempts)
    return hashlib.sha256(joined.encode()).hexdigest()


def _close_runs(
    evaluation: Mapping,
    plan: Sequence[Step],
    runs: Mapping[tuple[str, str], dict],
    *,
    partial: bool,
    stopped_early: bool = False,
    skipped: Collection[str] = (),
    fair: bool = False,
) -> tuple[list[ArmResult], float]:
    repo = memory_checks_repo()
    roles = {(check["id"], arm): role for check, role, _, arm in plan}
    expected = int(evaluation["runs_per_arm"])
    results: list[ArmResult] = []
    total = 0.0
    for (check_id, arm), run in runs.items():
        attempts = repo.attempts_for_run(run["id"], reader=MemoryReader.organisation())
        counted = sorted((a for a in attempts if a["status"] in RESULT_STATUSES), key=lambda a: a["ordinal"])
        passes = sum(1 for a in counted if a["status"] == "passed")
        cost = sum(float(a.get("cost_usd") or 0.0) for a in attempts)
        total += cost
        repo.close_run(
            run["id"],
            verdict=run_verdict(passes, len(counted), 0) if counted or not partial else None,
            passes=passes,
            attempts=len(counted),
            detail={
                "errors": _run_errors(attempts),
                **({STOPPED_EARLY: True} if stopped_early else {}),
                **({SKIPPED_UNRELIABLE: True} if check_id in skipped else {}),
                **({FAIR_SCORED: True} if fair else {}),
            },
            retrieval_set=sorted({i for a in counted for i in (a.get("detail") or {}).get("delivered_ids") or []}),
            attempts_detail=[
                {"session_id": a["session_id"], "ordinal": a["ordinal"], "status": a["status"]} for a in attempts
            ],
            knowledge_fingerprint=_knowledge_fingerprint(counted),
            cost_usd=cost,
        )
        results.append(ArmResult(check_id, roles[(check_id, arm)], arm, passes, len(counted), 0, expected))
    return results, total


def _close(
    evaluation: Mapping,
    proposal_id: str,
    plan: Sequence[Step],
    runs: Mapping[tuple[str, str], dict],
    *,
    positions_failed: bool = False,
    futile: bool = False,
) -> str:
    fair = fair_scoring(get_memory_config())
    skipped = _unreliable_neighbours(evaluation, plan) if fair and not futile else set()
    results, total = _close_runs(
        evaluation, plan, runs, partial=futile, stopped_early=futile, skipped=skipped, fair=fair and not futile
    )
    revised = {check["id"] for check, *_ in plan if check.get("source_ref")}
    verdict = (
        futile_verdict(results, margin=float(evaluation["margin"]), revised=revised)
        if futile
        else score_evaluation(
            [r for r in results if r.check_id not in skipped],
            margin=float(evaluation["margin"]),
            revised=revised,
            fair=fair,
        )
    )
    if futile and settles_unproven(get_memory_config()):
        verdict = proven_verdict(results, verdict, margin=float(evaluation["margin"]), revised=revised)
    if positions_failed and verdict.reason == "incomplete":
        verdict = Verdict(STATUS_UNVERIFIED, "error", None, None)
    rates = (verdict.baseline_rate, verdict.candidate_rate)
    reason = _settled_reason(proposal_id, verdict)
    settled = _settle(
        evaluation,
        proposal_id,
        verdict.status,
        reason,
        rates,
        total + _drafting_cost(evaluation),
        redraft=reason == REASON_REDRAFTED,
    )
    if settled and reason == "error":
        _retry_or_file(proposal_id)
    elif settled and reason != REASON_REDRAFTED:
        if _settle_without_review(proposal_id, verdict.status, reason) is None:
            file_for_proposal(proposal_id)
    return FINISHED


def _unreliable_neighbours(evaluation: Mapping, plan: Sequence[Step]) -> set[str]:
    neighbours = {check["id"]: check.get("item_id") for check, role, _, _ in plan if role == ROLE_REGRESSION}
    if not neighbours:
        return set()
    unstable = unstable_checks(neighbours, before=_started_at(evaluation))
    if unstable:
        request_item_rechecks(sorted({str(neighbours[c]) for c in unstable if neighbours[c]}))
    return unstable


def _started_at(evaluation: Mapping) -> datetime:
    started = evaluation.get("started_at")
    if started is None:
        stored = memory_checks_repo().get_evaluation(evaluation["id"], reader=MemoryReader.organisation()) or {}
        started = stored.get("started_at")
    return started or datetime.now(UTC)


def _settled_reason(proposal_id: str, verdict: Verdict) -> str:
    if not both_arms_failed(verdict):
        return verdict.reason
    proposal = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation())
    if proposal is None or not redrafts_unproven(proposal, get_memory_config()):
        return verdict.reason
    repo = memory_checks_repo()
    if REASON_REDRAFTED in repo.evaluation_reasons(proposal_id, reader=MemoryReader.organisation()):
        return REASON_UNPROVEN
    own = repo.list_checks(proposal_id=proposal_id, reader=MemoryReader.organisation())
    if own and all(check.get("created_by") == CHECK_RUNNER_ACTOR for check in own):
        return REASON_REDRAFTED
    return REASON_UNPROVEN


def _settle_without_review(proposal_id: str, status: str, reason: str) -> dict | None:
    if status == STATUS_VERIFIED:
        return _auto_apply(proposal_id)
    if reason == REASON_NO_LIFT:
        return _close_known(proposal_id)
    return None


def _auto_apply(proposal_id: str) -> dict | None:
    try:
        return auto_apply_if_allowed(proposal_id)
    except Exception:
        logger.exception("memory checks: auto-apply of verified proposal %s failed; it waits for review", proposal_id)
        return None


def _sweep_verified() -> int:
    try:
        return sweep_verified()["applied"]
    except Exception:
        logger.exception("memory checks: re-applying verified proposals failed; they wait for the next tick")
        return 0


def _close_evidence_withdrawn(moment: datetime) -> int:
    try:
        return close_evidence_withdrawn(moment)
    except Exception:
        logger.exception("memory checks: closing proposals whose evidence was withdrawn failed; next tick retries")
        return 0


def _close_known(proposal_id: str) -> dict | None:
    try:
        return close_already_known(proposal_id)
    except Exception:
        logger.exception("memory checks: closing already-known proposal %s failed; it waits for review", proposal_id)
        return None


def _parallel_attempts(config: Mapping) -> int:
    return max(1, int(config.get("check_parallel_attempts") or 1))


def _run_position(
    step: Step,
    run: Mapping,
    proposal_id: str | None,
    *,
    executor,
    judge: Judge | None,
    gate: Gate,
    stop: threading.Event,
    budget: CheckBudget,
) -> str | None:
    check, _, ordinal, arm = step
    repo = memory_checks_repo()
    unrecorded = 0
    while not stop.is_set():
        here = [a for a in repo.attempts_for_run(run["id"], reader=MemoryReader.organisation()) if a["ordinal"] == ordinal]
        if any(a["status"] in RESULT_STATUSES for a in here):
            return None
        if sum(1 for a in here if _counts_as_error(a)) + unrecorded >= MAX_ERRORS_PER_POSITION:
            return _POSITION_FAILED
        stopped = gate()
        if stopped is not None:
            return stopped
        if stop.is_set():
            return None
        with budget.attempt() as granted:
            result = _run_attempt(executor, check, run, ordinal, arm, proposal_id, judge) if granted else None
        if result is None:
            if budget.spent():
                return _BUDGET
            stop.wait(BUDGET_WAIT_S)
            continue
        if result == _LOST:
            return result
        if result == _UNRECORDED:
            unrecorded += 1
        if result == _NO_SANDBOX:
            stop.wait(SANDBOX_WAIT_S)
    return None


def _tolerated_failures(runs_per_arm: int) -> int:
    return max(0, runs_per_arm - required_attempts(runs_per_arm))


def _run_positions(
    plan: Sequence[Step],
    runs: Mapping[tuple[str, str], dict],
    proposal_id: str | None,
    *,
    executor,
    judge: Judge | None,
    gate: Gate,
    parallel: int,
    budget: CheckBudget,
    tolerated_failures: int = 0,
) -> set[str]:
    stop = threading.Event()
    failed: dict[tuple[str, str], int] = {}
    failed_lock = threading.Lock()

    def position(step: Step) -> str | None:
        key = (step[0]["id"], step[3])
        run = runs[key]
        try:
            reason = _run_position(
                step, run, proposal_id, executor=executor, judge=judge, gate=gate, stop=stop, budget=budget
            )
        except BaseException:
            stop.set()
            raise
        if reason == _POSITION_FAILED:
            with failed_lock:
                failed[key] = failed.get(key, 0) + 1
                if failed[key] <= tolerated_failures:
                    return reason
            reason = _ERROR
        if reason is not None:
            stop.set()
        return reason

    with ThreadPoolExecutor(max_workers=max(1, parallel), thread_name_prefix="memory-check-attempt") as pool:
        futures = [pool.submit(contextvars.copy_context().run, position, step) for step in plan]
    failures = [exc for future in futures if (exc := future.exception()) is not None]
    if failures:
        raise failures[0]
    return {reason for future in futures if (reason := future.result()) is not None}


def _scorable(evaluation: Mapping, runs: Mapping[tuple[str, str], dict]) -> bool:
    repo = memory_checks_repo()
    needed = required_attempts(int(evaluation["runs_per_arm"]))
    return all(
        sum(1 for a in repo.attempts_for_run(run["id"], reader=MemoryReader.organisation()) if a["status"] in RESULT_STATUSES)
        >= needed
        for run in runs.values()
    )


def _counted_result(run: Mapping, check_id: str, role: str, arm: str, expected: int) -> ArmResult:
    attempts = memory_checks_repo().attempts_for_run(run["id"], reader=MemoryReader.organisation())
    counted = [a for a in attempts if a["status"] in RESULT_STATUSES]
    return ArmResult(check_id, role, arm, sum(1 for a in counted if a["status"] == "passed"), len(counted), 0, expected)


def _open_positions(plan: Sequence[Step], runs: Mapping[tuple[str, str], dict]) -> int:
    repo = memory_checks_repo()
    answered = {
        key: {
            a["ordinal"]
            for a in repo.attempts_for_run(run["id"], reader=MemoryReader.organisation())
            if a["status"] in RESULT_STATUSES
        }
        for key, run in runs.items()
    }
    return sum(1 for check, _, ordinal, arm in plan if ordinal not in answered[(check["id"], arm)])


def _futility(evaluation: Mapping, plan: Sequence[Step], runs: Mapping[tuple[str, str], dict]) -> str | None:
    roles = {(check["id"], arm): role for check, role, _, arm in plan}
    expected = int(evaluation["runs_per_arm"])
    results = [
        _counted_result(run, check_id, ROLE_PROPOSAL, arm, expected)
        for (check_id, arm), run in runs.items()
        if roles[(check_id, arm)] == ROLE_PROPOSAL
    ]
    return _FUTILE if cannot_verify(results, margin=float(evaluation["margin"])) else None


def _execute(
    evaluation: Mapping,
    proposal_id: str,
    plan: Sequence[Step],
    runs: Mapping[tuple[str, str], dict],
    *,
    executor,
    judge: Judge | None,
    config: Mapping,
    deadline: float,
    owner: str,
    budget: CheckBudget,
) -> str:
    early_stop = bool(switch_value("memory_check_early_stop"))
    reasons = _run_positions(
        plan,
        runs,
        proposal_id,
        executor=executor,
        judge=judge,
        gate=lambda: _gate(evaluation, proposal_id, config, deadline, owner)
        or (_futility(evaluation, plan, runs) if early_stop else None),
        parallel=_parallel_attempts(config),
        budget=budget,
        tolerated_failures=_tolerated_failures(int(evaluation["runs_per_arm"])),
    )
    reason = next((r for r in (*_STOP_PRECEDENCE, _FUTILE) if r in reasons), None)
    if reason in (_LOST, _DEADLINE):
        return PAUSED
    if reason == _FUTILE:
        return _close(evaluation, proposal_id, plan, runs, positions_failed=_POSITION_FAILED in reasons, futile=True)
    if reason == _DECIDED:
        return _abandon(evaluation)
    if reason == _BUDGET:
        if not _scorable(evaluation, runs):
            _close_runs(evaluation, plan, runs, partial=True)
            return _exhaust(evaluation, proposal_id)
        _close(evaluation, proposal_id, plan, runs, positions_failed=_POSITION_FAILED in reasons)
        return EXHAUSTED
    if reason == _ERROR:
        _close_runs(evaluation, plan, runs, partial=True)
        return _retry_after_error(evaluation, proposal_id)
    return _close(evaluation, proposal_id, plan, runs, positions_failed=_POSITION_FAILED in reasons)


def evaluate_proposal(
    proposal: dict,
    evaluation: dict,
    *,
    executor,
    extractor,
    config: Mapping,
    deadline: float,
    catalog: Catalog,
    owner: str,
    budget: CheckBudget,
) -> str:
    proposal_id = proposal["id"]
    _await_room(budget, deadline)
    if not _hold_lease(evaluation, owner):
        return PAUSED
    current = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation())
    if current is None or current["status"] != STATUS_EVALUATING:
        return _abandon(evaluation)
    if current.get("directive_findings"):
        return _finish(evaluation, proposal_id, REASON_DIRECTIVE)
    payload = proposal.get("payload") or {}
    if check_audience(payload, domain_ids=runner_domain_ids()) is None:
        return _not_checkable(evaluation, proposal_id, not_checkable_reason(payload))
    if ARM_BASELINE in arms_carrying_skill(current) and arm_skill(current, ARM_BASELINE) is None:
        logger.warning("memory checks: the skill %s updates could not be read; not checked", proposal_id)
        return _retry_after_error(evaluation, proposal_id)
    if _time_left(deadline) < ATTEMPT_MARGIN_S:
        return PAUSED
    try:
        with budget.attempt() as granted:
            if not granted:
                return _exhaust(evaluation, proposal_id) if budget.spent() else PAUSED
            checks = _ensure_checks(
                proposal,
                evaluation,
                extractor,
                catalog,
                runs_per_check=int(evaluation["runs_per_arm"]),
                deadline=deadline,
            )
    except (LLMRateLimitError, LLMTimeoutError) as exc:
        logger.info("memory checks: drafting for %s paused by a transient model error: %s", proposal_id, exc)
        return STALLED
    except LLMUnsupportedError as exc:
        logger.warning("memory checks: the model provider refused to draft checks for %s: %s", proposal_id, exc)
        return _retry_after_error(evaluation, proposal_id)
    if checks is None:
        return _abandon(evaluation)
    if not checks:
        return _finish(evaluation, proposal_id, "no_checks")
    if not _hold_lease(evaluation, owner):
        return PAUSED
    plan = _plan(checks, _regression_for(proposal, evaluation, checks), int(evaluation["runs_per_arm"]))
    runs = _ensure_runs(evaluation["id"], proposal_id, plan)
    if budget.waits_for_reset(_open_positions(plan, runs)):
        logger.info("memory checks: %s does not fit what is left of today's check budget; it waits", proposal_id)
        return WAITING
    return _execute(
        evaluation,
        proposal_id,
        plan,
        runs,
        executor=executor,
        judge=ClaimJudge(extractor),
        config=config,
        deadline=deadline,
        owner=owner,
        budget=budget,
    )


def _evaluate_safely(proposal: dict, evaluation: dict, **kwargs) -> str:
    try:
        return evaluate_proposal(proposal, evaluation, **kwargs)
    except ACCOUNT_LEVEL_LLM_ERRORS:
        raise
    except Exception:
        logger.exception("memory checks: evaluating proposal %s failed; it resumes on a later tick", proposal["id"])
        return FAILED


def _tick(
    config: Mapping,
    *,
    executor,
    extractor,
    deadline: float,
    catalog: Catalog,
    owner: str,
    moment: datetime,
    proposal_ids: Sequence[str] | None,
) -> dict:
    stats = {
        "stale": 0,
        "orphaned": 0,
        "resumed": 0,
        "claimed": 0,
        "finished": 0,
        "paused": 0,
        "waiting": 0,
        "failed": 0,
    }
    stats["costs_settled"] = _settle_costs(moment)
    stats["stale"] = _sweep_stale(moment, owner) + _close_decided_waits()
    stats["orphaned"] = _requeue_orphans(moment)
    stats["auto_applied"] = _sweep_verified()
    stats["evidence_withdrawn_closed"] = _close_evidence_withdrawn(moment)
    if not _room_for_an_attempt(deadline):
        return stats
    budget = CheckBudget(config)
    work = _open_or_resume(config, owner, stats, proposal_ids, budget, moment)
    checks = memory_checks_repo()
    try:
        for proposal, evaluation in work:
            outcome = _evaluate_safely(
                proposal,
                evaluation,
                executor=executor,
                extractor=extractor,
                config=config,
                deadline=deadline,
                catalog=catalog,
                owner=owner,
                budget=budget,
            )
            if outcome == WAITING:
                checks.park_evaluation(evaluation["id"], owner=owner, until=next_reset(moment))
                stats[WAITING] += 1
                continue
            settled = PAUSED if outcome == STALLED else outcome if outcome in (PAUSED, FAILED) else FINISHED
            if settled != FINISHED:
                checks.release_evaluation(evaluation["id"], owner=owner, progressed=outcome == PAUSED)
            stats[settled] += 1
            if outcome == EXHAUSTED:
                break
    finally:
        for _, evaluation in work:
            checks.release_evaluation(evaluation["id"], owner=owner)
    logger.info("memory checks: %s", stats)
    return stats


def run_checks(
    *,
    executor,
    extractor,
    deadline: float,
    catalog: Catalog,
    owner: str | None = None,
    now: datetime | None = None,
    proposal_ids: Sequence[str] | None = None,
) -> dict:
    config = get_memory_config()
    if config is None:
        return {"status": "skipped", "reason": "corporate_memory_v2 disabled"}
    try:
        checks = memory_checks_repo()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires the Postgres app-state backend"}
    with checks.exclusive(CHECK_RUN_LOCK) as held:
        if not held:
            return dict(RUN_IN_PROGRESS)
        return _tick(
            config,
            executor=executor,
            extractor=extractor,
            deadline=deadline,
            catalog=catalog,
            owner=owner or uuid.uuid4().hex,
            moment=now or datetime.now(UTC),
            proposal_ids=proposal_ids,
        )
