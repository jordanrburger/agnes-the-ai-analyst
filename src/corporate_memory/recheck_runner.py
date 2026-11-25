from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import logging
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError

from connectors.llm.exceptions import LLMError

from app.instance_config import get_memory_config
from src.corporate_memory.candidates import candidate_item_id
from src.corporate_memory.check_budget import CheckBudget
from src.corporate_memory.check_drafting import draft_checks
from src.corporate_memory.check_judge import ClaimJudge, Judge
from src.corporate_memory.check_recovery import FAILING_CHECK_KEY, NEEDS_RECHECK, recovery_on
from src.corporate_memory.check_runner import (
    _BUDGET,
    _DEADLINE,
    _DECIDED,
    _ERROR,
    _LOST,
    _STOP_PRECEDENCE,
    CHECK_RUN_LOCK,
    EVALUATION_ABANDONED,
    LEASE_SECONDS,
    REASON_DECIDED,
    RESULT_STATUSES,
    RUN_IN_PROGRESS,
    STALE_AFTER,
    Catalog,
    Step,
    _draft_timeout,
    _hold_lease,
    _knowledge_fingerprint,
    _parallel_attempts,
    _room_for_an_attempt,
    _run_errors,
    _run_positions,
)
from src.corporate_memory.check_scoring import (
    ARM_BASELINE,
    RECHECK_FAILING,
    RECHECK_FLAKY,
    RECHECK_PASSING,
    ROLE_RECHECK,
    STATUS_UNVERIFIED,
    STATUS_VERIFIED,
    ArmResult,
    RecheckVerdict,
    run_verdict,
    score_recheck,
)
from src.corporate_memory.check_sessions import not_checkable_reason, recheck_audience, runner_domain_ids
from src.corporate_memory.policy import fair_scoring
from src.knowledge_directive_scan import scan_for_agent_directives
from src.repositories import improvement_proposals_repo, memory_checks_repo, memory_items_repo
from src.repositories.improvement_proposals_pg import EVIDENCE_KIND_RECHECK, NEEDS_PERSON_KEY
from src.repositories.improvement_proposals_pg import STATUS_UNVERIFIED as PROPOSAL_UNVERIFIED
from src.repositories.memory_items_pg import (
    ITEM_ACTIVE,
    VERIFICATION_FAILING,
    VERIFICATION_VERIFIED,
)
from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)

MAX_ITEMS_PER_TICK = 3
MAX_RECHECK_CHECKS = 20
MAX_STALE_PROPOSALS_PER_TICK = 10
RECHECK_ACTOR = "memory-recheck"
BACKFILL_ACTOR = "memory-check-backfill"
BACKFILL_SWITCH = "memory_check_backfill"
CHECKS_NOT_DRAFTED = "checks_not_drafted"
MAX_BACKFILL_PER_TICK = 1
MAX_BACKFILL_PAGE = 20
MAX_BACKFILL_SCAN = 200
RECHECK_SOURCE = "memory_check"
UPDATE_REASON = "its memory check stopped passing: {question}"
STALE_REASON = "not used and not re-verified in {days} days"
NOT_CHECKABLE = "not_checkable"
NO_CHECKS = "no_checks"
SKIPPED = "skipped"
PAUSED = "paused"
STOPPED = "stopped"


def _new_stats() -> dict:
    return {
        "stale": 0,
        "due": 0,
        "checked": 0,
        RECHECK_PASSING: 0,
        RECHECK_FAILING: 0,
        RECHECK_FLAKY: 0,
        STATUS_UNVERIFIED: 0,
        NOT_CHECKABLE: 0,
        PAUSED: 0,
        "stale_retire_proposals": 0,
        "update_proposals": 0,
        "checks_backfilled": 0,
        CHECKS_NOT_DRAFTED: 0,
        "check_draft_errors": 0,
    }


def _findings(statement: str) -> list[dict]:
    return [f.to_dict() for f in scan_for_agent_directives(statement)] if statement else []


def _evaluation_cost(evaluation_id: str) -> float:
    repo = memory_checks_repo()
    return sum(
        float(a.get("cost_usd") or 0.0)
        for run in repo.runs_for_evaluation(evaluation_id, reader=MemoryReader.organisation())
        for a in repo.attempts_for_run(run["id"], reader=MemoryReader.organisation())
    )


def _close(evaluation: Mapping, status: str, reason: str, rate: float | None = None) -> bool:
    return memory_checks_repo().close_evaluation(
        evaluation["id"],
        status=status,
        reason=reason,
        baseline_rate=rate,
        candidate_rate=None,
        cost_usd=_evaluation_cost(evaluation["id"]),
    )


