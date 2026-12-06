"""What an owner has scheduled, and how it has been going.

ONE assembly, because two surfaces render it: ``GET /api/v1/agent-schedules``
(which the CLI and MCP call) and the ``/agents/schedules`` page, which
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
from datetime import UTC, datetime, timedelta
from typing import Any

from app.chat.agent_display import initials
from app.chat.agent_run_cards import run_fix
from app.services.per_user_connections import connection_fix_href
from src.agent_runs import (
    ACTIVE_STATUSES,
    STUCK_AFTER,
    TASK_STILL_WAITING,
    asks_owner,
    attention_text,
    denied_tool,
    end_reason,
    needs_attention,
    yielded_to_wait,
)
from src.repositories import (
    RequiresPostgresBackend,
    agent_runs_repo,
    agent_schedules_repo,
    agents_repo,
)
from src.request_memo import memoized
from src.scheduler import describe_schedule, next_due_at

TASK_WAITING = "task_waiting"

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OwnerSchedules:
    """Every schedule one owner has, with whatever is known about its runs."""

    rows: list[dict[str, Any]]
    #: False when this instance cannot record run outcomes at all.
    runs_available: bool
    #: How many SCHEDULES here have a run still asking for the owner — the
    #: rail badge's number (`count_attention_for_owner`, distinct causes).
    #: Schedules, not runs: one schedule failing nightly against one expired
    #: token is one problem, however many mornings it has been true.
    attention_total: int = 0
    #: The owner's per-user connections that USED to work and no longer do —
    #: an expired OAuth grant with no refresh, a removed personal token. A
    #: scheduled run runs as its owner, so every schedule of an agent that
    #: reaches such a source is about to fail (or answer without that data),
    #: and nobody is present when it does. Each: `{id, name, auth_kind, href,
    #: affected}` — `affected` is how many schedules here reach it.
    lapsed_connections: list[dict[str, Any]] = field(default_factory=list)


def next_run_at(
    schedule: str | None, last_run_at: Any, *, enabled: bool, now: datetime, timezone: str | None = None
) -> datetime | None:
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
    return next_due_at(schedule, anchor, now=now, report_missed=True, tz=timezone)


def owner_agents(owner_user_id: str) -> list[dict[str, Any]]:
    """The agents this owner could put a schedule on — for the empty state.

    A schedule belongs to an agent, so "nothing scheduled yet" has three
    honest continuations depending on what the owner already has: no agent
    (build one first), one agent (add a schedule to it), several (pick which).
    Ready agents first: a draft's schedule is authorable but will not run
    until the agent is marked ready, so it is the second-best door.

    Marks are derived the same way the schedule rows derive theirs
    (`_mark_kind` / `_mark_initials`), so an agent looks the same in the
    empty state as it will in the table once it has a row there.
    """
    rows = agents_repo().list_for_user(owner_user_id)
    out = []
    for a in rows:
        shaped = {"agent_name": a.get("name"), "agent_is_default": a.get("is_default")}
        out.append(
            {
                "id": a["id"],
                "name": a.get("name") or "",
                "status": a.get("status") or "ready",
                "kind": _mark_kind(shaped),
                "initials": _mark_initials(shaped),
            }
        )
    out.sort(key=lambda a: (a["status"] == "draft", a["name"].casefold()))
    return out


def _successes(runs: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "last_success": _run(runs[0] if runs else None),
        "previous_success": _run(runs[1] if len(runs) > 1 else None),
    }


def owner_schedules(
    owner_user_id: str,
    *,
    now: datetime | None = None,
    connections: list[dict[str, Any]] | None = None,
    only_agent_id: str | None = None,
    with_last_success: bool = False,
) -> OwnerSchedules:
    """Assemble the activity view's rows for one owner."""
    now = now or datetime.now(UTC)
    rows = memoized(
        ("agent_schedules_for_owner", owner_user_id), lambda: agent_schedules_repo().list_for_owner(owner_user_id)
    )
    # One agent's rows only (the builder's schedule list): the per-row reads
    # below then cost that agent's schedules, not the owner's whole stack.
    # The owner-level counts are single grouped queries either way.
    if only_agent_id is not None:
        rows = [r for r in rows if r["agent_id"] == only_agent_id]
    issues_by_agent, lapsed = _connection_issues(rows, connections or [])
    # What each Reconnect unblocks — the one number the card adds that the
    # rows cannot: how many schedules that are GOING TO RUN reach this
    # connection. A paused schedule, or one held by a draft agent, is not
    # about to hit anything, and the row carries no warning for it either.
    for c in lapsed:
        c["affected"] = sum(
            1
            for r in rows
            if r.get("enabled")
            and (r.get("agent_status") or "") != "draft"
            and any(i["id"] == c["id"] for i in issues_by_agent.get(r["agent_id"], ()))
        )
    # A lapsed connection only a paused schedule or a draft's reaches is not
    # about to fail anything: the card would say "its schedules will fail"
    # over "(0 schedules)". Warn about what is actually in the way.
    lapsed = [c for c in lapsed if c["affected"]]

    latest: dict[str, dict[str, Any]] = {}
    succeeded: dict[str, list[dict[str, Any]]] = {}
    # EVERY run still asking for this owner, not only each schedule's newest.
    # The rail badge counts all of them, and a page that marked only rows
    # whose LAST run failed sent the reader here for a "1" they could not
    # find: the failure had been followed by a success, so its row read
    # "Succeeded" with nothing on it to click. One read, grouped by cause.
    asking: dict[str, list[dict[str, Any]]] = {}
    # How many runs of each schedule are asking — from the badge's own
    # predicate with no limit, so the tab, the rail and the rows count the
    # same schedules however many runs one noisy schedule has piled up. The
    # run LIST below is capped and only supplies the ids a client can dismiss
    # or fetch; it never decides whether a row is marked.
    counts: dict[str, int] = {}
    # How many runs each schedule has recorded at all — so an opened row can
    # say how many lie behind the few it shows.
    totals: dict[str, int] = {}
    # When each schedule's unseen problems began and last happened — from the
    # same unbounded predicate, so the Needs-you panel can say "since Monday"
    # about a first failure the capped list above no longer holds.
    spans: dict[str, tuple[Any, Any]] = {}
    stuck: set[str] = set()
    runs_available = True
    try:
        repo = agent_runs_repo()
        latest = _with_task_waits(repo.latest_for_triggers("schedule", [row["id"] for row in rows]))
        if with_last_success:
            succeeded = repo.recent_succeeded_for_triggers("schedule", [row["id"] for row in rows])
        for run in repo.list_attention_for_owner(owner_user_id, limit=_ATTENTION_LIMIT):
            # The repository already narrows to runs a row here can carry; the
            # membership check only guards against a schedule deleted between
            # the two reads.
            asking.setdefault(run.get("trigger_ref"), []).append(run)
        known = {row["id"] for row in rows}
        asking = {ref: runs for ref, runs in asking.items() if ref in known}
        counts = {ref: n for ref, n in repo.count_attention_by_schedule(owner_user_id).items() if ref in known}
        totals = {ref: n for ref, n in repo.count_runs_by_schedule(owner_user_id).items() if ref in known}
        spans = {ref: v for ref, v in repo.attention_span_by_schedule(owner_user_id).items() if ref in known}
        stuck = {ref for ref in repo.stuck_by_schedule(owner_user_id) if ref in known}
        # A schedule counted as asking but pushed out of the capped list by
        # another schedule's newer runs still gets its newest run, so its
        # summary has a message and a next step (Devin Review on #3066).
        missing = [ref for ref in counts if counts[ref] and not asking.get(ref)]
        if missing:
            newest = repo.newest_attention_by_schedule(owner_user_id)
            for ref in missing:
                if ref in newest:
                    asking[ref] = [newest[ref]]
    except RequiresPostgresBackend:
        runs_available = False
    except Exception:
        # A read that fails for any OTHER reason must not take the schedules
        # down with it — the schedules are the half of this view that always
        # exists, and showing them without outcomes beats showing nothing.
        logger.exception("agent activity: reading run outcomes for %s failed", owner_user_id)
        runs_available = False

    return OwnerSchedules(
        rows=sorted(
            (
                _row(
                    r,
                    latest.get(r["id"]),
                    asking.get(r["id"], ()),
                    issues_by_agent.get(r["agent_id"], ()),
                    now=now,
                    attention_count=counts.get(r["id"], 0),
                    run_count=totals.get(r["id"], 0),
                    attention_span=spans.get(r["id"]),
                    stuck=r["id"] in stuck,
                )
                | (_successes(succeeded.get(r["id"], [])) if with_last_success else {})
                for r in rows
            ),
            key=_order,
        ),
        runs_available=runs_available,
        # Schedules with something asking, not runs — the same number the rail
        # badge shows (`count_attention_for_owner`), from the same predicate.
        attention_total=len(set(counts) | stuck),
        lapsed_connections=lapsed,
    )


