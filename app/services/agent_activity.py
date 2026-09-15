"""What an owner has scheduled, and how it has been going.

ONE assembly, because two surfaces render it: ``GET /api/v1/agent-schedules``
(which the CLI and MCP call) and the ``/agents/activity`` page, which
server-renders so its first paint is already correct rather than a spinner.
Building it twice is how the `/chats` agent column and the rail's list came to
disagree about a deleted agent — see ``app/chat/agent_display.py``.

The shape answers four questions in one row, which is the whole reason the view
exists: what is scheduled, when does it next run, did the last run work, and
what did it produce.

**Two different facts about "last time", never collapsed.**
``agent_schedules.last_status`` is a DISPATCH outcome — ``enqueued`` /
``backlogged`` / ``failed_enqueue``, whether Agnes managed to queue a job — and
it is overwritten every tick. ``last_run`` is the ``agent_runs`` row, which is
whether the agent actually succeeded. A schedule that queues cleanly every
night while failing every night is healthy under the first and broken under the
second, so the wire keeps them apart by name.

**``agent_runs`` is Postgres-only** (A3), so outcomes are unreadable on the
frozen DuckDB app-state backend. The listing degrades rather than failing:
schedules are real on both backends and still firing on both, and only their
outcomes need Postgres. ``runs_available`` is what lets a caller tell "nothing
has run" from "we cannot see what ran" — without it those render identically,
and the honest one is the alarming one.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.chat.agent_display import initials
from src.repositories import (
    RequiresPostgresBackend,
    agent_runs_repo,
    agent_schedules_repo,
)
from src.scheduler import next_due_at

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OwnerSchedules:
    """Every schedule one owner has, with whatever is known about its runs."""

    rows: list[dict[str, Any]]
    #: False when this instance cannot record run outcomes at all.
    runs_available: bool


def next_run_at(schedule: str | None, last_run_at: Any, *, enabled: bool, now: datetime) -> datetime | None:
    """When this schedule fires next, or ``None`` when that has no answer.

    ``None`` for a DISABLED schedule by construction rather than by the
    estimator declining: a paused schedule has no next run, and printing one
    would be a promise nothing intends to keep.

    A DISPLAY estimate throughout — ``src.scheduler.is_table_due``, evaluated
    fresh at dispatch, remains the only thing that decides a real run.
    """
    if not enabled:
        return None
    anchor = last_run_at.isoformat() if isinstance(last_run_at, datetime) else last_run_at
    return next_due_at(schedule, anchor, now=now)


def owner_schedules(owner_user_id: str, *, now: datetime | None = None) -> OwnerSchedules:
    """Assemble the activity view's rows for one owner.

    One query for the schedules (joined to their agents in the repository) and
    one per schedule for its newest run. That second read is per-row on
    purpose: an owner's schedule count is small and bounded by a per-agent cap
    of 20, and the alternative — a window function over ``agent_runs`` — has no
    DuckDB-side meaning on an instance where the table does not exist at all.
    """
    now = now or datetime.now(UTC)
    rows = agent_schedules_repo().list_for_owner(owner_user_id)

    latest: dict[str, dict[str, Any]] = {}
    runs_available = True
    try:
        repo = agent_runs_repo()
        for row in rows:
            found = repo.latest_for_trigger("schedule", row["id"])
            if found is not None:
                latest[row["id"]] = found
    except RequiresPostgresBackend:
        runs_available = False
    except Exception:
        # A read that fails for any OTHER reason must not take the schedules
        # down with it — the schedules are the half of this view that always
        # exists, and showing them without outcomes beats showing nothing.
        logger.exception("agent activity: reading run outcomes for %s failed", owner_user_id)
        runs_available = False

    return OwnerSchedules(
        rows=[_row(r, latest.get(r["id"]), now=now) for r in rows],
        runs_available=runs_available,
    )


def _row(row: dict[str, Any], last_run: dict[str, Any] | None, *, now: datetime) -> dict[str, Any]:
    last_run_at = row.get("last_run_at")
    enabled = bool(row.get("enabled"))
    upcoming = next_run_at(row.get("schedule"), last_run_at, enabled=enabled, now=now)
    return {
        "id": row["id"],
        "name": row["name"],
        "schedule": row["schedule"],
        "prompt": row["prompt"],
        "enabled": enabled,
        "agent_id": row["agent_id"],
        "agent_name": row.get("agent_name"),
        "agent_slug": row.get("agent_slug"),
        # The SAME monogram the agent wears in the chat list and the rail, from
        # the same rule — an agent that reads as "DH" in one place and
        # something else in another is two agents as far as a reader is
        # concerned. `initials` lives in `app.chat.agent_display` because that
        # is where it was first needed, not because it is chat-specific.
        "agent_initials": initials(row.get("agent_name") or ""),
        "next_run_at": upcoming.isoformat() if upcoming else None,
        # Named for what it is: whether Agnes QUEUED a job, not whether the
        # agent succeeded. See the module docstring.
        "last_dispatch_status": row.get("last_status"),
        "last_run_at": last_run_at.isoformat() if isinstance(last_run_at, datetime) else last_run_at,
        "last_job_id": row.get("last_job_id"),
        "last_run": last_run,
    }