def _sweep_stale(moment: datetime, owner: str) -> int:
    checks = memory_checks_repo()
    swept = 0
    for evaluation in checks.stale_rechecks(idle_before=moment - STALE_AFTER, reader=MemoryReader.organisation()):
        if not checks.lease_evaluation(evaluation["id"], owner=owner, seconds=LEASE_SECONDS):
            continue
        checks.abandon_running_attempts(evaluation["id"])
        if _close(evaluation, STATUS_UNVERIFIED, "stale"):
            swept += 1
    return swept


def _propose_retire(item: Mapping, days: int, moment: datetime) -> str | None:
    proposals = improvement_proposals_repo()
    items = memory_items_repo()
    with items.transaction() as conn:
        if items.lock_items([item["id"]], conn=conn).get(item["id"]) != ITEM_ACTIVE:
            return None
        if not items.still_stale(item["id"], stale_after_days=days, now=moment, conn=conn, reader=MemoryReader.organisation()):
            return None
        payload = {
            "title": item["title"],
            "statement": item["statement"],
            "reason": STALE_REASON.format(days=days),
            "domain_ids": list(item["domain_ids"]),
            "conflict_item_ids": [],
            "scope": item["scope"],
        }
        return proposals.create(
            action="retire",
            subject=item["title"],
            payload=payload,
            target_id=item["id"],
            created_by=RECHECK_ACTOR,
            directive_findings=_findings(item["statement"]),
            status=PROPOSAL_UNVERIFIED,
            conn=conn,
        )["id"]


def _propose_stale_retirements(config: Mapping, moment: datetime) -> int:
    days = int(config.get("stale_after_days") or 0)
    if days <= 0:
        return 0
    items = memory_items_repo()
    created = 0
    for row in items.stale_candidates(stale_after_days=days, limit=MAX_STALE_PROPOSALS_PER_TICK, now=moment, reader=MemoryReader.organisation()):
        item = items.get(row["id"], reader=MemoryReader.organisation())
        if item is not None and _propose_retire(item, days, moment) is not None:
            created += 1
    return created


def _expected(check: Mapping) -> str:
    expectations = check.get("expectations") or {}
    wanted = [str(v) for v in expectations.get("must_contain") or []]
    avoided = [str(v) for v in expectations.get("must_not_contain") or []]
    parts = []
    if expectations.get("must_state"):
        parts.append(f"expected claim: {expectations['must_state']}")
    if wanted:
        parts.append("expected: " + ", ".join(wanted))
    if avoided:
        parts.append("not expected: " + ", ".join(avoided))
    return "; ".join(parts)


def _evidence(evaluation: Mapping, check: Mapping, result: ArmResult) -> dict:
    quote = f"{result.passes}/{result.attempts} passes"
    expected = _expected(check)
    return {
        "evidence_kind": EVIDENCE_KIND_RECHECK,
        "source": RECHECK_SOURCE,
        "thread_id": evaluation["id"],
        "statement": check["question"],
        "evidence_quote": f"{quote}; {expected}" if expected else quote,
    }


def _propose_update(
    item: Mapping, evaluation: Mapping, checks: Sequence[dict], results: Sequence[ArmResult], failing: Sequence[str]
) -> str | None:
    proposals = improvement_proposals_repo()
    items = memory_items_repo()
    by_id = {check["id"]: check for check in checks}
    failed = [r for r in results if r.check_id in failing]
    first = by_id[failed[0].check_id]
    with items.transaction() as conn:
        if items.lock_items([item["id"]], conn=conn).get(item["id"]) != ITEM_ACTIVE:
            return None
        current = items.get(item["id"], conn=conn, reader=MemoryReader.organisation())
        if current is None or current["revision"] != item["revision"]:
            return None
        if proposals.has_open_for_target(target_id=item["id"], action="update", conn=conn, reader=MemoryReader.organisation()):
            return None
        payload = {
            "title": current["title"],
            "statement": current["statement"],
            "entities": list(current.get("entities") or []),
            "scope": current["scope"],
            "domain_ids": list(current["domain_ids"]),
            "conflict_item_ids": [],
            "reason": UPDATE_REASON.format(question=first["question"]),
        }
        if recovery_on():
            payload[NEEDS_PERSON_KEY] = NEEDS_RECHECK
            payload[FAILING_CHECK_KEY] = {
                "question": first["question"],
                "result": _evidence(evaluation, first, failed[0])["evidence_quote"],
            }
        return proposals.create(
            action="update",
            subject=current["title"],
            payload=payload,
            target_id=item["id"],
            created_by=RECHECK_ACTOR,
            directive_findings=_findings(current["statement"]),
            evidence=[_evidence(evaluation, by_id[r.check_id], r) for r in failed],
            status=PROPOSAL_UNVERIFIED,
            conn=conn,
        )["id"]