@dataclass
class RunStates:
    running: set[str] = field(default_factory=set)
    failed: set[str] = field(default_factory=set)
    attention: dict[str, int] = field(default_factory=dict)
    asking: dict[str, int] = field(default_factory=dict)


def summary_asks(summary: dict[str, Any] | None) -> bool:
    if not summary:
        return False
    return not summary.get("all_failed") and summary.get("last_status") != "failed"


def _open_summary(row: dict[str, Any]) -> dict[str, Any] | None:
    return row.get("attention_summary") if row.get("attention_count") else None


def schedule_asks(row: dict[str, Any]) -> bool:
    return summary_asks(_open_summary(row))


def schedule_failed(row: dict[str, Any]) -> bool:
    summary = _open_summary(row)
    if summary and not summary_asks(summary):
        return True
    last_run = row.get("last_run") or {}
    return (last_run.get("status") or "") in {"failed", "error"} and not last_run.get("acknowledged_at")


def run_states_for_owner(owner_user_id: str, states: RunStates | None = None) -> RunStates:
    states = states if states is not None else RunStates()
    try:
        rows = owner_schedules(owner_user_id, connections=[]).rows
    except Exception:
        logger.exception("agent activity: reading schedule runs for %s failed", owner_user_id)
        return states
    for r in rows:
        agent_id = r["agent_id"]
        status = (r.get("last_run") or {}).get("status") or ""
        asks = schedule_asks(r)
        if status in {"running", "queued"}:
            states.running.add(agent_id)
        if schedule_failed(r):
            states.failed.add(agent_id)
        if asks:
            states.asking[agent_id] = states.asking.get(agent_id, 0) + 1
        if r.get("attention_count") or r.get("stuck"):
            states.attention[agent_id] = states.attention.get(agent_id, 0) + 1
    return states


