from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from src.job_priority import DEFAULT
from src.repositories.workflow_engine_pg import OpenRunExists
from src.workflows import watcher
from src.workflows.engine.coordinator import Coordinator
from src.workflows.errors import ActivationInactive, WorkflowPaused
from src.workflows.fence import Fence, LeaseLost
from src.workflows.schedule import After, Cron, Interval
from src.workflows.schedule import parse as parse_schedule

logger = logging.getLogger(__name__)

WORKFLOW_RUN_KIND = "workflow-run"
WORKFLOW_SWEEP_KIND = "workflow-sweep"
RUN_JOB_MAX_ATTEMPTS = 25
CRON_LOOKBACK_DAYS = 400
NEXT_SLOT_SCAN_DAYS = 4 * 366 + 1


def job_key(root_run_id: str) -> str:
    return f"{WORKFLOW_RUN_KIND}:{root_run_id}"


def wake_open_runs(artifact_id: str) -> None:
    from src.repositories import workflow_engine_repo

    for root in workflow_engine_repo().open_roots_for(artifact_id):
        kick_run(root)


def kick_run(root_run_id: str, *, priority: int = DEFAULT) -> None:
    from src.repositories import jobs_repo, workflow_engine_repo

    job = jobs_repo().enqueue(
        WORKFLOW_RUN_KIND,
        {"root_run_id": root_run_id},
        priority=priority,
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


def _cron_fields(schedule: Cron) -> list[set[int]] | None:
    from src.scheduler import _parse_cron_fields

    return _parse_cron_fields(schedule.expression)


def _cron_times(day: Any, fields: list[set[int]], tz: Any, zone: str | None) -> list[datetime]:
    from src.scheduler import _cron_day_times, _zoned_slots, resolve_zone

    located = resolve_zone(zone)
    if located is None:
        return [datetime.combine(day, time(hour, minute), tzinfo=tz) for hour, minute in _cron_day_times(fields)]
    return _zoned_slots(day, _cron_day_times(fields), located)


def _local_day(moment: datetime, zone: str | None) -> Any:
    from src.scheduler import resolve_zone

    located = resolve_zone(zone)
    return moment.date() if located is None else moment.astimezone(located).date()


def latest_slot(schedule: str, anchor: datetime, now: datetime, zone: str | None = None) -> datetime | None:
    parsed = parse_schedule(schedule)
    if isinstance(parsed, After):
        due = anchor + timedelta(minutes=parsed.minutes)
        return due if now >= due else None
    if isinstance(parsed, Interval):
        try:
            period = timedelta(minutes=parsed.minutes)
            if now < anchor + period:
                return None
            return anchor + period * int((now - anchor) // period)
        except OverflowError:
            return None
    if not isinstance(parsed, Cron):
        return None
    from src.scheduler import _cron_date_matches

    fields = _cron_fields(parsed)
    if fields is None:
        return None
    today = _local_day(now, zone)
    for offset in range(CRON_LOOKBACK_DAYS):
        day = today - timedelta(days=offset)
        if not _cron_date_matches(day, fields):
            continue
        reached = [moment for moment in _cron_times(day, fields, now.tzinfo, zone) if moment <= now]
        if reached:
            slot = max(reached)
            return slot if slot > anchor else None
    return None


def next_slot(schedule: str, anchor: datetime, now: datetime, zone: str | None = None) -> datetime | None:
    parsed = parse_schedule(schedule)
    if isinstance(parsed, After):
        return anchor + timedelta(minutes=parsed.minutes)
    if isinstance(parsed, Interval):
        try:
            period = timedelta(minutes=parsed.minutes)
            if now < anchor + period:
                return anchor + period
            return anchor + period * (int((now - anchor) // period) + 1)
        except OverflowError:
            return None
    if not isinstance(parsed, Cron):
        return None
    from src.scheduler import _cron_date_matches

    fields = _cron_fields(parsed)
    if fields is None:
        return None
    floor = max(now, anchor)
    today = _local_day(now, zone)
    for offset in range(NEXT_SLOT_SCAN_DAYS):
        day = today + timedelta(days=offset)
        if not _cron_date_matches(day, fields):
            continue
        ahead = [moment for moment in _cron_times(day, fields, now.tzinfo, zone) if moment > floor]
        if ahead:
            return min(ahead)
    return None


def upcoming_slots(trigger: Any, now: datetime, count: int = 3) -> list[datetime]:
    if not isinstance(trigger, dict) or not isinstance(trigger.get("schedule"), str):
        return []
    schedule = trigger["schedule"]
    zone = trigger.get("timezone")
    if not isinstance(parse_schedule(schedule), Cron) or (zone is not None and not isinstance(zone, str)):
        return []
    found: list[datetime] = []
    moment = now
    try:
        while len(found) < count:
            slot = next_slot(schedule, moment, moment, zone)
            if slot is None:
                break
            found.append(slot.astimezone(UTC))
            moment = slot
    except ValueError:
        return []
    return found


def schedule_anchor(schedule: str, activated_at: datetime, last_finish: datetime | None) -> datetime:
    if isinstance(parse_schedule(schedule), After) and last_finish is not None:
        return max(activated_at, last_finish)
    return activated_at


def start_due_schedules(now: datetime) -> int:
    from src.repositories import workflow_engine_repo, workflow_runs_repo
    from src.repositories.workflow_runs_pg import last_live_finish_in

    from src.workflows import exposure

    engine = workflow_engine_repo()
    runs = workflow_runs_repo()
    started = 0
    instance_owner = None if exposure.instance_ops_on() else exposure.instance_owner_id()
    for candidate in engine.schedule_candidates():
        if instance_owner is not None and candidate["owner_user_id"] == instance_owner:
            continue
        schedule = candidate["schedule"]
        try:
            anchor = schedule_anchor(schedule, candidate["activated_at"], candidate.get("last_finished_at"))
            slot = latest_slot(schedule, anchor, now, candidate.get("timezone"))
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

        def slot_still_due(conn: Any, activation: dict[str, Any], expected: datetime = slot) -> None:
            if not isinstance(parse_schedule(activation["schedule"] or ""), After):
                return
            fresh = schedule_anchor(
                activation["schedule"], activation["activated_at"], last_live_finish_in(conn, activation["artifact_id"])
            )
            if latest_slot(activation["schedule"], fresh, now) != expected:
                raise SlotMoved("a run finished since the delay was computed")

        try:
            run, created = runs.create_root_run(
                activation_id=candidate["activation_id"],
                initiator_user_id=None,
                trigger_kind="schedule",
                trigger_key=slot.astimezone(UTC).isoformat(),
                budget_cap_usd=cap,
                guard=slot_still_due,
            )
        except (WorkflowPaused, ActivationInactive, OpenRunExists) as exc:
            if not isinstance(exc, SlotMoved):
                record_skipped_slot(candidate, slot, exc)
            continue
        if created:
            started += 1
            kick_run(run["id"])
    return started


class SlotMoved(OpenRunExists):
    pass


SKIPPED_REASONS = {WorkflowPaused: "paused", ActivationInactive: "inactive", OpenRunExists: "open_run"}


def record_skipped_slot(candidate: dict[str, Any], slot: datetime, exc: Exception) -> None:
    from app.observability.metrics import record_workflow_skipped_slot
    from src.repositories import workflow_engine_repo

    reason = next((name for kind, name in SKIPPED_REASONS.items() if isinstance(exc, kind)), "other")
    try:
        if workflow_engine_repo().record_skipped_slot(candidate["activation_id"], slot, reason):
            record_workflow_skipped_slot(reason)
    except Exception:
        logger.warning(
            "workflow sweep: a skipped slot of %s was not recorded", candidate["activation_id"], exc_info=True
        )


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
    from app.instance_config import get_agent_workflows_works
    from src.repositories import use_pg, workflow_approvals_repo, workflow_engine_repo, workflow_human_tasks_repo

    if not use_pg():
        return {"skipped": "the app-state backend is not Postgres"}
    now = datetime.now(UTC)
    engine = workflow_engine_repo()
    summary: dict[str, Any] = {"scheduled": 0, "expired": 0, "kicked": 0, "reconciled": 0}
    if get_agent_workflows_works():
        summary["woken"] = engine.wake_switched_off()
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