def _record_not_checkable(item: Mapping, moment: datetime) -> None:
    checks = memory_checks_repo()
    reason = not_checkable_reason(item)
    latest = checks.latest_recheck(item["id"], reader=MemoryReader.organisation())
    if not (latest is not None and latest.get("reason") == reason and latest.get("item_revision") == item["revision"]):
        checks.record_recheck(item_id=item["id"], item_revision=item["revision"], status=STATUS_UNVERIFIED, reason=reason)
    memory_items_repo().mark_checked(item["id"], verification=None, now=moment)


def _gate(evaluation: Mapping, item: Mapping, config: Mapping, deadline: float, owner: str) -> str | None:
    if not _hold_lease(evaluation, owner):
        return _LOST
    if not _room_for_an_attempt(deadline):
        return _DEADLINE
    current = memory_items_repo().get(item["id"], reader=MemoryReader.organisation())
    if current is None or current["status"] != ITEM_ACTIVE or current["revision"] != item["revision"]:
        return _DECIDED
    return None


def _close_runs(evaluation: Mapping, runs: Mapping[tuple[str, str], dict]) -> list[ArmResult]:
    repo = memory_checks_repo()
    expected = int(evaluation["runs_per_arm"])
    results: list[ArmResult] = []
    for (check_id, arm), run in runs.items():
        attempts = repo.attempts_for_run(run["id"], reader=MemoryReader.organisation())
        counted = sorted((a for a in attempts if a["status"] in RESULT_STATUSES), key=lambda a: a["ordinal"])
        passes = sum(1 for a in counted if a["status"] == "passed")
        repo.close_run(
            run["id"],
            verdict=run_verdict(passes, len(counted), 0),
            passes=passes,
            attempts=len(counted),
            detail={"errors": _run_errors(attempts)},
            retrieval_set=sorted({i for a in counted for i in (a.get("detail") or {}).get("delivered_ids") or []}),
            attempts_detail=[
                {"session_id": a["session_id"], "ordinal": a["ordinal"], "status": a["status"]} for a in attempts
            ],
            knowledge_fingerprint=_knowledge_fingerprint(counted),
            cost_usd=sum(float(a.get("cost_usd") or 0.0) for a in attempts),
        )
        results.append(ArmResult(check_id, ROLE_RECHECK, arm, passes, len(counted), 0, expected))
    return results


def _act(
    item: Mapping,
    evaluation: Mapping,
    checks: Sequence[dict],
    results: Sequence[ArmResult],
    verdict: RecheckVerdict,
    moment: datetime,
    stats: dict,
) -> str:
    items = memory_items_repo()
    if verdict.status == RECHECK_PASSING:
        _close(evaluation, STATUS_VERIFIED, verdict.reason, verdict.rate)
        items.mark_checked(
            item["id"],
            verification=VERIFICATION_VERIFIED,
            now=moment,
            requested_before=evaluation["started_at"],
            revision=item["revision"],
        )
        return RECHECK_PASSING
    if verdict.status == RECHECK_FAILING:
        _close(evaluation, STATUS_UNVERIFIED, verdict.reason, verdict.rate)
        items.mark_checked(
            item["id"],
            verification=VERIFICATION_FAILING,
            now=moment,
            requested_before=evaluation["started_at"],
            revision=item["revision"],
        )
        if _propose_update(item, evaluation, checks, results, verdict.failing_check_ids) is not None:
            stats["update_proposals"] += 1
        return RECHECK_FAILING
    if verdict.status == RECHECK_FLAKY:
        _close(evaluation, STATUS_UNVERIFIED, verdict.reason, verdict.rate)
        items.mark_checked(
            item["id"],
            verification=None,
            now=moment,
            requested_before=evaluation["started_at"],
            revision=item["revision"],
        )
        return RECHECK_FLAKY
    _close(evaluation, STATUS_UNVERIFIED, verdict.reason, verdict.rate)
    return STATUS_UNVERIFIED


