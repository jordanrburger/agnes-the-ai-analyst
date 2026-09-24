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
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.chat.agent_display import initials
from src.agent_runs import needs_attention
from src.repositories import (
    RequiresPostgresBackend,
    agent_runs_repo,
    agent_schedules_repo,
    agents_repo,
)
from src.scheduler import next_due_at

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OwnerSchedules:
    """Every schedule one owner has, with whatever is known about its runs."""

    rows: list[dict[str, Any]]
    #: False when this instance cannot record run outcomes at all.
    runs_available: bool
    #: Every run of this owner's that is still asking for them — the number
    #: the rail badge shows. Each row's `attention_count` is its share; the
    #: remainder is `unscheduled_attention`.
    attention_total: int = 0
    #: Runs asking for the owner that no row in `rows` can carry: a webhook or
    #: delegation fired, or the schedule that caused the run has since been
    #: deleted. Without these the badge could name a number the page had
    #: nothing to show for, which is the one thing a badge must never do.
    unscheduled_attention: list[dict[str, Any]] = field(default_factory=list)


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
    # EVERY run still asking for this owner, not only each schedule's newest.
    # The rail badge counts all of them, and a page that marked only rows
    # whose LAST run failed sent the reader here for a "1" they could not
    # find: the failure had been followed by a success, so its row read
    # "Succeeded" with nothing on it to click. One read, grouped by cause.
    asking: dict[str, list[dict[str, Any]]] = {}
    unscheduled: list[dict[str, Any]] = []
    runs_available = True
    try:
        repo = agent_runs_repo()
        for row in rows:
            found = repo.latest_for_trigger("schedule", row["id"])
            if found is not None:
                latest[row["id"]] = found
        known = {row["id"] for row in rows}
        for run in repo.list_attention_for_owner(owner_user_id, limit=_ATTENTION_LIMIT):
            ref = run.get("trigger_ref")
            if run.get("trigger_kind") == "schedule" and ref in known:
                asking.setdefault(ref, []).append(run)
            else:
                unscheduled.append(run)
    except RequiresPostgresBackend:
        runs_available = False
    except Exception:
        # A read that fails for any OTHER reason must not take the schedules
        # down with it — the schedules are the half of this view that always
        # exists, and showing them without outcomes beats showing nothing.
        logger.exception("agent activity: reading run outcomes for %s failed", owner_user_id)
        runs_available = False

    agents = {r["agent_id"]: (r.get("agent_name"), r.get("agent_slug")) for r in rows}
    return OwnerSchedules(
        rows=sorted((_row(r, latest.get(r["id"]), asking.get(r["id"], ()), now=now) for r in rows), key=_order),
        runs_available=runs_available,
        attention_total=sum(len(v) for v in asking.values()) + len(unscheduled),
        unscheduled_attention=[_unscheduled(run, agents) for run in unscheduled],
    )


#: The most attention runs one read fetches — the repository's own page cap.
#: An owner with more than this many unseen failures has a bigger problem than
#: pagination, and the badge still shows "9+".
_ATTENTION_LIMIT = 200


def _unscheduled(run: dict[str, Any], agents: dict[str, tuple[Any, Any]]) -> dict[str, Any]:
    """One attention run with no schedule row to sit under, plus WHOSE it is —
    the page needs the agent's name to say so and its slug to dismiss it."""
    agent_id = run.get("agent_id")
    name, slug = agents.get(agent_id, (None, None))
    if slug is None and agent_id:
        try:
            row = agents_repo().get_by_id(agent_id)
        except Exception:  # noqa: BLE001 - a missing name degrades the label, never the page
            row = None
        if row:
            name, slug = row.get("name"), row.get("slug")
    out = _run(run) or {}
    out["trigger_kind"] = run.get("trigger_kind")
    out["agent_id"] = agent_id
    out["agent_name"] = name
    out["agent_slug"] = slug
    return out


def _order(row: dict[str, Any]) -> tuple:
    """What the page opens on: anything asking for you, then anything about to
    run, then everything dormant.

    The repository returns creation order, which answers no question anybody
    arrives with — on a stack of twenty schedules it put the only failure below
    the fold of a page whose own lede says it is where you find out what
    happened.

    **Needs-attention outranks dormant, and that order matters.** A reader
    arrives here from the rail badge, which counts exactly these rows; sinking
    one because its schedule is paused or its agent went back to draft puts the
    thing they were sent to find underneath the things that are fine. It is
    also the likeliest order of events — a schedule gets paused, or its agent
    gets un-readied, BECAUSE it broke.

    Below that band, dormant rows sink: they are not going to run, so they are
    never the answer to "what is happening", and someone looking for one is
    looking for it by name. A schedule held back because its agent is still a
    draft sinks with the paused ones, for the same reason and not a different
    one — the two differ in why, which the row says in words, not in how urgent
    they are. Within each band, soonest first — and a schedule with no estimate
    sorts last of its band rather than first, which is what an empty string
    would have done.
    """
    last_run = row.get("last_run") or {}
    # ANY unseen failure lifts the row, not only one on its newest run — the
    # badge counts all of them, and the page has to put every one of those
    # where the reader looks first.
    # The newest run asking is normally IN that set; the fallback keeps the
    # order right for a caller that built the row without the set.
    asking = bool(row.get("attention_count")) or bool(last_run.get("needs_attention"))
    not_failed = last_run.get("status") != "failed"
    dormant = not row["enabled"] or row["agent_is_draft"]
    return (not asking, dormant, not_failed, row.get("next_run_at") or "9999")


