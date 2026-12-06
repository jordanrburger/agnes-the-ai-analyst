"""Tell a schedule's owner the first time it starts needing them.

Scheduled-agents UX plan, Task 12. A scheduled run fails while nobody is
watching; until now the only signal was the rail badge, seen the next time the
owner happened to open Agnes. This publishes one notification — over the same
channel every other producer uses (`app.notifications.publish_notification`,
which today reaches the desktop app) — when a schedule goes from "fine" to
"needs you":

- only for a run in the owner's attention set (`src.agent_runs.asks_owner`):
  never a chat turn, an API call, or a Run now someone watched;
- only for the FIRST asking run of that schedule — an hourly schedule failing
  against one expired token is one problem, not twenty-four notifications. A
  Dismiss (or a later success) resets it, so the next failure is news again;
- never able to affect the run it describes: every step is best-effort and a
  lost notification is logged, not raised.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def _inbox_body(run: dict[str, Any]) -> str:
    status = str(run.get("status"))
    if status == "needs_input":
        return "Asking you a question"
    if status == "needs_attention":
        from src.agent_runs import denied_tool_phrase

        return f"Couldn't use {denied_tool_phrase(run.get('attention_tool'))}"
    reason = _failure_reason(run.get("error_code"))
    return f"Run failed: {reason}" if reason else "Run failed"


FAILURE_REASONS: dict[str, str] = {
    "run_budget_exhausted": "run budget used up",
    "budget_exhausted": "budget used up",
    "daily_budget": "daily budget used up",
    "max_session_tokens": "conversation too long",
    "rate_limit": "model was busy",
    "server_restarting": "Agnes was restarting",
    "subprocess_crashed": "sandbox stopped",
    "turn_idle_timeout": "timed out",
    "human_input_timeout": "timed out",
    "start_deadline_passed": "never started",
    "wait_exhausted": "timed out",
    "engine_approval_failed": "approval not delivered",
    "mandate_refused": "tool call refused",
    "misconfigured": "misconfigured",
}


def _failure_reason(code: Any) -> str | None:
    return FAILURE_REASONS.get(str(code or "").strip().lower())


ATTENTION_KIND = "agent_schedule_attention"
SCHEDULE_TARGET = "agent_schedule"


def resolve_schedule_attention(
    schedule_id: str | None, resolution: str, *, owner_id: str | None = None, by_user_id: str | None = None
) -> None:
    from app.notifications import resolve_target_notifications

    if schedule_id is None and owner_id is None:
        return
    resolve_target_notifications(
        ATTENTION_KIND, SCHEDULE_TARGET, schedule_id, resolution, user_id=owner_id, by_user_id=by_user_id
    )


def _yielded_task_run(run_id: str) -> bool:
    from src.repositories import agent_tasks_repo, use_pg

    if not use_pg():
        return False
    held = agent_tasks_repo().task_for_run(run_id)
    return held is not None and held["link"]["yielded_at"] is not None


def notify_for_job(job_id: str) -> bool:
    """`notify_if_new_problem` for the run a job just closed — the lookup is
    inside the same best-effort guard, so it can never fail the close."""
    try:
        from src.repositories import agent_runs_repo

        run = agent_runs_repo().get_by_job_id(job_id)
        if run and _yielded_task_run(str(run["id"])):
            return False
        return notify_if_new_problem(run)
    except Exception:
        logger.warning("could not notify about the run of job %s (non-fatal)", job_id, exc_info=True)
        return False


def resolve_if_settled(
    schedule_id: str | None, owner_id: str | None, resolution: str, *, by_user_id: str | None = None
) -> None:
    try:
        from src.repositories import agent_runs_repo

        if not schedule_id or not owner_id:
            return
        if agent_runs_repo().count_attention_by_schedule(owner_id).get(schedule_id, 0) == 0:
            resolve_schedule_attention(schedule_id, resolution, owner_id=owner_id, by_user_id=by_user_id)
    except Exception:
        logger.warning("could not resolve attention for schedule %s (non-fatal)", schedule_id, exc_info=True)


def resolve_after_success(job_id: str) -> None:
    try:
        from src.repositories import agent_runs_repo

        run = agent_runs_repo().get_by_job_id(job_id)
        if (
            run
            and run.get("trigger_kind") == "schedule"
            and run.get("status") == "succeeded"
            and run.get("report_kind") != "question"
        ):
            resolve_if_settled(run.get("trigger_ref"), run.get("owner_user_id"), "A later run succeeded")
    except Exception:
        logger.warning("could not resolve attention after the run of job %s (non-fatal)", job_id, exc_info=True)


def _plain_detail(run: dict[str, Any]) -> str:
    if run.get("status") == "needs_attention":
        return "It needed your approval and nobody was there."
    if run.get("error_message"):
        from app.chat.agent_run_cards import plain_error

        plain = plain_error(run.get("error_message"), run.get("error_code"))
        return plain["text"] if plain else ""
    return str(run.get("attention_reason") or "")


def _run_url(run: dict[str, Any]) -> str:
    from urllib.parse import quote

    return f"/agents?open={quote(str(run.get('agent_id')), safe='')}&run={quote(str(run.get('id')), safe='')}"


def notify_if_new_problem(run: dict[str, Any] | None) -> bool:
    """Publish one notification if ``run`` is the first of its schedule to ask
    its owner. Returns whether one was sent."""
    try:
        from src.agent_runs import asks_owner

        if not run or not asks_owner(run) or run.get("trigger_kind") != "schedule":
            return False
        from src.repositories import agent_runs_repo, agent_schedules_repo

        schedule_id = run.get("trigger_ref")
        owner = run.get("owner_user_id")
        if not schedule_id or not owner:
            return False
        asking = agent_runs_repo().count_attention_by_schedule(owner).get(schedule_id, 0)
        if asking != 1:
            # 0: it stopped asking already (dismissed, or a later success);
            # more: the owner was already told about this schedule.
            return False
        schedule = agent_schedules_repo().get(schedule_id) or {}
        name = schedule.get("name") or "Schedule"
        detail = _plain_detail(run)
        from app.notifications import publish_notification

        publish_notification(
            owner,
            {
                "kind": "agent_schedule_attention",
                "title": " ".join(str(name).split()),
                "body": _inbox_body(run),
                "message": str(detail).splitlines()[0][:200] if detail else "Open the run to see what happened.",
                "url": _run_url(run),
                "schedule_id": schedule_id,
                "run_id": run.get("id"),
                "agent_id": run.get("agent_id"),
                "event_key": f"agent_run:{run.get('id')}:attention",
                "target_type": SCHEDULE_TARGET,
                "target_id": schedule_id,
            },
            inbox=False,
        )
        return True
    except Exception:
        logger.warning("could not notify about agent run %s (non-fatal)", (run or {}).get("id"), exc_info=True)
        return False