def _open_or_resume(item: Mapping, config: Mapping, owner: str) -> dict | None:
    checks = memory_checks_repo()
    running = checks.running_recheck(item["id"], reader=MemoryReader.organisation())
    if running is not None:
        if not checks.lease_evaluation(running["id"], owner=owner, seconds=LEASE_SECONDS):
            return None
        checks.abandon_running_attempts(running["id"])
        if running.get("item_revision") != item["revision"]:
            _close(running, EVALUATION_ABANDONED, REASON_DECIDED)
            return None
        return checks.get_evaluation(running["id"], reader=MemoryReader.organisation())
    try:
        return checks.open_recheck(
            item_id=item["id"],
            item_revision=item["revision"],
            runs_per_arm=int(config["check_runs_per_arm"]),
            margin=float(config["check_margin"]),
            leased_by=owner,
            lease_seconds=LEASE_SECONDS,
        )
    except IntegrityError:
        logger.info("memory re-checks: %s is already being re-checked", item["id"])
        return None


def _recheck_item(
    row: Mapping,
    config: Mapping,
    *,
    executor,
    judge: Judge | None,
    deadline: float,
    owner: str,
    moment: datetime,
    stats: dict,
    budget: CheckBudget,
) -> str:
    items, checks = memory_items_repo(), memory_checks_repo()
    item = items.get(row["id"], reader=MemoryReader.organisation())
    if item is None or item["status"] != ITEM_ACTIVE:
        return SKIPPED
    if recheck_audience(item, domain_ids=runner_domain_ids()) is None:
        _record_not_checkable(item, moment)
        return NOT_CHECKABLE
    adopted = checks.list_checks(item_id=item["id"], limit=MAX_RECHECK_CHECKS, reader=MemoryReader.organisation())
    if not adopted:
        items.mark_checked(item["id"], verification=None, now=moment)
        return NO_CHECKS
    if budget.spent():
        return STOPPED
    evaluation = _open_or_resume(item, config, owner)
    if evaluation is None:
        return SKIPPED
    try:
        k = int(evaluation["runs_per_arm"])
        plan: list[Step] = [(check, ROLE_RECHECK, ordinal, ARM_BASELINE) for check in adopted for ordinal in range(k)]
        runs = {
            (check["id"], ARM_BASELINE): checks.ensure_run(
                evaluation_id=evaluation["id"], check_id=check["id"], arm=ARM_BASELINE, role=ROLE_RECHECK, overlay=None
            )
            for check in adopted
        }
        reasons = _run_positions(
            plan,
            runs,
            None,
            executor=executor,
            judge=judge,
            gate=lambda: _gate(evaluation, item, config, deadline, owner),
            parallel=_parallel_attempts(config),
            budget=budget,
        )
        reason = next((r for r in _STOP_PRECEDENCE if r in reasons), None)
        if reason in (_LOST, _DEADLINE):
            return PAUSED
        if reason == _DECIDED:
            _close(evaluation, EVALUATION_ABANDONED, REASON_DECIDED)
            return SKIPPED
        if reason == _BUDGET:
            _close(evaluation, STATUS_UNVERIFIED, _BUDGET)
            stats[STATUS_UNVERIFIED] += 1
            return STOPPED
        if reason == _ERROR:
            _close(evaluation, STATUS_UNVERIFIED, "error")
            return STATUS_UNVERIFIED
        results = _close_runs(evaluation, runs)
        return _act(item, evaluation, adopted, results, score_recheck(results), moment, stats)
    finally:
        checks.release_evaluation(evaluation["id"], owner=owner)


def backfill_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(BACKFILL_SWITCH))


def _backfill_candidate(domain_ids: frozenset[str]) -> dict | None:
    items = memory_items_repo()
    after: tuple[datetime, str] | None = None
    scanned = 0
    while scanned < MAX_BACKFILL_SCAN:
        rows = items.without_checks(
            not_drafted_reason=CHECKS_NOT_DRAFTED,
            limit=min(MAX_BACKFILL_PAGE, MAX_BACKFILL_SCAN - scanned),
            after=after,
            reader=MemoryReader.organisation(),
        )
        for row in rows:
            item = items.get(row["id"], reader=MemoryReader.organisation())
            if (
                item is not None
                and item["status"] == ITEM_ACTIVE
                and recheck_audience(item, domain_ids=domain_ids) is not None
            ):
                return item
        if len(rows) < MAX_BACKFILL_PAGE:
            return None
        scanned += len(rows)
        after = (rows[-1]["updated_at"], rows[-1]["id"])
    return None


def _backfill_draft(item: Mapping, config: Mapping, extractor, catalog: Catalog, deadline: float) -> list:
    proposal = {
        "id": item["id"],
        "action": "create",
        "subject": item["title"],
        "payload": {"statement": item["statement"], "entities": list(item.get("entities") or [])},
    }
    return draft_checks(
        proposal,
        extractor,
        current={},
        known_tables=catalog.tables,
        known_metrics=catalog.metrics,
        timeout_s=_draft_timeout(deadline),
        fair=fair_scoring(config),
    )


