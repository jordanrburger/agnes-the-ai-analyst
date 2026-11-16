from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import logging
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from app.instance_config import get_memory_config
from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)

BUDGET_REASON = "budget_exhausted"
AUDIENCE_REASONS = ("audience_not_checkable", "audience_group_unavailable")
RETRY_REASONS = frozenset({"error", "stale", "no_checks"})
MAX_EVALUATIONS_WAITING_ON_BUDGET = 3


def _require_postgres() -> None:
    from src.repositories import memory_checks_repo

    memory_checks_repo()


def _rerun_allowed(proposal_id: str, latest: Mapping | None, config: Mapping, checks) -> bool:
    from src.corporate_memory.check_budget import CheckBudget
    from src.corporate_memory.check_runner import MAX_EVALUATIONS_PER_PROPOSAL

    if latest is None:
        return True
    reason = latest.get("reason")
    if reason == BUDGET_REASON:
        return not CheckBudget(config).spent()
    if reason in RETRY_REASONS:
        return checks.evaluation_count(proposal_id, reader=MemoryReader.organisation()) < MAX_EVALUATIONS_PER_PROPOSAL
    return False


def _eligible(proposal_ids: Sequence[str], config: Mapping) -> tuple[list[dict], list[str]]:
    from src.repositories import improvement_proposals_repo, memory_checks_repo
    from src.session_analysis.skill_checks import checked_target_kinds

    proposals, checks = improvement_proposals_repo(), memory_checks_repo()
    eligible: list[dict] = []
    skipped: list[str] = []
    kinds = checked_target_kinds()
    for proposal_id in dict.fromkeys(proposal_ids):
        proposal = proposals.get(proposal_id, reader=MemoryReader.organisation())
        status = (proposal or {}).get("status")
        if proposal is None or (proposal.get("target_kind") or "memory") not in kinds:
            skipped.append(proposal_id)
        elif status == "drafted":
            eligible.append(proposal)
        elif (
            status in ("unverified", "verified")
            and _rerun_allowed(proposal_id, checks.latest_evaluation(proposal_id, reader=MemoryReader.organisation()), config, checks)
            and proposals.requeue_for_evaluation(proposal_id, statuses=("unverified", "verified"), target_kinds=kinds)
        ):
            eligible.append(proposals.get(proposal_id, reader=MemoryReader.organisation()))
        else:
            skipped.append(proposal_id)
    return sorted(eligible, key=lambda p: p["id"]), skipped


def check_queue() -> list[dict]:
    from src.corporate_memory.check_recovery import recovery_on
    from src.repositories import improvement_proposals_repo
    from src.session_analysis.skill_checks import checked_target_kinds

    return improvement_proposals_repo().check_queue(
        waiting_reason=BUDGET_REASON,
        max_evaluations=MAX_EVALUATIONS_WAITING_ON_BUDGET,
        reader=MemoryReader.organisation(),
        target_kinds=checked_target_kinds(),
        recovering=recovery_on(),
    )


def requeue_budget_waiting(limit: int) -> list[str]:
    from src.repositories import improvement_proposals_repo
    from src.session_analysis.skill_checks import checked_target_kinds
    from src.repositories.improvement_proposals_pg import STATUS_UNVERIFIED

    proposals = improvement_proposals_repo()
    head = [row["id"] for row in check_queue() if row["status"] == STATUS_UNVERIFIED][:limit]
    kinds = checked_target_kinds()
    return [
        pid
        for pid in head
        if proposals.requeue_for_evaluation(pid, statuses=(STATUS_UNVERIFIED,), target_kinds=kinds)
    ]


def requeue_now_checkable(limit: int, *, max_evaluations: int) -> list[str]:
    from src.corporate_memory.check_sessions import check_audience, runner_domain_ids
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import STATUS_UNVERIFIED
    from src.session_analysis.skill_checks import checked_target_kinds

    proposals = improvement_proposals_repo()
    kinds = checked_target_kinds()
    waiting = [
        row["id"]
        for reason in AUDIENCE_REASONS
        for row in proposals.check_queue(
            waiting_reason=reason,
            max_evaluations=max_evaluations,
            reader=MemoryReader.organisation(),
            target_kinds=kinds,
            uncounted_reasons=AUDIENCE_REASONS,
        )
        if row["status"] == STATUS_UNVERIFIED
    ]
    if not waiting:
        return []
    domain_ids = runner_domain_ids()
    requeued: list[str] = []
    for proposal_id in waiting:
        if len(requeued) >= limit:
            break
        proposal = proposals.get(proposal_id, reader=MemoryReader.organisation())
        if (
            proposal is not None
            and check_audience(proposal.get("payload") or {}, domain_ids=domain_ids) is not None
            and proposals.requeue_for_evaluation(proposal_id, statuses=(STATUS_UNVERIFIED,), target_kinds=kinds)
        ):
            logger.info("memory checks: %s can now be checked; requeued", proposal_id)
            requeued.append(proposal_id)
    return requeued