def _mark_kind(row: dict[str, Any]) -> str:
    """Which mark register this schedule's agent wears — the same three the
    conversation list uses, so an agent looks the same on both."""
    return "default" if row.get("agent_is_default") else "named"


def _mark_initials(row: dict[str, Any]) -> str:
    """The monogram, empty when the caller should draw the neutral glyph.

    Empty for the DEFAULT agent (whose row is literally named "Default" — a
    monogram of it would be a confident "DE" for a word nothing displays), and
    empty for a name that yields nothing renderable, which is exactly when
    `initials` returns "" anyway.
    """
    if row.get("agent_is_default"):
        return ""
    return initials(row.get("agent_name") or "")


def _iso(value: Any) -> Any:
    """A timestamp both consumers can use, whatever the repo handed back.

    `agent_runs_pg` returns real `datetime`s. The API path serialised them on
    its way out, but the PAGE consumed the raw row and sliced the value like a
    string — so `/agents/activity` raised `TypeError: 'datetime.datetime'
    object is not subscriptable` the moment any schedule had a recorded run.
    Every test missed it because they run on the DuckDB backend, where
    `agent_runs` does not exist and `last_run` is always None.

    Normalising HERE rather than in either caller is the point: the two cannot
    disagree about the shape again, which is the same reason this module exists
    at all.
    """
    return value.isoformat() if isinstance(value, datetime) else value


#: The run fields both surfaces show. A whitelist rather than the whole row:
#: the repo row carries `prompt` and `outcome_json`, and a SCHEDULE listing has
#: no business shipping either — the per-run detail read is where those belong.
_RUN_FIELDS = (
    "id",
    "status",
    "summary",
    "session_id",
    "job_id",
    "error_code",
    "error_message",
    "attention_reason",
    "cost_usd",
    "duration_ms",
    "started_at",
    "finished_at",
    "acknowledged_at",
)


def _run(run: dict[str, Any] | None) -> dict[str, Any] | None:
    """One run, narrowed to what a listing shows and with timestamps as strings.

    `needs_attention` is DERIVED here exactly as the run endpoints derive it
    (`src.agent_runs.needs_attention`) rather than copied off the row, because
    it is not a stored column — see that function for why a boolean column
    would be a second source of truth.
    """
    if run is None:
        return None
    out = {k: _iso(run.get(k)) for k in _RUN_FIELDS}
    out["needs_attention"] = needs_attention(run)
    return out


def _row(
    row: dict[str, Any],
    last_run: dict[str, Any] | None,
    asking: Any = (),
    *,
    now: datetime,
) -> dict[str, Any]:
    last_run_at = row.get("last_run_at")
    enabled = bool(row.get("enabled"))
    # The sweep refuses to dispatch a draft agent's schedules
    # (`app.api.agent_schedules._dispatch_if_due`), so this row has no next run
    # however enabled its own switch is. Derived from the agent's status rather
    # than stored on the schedule: `status` is a toggle both ways, and a stored
    # copy would be stale the moment someone marks the agent Ready.
    is_draft = (row.get("agent_status") or "") == "draft"
    upcoming = next_run_at(row.get("schedule"), last_run_at, enabled=enabled and not is_draft, now=now)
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
        # The mark's REGISTER, not just its letters. `_row` used to call
        # `initials` directly and the template hard-coded `--named`, which had
        # two consequences: a schedule on the DEFAULT agent showed a confident
        # "DE" standing for the word "Default" that no other surface displays,
        # and an agent named only with an emoji got an empty coloured tile —
        # which the shared component's own note calls a rendering failure.
        # Going through the same resolver every other surface uses removes
        # both by construction.
        "agent_kind": _mark_kind(row),
        "agent_initials": _mark_initials(row),
        # Kept apart from `enabled`: one is "you switched this off", the other
        # is "the agent it belongs to isn't finished". Collapsing them would
        # send someone to the schedule's own toggle, which is already on and
        # cannot fix it.
        "agent_is_draft": is_draft,
        "next_run_at": upcoming.isoformat() if upcoming else None,
        # Named for what it is: whether Agnes QUEUED a job, not whether the
        # agent succeeded. See the module docstring.
        "last_dispatch_status": row.get("last_status"),
        "last_run_at": _iso(last_run_at),
        "last_job_id": row.get("last_job_id"),
        "last_run": _run(last_run),
        # Runs of THIS schedule still asking for the owner — however old. The
        # newest run above may well have succeeded since; that is exactly the
        # case in which the reader could not otherwise find what the badge
        # counted. The ids let a client dismiss them and fetch them even when
        # they have scrolled off the bottom of the run history.
        "attention_count": len(asking),
        "attention_run_ids": [r["id"] for r in asking],
    }
