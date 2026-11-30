from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from src.corporate_memory.scope import MemoryReader

logger = logging.getLogger(__name__)

MEASURED_ESTIMATE_SWITCH = "memory_check_measured_estimate"
MAX_BUDGET_DAYS = 7
NEEDS_BUDGET = "budget_too_small"
NEEDS_CHECKS = "checks_never_ran"
NEEDS_REVISION = "revise_statement"
NEEDS_RECHECK = "recheck_failed"
NEEDS_TRIES = "checks_out_of_tries"
NEEDS_GROUP = "group_unavailable"
NEEDS_PERSON_REASONS = (NEEDS_BUDGET, NEEDS_CHECKS, NEEDS_REVISION, NEEDS_RECHECK, NEEDS_TRIES, NEEDS_GROUP)
NO_CHECKS_REASON = "no_checks"
_TOLERANCE = 1e-9
FAILING_CHECK_KEY = "failing_check"
CHECKED_REVISION_KEY = "checked_revision"
_ARMS = 2
_OLDEST = datetime.min.replace(tzinfo=UTC)


@dataclass(frozen=True)
class BudgetPlan:
    requeue: tuple[str, ...]
    give_up: tuple[str, ...]
    out_of_tries: tuple[str, ...] = ()


def plan_budget_requeue(
    rows: Sequence[Mapping], *, remaining: float, each: float, max_counted: int, max_days: int = MAX_BUDGET_DAYS
) -> BudgetPlan:
    ordered = sorted(rows, key=lambda row: (row.get("finished_at") or _OLDEST, str(row["id"])))
    give_up = tuple(str(row["id"]) for row in ordered if int(row.get("budget_days") or 0) >= max_days)
    out_of_tries = tuple(
        str(row["id"])
        for row in ordered
        if int(row.get("budget_days") or 0) < max_days and int(row.get("counted") or 0) >= max_counted
    )
    candidates = [
        str(row["id"])
        for row in ordered
        if int(row.get("budget_days") or 0) < max_days and int(row.get("counted") or 0) < max_counted
    ]
    room = math.floor(remaining / each + _TOLERANCE) if each > 0 and remaining > 0 else 0
    return BudgetPlan(requeue=tuple(candidates[:room]), give_up=give_up, out_of_tries=out_of_tries)


def measured_estimate_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(MEASURED_ESTIMATE_SWITCH))


def measured_evaluation_cost(now: datetime) -> float | None:
    from src.corporate_memory.check_budget import ESTIMATE_WINDOW
    from src.corporate_memory.checks import BUDGET_REASON
    from src.repositories import memory_checks_repo

    mean = memory_checks_repo().proposal_evaluation_mean_cost(
        since=now - ESTIMATE_WINDOW, exclude_reason=BUDGET_REASON, reader=MemoryReader.organisation()
    )
    return mean if mean is not None and mean > 0 else None


def evaluation_estimate(config: Mapping, now: datetime) -> float:
    from src.corporate_memory.check_budget import budget_usd, typical_attempt_cost
    from src.corporate_memory.check_drafting import MAX_CHECKS_PER_PROPOSAL
    from src.corporate_memory.check_runner import MAX_REGRESSION_CHECKS

    estimate = measured_evaluation_cost(now) if measured_estimate_on() else None
    if estimate is None:
        attempts = (
            (MAX_CHECKS_PER_PROPOSAL + MAX_REGRESSION_CHECKS) * int(config.get("check_runs_per_arm") or 1) * _ARMS
        )
        estimate = attempts * typical_attempt_cost(now)
    budget = budget_usd(config)
    return min(estimate, budget) if budget > 0 else estimate


def same_as_item(action: str | None, target_id: str | None, statement: str | None) -> bool:
    from src.repositories import memory_items_repo
    from src.repositories.improvement_proposals_pg import normalise_statement

    if action != "update" or not target_id or not statement:
        return False
    item = memory_items_repo().get(str(target_id), reader=MemoryReader.organisation())
    return item is not None and normalise_statement(item.get("statement") or "") == normalise_statement(statement)


def unrevised_recheck(proposal: Mapping) -> bool:
    from src.corporate_memory.recheck_runner import RECHECK_ACTOR
    from src.repositories import memory_items_repo

    target_id = proposal.get("target_id")
    if proposal.get("created_by") != RECHECK_ACTOR or proposal.get("action") != "update" or not target_id:
        return False
    payload = proposal.get("payload") or {}
    revisions = memory_items_repo().list_revisions(str(target_id), reader=MemoryReader.organisation())
    revision = payload.get(CHECKED_REVISION_KEY)
    if revision is not None:
        checked = [r for r in revisions if r["revision"] == revision]
    else:
        filed_at = proposal.get("created_at")
        checked = [r for r in revisions if filed_at is None or r["created_at"] <= filed_at]
    return bool(checked) and checked[-1]["statement"] == payload.get("statement")