def check_waits(proposal_ids: Sequence[str], config: Mapping, now: datetime) -> dict[str, dict]:
    from src.corporate_memory.check_budget import CheckBudget, budget_usd, fits_a_check, next_reset

    from src.repositories import memory_checks_repo

    if budget_usd(config) <= 0:
        return {}
    wanted = set(proposal_ids)
    parked = memory_checks_repo().budget_waiting_evaluations(reader=MemoryReader.organisation())
    queue = check_queue()
    if not wanted.intersection([*(e["proposal_id"] for e in parked), *(row["id"] for row in queue)]):
        return {}
    waits = {
        e["proposal_id"]: {
            "position": index,
            "runs_at": e["lease_expires_at"],
            "budget_spent": False,
            "budget_too_small": False,
        }
        for index, e in enumerate(parked, start=1)
        if e["proposal_id"] in wanted
    }
    too_small = not fits_a_check(config, now)
    blocked = too_small or CheckBudget(config, clock=lambda: now).spent()
    runs_at = next_reset(now) if blocked and not too_small else None
    waits.update(
        {
            row["id"]: {
                "position": len(parked) + index,
                "runs_at": runs_at,
                "budget_spent": blocked,
                "budget_too_small": too_small,
            }
            for index, row in enumerate(queue, start=1)
            if row["id"] in wanted and (blocked or row["status"] != "drafted")
        }
    )
    return waits


def _enqueue(proposals: Sequence[Mapping]) -> dict | None:
    from app.worker.kinds_memory_checks import enqueue_memory_checks

    return enqueue_memory_checks(proposals)


def _ids(proposal_ids: Any) -> list[str]:
    try:
        return [str(i) for i in proposal_ids or []]
    except Exception:
        logger.warning("memory checks: the proposal ids of a check request were unreadable", exc_info=True)
        return []


def checks_disabled_reason() -> str | None:
    config = get_memory_config()
    if config is None:
        return "corporate_memory_v2 disabled"
    try:
        _require_postgres()
    except RequiresPostgresBackend:
        return "requires the Postgres app-state backend"
    if float(config.get("check_daily_budget_usd") or 0.0) <= 0:
        return "check budget is 0"
    return None


def _request(ids: list[str]) -> dict:
    disabled = checks_disabled_reason()
    if disabled is not None:
        return {"status": "disabled", "reason": disabled, "proposal_ids": ids}
    config = get_memory_config() or {}
    eligible, skipped = _eligible(ids, config)
    if not eligible:
        return {"status": "none", "proposal_ids": [], "skipped": skipped}
    try:
        row = _enqueue(eligible)
    except Exception:
        logger.warning("memory checks: could not queue a requested run; the next tick picks it up", exc_info=True)
        return {"status": "error", "reason": "enqueue_failed", "proposal_ids": ids}
    return {
        "status": "queued",
        "proposal_ids": [p["id"] for p in eligible],
        "skipped": skipped,
        "job_id": (row or {}).get("id"),
    }


def _request_rechecks(ids: list[str]) -> dict:
    from src.repositories import memory_items_repo

    if get_memory_config() is None:
        return {"status": "skipped", "reason": "corporate_memory_v2 disabled", "item_ids": ids}
    try:
        items = memory_items_repo()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires the Postgres app-state backend", "item_ids": ids}
    return {"status": "requested", "item_ids": ids, "count": items.request_recheck(ids)}


def request_item_rechecks(item_ids: Sequence[str]) -> dict:
    ids = _ids(item_ids)
    try:
        return _request_rechecks(ids)
    except Exception:
        logger.warning("memory checks: a re-check request failed; the item is re-checked on its interval", exc_info=True)
        return {"status": "error", "reason": "internal_error", "item_ids": ids}


def request_memory_checks(proposal_ids: Sequence[str]) -> dict:
    ids = _ids(proposal_ids)
    try:
        return _request(ids)
    except Exception:
        logger.warning(
            "memory checks: a check request failed inside the hook; the next tick picks it up", exc_info=True
        )
        return {"status": "error", "reason": "internal_error", "proposal_ids": ids}
