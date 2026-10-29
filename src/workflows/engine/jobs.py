from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import sqlalchemy as sa

from src.repositories.workflow_engine_pg import OPEN_RUN_STATES, OpenRunExists
from src.workflows import watcher
from src.workflows.engine.coordinator import Coordinator
from src.workflows.errors import ActivationInactive, WorkflowPaused
from src.workflows.fence import Fence, LeaseLost

logger = logging.getLogger(__name__)

WORKFLOW_RUN_KIND = "workflow-run"
WORKFLOW_SWEEP_KIND = "workflow-sweep"
RUN_JOB_MAX_ATTEMPTS = 25
_INTERVAL = re.compile(r"^every (\d+)([mh])$")
_CRON = re.compile(r"^cron ((?:\S+\s+){4}\S+)$")
CRON_LOOKBACK_DAYS = 400
NEXT_SLOT_SCAN_DAYS = 4 * 366 + 1


def job_key(root_run_id: str) -> str:
    return f"{WORKFLOW_RUN_KIND}:{root_run_id}"


def kick_run(root_run_id: str) -> None:
    from src.repositories import jobs_repo, workflow_engine_repo

    job = jobs_repo().enqueue(
        WORKFLOW_RUN_KIND,
        {"root_run_id": root_run_id},
        max_attempts=RUN_JOB_MAX_ATTEMPTS,
        idempotency_key=job_key(root_run_id),
    )
    if job and job.get("deduped"):
        workflow_engine_repo().wake_job(job_key(root_run_id))


def run_workflow_job(payload: dict[str, Any], claim: Any) -> dict[str, Any] | Any:
    from app.worker.registry import Deferred

    root = str(payload["root_run_id"])
    coordinator = Coordinator(fence=Fence(claim.job_id, claim.lease_token))
    try:
        result = coordinator.tick(root)
    except LeaseLost:
        logger.warning("workflow run %s: the worker lost its lease and stopped", root)
        return {"abandoned": "lease_lost", "root_run_id": root}
    if result.done:
        return {"root_run_id": root, "state": result.state}
    return Deferred(run_after=result.wake or datetime.now(UTC) + timedelta(seconds=60))