def run_health_for_agents(agent_ids: list[str], *, now: datetime | None = None) -> dict[str, dict[str, Any]] | None:
    if not agent_ids:
        return {}
    now = now or datetime.now(UTC)
    try:
        found = agent_runs_repo().schedule_health_for_agents(agent_ids, since=now - timedelta(days=7))
    except RequiresPostgresBackend:
        return None
    except Exception:
        logger.exception("agent activity: reading agent run health failed")
        return None
    out: dict[str, dict[str, Any]] = {}
    for agent_id, h in found.items():
        last = _aware(h.get("last_run_at"))
        active = _aware(h.get("oldest_active_at"))
        if active is not None and now - active > STUCK_AFTER:
            state = "stuck"
        elif h.get("failed_unhandled"):
            state = "failing"
        elif active is not None or h.get("last_status") in ACTIVE_STATUSES:
            state = "running"
        else:
            state = "ok"
        out[agent_id] = {
            "state": state,
            "runs_7d": int(h.get("runs") or 0),
            "failed_7d": int(h.get("failed") or 0),
            "last_run_at": last.isoformat() if last else None,
            "owner_notified": bool(h.get("owner_notified")),
            "failed": bool(h.get("failed_unhandled")),
        }
    return out


def _aware(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def attention_by_agent(owner_user_id: str) -> dict[str, int]:
    """``{agent_id: schedules of it that need you}`` — the agent cards' number.

    Built from the badge's own per-schedule read (`count_attention_by_schedule`
    — same predicate, no limit) mapped onto the owner's live schedules, so the
    cards on `/agents` sum to exactly the rail's number: the reader who clicked
    a "3" finds 3 across the cards, never a card saying 2 beside a badge
    saying 3. Empty for every reason the count is unanswerable (DuckDB
    backend, a failed read) — a card that might be wrong is worse than a card
    that says nothing, the same rule the badge follows.
    """
    try:
        repo = agent_runs_repo()
        counts = repo.count_attention_by_schedule(owner_user_id)
        needing = {ref for ref, n in counts.items() if n} | set(repo.stuck_by_schedule(owner_user_id))
        if not needing:
            return {}
        out: dict[str, int] = {}
        for row in agent_schedules_repo().list_for_owner(owner_user_id):
            if row["id"] in needing:
                out[row["agent_id"]] = out.get(row["agent_id"], 0) + 1
        return out
    except RequiresPostgresBackend:
        return {}
    except Exception:
        logger.exception("agent activity: counting attention per agent for %s failed", owner_user_id)
        return {}


def _connection_issues(
    rows: list[dict[str, Any]], connections: list[dict[str, Any]]
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """``({agent_id: [issue, ...]}, lapsed)`` — which of the owner's per-user
    connections each agent's schedules are about to hit without a working
    credential.

    `connections` is `app.services.per_user_connections.connection_statuses`
    for the owner. A connection that is `stored` and not `has_secret` has
    LAPSED — it worked once and will not now — and that is worth saying about
    every agent that may reach it. An agent with `connections_mode='all'` may
    reach any of them; one on `'selected'` only its declared `connection`
    scope rows — and for those, a source never connected at all counts too,
    because the agent's owner chose it by name.

    Read-only and best-effort: a failure here degrades to "no warning", never
    to a page that will not render — the schedules are the half that always
    exists.
    """
    lapsed = [_issue(c, "expired") for c in connections if c.get("stored") and not c.get("has_secret")]
    unusable = {c["id"]: c for c in connections if not c.get("has_secret")}
    agent_ids = sorted({r["agent_id"] for r in rows})
    if not agent_ids or (not lapsed and not unusable):
        return {}, lapsed
    out: dict[str, list[dict[str, Any]]] = {}
    try:
        repo = agents_repo()
        scope = repo.get_scope_for_agents(agent_ids)
        for agent_id in agent_ids:
            agent = repo.get_by_id(agent_id) or {}
            if (agent.get("connections_mode") or "all") == "selected":
                chosen = [i["item_id"] for i in scope.get(agent_id, []) if i.get("item_type") == "connection"]
                issues = [
                    _issue(unusable[sid], "expired" if unusable[sid].get("stored") else "not_connected")
                    for sid in chosen
                    if sid in unusable
                ]
            else:
                issues = list(lapsed)
            if issues:
                out[agent_id] = issues
    except Exception:
        logger.exception("agent activity: reading connection scope failed")
        return {}, lapsed
    return out, lapsed


def agent_connection_issues(agent_id: str, connections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    issues, _lapsed = _connection_issues([{"agent_id": agent_id}], connections)
    return issues.get(agent_id, [])


def _issue(connection: dict[str, Any], kind: str) -> dict[str, Any]:
    return {
        "id": connection["id"],
        "name": connection.get("name") or connection["id"],
        "auth_kind": connection.get("auth_kind"),
        "kind": kind,
        "href": connection_fix_href(connection["id"]),
    }


#: The most attention runs one read fetches — the repository's own page cap.
#: An owner with more than this many unseen failures has a bigger problem than
#: pagination, and the badge still shows "9+".
_ATTENTION_LIMIT = 200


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
    asking = bool(row.get("attention_count")) or bool(last_run.get("asks_owner"))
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
    string — so `/agents/schedules` raised `TypeError: 'datetime.datetime'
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
    "stuck_dismissed_at",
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
    out["attention_reason"] = attention_text(run)
    out["needs_attention"] = needs_attention(run)
    out["asks_owner"] = asks_owner(run)
    out["fix"] = run_fix(run)
    out["end_reason"] = TASK_WAITING if end_reason(run) == TASK_WAITING else None
    return out


def _with_task_waits(runs: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    waited = [str(run["id"]) for run in runs.values() if yielded_to_wait(run)]
    if not waited:
        return runs
    from src.repositories import agent_tasks_repo

    try:
        waiting = agent_tasks_repo().still_waiting_runs(waited)
    except Exception:
        logger.warning("agent activity: could not read which waiting tasks still wait", exc_info=True)
        return runs
    return {
        ref: {**run, TASK_STILL_WAITING: str(run["id"]) in waiting} if str(run["id"]) in waited else run
        for ref, run in runs.items()
    }


def _attention_summary(count: int, asking: Any, span: tuple[Any, Any] | None) -> dict[str, Any] | None:
    """What the Needs-you panel says about one schedule: how many runs are
    asking, since when, and the newest one's own words.

    ONE line per schedule, never per run — the badge counts schedules, and a
    panel that listed seven identical hourly failures made one problem read
    as seven. `count` is the unbounded per-schedule count (the badge's
    predicate); `span` comes from the same predicate, so "since" survives a
    first failure that scrolled out of the capped run list. `asking` is that
    capped list, newest first: it supplies the newest run's message and
    whether every asking run is a plain failure (the panel says "failed 7
    times" only then, and "7 runs need you" for a mix of failures and
    questions).
    """
    if not count:
        return None
    runs = list(asking)
    newest = runs[0] if runs else {}
    statuses = {r.get("status") for r in runs}
    first, last = span if span else (None, None)
    return {
        "count": count,
        "first_at": _iso(first or (runs[-1].get("started_at") if runs else None)),
        "last_at": _iso(last or newest.get("started_at")),
        "last_status": newest.get("status"),
        "all_failed": bool(runs) and statuses == {"failed"},
        "last_error_code": newest.get("error_code"),
        # The newest run's own words: a failure's message, a question's text,
        # a flagged run's refused tool. Model or driver text — escaped by
        # every renderer, never interpreted.
        "last_message": newest.get("error_message") or attention_text(newest) or newest.get("summary"),
        "denied_tool": denied_tool(newest) if newest else None,
        # What fixes the newest one — the panel's "Fix →" (`src.agent_runs.fix_for`).
        "fix": run_fix(newest) if newest else None,
    }


def _with_sign_in_code(summary: dict[str, Any] | None, connection_issues: Any) -> dict[str, Any] | None:
    if not summary or summary.get("last_error_code") or not summary.get("last_message"):
        return summary
    if summary.get("last_status") != "failed":
        return summary
    if not any(issue.get("kind") == "expired" for issue in connection_issues):
        return summary
    from app.chat.agent_run_cards import plain_error

    cause = (plain_error(summary["last_message"]) or {}).get("cause")
    return {**summary, "last_error_code": "mcp_auth_failed"} if cause == "auth" else summary


def _row(
    row: dict[str, Any],
    last_run: dict[str, Any] | None,
    asking: Any = (),
    connection_issues: Any = (),
    *,
    now: datetime,
    attention_count: int | None = None,
    run_count: int = 0,
    attention_span: tuple[Any, Any] | None = None,
    stuck: bool = False,
) -> dict[str, Any]:
    last_run_at = row.get("last_run_at")
    enabled = bool(row.get("enabled"))
    # The sweep refuses to dispatch a draft agent's schedules
    # (`app.api.agent_schedules._dispatch_if_due`), so this row has no next run
    # however enabled its own switch is. Derived from the agent's status rather
    # than stored on the schedule: `status` is a toggle both ways, and a stored
    # copy would be stale the moment someone marks the agent Ready.
    is_draft = (row.get("agent_status") or "") == "draft"
    upcoming = next_run_at(
        row.get("schedule"),
        last_run_at,
        enabled=enabled and not is_draft and row.get("last_status") != "owner_deactivated",
        now=now,
        timezone=row.get("timezone"),
    )
    return {
        "id": row["id"],
        "name": row["name"],
        "schedule": row["schedule"],
        # The cadence as a person says it ("Weekdays at 06:00 UTC"); the raw
        # expression above stays the tooltip and the thing you edit.
        "schedule_label": describe_schedule(row["schedule"], row.get("timezone")),
        "timezone": row.get("timezone"),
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
        # The count comes from the unbounded per-schedule query when the
        # caller has it; the ids are the capped list's, so a client can dismiss
        # what it can see. A count above the ids means more is asking than the
        # page fetched — still a marked row, still one problem.
        "attention_count": attention_count if attention_count is not None else len(asking),
        "stuck": stuck,
        "attention_run_ids": [r["id"] for r in asking],
        # One line's worth of "what is wrong" for the Needs-you panel — see
        # `_attention_summary`. None when nothing is asking.
        "attention_summary": _with_sign_in_code(
            _attention_summary(attention_count if attention_count is not None else len(asking), asking, attention_span),
            connection_issues,
        ),
        # Every run recorded for this schedule, so a client showing the newest
        # few can say how many more there are.
        "run_count": run_count,
        # The owner's connections this schedule's agent reaches that no longer
        # work — said BEFORE the run, with the fix. See `_connection_issues`.
        "connection_issues": list(connection_issues),
    }
