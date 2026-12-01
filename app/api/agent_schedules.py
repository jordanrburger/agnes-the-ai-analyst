"""Scheduled runs for agent profiles (agent schedules, v119).

Design doc: docs/superpowers/specs/2026-08-17-agent-schedules-design.md.

Two surfaces, one router (``prefix="/api/v1/agents"``):

- Owner-scoped CRUD — ``GET/POST /{slug}/schedules``,
  ``PATCH/DELETE /{slug}/schedules/{schedule_id}``. Same auth posture as the
  rest of the agent-profiles management surface (``app/api/agents_admin.py``,
  ``app/api/agent_webhooks.py``): ``require_session_token`` rejects every
  PAT flavor (plain and agent PATs alike) — a schedule is a standing config
  an owner sets up once, not something an agent tool call should be able to
  grant itself unattended runs through.
- ``POST /run-due`` — the admin/scheduler-driven sweep. Modeled on
  ``POST /api/scripts/run-due`` (``app/api/scripts.py``): walk every
  enabled row (any owner), evaluate due-ness with
  ``src.scheduler.is_table_due``, atomically claim via
  ``AgentSchedulesRepository.claim_for_run`` (optimistic concurrency — a
  concurrent sweep tick that already won the claim is silently skipped),
  and enqueue the existing ``agent_response`` job kind directly with the
  agent OWNER's identity. This is what makes scheduler-initiated runs work
  at all: the public ``/responses`` endpoint resolves an agent by
  (caller, slug) and the scheduler owns no agents of its own, so the sweep
  enqueues straight into the jobs table instead of impersonating a session.
  Per-row failures are logged and skipped — they never abort the sweep.
"""

from __future__ import annotations

import asyncio

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import exc as sa_exc

from app.api.agent_runtime import ScheduleRunOut
from app.api.agent_settings_change_out import AgentSettingsChangeOut
from app.api.agent_topics import require_posting_session, require_reporting_session
from app.auth.access import require_admin, require_agent_profiles_enabled
from app.auth.dependencies import _get_db, require_session_or_user_pat, require_session_token
from app.chat import agent_jobs
from app.chat.structured_output import response_format_error, schema_directive
from app.worker.registry import job_max_attempts
from src.agent_runs import RUN_REPORT_DIRECTIVE
from src.audit_helpers import log_safe
from src.chief_of_staff.provisioning import require_enabled as chief_of_staff_require_enabled
from src.plain_text import CONTROL_CHAR_RE, has_invisible_format
from src.repositories import (
    RequiresPostgresBackend,
    agent_runs_repo,
    agent_schedules_repo,
    agents_repo,
    audit_repo,
    chat_session_repo,
    jobs_repo,
    use_pg,
    users_repo,
)
from src.repositories.agent_schedules_pg import ScheduleConflict
from src.scheduler import describe_schedule, is_table_due, is_valid_schedule, is_valid_timezone, parse_interval_minutes

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/agents",
    tags=["agent-schedules"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)
admin_router = APIRouter(
    prefix="/api/v1/agents",
    tags=["agent-schedules"],
    dependencies=[Depends(require_admin), Depends(require_agent_profiles_enabled)],
)

#: Design doc "Storage" — the "unattended fan-out needs a ceiling" cap.
MAX_SCHEDULES_PER_AGENT = 20

#: A schedule's name is what a PERSON calls it — "Morning delivery check",
#: 每日营收 — and it is shown as the row's title everywhere. It used to be a
#: path-ish slug ("morning-briefing"), but nothing uses it as a path or a key:
#: it is stored, shown, matched by the CLI, and carried as job metadata. So
#: any printable text up to 64 characters, trimmed; control characters are
#: refused (they would break a terminal listing and every rendering of it).
#: Every name the old rule allowed is still valid.
_NAME_MAX = 64
_INTERVAL_MAX_MINUTES = 365 * 24 * 60

#: The existing background job kind a schedule fires — see
#: `app/worker/kinds.py::_run_agent_response` for the payload shape this
#: matches (`mode`, `owner_user_id`, `owner_email`, `agent_id`, `prompt`).
_JOB_KIND = "agent_response"
_RAN_STATUSES = frozenset({"enqueued", "backlogged"})
_OWNER_DEACTIVATED_STATUS = "owner_deactivated"