def latest_slot(schedule: str, activated_at: datetime, now: datetime) -> datetime | None:
    text = schedule.strip()
    interval = _INTERVAL.match(text)
    if interval is not None:
        try:
            period = timedelta(minutes=int(interval.group(1)) * (60 if interval.group(2) == "h" else 1))
            if now < activated_at + period:
                return None
            return activated_at + period * int((now - activated_at) // period)
        except OverflowError:
            return None
    cron = _CRON.match(text)
    if cron is None:
        return None
    from src.scheduler import _cron_date_matches, _parse_cron_fields

    fields = _parse_cron_fields(cron.group(1))
    if fields is None:
        return None
    for offset in range(CRON_LOOKBACK_DAYS):
        day = now.date() - timedelta(days=offset)
        if not _cron_date_matches(day, fields):
            continue
        reached = [
            datetime.combine(day, time(hour, minute), tzinfo=now.tzinfo)
            for hour in sorted(fields[1])
            for minute in sorted(fields[0])
        ]
        reached = [moment for moment in reached if moment <= now]
        if reached:
            slot = max(reached)
            return slot if slot > activated_at else None
    return None


def next_slot(schedule: str, activated_at: datetime, now: datetime) -> datetime | None:
    text = schedule.strip()
    interval = _INTERVAL.match(text)
    if interval is not None:
        try:
            period = timedelta(minutes=int(interval.group(1)) * (60 if interval.group(2) == "h" else 1))
            if now < activated_at + period:
                return activated_at + period
            return activated_at + period * (int((now - activated_at) // period) + 1)
        except OverflowError:
            return None
    cron = _CRON.match(text)
    if cron is None:
        return None
    from src.scheduler import _cron_date_matches, _parse_cron_fields

    fields = _parse_cron_fields(cron.group(1))
    if fields is None:
        return None
    floor = max(now, activated_at)
    for offset in range(NEXT_SLOT_SCAN_DAYS):
        day = now.date() + timedelta(days=offset)
        if not _cron_date_matches(day, fields):
            continue
        ahead = [
            datetime.combine(day, time(hour, minute), tzinfo=now.tzinfo)
            for hour in sorted(fields[1])
            for minute in sorted(fields[0])
        ]
        ahead = [moment for moment in ahead if moment > floor]
        if ahead:
            return min(ahead)
    return None


def start_due_schedules(now: datetime) -> int:
    from src.repositories import workflow_engine_repo, workflow_runs_repo

    engine = workflow_engine_repo()
    runs = workflow_runs_repo()
    started = 0
    for candidate in engine.schedule_candidates():
        try:
            slot = latest_slot(candidate["schedule"], candidate["activated_at"], now)
        except Exception:
            logger.warning(
                "workflow sweep: the schedule of activation %s could not be evaluated",
                candidate["activation_id"],
                exc_info=True,
            )
            continue
        if slot is None:
            continue
        cap = Decimal(candidate["budget_usd"]) if candidate.get("budget_usd") else None

        def no_open_run(conn: Any, activation: dict[str, Any], activation_id: str = candidate["activation_id"]) -> None:
            if conn.execute(
                sa.text(
                    "SELECT 1 FROM workflow_runs WHERE activation_id = :a AND trigger_kind = 'schedule' "
                    "AND parent_run_id IS NULL AND state = ANY(CAST(:states AS VARCHAR[])) LIMIT 1"
                ),
                {"a": activation_id, "states": list(OPEN_RUN_STATES)},
            ).first():
                raise OpenRunExists("the previous scheduled run is still open")

        try:
            run, created = runs.create_root_run(
                activation_id=candidate["activation_id"],
                initiator_user_id=None,
                trigger_kind="schedule",
                trigger_key=slot.astimezone(UTC).isoformat(),
                budget_cap_usd=cap,
                guard=no_open_run,
            )
        except (WorkflowPaused, ActivationInactive, OpenRunExists):
            continue
        if created:
            started += 1
            kick_run(run["id"])
    return started


def reconcile_finished_runs() -> int:
    from src.repositories import workflow_budget_repo
    from src.workflows.agent_steps import reconcile_due_reservations

    budgets = workflow_budget_repo()
    try:
        return reconcile_due_reservations(lambda reservation, actual: budgets.settle(reservation, actual))
    except Exception:
        logger.warning("workflow sweep: unknown agent costs could not be reconciled", exc_info=True)
        return 0


def close_task_notices() -> int:
    from src.workflows.human_tasks import close_stale_notices

    try:
        return close_stale_notices()
    except Exception:
        logger.warning("workflow sweep: the notices of closed tasks could not be resolved", exc_info=True)
        return 0


def close_approval_notices() -> int:
    from src.workflows.approvals import close_stale_approval_notices

    try:
        return close_stale_approval_notices()
    except Exception:
        logger.warning("workflow sweep: the notices of closed approvals could not be resolved", exc_info=True)
        return 0


def run_sweep_job(payload: dict[str, Any]) -> dict[str, Any]:
    from app.instance_config import get_agent_workflows_enabled
    from src.repositories import use_pg, workflow_approvals_repo, workflow_engine_repo, workflow_human_tasks_repo

    if not use_pg():
        return {"skipped": "the app-state backend is not Postgres"}
    now = datetime.now(UTC)
    engine = workflow_engine_repo()
    summary: dict[str, Any] = {"scheduled": 0, "expired": 0, "kicked": 0, "reconciled": 0}
    if get_agent_workflows_enabled():
        summary["scheduled"] = start_due_schedules(now)
        summary["expired"] = workflow_approvals_repo().expire_due(now)
        summary["tasks_expired"] = workflow_human_tasks_repo().expire_due(now)
        roots = engine.open_roots()
        try:
            summary["watch"] = watcher.sweep(now)
        except Exception:
            logger.warning("the workflow watcher sweep failed", exc_info=True)
    else:
        roots = engine.cancelling_roots()
    for root in roots:
        kick_run(root)
        summary["kicked"] += 1
    summary["reconciled"] = reconcile_finished_runs()
    summary["task_notices"] = close_task_notices()
    summary["approval_notices"] = close_approval_notices()
    return summary
