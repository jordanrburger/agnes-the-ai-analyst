from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import sqlalchemy as sa

from src.workflows.engine.coordinator import Coordinator
from src.workflows.errors import ActivationInactive, WorkflowPaused
from src.workflows.fence import Fence, LeaseLost

logger = logging.getLogger(__name__)

WORKFLOW_RUN_KIND = "workflow-run"
WORKFLOW_SWEEP_KIND = "workflow-sweep"
RUN_JOB_MAX_ATTEMPTS = 25
SCHEDULE_LOCK_CLASS = 0x5746534B
_INTERVAL = re.compile(r"^every (\d+)([mh])$")
_CRON = re.compile(r"^cron ((?:\S+\s+){4}\S+)$")
CRON_LOOKBACK = timedelta(days=2)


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
        period = timedelta(minutes=int(interval.group(1)) * (60 if interval.group(2) == "h" else 1))
        if now < activated_at + period:
            return None
        return activated_at + period * int((now - activated_at) // period)
    cron = _CRON.match(text)
    if cron is None:
        return None
    from src.scheduler import _next_cron_occurrence, _parse_cron_fields

    fields = _parse_cron_fields(cron.group(1))
    if fields is None:
        return None
    cursor = max(activated_at, now - CRON_LOOKBACK)
    slot: datetime | None = None
    for _ in range(5000):
        following = _next_cron_occurrence(cursor, fields)
        if following is None or following > now:
            break
        slot = following
        cursor = following
    return slot if slot is not None and slot > activated_at else None


def start_due_schedules(now: datetime) -> int:
    from src.repositories import workflow_engine_repo, workflow_runs_repo

    engine = workflow_engine_repo()
    runs = workflow_runs_repo()
    started = 0
    for candidate in engine.schedule_candidates():
        slot = latest_slot(candidate["schedule"], candidate["activated_at"], now)
        if slot is None:
            continue
        cap = Decimal(candidate["budget_usd"]) if candidate.get("budget_usd") else None
        with engine.engine.connect() as guard:
            guard.execute(
                sa.text("SELECT pg_advisory_lock(:class_id, hashtext(CAST(:key AS TEXT)))"),
                {"class_id": SCHEDULE_LOCK_CLASS, "key": candidate["artifact_id"]},
            )
            try:
                if engine.has_open_run(candidate["activation_id"], "schedule"):
                    continue
                try:
                    run, created = runs.create_root_run(
                        activation_id=candidate["activation_id"],
                        initiator_user_id=None,
                        trigger_kind="schedule",
                        trigger_key=slot.astimezone(UTC).isoformat(),
                        budget_cap_usd=cap,
                    )
                except (WorkflowPaused, ActivationInactive):
                    continue
            finally:
                guard.execute(
                    sa.text("SELECT pg_advisory_unlock(:class_id, hashtext(CAST(:key AS TEXT)))"),
                    {"class_id": SCHEDULE_LOCK_CLASS, "key": candidate["artifact_id"]},
                )
        if created:
            started += 1
            kick_run(run["id"])
    return started


def run_sweep_job(payload: dict[str, Any]) -> dict[str, Any]:
    from app.instance_config import get_agent_workflows_enabled
    from src.repositories import use_pg, workflow_approvals_repo, workflow_engine_repo

    if not use_pg():
        return {"skipped": "the app-state backend is not Postgres"}
    now = datetime.now(UTC)
    engine = workflow_engine_repo()
    summary = {"scheduled": 0, "expired": 0, "kicked": 0}
    if get_agent_workflows_enabled():
        summary["scheduled"] = start_due_schedules(now)
        summary["expired"] = workflow_approvals_repo().expire_due(now)
        roots = engine.open_roots()
    else:
        roots = engine.cancelling_roots()
    for root in roots:
        kick_run(root)
        summary["kicked"] += 1
    return summary