def _item_expectations(expectations: Mapping, item_id: str) -> dict:
    adopted = dict(expectations)
    if adopted.get("expected_source") == {"memory_item": candidate_item_id(item_id)}:
        adopted["expected_source"] = {"memory_item": item_id}
    return adopted


def _store_backfill(item: Mapping, drafted: Sequence, config: Mapping) -> int:
    items, checks = memory_items_repo(), memory_checks_repo()
    with items.transaction() as conn:
        if items.lock_items([item["id"]], conn=conn).get(item["id"]) != ITEM_ACTIVE:
            return 0
        current = items.get(item["id"], conn=conn, reader=MemoryReader.organisation())
        if current is None or current["revision"] != item["revision"]:
            return 0
        if checks.list_checks(item_id=item["id"], limit=1, reader=MemoryReader.organisation()):
            return 0
        for draft in drafted:
            checks.create_check(
                question=draft.question,
                expectations=_item_expectations(draft.expectations, item["id"]),
                runs_per_check=int(config["check_runs_per_arm"]),
                created_by=BACKFILL_ACTOR,
                item_id=item["id"],
                title=draft.title,
                origin="authored",
                conn=conn,
            )
        items.request_recheck([item["id"]], conn=conn)
    return len(drafted)


def _backfill(config: Mapping, *, extractor, catalog: Catalog | None, deadline: float, budget: CheckBudget, stats: dict) -> None:
    if extractor is None or catalog is None or not backfill_on():
        return
    for _ in range(MAX_BACKFILL_PER_TICK):
        if not _room_for_an_attempt(deadline) or budget.spent() or not budget.has_room():
            return
        item = _backfill_candidate(runner_domain_ids())
        if item is None:
            return
        try:
            drafted = _backfill_draft(item, config, extractor, catalog, deadline)
        except LLMError:
            logger.warning("memory re-checks: drafting checks for %s failed; a later tick tries again", item["id"], exc_info=True)
            stats["check_draft_errors"] += 1
            return
        if not drafted:
            memory_checks_repo().record_recheck(
                item_id=item["id"], item_revision=item["revision"], status=STATUS_UNVERIFIED, reason=CHECKS_NOT_DRAFTED
            )
            stats[CHECKS_NOT_DRAFTED] += 1
        elif _store_backfill(item, drafted, config):
            stats["checks_backfilled"] += 1


def _tick(
    config: Mapping,
    *,
    executor,
    judge: Judge | None,
    deadline: float,
    owner: str,
    moment: datetime,
    extractor=None,
    catalog: Catalog | None = None,
) -> dict:
    stats = _new_stats()
    stats["stale"] = _sweep_stale(moment, owner)
    stats["stale_retire_proposals"] = _propose_stale_retirements(config, moment)
    due = memory_items_repo().due_for_recheck(
        interval_days=int(config.get("recheck_interval_days") or 0), limit=MAX_ITEMS_PER_TICK, now=moment, reader=MemoryReader.organisation())
    stats["due"] = len(due)
    budget = CheckBudget(config)
    stopped = False
    for row in due:
        if not _room_for_an_attempt(deadline):
            break
        try:
            outcome = _recheck_item(
                row,
                config,
                executor=executor,
                judge=judge,
                deadline=deadline,
                owner=owner,
                moment=moment,
                stats=stats,
                budget=budget,
            )
        except Exception:
            logger.exception("memory re-checks: re-checking %s failed; it stays due", row["id"])
            continue
        if outcome == STOPPED:
            stopped = True
            break
        if outcome in (RECHECK_PASSING, RECHECK_FAILING, RECHECK_FLAKY, STATUS_UNVERIFIED):
            stats["checked"] += 1
        if outcome in stats:
            stats[outcome] += 1
    if not stopped and len(due) < MAX_ITEMS_PER_TICK:
        try:
            _backfill(config, extractor=extractor, catalog=catalog, deadline=deadline, budget=budget, stats=stats)
        except Exception:
            logger.exception("memory re-checks: writing checks for an item without one failed")
    logger.info("memory re-checks: %s", stats)
    return stats


def run_rechecks(
    *,
    executor,
    deadline: float,
    extractor=None,
    catalog: Catalog | None = None,
    owner: str | None = None,
    now: datetime | None = None,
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
            judge=ClaimJudge(extractor) if extractor is not None else None,
            deadline=deadline,
            owner=owner or uuid.uuid4().hex,
            moment=now or datetime.now(UTC),
            extractor=extractor,
            catalog=catalog,
        )