def _err(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _audit(actor: str | None, action: str, target: str, params: dict | None = None) -> None:
    log_safe(user_id=actor, action=action, resource=f"agent_schedule:{target}", params=params, result="success")


def _load_agent_by_slug(slug: str, user: dict) -> dict[str, Any]:
    """404 (never 403) for an unknown or not-owned slug — existence of
    another owner's agent is never leaked, matching
    `app/api/agent_webhooks.py::_load_agent_by_slug`."""
    agent = agents_repo().get_by_slug(user["id"], slug)
    if agent is None or agent.get("deleted_at") is not None:
        raise _err(404, "agent_not_found", "Agent not found")
    return agent


class ScheduleOut(BaseModel):
    """Public shape of one schedule row — mirrors :func:`_serialize`."""

    id: str
    agent_id: str
    name: str
    schedule: str
    schedule_label: str | None = None
    prompt: str
    enabled: bool
    response_format: dict[str, Any] | None = None
    timezone: str | None = None
    last_run_at: str | None = None
    last_status: str | None = None
    last_job_id: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class AgentScheduleRowOut(ScheduleOut):
    last_run: ScheduleRunOut | None = None
    attention_count: int = 0
    run_count: int = 0


class AgentSchedulesOut(BaseModel):
    data: list[AgentScheduleRowOut]
    has_more: bool = False
    next_cursor: str | None = None
    runs_available: bool


def _serialize(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    if out.get("last_status") not in _RAN_STATUSES and out.get("last_status") != _OWNER_DEACTIVATED_STATUS:
        out["last_run_at"] = None
    for key in ("last_run_at", "created_at", "updated_at"):
        if out.get(key) is not None:
            out[key] = str(out[key])
    # Both repo backends already return this key on every read (PG with the
    # persisted value, DuckDB honestly `None` — see AgentSchedulesRepository,
    # a frozen pre-A3 pair with no column for it). `setdefault` here makes
    # that contract visible at the API layer too, rather than depending
    # entirely on repo internals a future repo change could silently drop.
    out.setdefault("response_format", None)
    out.setdefault("timezone", None)
    # The cadence as a person says it — the same words the Schedules tab
    # shows (`app.services.agent_activity._row`), from the same function.
    out["schedule_label"] = describe_schedule(out.get("schedule"), out.get("timezone"))
    return out


def _validate_name(name: str) -> str:
    raw = name or ""
    name = raw.strip()
    if not name or len(name) > _NAME_MAX or CONTROL_CHAR_RE.search(raw) or has_invisible_format(name):
        raise _err(
            400,
            "invalid_name",
            f"name must be 1 to {_NAME_MAX} characters of plain text (no line breaks, control or invisible formatting characters)",
        )
    return name


def _validate_schedule(schedule: str) -> str:
    if not is_valid_schedule(schedule):
        raise _err(
            400,
            "invalid_schedule",
            "schedule must be 'every Nm' / 'every Nh', 'daily HH:MM[,HH:MM,...]' "
            "or 'cron <5-field expr>' (in the schedule's time zone, UTC when none is set) "
            "— note the literal 'cron ' prefix",
        )
    if schedule.strip().lower() in ("on_change", "manual"):
        raise _err(400, "invalid_schedule", "an agent schedule needs a cadence: on_change and manual are not supported")
    interval = parse_interval_minutes(schedule)
    if interval == 0:
        raise _err(400, "invalid_schedule", "an interval of zero would run the agent on every sweep")
    if interval is not None and interval > _INTERVAL_MAX_MINUTES:
        raise _err(400, "invalid_schedule", "an interval cannot be longer than one year")
    return schedule


def _validate_timezone(timezone: str | None) -> str | None:
    if timezone is None:
        return None
    if not is_valid_timezone(timezone):
        raise _err(400, "invalid_timezone", "timezone must be an IANA time zone name such as Europe/Prague")
    return timezone.strip()


def _validate_prompt(prompt: str) -> str:
    if not prompt or not prompt.strip():
        raise _err(400, "invalid_prompt", "prompt is required")
    return prompt


def _validate_response_format(response_format: dict[str, Any] | None) -> dict[str, Any] | None:
    # A schedule fires unattended, so a format `validate()` can never satisfy
    # would spend a paid turn on every tick — refuse it when it is saved.
    error = response_format_error(response_format)
    if error is not None:
        raise _err(400, "invalid_response_format", error)
    return response_format


def validate_schedule_terms(name: str, schedule: str, prompt: str, timezone: str | None) -> dict[str, Any]:
    return {
        "name": _validate_name(name),
        "schedule": _validate_schedule(schedule),
        "prompt": _validate_prompt(prompt),
        "timezone": _validate_timezone(timezone),
    }


class CreateScheduleRequest(BaseModel):
    name: str
    schedule: str
    prompt: str
    enabled: bool = True
    #: Same shape and contract as `AgentResponseRequest.response_format`
    #: (`app/api/agent_runtime.py`) — `{"type": "json_schema", "schema":
    #: {...}}`. Carried on every dispatched job so a scheduled run's
    #: validated answer can be persisted to `agent_runs.outcome_json` and
    #: read back by a LATER run of the same schedule. Postgres-only (A3
    #: ratchet): on a DuckDB-backed instance the repository refuses a
    #: non-null value with the typed 501. Checked when saved (`400
    #: invalid_response_format`). REST-only for now: `agnes agent schedule
    #: add` has no `--response-format`, just as `agnes agent ask` has none.
    response_format: dict[str, Any] | None = None
    timezone: str | None = None


class UpdateScheduleRequest(BaseModel):
    name: str | None = None
    schedule: str | None = None
    prompt: str | None = None
    enabled: bool | None = None
    response_format: dict[str, Any] | None = None
    timezone: str | None = None


# ---------------------------------------------------------------------------
# Owner-scoped CRUD
# ---------------------------------------------------------------------------


@router.get("/{slug}/schedules", response_model=AgentSchedulesOut)
def list_schedules(
    slug: str,
    user: dict = Depends(require_session_or_user_pat(allow_stack_surface=True)),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    agent = _load_agent_by_slug(slug, user)
    rows = agent_schedules_repo().list_for_agent(agent["id"])
    outcomes, runs_available = _outcomes_for(user["id"], agent["id"]) if rows else ({}, _runs_recorded())
    return {
        "data": [{**_serialize(r), **outcomes.get(r["id"], _NO_OUTCOME)} for r in rows],
        "has_more": False,
        "next_cursor": None,
        # Whether this deployment records runs at all (Postgres app-state):
        # without it Run now always answers 501, so the builder does not
        # offer it — the same flag the Schedules tab reads.
        "runs_available": runs_available,
    }


def _runs_recorded() -> bool:
    try:
        agent_runs_repo()
    except RequiresPostgresBackend:
        return False
    return True


#: What a schedule row carries when its outcome is unknown (no runs yet, or
#: an instance that cannot record them).
_NO_OUTCOME: dict[str, Any] = {"last_run": None, "attention_count": 0, "run_count": 0}


def _outcomes_for(owner_user_id: str, agent_id: str) -> tuple[dict[str, dict[str, Any]], bool]:
    """``{schedule_id: {last_run, attention_count, run_count}}`` for one agent —
    taken from the SAME assembly the Schedules tab renders
    (`app.services.agent_activity.owner_schedules`), so the builder and that
    tab cannot disagree about whether a schedule is healthy. They used to: the
    builder knew only the dispatch status, and called a schedule "Queued"
    while the tab called it "Failed". Best-effort: a failed read costs the
    outcomes, never the list.
    """
    from app.services.agent_activity import owner_schedules

    try:
        listing = owner_schedules(owner_user_id, only_agent_id=agent_id)
    except Exception:
        logger.exception("agent_schedules: reading outcomes for agent %s failed", agent_id)
        return {}, _runs_recorded()
    return (
        {
            r["id"]: {"last_run": r["last_run"], "attention_count": r["attention_count"], "run_count": r["run_count"]}
            for r in listing.rows
            if r["agent_id"] == agent_id
        },
        listing.runs_available,
    )


@router.post("/{slug}/schedules", status_code=201, response_model=ScheduleOut)
def create_schedule(
    slug: str,
    payload: CreateScheduleRequest,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    agent = _load_agent_by_slug(slug, user)
    repo = agent_schedules_repo()

    terms = validate_schedule_terms(payload.name, payload.schedule, payload.prompt, payload.timezone)
    name, timezone = terms["name"], terms["timezone"]
    response_format = _validate_response_format(payload.response_format)

    schedule_id = str(uuid.uuid4())
    try:
        outcome = repo.create_within_cap(
            MAX_SCHEDULES_PER_AGENT,
            id=schedule_id,
            agent_id=agent["id"],
            name=name,
            schedule=terms["schedule"],
            prompt=terms["prompt"],
            enabled=payload.enabled,
            response_format=response_format,
            timezone=timezone,
        )
        if outcome == "limit":
            raise _err(
                400,
                "schedule_limit",
                f"agent already has the maximum of {MAX_SCHEDULES_PER_AGENT} schedules",
            )
        if outcome == "name_taken":
            raise _err(409, "schedule_name_taken", f"schedule name '{name}' is already in use for this agent")
    except (duckdb.ConstraintException, sa_exc.IntegrityError) as exc:
        # Race backstop — see `tests/db_pg/test_agent_schedules_contract.py
        # ::test_unique_name_per_agent_enforced_at_the_db_layer`.
        raise _err(409, "schedule_name_taken", f"schedule name '{name}' is already in use for this agent") from exc

    row = repo.get(schedule_id)
    assert row is not None  # just created above, same transaction/connection
    _audit(
        user["id"],
        "agent_schedules.create",
        schedule_id,
        {"agent_id": agent["id"], "name": name, "timezone": timezone},
    )
    return _serialize(row)


@router.patch("/{slug}/schedules/{schedule_id}", response_model=ScheduleOut)
async def update_schedule(
    slug: str,
    schedule_id: str,
    payload: UpdateScheduleRequest,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    agent = _load_agent_by_slug(slug, user)
    repo = agent_schedules_repo()
    row = repo.get(schedule_id)
    if row is None or row["agent_id"] != agent["id"]:
        raise _err(404, "schedule_not_found", "Schedule not found")

    updates = payload.model_dump(exclude_unset=True)
    # An explicitly-sent `"enabled": null` survives exclude_unset and would
    # trip the column's NOT NULL constraint — which the except below maps to
    # a misleading 409 schedule_name_taken (Devin Review on #1404). Reject it
    # as the validation error it is.
    if "enabled" in updates and updates["enabled"] is None:
        raise _err(400, "invalid_enabled", "enabled must be true or false, not null")
    if "name" in updates:
        updates["name"] = _validate_name(updates["name"])
        existing = repo.get_by_name(agent["id"], updates["name"])
        if existing is not None and existing["id"] != schedule_id:
            raise _err(
                409,
                "schedule_name_taken",
                f"schedule name '{updates['name']}' is already in use for this agent",
            )
    if "schedule" in updates:
        updates["schedule"] = _validate_schedule(updates["schedule"])
    if "prompt" in updates:
        updates["prompt"] = _validate_prompt(updates["prompt"])
    if updates.get("response_format") is not None:  # an explicit null is a "clear"
        updates["response_format"] = _validate_response_format(updates["response_format"])
    if "timezone" in updates:
        updates["timezone"] = _validate_timezone(updates["timezone"])

    # A CADENCE change re-anchors the schedule at now, so the next run is the
    # new cadence's next tick — never a catch-up run fired because the old
    # anchor makes a slot look missed (see `reanchor`). Only a real change:
    # re-sending the same cadence must not quietly delay the next run.
    cadence_changed = ("schedule" in updates and updates["schedule"] != row["schedule"]) or (
        "timezone" in updates and updates["timezone"] != row.get("timezone")
    )
    if updates:
        try:
            # One statement: the cadence and its new anchor together. Written
            # apart, a sweep between the two read the new cadence against the
            # old anchor and fired the very catch-up run the re-anchor exists
            # to prevent (Devin Review on #3066).
            repo.update(schedule_id, reanchor_at=datetime.now(UTC) if cadence_changed else None, **updates)
        except ScheduleConflict as exc:
            if exc.code == "schedule_not_found":
                raise _err(404, "schedule_not_found", "Schedule not found") from exc
            raise _err(409, "schedule_name_taken", "schedule name is already in use for this agent") from exc
        except (duckdb.ConstraintException, sa_exc.IntegrityError) as err:
            raise _err(409, "schedule_name_taken", "schedule name is already in use for this agent") from err
        audit_params: dict[str, Any] = {"fields": sorted(updates)}
        if "timezone" in updates:
            audit_params["timezone"] = updates["timezone"]
        _audit(user["id"], "agent_schedules.update", schedule_id, audit_params)

    updated = repo.get(schedule_id)
    assert updated is not None  # just updated (or no-op) above, same connection
    return _serialize(updated)


@router.delete("/{slug}/schedules/{schedule_id}", status_code=204)
async def delete_schedule(
    slug: str,
    schedule_id: str,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    agent = _load_agent_by_slug(slug, user)
    repo = agent_schedules_repo()
    row = repo.get(schedule_id)
    if row is None or row["agent_id"] != agent["id"]:
        raise _err(404, "schedule_not_found", "Schedule not found")
    repo.delete(schedule_id)
    _audit(user["id"], "agent_schedules.delete", schedule_id, {"agent_id": agent["id"]})
    from app.services.agent_attention_notify import resolve_schedule_attention

    resolve_schedule_attention(schedule_id, "Schedule deleted")


#: A run of the schedule already in flight: Run now waits for it instead of
#: stacking a second one on top.
_IN_FLIGHT = ("queued", "running")


class RunNowOut(BaseModel):
    """Body of `POST /api/v1/agents/{slug}/schedules/{schedule_id}/runs`."""

    #: The recorded run to follow (`GET /api/v1/agents/{slug}/runs/{run_id}`);
    #: null only if the run row could not be written, while the job still runs.
    run_id: str | None = None
    job_id: str


@router.post("/{slug}/schedules/{schedule_id}/runs", status_code=202, response_model=RunNowOut)
async def run_schedule_now(
    slug: str,
    schedule_id: str,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Run this schedule once, now — the way to test one without waiting for
    its next tick (scheduled-agents UX plan, Task 8).

    The same job the sweep would send (`_enqueue_schedule_job`: the
    schedule's own prompt and `response_format`), with three differences,
    each on purpose:

    - it never touches the cadence: no claim, no `last_run_at` /
      `last_status` write, so the next scheduled run happens when it would
      have anyway (D4);
    - it runs a DISABLED schedule, and one on a DRAFT agent (D3): a person is
      testing it while they watch, and the draft rule exists to stop runs
      nobody watches;
    - the run records who started it (`triggered_by_user_id`), which keeps a
      failure out of the owner's attention badge — the person who clicked is
      looking at the result (D5).

    `409 run_in_progress` while this schedule's newest run is still queued or
    running. Owner only (404 for anyone else's agent, like every schedule
    route), interactive session only. Postgres app-state only: without
    `agent_runs` there is no run to record or to show, so the DuckDB backend
    answers the typed `501`.
    """
    agent, row, started = await asyncio.to_thread(_run_now, slug, schedule_id, user)
    log_safe(
        user_id=user["id"],
        action="agent_schedule.run_now",
        resource=f"agent_schedule:{row['id']}",
        params={"agent_id": agent["id"], "job_id": started["job_id"], "run_id": started["run_id"]},
        result="success",
    )
    return started


def _run_now(slug: str, schedule_id: str, user: dict) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    agent = _load_agent_by_slug(slug, user)
    row = agent_schedules_repo().get(schedule_id)
    if row is None or row["agent_id"] != agent["id"]:
        raise _err(404, "schedule_not_found", "Schedule not found")
    return agent, row, _start_manual_run(row, agent, user)


def _start_manual_run(row: dict[str, Any], agent: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    runs = agent_runs_repo()  # RequiresPostgresBackend -> the typed 501
    latest = runs.latest_for_trigger("schedule", row["id"])
    if latest is not None and latest.get("status") in _IN_FLIGHT:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "run_in_progress",
                "message": "This schedule is already running. Wait for that run to finish.",
                "run_id": latest["id"],
            },
        )
    owner = users_repo().get_by_id(agent["owner_user_id"]) or user
    # One key per SCHEDULE, not per second: the jobs table de-duplicates a key
    # while its job is still queued or running, in the insert itself — so two
    # presses (or two tabs) at once land on ONE job, and so does a retry after
    # a run row that failed to record, which the run check above cannot see.
    # Once that job finishes the key is free again (Devin Review on #3066).
    idempotency_key = f"agent-schedule-manual:{row['id']}"
    try:
        job = _enqueue_schedule_job(
            row, agent, owner, idempotency_key=idempotency_key, manual=True, triggered_by_user_id=user["id"]
        )
    except Exception as exc:
        logger.exception("agent_schedule %s: Run now enqueue failed", row["id"])
        raise _err(503, "enqueue_failed", "Could not start the run — try again in a moment.") from exc
    existing = runs.get_by_job_id(job["id"])
    if job.get("deduped"):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "run_in_progress",
                "message": "This schedule is already running. Wait for that run to finish.",
                "run_id": existing["id"] if existing else None,
            },
        )
    run_id = job.get("run_id") or (existing["id"] if existing else None)
    return {"run_id": run_id, "job_id": job["id"]}


# ---------------------------------------------------------------------------
# Admin/scheduler-driven sweep
# ---------------------------------------------------------------------------


def _ensure_owner_conversation(owner: dict[str, Any], agent: dict[str, Any]) -> None:
    from app.chat.agent_conversations import ensure_main_for_run

    if agent.get("is_default"):
        return
    try:
        ensure_main_for_run(owner["email"], agent["id"])
    except Exception:
        logger.warning("agent_schedule: could not ensure the owner's conversation with %s", agent["id"], exc_info=True)


def _enqueue_schedule_job(
    row: dict[str, Any],
    agent: dict[str, Any],
    owner: dict[str, Any],
    *,
    idempotency_key: str,
    manual: bool = False,
    triggered_by_user_id: str | None = None,
) -> dict[str, Any]:
    """Enqueue one ``agent_response`` job for this schedule — the part of a
    dispatch the sweep and Run now share. Raises on an enqueue failure; each
    caller records that its own way.

    Prompt-steering, exactly as the direct path does it
    (`_create_agent_response_impl`, "Prompt-steering (C12)"): the worker
    validates the final answer against `response_format` but never adds the
    JSON directive itself -- only whoever enqueues the job does. Without it a
    schedule's prose answer fails EVERY run with `schema_validation_failed`.
    """
    response_format = row.get("response_format")
    prompt = row["prompt"]
    if response_format is not None:
        prompt = f"{prompt}\n\n{schema_directive(response_format, keep_prose=True)}"
    prompt = f"{prompt}\n\n{RUN_REPORT_DIRECTIVE}"
    metadata: dict[str, Any] = {"trigger": "agent_schedule", "schedule_id": row["id"], "schedule_name": row["name"]}
    if manual:
        # Nothing branches on this today; it says, in the job itself, that a
        # person asked for this run rather than the cadence.
        metadata["manual"] = True
    payload = {
        "mode": "fresh",
        "owner_user_id": agent["owner_user_id"],
        "owner_email": owner["email"],
        "agent_id": agent["id"],
        "prompt": prompt,
        "metadata": metadata,
        "response_format": response_format,
        "origin": "schedule",
    }
    _ensure_owner_conversation(owner, agent)
    from app.chat.schedule_home import home_for_run

    run = {
        "id": f"run_{uuid.uuid4().hex[:16]}",
        "agent_id": agent["id"],
        "owner_user_id": agent["owner_user_id"],
        "trigger_kind": "schedule",
        "prompt": row["prompt"],
        "trigger_ref": row["id"],
        "triggered_by_user_id": triggered_by_user_id,
        "started_at": datetime.now(UTC),
        "home_session_id": home_for_run(row, agent, owner),
    }
    if agent_jobs.durable_runs_enabled():
        job = agent_jobs.create_job(payload, run=run, idempotency_key=idempotency_key)
        return {**job, "durable": True}
    if use_pg():
        return agent_jobs.create_legacy_job(payload, run=run, idempotency_key=idempotency_key)
    return jobs_repo().enqueue(
        _JOB_KIND,
        payload,
        idempotency_key=idempotency_key,
        max_attempts=job_max_attempts(_JOB_KIND, {"mode": "fresh"}),
    )


def _dispatch_if_due(row: dict[str, Any], now: datetime) -> bool:
    """Evaluate one ``agent_schedules`` row and, if due, claim + dispatch it.

    Returns True iff this call won the claim (i.e. the row was due and no
    concurrent sweep tick got there first) — the caller counts that as one
    dispatched row, whether or not the subsequent enqueue itself succeeded
    (a failed enqueue still records `last_status='failed_enqueue'` so the
    row isn't silently stuck). Returns False for every other outcome
    (disabled — filtered by the caller already, agent missing/soft-deleted,
    still a draft, not due yet, or lost the claim race). Never raises: the
    caller wraps this per-row and keeps sweeping regardless.
    """
    agent = agents_repo().get_by_id(row["agent_id"])
    if agent is None or agent.get("deleted_at") is not None:
        return False

    # A draft is unfinished by its author's own say-so, and `status` is a
    # toggle both ways — an agent that was Ready and carried schedules can be
    # switched back to Draft. Firing it anyway is the one place the label
    # turns into an action nobody watched: an unattended run, every cadence
    # tick, of a configuration its owner has said isn't done. The composer's
    # agent picker already withholds drafts for the same reason.
    #
    # The tick is NOT claimed and no dispatch is recorded: `last_run_at` must
    # keep meaning "last actually ran", and the schedule resumes on its own
    # the moment the agent is marked Ready. `/agents/schedules` derives the
    # explanation from the same `status`, so the row says why instead of
    # showing a Next run that will never arrive.
    #
    # Only the literal 'draft' stops a run. An unrecognised status on some
    # instance is not evidence of intent, and silently stopping a schedule
    # that works today would be the worse failure of the two.
    if (agent.get("status") or "") == "draft":
        return False

    last_run_at = row.get("last_run_at")
    last_run_iso = last_run_at.isoformat() if last_run_at else None
    if not is_table_due(row["schedule"], last_run_iso, now=now, tz=row.get("timezone")):
        return False

    owner = users_repo().get_by_id(agent["owner_user_id"])
    if owner is not None and owner.get("active") is False:
        if row.get("last_status") != _OWNER_DEACTIVATED_STATUS:
            agent_schedules_repo().record_dispatch_result(
                row["id"], _OWNER_DEACTIVATED_STATUS, job_id=row.get("last_job_id")
            )
        return False

    from app.auth.run_identity import dispatch_guard

    with dispatch_guard(agent["id"]) as paused:
        if paused:
            return False
        return _claim_and_enqueue(row, agent, last_run_at, now)


def _claim_and_enqueue(row: dict[str, Any], agent: dict[str, Any], last_run_at: Any, now: datetime) -> bool:
    repo = agent_schedules_repo()
    # Backlog guard: if this schedule's previous run is still sitting queued
    # (no worker has claimed it — e.g. a process topology where nothing
    # registers the agent_response kind, or a saturated LIGHT lane), don't
    # stack another job on top of it every cadence hit. The pile-up is
    # bounded to ONE queued job per schedule; the row's tick is still
    # consumed via the claim below so the next check is a cadence away
    # (Devin Review on #1404).
    prev_job_id = row.get("last_job_id")
    if prev_job_id:
        prev = jobs_repo().get(prev_job_id)
        if prev is not None and prev.get("status") == "queued":
            if not repo.claim_for_run(row["id"], last_run_at, now, row.get("config_revision")):
                return False
            logger.warning(
                "agent_schedule %s: previous run %s is still queued — recording backlogged instead of enqueuing another",
                row["id"],
                prev_job_id,
            )
            repo.record_dispatch_result(row["id"], "backlogged", job_id=prev_job_id)
            return True

    if not repo.claim_for_run(row["id"], last_run_at, now, row.get("config_revision")):
        # Lost the race to a concurrent sweep tick — not an error.
        return False

    owner = users_repo().get_by_id(agent["owner_user_id"])
    if owner is None:
        logger.warning(
            "agent_schedule %s: owner %s no longer exists; recording failed_enqueue",
            row["id"],
            agent["owner_user_id"],
        )
        repo.record_dispatch_result(row["id"], "failed_enqueue")
        return True

    # "agent-schedule:<schedule_id>:<floor(unix_now/60)>" — a retried sweep
    # within the same minute dedupes at the jobs table (see
    # `src.repositories.jobs.JobsRepository.enqueue`).
    idempotency_key = f"agent-schedule:{row['id']}:{int(now.timestamp() // 60)}"
    try:
        # Inside the `try` so a malformed stored schema is recorded as
        # `failed_enqueue` like any other dispatch error rather than escaping
        # after the tick has already been claimed.
        job = _enqueue_schedule_job(row, agent, owner, idempotency_key=idempotency_key)
    except Exception:
        logger.exception("agent_schedule %s: enqueue failed", row["id"])
        repo.record_dispatch_result(row["id"], "failed_enqueue")
        return True

    repo.record_dispatch_result(row["id"], "enqueued", job_id=job["id"])
    return True


@admin_router.post("/run-due")
def run_due_agent_schedules(
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Fire every enabled schedule whose cadence says it is due.

    Gated like every other scheduler-driven sweep (`require_admin` — the
    scheduler's shared-secret token resolves to a synthetic Admin-group
    user, see `app.auth.scheduler_token`). Scheduler row: `agents:run-due`
    in `services/scheduler/__main__.py`, `every 1m`, gated on
    `SCHEDULER_AGENT_SCHEDULES` (default on).
    """
    now = datetime.now(UTC)
    repo = agent_schedules_repo()
    dispatched: list[str] = []
    for row in repo.list_enabled():
        try:
            if _dispatch_if_due(row, now):
                dispatched.append(row["id"])
        except Exception:
            # Never let one bad row abort the sweep.
            logger.exception("agents:run-due — schedule %s failed; continuing sweep", row.get("id"))

    try:
        audit_repo().log(
            user_id=user.get("id"),
            action="agent_schedules.run_due.tick",
            params={"dispatched": len(dispatched)},
            result="success",
            client_kind="scheduler",
        )
    except Exception:
        logger.exception("audit_log write failed for agent_schedules.run_due.tick; continuing")

    return {"dispatched": dispatched, "count": len(dispatched)}


own_router = APIRouter(
    prefix="/api/v1/own-schedules",
    tags=["agent-schedules"],
    dependencies=[Depends(require_agent_profiles_enabled), Depends(chief_of_staff_require_enabled)],
)


class OwnScheduleListOut(BaseModel):
    data: list[dict[str, Any]]
    timezone: str


class OwnScheduleOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    schedule: str
    schedule_local: str
    timezone: str
    created: bool


class OwnRunOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    schedule_id: str
    name: str
    created: bool
    message: str


class OwnScheduleBody(BaseModel):
    schedule: str
    prompt: str
    enabled: bool = True
    timezone: str | None = None


def _own_agent(principal: tuple[str, str, str]) -> tuple[dict[str, Any], str]:
    session_id, caller_user_id, _email = principal
    session = chat_session_repo().get_session(session_id)
    agent = agents_repo().get_by_id(session.agent_id) if session is not None and session.agent_id else None
    if agent is None or agent.get("deleted_at") is not None:
        raise _err(409, "own_schedules_require_agent_session", "Only an agent's own session can read its schedules")
    if str(agent["owner_user_id"]) != str(caller_user_id):
        raise _err(403, "own_schedules_owner_only", "Only the agent's owner may run it to change its schedules")
    return agent, caller_user_id


def _own_zone(owner_user_id: str, override: str | None) -> tuple[str, Any]:
    from src.agent_tasks.when import user_timezone, zone_of
    from src.personal_agent.settings import valid_timezone

    wanted = (override or "").strip()
    if wanted:
        if not valid_timezone(wanted):
            raise _err(400, "invalid_timezone", "timezone must be an IANA time zone name")
        return wanted, zone_of(wanted)
    name = user_timezone(owner_user_id)
    return name, zone_of(name)


def shown_local(row: dict[str, Any], zone: Any, now: datetime) -> str:
    from src.agent_tasks.when import schedule_between, zone_of

    return schedule_between(row["schedule"], zone_of(row.get("timezone")), zone, now)


def cadence_moved(schedule: str, zone: str | None, held: dict[str, Any]) -> bool:
    from src.scheduler import INTERVAL_PATTERN

    if schedule != held["schedule"]:
        return True
    return not INTERVAL_PATTERN.match(" ".join(schedule.split())) and (zone or "UTC") != (held.get("timezone") or "UTC")


def view_zone(row: dict[str, Any], zone_name: str, zone: Any) -> tuple[str, Any]:
    from src.agent_tasks.when import zone_of

    own = row.get("timezone")
    if own:
        return str(own), zone_of(str(own))
    return zone_name, zone


def _own_serialize(row: dict[str, Any], zone_name: str, zone: Any, now: datetime) -> dict[str, Any]:
    name, shown = view_zone(row, zone_name, zone)
    out = _serialize(row)
    out["schedule_local"] = shown_local(row, shown, now)
    out["schedule_local_label"] = describe_schedule(out["schedule_local"]).replace(" UTC", f" {name}")
    out["timezone"] = name
    return out


@own_router.get("", response_model=OwnScheduleListOut)
def list_own_schedules(principal: tuple[str, str, str] = Depends(require_reporting_session)):
    """The schedules of the agent the calling session belongs to, for the agent itself: each row carries the stored cadence and `schedule_local` in the owner's time zone, or in the schedule's own time zone when it keeps one and the browser time zone switch is on (`timezone` names the zone of each row). Only a session of the agent's owner (`403 own_schedules_owner_only`, `409 own_schedules_require_agent_session`)."""
    agent, owner_id = _own_agent(principal)
    zone_name, zone = _own_zone(owner_id, None)
    now = datetime.now(UTC)
    rows = agent_schedules_repo().list_for_agent(agent["id"])
    return {"data": [_own_serialize(r, zone_name, zone, now) for r in rows], "timezone": zone_name}


@own_router.put("/{name}", response_model=OwnScheduleOut, responses={202: {"model": AgentSettingsChangeOut}})
def set_own_schedule(
    name: str, payload: OwnScheduleBody, principal: tuple[str, str, str] = Depends(require_posting_session)
):
    """Create or replace one schedule of the agent the calling session belongs to, by name. Clock times in `schedule` (`daily HH:MM`, a numeric cron hour) are read in the owner's time zone, or in `timezone`, and stored in UTC; `every Nm` / `every Nh` need no conversion. `400 invalid_name|invalid_schedule|invalid_prompt|invalid_timezone|schedule_limit`. Only a session of the agent's owner (`403 own_schedules_owner_only`, `409 own_schedules_require_agent_session`, `409 own_setup_requires_live_chat` from an unattended run, `409 own_settings_conflict` when it changed at the same moment). While the agent chat setup switch is on, a call outside the owner's own live turn (a scheduled, triggered or delegated run) changes nothing and answers `202` with a settings-change proposal the owner confirms (`POST /api/v1/agent-settings-changes/{change_id}/confirm`)."""
    from src.agent_tasks.when import ScheduleNotConvertible, normalized_schedule, schedule_to_utc

    from app.chat.browser_zone import chat_schedule_zone, keeps_own_zone

    agent, owner_id = _own_agent(principal)
    zone_name, zone = _own_zone(owner_id, chat_schedule_zone(payload.timezone, owner_id, principal[0], principal[2]))
    shown_name, _shown = _own_zone(owner_id, None)
    stored_zone = zone_name if keeps_own_zone(zone_name, shown_name) else None
    kept = {"timezone": stored_zone}
    now = datetime.now(UTC)
    name = _validate_name(name)
    try:
        converted = (
            normalized_schedule(payload.schedule, now) if stored_zone else schedule_to_utc(payload.schedule, zone, now)
        )
        schedule = _validate_schedule(converted)
    except ScheduleNotConvertible as exc:
        raise _err(400, "invalid_schedule", str(exc)) from exc
    prompt = _validate_prompt(payload.prompt)
    proposal = _own_schedule_proposal(
        principal[0],
        agent,
        owner_id,
        {"name": name, "schedule": schedule, "prompt": prompt, "enabled": payload.enabled, **kept},
    )
    if proposal is not None:
        return proposal
    require_live_chat(principal[0])
    repo = agent_schedules_repo()
    existing = repo.get_by_name(agent["id"], name)
    if existing is None:
        schedule_id = str(uuid.uuid4())
        _create_own_routine(
            agent["id"], schedule_id, name, schedule=schedule, prompt=prompt, enabled=payload.enabled, **kept
        )
    else:
        schedule_id = existing["id"]
        moved = cadence_moved(schedule, stored_zone, existing)
        try:
            repo.update(
                schedule_id,
                reanchor_at=now if moved else None,
                schedule=schedule,
                prompt=prompt,
                enabled=payload.enabled,
                **kept,
            )
        except ScheduleConflict as exc:
            raise _err(
                409, "own_settings_conflict", "This routine changed at the same moment; read it again and retry"
            ) from exc
    from app.chat.schedule_home import home_schedules

    home_schedules(agent, principal[0], [schedule_id])
    row = repo.get(schedule_id)
    if row is None:
        raise _err(409, "own_settings_conflict", "This routine changed at the same moment; read it again and retry")
    log_safe(
        user_id=owner_id,
        action="agent_schedules.self_set",
        resource=f"agent_schedule:{schedule_id}",
        params={"agent_id": agent["id"], "name": name, "created": existing is None},
        result="success",
    )
    return {**_own_serialize(row, zone_name, zone, now), "created": existing is None}


@own_router.delete("/{name}", status_code=204, responses={202: {"model": AgentSettingsChangeOut}})
def delete_own_schedule(name: str, principal: tuple[str, str, str] = Depends(require_posting_session)):
    """Delete one schedule of the agent the calling session belongs to, by name; `404 schedule_not_found` when there is none. Only a session of the agent's owner (`403 own_schedules_owner_only`, `409 own_schedules_require_agent_session`, `409 own_setup_requires_live_chat` from an unattended run). An owner who approves every change gets `202` with a settings-change proposal instead, and nothing is deleted until they confirm it."""
    agent, owner_id = _own_agent(principal)
    require_live_chat(principal[0])
    repo = agent_schedules_repo()
    row = repo.get_by_name(agent["id"], (name or "").strip())
    if row is None:
        raise _err(404, "schedule_not_found", "Schedule not found")
    proposal = _own_delete_proposal(principal[0], agent, owner_id, row["name"])
    if proposal is not None:
        return proposal
    try:
        repo.delete(row["id"])
    except ScheduleConflict as exc:
        raise _err(404, "schedule_not_found", "Schedule not found") from exc
    log_safe(
        user_id=owner_id,
        action="agent_schedules.self_delete",
        resource=f"agent_schedule:{row['id']}",
        params={"agent_id": agent["id"], "name": row["name"]},
        result="success",
    )
    from app.services.agent_attention_notify import resolve_schedule_attention

    resolve_schedule_attention(row["id"], "Schedule deleted")


_OWN_WORK_SCHEDULE = "daily 03:00"


class OwnRunBody(BaseModel):
    goal: str | None = None


def _require_autonomous_agent() -> None:
    from app.agent_autonomy import autonomous_agent_enabled

    if not autonomous_agent_enabled():
        raise _err(404, "autonomous_agent_disabled", "Unattended agent work is off on this instance")


def _refuse_inside_unattended_run(session_id: str) -> None:
    from src.agent_runs import UNATTENDED_TRIGGER_KINDS

    runs = agent_runs_repo()
    run_id = runs.open_run_id_for_session(session_id)
    run = runs.get(run_id) if run_id else None
    if run is not None and run.get("trigger_kind") in UNATTENDED_TRIGGER_KINDS:
        raise _err(
            409,
            "own_run_inside_unattended_run",
            "This run already works unattended; hold the work with task_continue instead of starting another run",
        )


def _own_schedule_proposal(
    session_id: str, agent: dict[str, Any], owner_id: str, item: dict[str, Any]
) -> JSONResponse | None:
    from app.api.agent_settings_changes import own_setup_proposal

    rows = [
        {
            "name": r["name"],
            "schedule": r["schedule"],
            "timezone": r.get("timezone"),
            "prompt": r["prompt"],
            "enabled": bool(r["enabled"]),
        }
        for r in agent_schedules_repo().list_for_agent(agent["id"])
        if r["name"] != item["name"]
    ]
    if len(rows) >= MAX_SCHEDULES_PER_AGENT:
        raise _err(400, "schedule_limit", f"agent already has the maximum of {MAX_SCHEDULES_PER_AGENT} schedules")
    view = own_setup_proposal(session_id, agent, owner_id, {"schedules": [*rows, item]})
    return None if view is None else JSONResponse(status_code=202, content=view)


def _own_delete_proposal(session_id: str, agent: dict[str, Any], owner_id: str, name: str) -> JSONResponse | None:
    from app.api.agent_settings_changes import own_setup_proposal

    rows = [
        {
            "name": r["name"],
            "schedule": r["schedule"],
            "timezone": r.get("timezone"),
            "prompt": r["prompt"],
            "enabled": bool(r["enabled"]),
        }
        for r in agent_schedules_repo().list_for_agent(agent["id"])
        if r["name"] != name
    ]
    view = own_setup_proposal(session_id, agent, owner_id, {"schedules": rows})
    return None if view is None else JSONResponse(status_code=202, content=view)


def require_live_chat(session_id: str) -> None:
    from src.agent_runs import UNATTENDED_TRIGGER_KINDS

    runs = agent_runs_repo()
    run_id = runs.open_run_id_for_session(session_id)
    run = runs.get(run_id) if run_id else None
    if run is not None and run.get("trigger_kind") in UNATTENDED_TRIGGER_KINDS:
        raise _err(
            409,
            "own_setup_requires_live_chat",
            "An agent changes its own setup only in its owner's live chat, never from an unattended run",
        )


def _create_own_routine(
    agent_id: str,
    schedule_id: str,
    name: str,
    *,
    schedule: str,
    prompt: str,
    enabled: bool,
    timezone: str | None = None,
) -> None:
    try:
        outcome = agent_schedules_repo().create_within_cap(
            MAX_SCHEDULES_PER_AGENT,
            id=schedule_id,
            agent_id=agent_id,
            name=name,
            schedule=schedule,
            prompt=prompt,
            enabled=enabled,
            timezone=timezone,
        )
    except sa_exc.IntegrityError as exc:
        raise _err(409, "schedule_name_taken", f"schedule name '{name}' is already in use for this agent") from exc
    if outcome == "limit":
        raise _err(400, "schedule_limit", f"agent already has the maximum of {MAX_SCHEDULES_PER_AGENT} schedules")
    if outcome == "name_taken":
        raise _err(409, "schedule_name_taken", f"schedule name '{name}' is already in use for this agent")


def _own_run_routine(agent: dict[str, Any], name: str, goal: str) -> tuple[str, bool, str | None]:
    repo = agent_schedules_repo()
    existing = repo.get_by_name(agent["id"], name)
    if not goal:
        if existing is None:
            raise _err(404, "schedule_not_found", "Schedule not found")
        return existing["id"], False, None
    prompt = _validate_prompt(goal)
    if existing is not None:
        if existing.get("enabled"):
            raise _err(
                409,
                "own_run_name_taken",
                f"'{name}' is a routine that runs on its own cadence; give the new work another name",
            )
        latest = agent_runs_repo().latest_for_trigger("schedule", existing["id"])
        if latest is not None and latest.get("status") in _IN_FLIGHT:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "run_in_progress",
                    "message": "This schedule is already running. Wait for that run to finish.",
                    "run_id": latest["id"],
                },
            )
        repo.update(existing["id"], prompt=prompt)
        return existing["id"], False, str(existing.get("prompt") or "")
    schedule_id = str(uuid.uuid4())
    _create_own_routine(agent["id"], schedule_id, name, schedule=_OWN_WORK_SCHEDULE, prompt=prompt, enabled=False)
    return schedule_id, True, None


@own_router.post(
    "/{name}/runs", status_code=202, response_model=OwnRunOut, dependencies=[Depends(_require_autonomous_agent)]
)
def run_own_schedule(
    name: str, payload: OwnRunBody, principal: tuple[str, str, str] = Depends(require_posting_session)
):
    """Start unattended work of the agent the calling session belongs to, now. With `goal`, the routine `name` is created paused (or a paused one gets the goal as its prompt) and runs once at once, like Run now and as the owner; without `goal`, an existing routine of that name runs as it is. The run then works on its own: it holds a task (`task_continue`), waits (`task_wait`) and delivers to the owner's conversation. Only from a live chat of the agent's owner (`403 own_schedules_owner_only`, `409 own_schedules_require_agent_session`, `409 own_run_inside_unattended_run`). `409 own_run_name_taken` when `goal` names a routine that runs on its own cadence, `409 run_in_progress` while that routine's last run is still going, `404 schedule_not_found`, `400 invalid_name|invalid_prompt|schedule_limit`, `404 autonomous_agent_disabled` while the switch is off."""
    session_id, caller_user_id, caller_email = principal
    agent, _owner_id = _own_agent(principal)
    _refuse_inside_unattended_run(session_id)
    name = _validate_name(name)
    schedule_id, created, previous_prompt = _own_run_routine(agent, name, (payload.goal or "").strip())
    row = agent_schedules_repo().get(schedule_id)
    assert row is not None
    try:
        started = _start_manual_run(row, agent, {"id": caller_user_id, "email": caller_email})
    except HTTPException:
        if previous_prompt is not None:
            agent_schedules_repo().update(schedule_id, prompt=previous_prompt)
        raise
    log_safe(
        user_id=caller_user_id,
        action="agent_schedules.self_run",
        resource=f"agent_schedule:{schedule_id}",
        params={"agent_id": agent["id"], "name": name, "created": created, **started},
        result="success",
    )
    return {
        **started,
        "schedule_id": schedule_id,
        "name": name,
        "created": created,
        "message": (
            f"The work started as an unattended run of your paused routine '{name}'. Stop now and tell your owner "
            "in one line that you are on it; that run holds the task, waits when it has to and reports to their "
            "conversation."
        ),
    }