def flag_for_person(proposal_id: str, reason: str) -> bool:
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import NEEDS_PERSON_KEY

    flagged = improvement_proposals_repo().set_payload_value(proposal_id, NEEDS_PERSON_KEY, reason)
    if flagged:
        logger.info("memory checks: %s goes to a person (%s)", proposal_id, reason)
    return flagged


def _requeue_budget_waiting(remaining: float, each: float, stats: dict) -> float:
    from src.corporate_memory.checks import BUDGET_REASON, MAX_EVALUATIONS_WAITING_ON_BUDGET
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import STATUS_UNVERIFIED
    from src.session_analysis.skill_checks import checked_target_kinds

    proposals, kinds = improvement_proposals_repo(), checked_target_kinds()
    rows = proposals.budget_waiting(
        waiting_reason=BUDGET_REASON, reader=MemoryReader.organisation(), target_kinds=kinds
    )
    plan = plan_budget_requeue(rows, remaining=remaining, each=each, max_counted=MAX_EVALUATIONS_WAITING_ON_BUDGET)
    stats["budget_gave_up"] = sum(
        1 for proposal_id in plan.give_up if flag_for_person(proposal_id, NEEDS_BUDGET)
    ) + sum(1 for proposal_id in plan.out_of_tries if flag_for_person(proposal_id, NEEDS_TRIES))
    requeued = [
        proposal_id
        for proposal_id in plan.requeue
        if proposals.requeue_for_evaluation(proposal_id, statuses=(STATUS_UNVERIFIED,), target_kinds=kinds)
    ]
    for proposal_id in requeued:
        logger.info("memory checks: %s fits today's check budget again; requeued", proposal_id)
    stats["budget_requeued"] = len(requeued)
    return remaining - len(requeued) * each


def _requeue_unchecked(proposals, proposal_id: str, now: datetime, kinds) -> bool:
    from src.repositories.improvement_proposals_pg import CHECKS_REQUEUED_KEY, STATUS_UNVERIFIED, STATUS_VERIFIED

    if not proposals.set_payload_value(proposal_id, CHECKS_REQUEUED_KEY, now.isoformat()):
        return False
    requeued = proposals.requeue_for_evaluation(
        proposal_id, statuses=(STATUS_UNVERIFIED, STATUS_VERIFIED), target_kinds=kinds
    )
    if requeued:
        logger.info("memory checks: %s had no checks and none queued; requeued", proposal_id)
    return requeued


def _recover_unchecked(idle_before: datetime, now: datetime, remaining: float, each: float, stats: dict) -> None:
    from src.corporate_memory.recheck_runner import RECHECK_ACTOR
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import CHECKS_REQUEUED_KEY
    from src.session_analysis.skill_checks import checked_target_kinds

    proposals, kinds = improvement_proposals_repo(), checked_target_kinds()
    stats["unchecked_requeued"] = 0
    stats["unchecked_flagged"] = 0
    for row in proposals.unchecked_open(
        idle_before=idle_before,
        no_checks_reason=NO_CHECKS_REASON,
        reader=MemoryReader.organisation(),
        target_kinds=kinds,
    ):
        payload = row.get("payload") or {}
        if same_as_item(row.get("action"), row.get("target_id"), payload.get("statement")):
            reason = NEEDS_RECHECK if row.get("created_by") == RECHECK_ACTOR else NEEDS_REVISION
            stats["unchecked_flagged"] += flag_for_person(row["id"], reason)
        elif payload.get(CHECKS_REQUEUED_KEY):
            stats["unchecked_flagged"] += flag_for_person(row["id"], NEEDS_CHECKS)
        elif remaining + _TOLERANCE >= each > 0 and _requeue_unchecked(proposals, row["id"], now, kinds):
            stats["unchecked_requeued"] += 1
            remaining -= each


def recover(budget, config: Mapping, *, now: datetime, idle_before: datetime) -> dict[str, int]:
    from src.corporate_memory.checks import check_queue
    from src.repositories.improvement_proposals_pg import STATUS_DRAFTED

    stats: dict[str, int] = {}
    each = evaluation_estimate(config, now)
    drafted = sum(1 for row in check_queue() if row["status"] == STATUS_DRAFTED)
    remaining = budget.remaining() - drafted * each
    remaining = _requeue_budget_waiting(remaining, each, stats)
    _recover_unchecked(idle_before, now, remaining, each, stats)
    return stats


def failing_check(payload: Mapping) -> dict[str, str | None] | None:
    from src.repositories.improvement_proposals_pg import NEEDS_PERSON_KEY

    if payload.get(NEEDS_PERSON_KEY) != NEEDS_RECHECK:
        return None
    stored = payload.get(FAILING_CHECK_KEY)
    if isinstance(stored, Mapping) and stored.get("question"):
        return {"question": str(stored["question"]), "result": stored.get("result")}
    reason = str(payload.get("reason") or "")
    question = reason.split(": ", 1)[1] if ": " in reason else ""
    return {"question": question, "result": None} if question else None
