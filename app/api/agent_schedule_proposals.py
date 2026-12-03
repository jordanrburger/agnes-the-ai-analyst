from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from app.agent_autonomy import autonomous_agent_enabled
from app.api.agent_schedules import (
    MAX_SCHEDULES_PER_AGENT,
    ScheduleOut,
    _serialize,
    _validate_timezone,
    validate_schedule_terms,
)
from app.api.agent_topics import require_posting_session, require_reporting_session
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import require_human_credential, require_session_token
from app.services.chat_connections import agent_display_name
from app.chat.schedule_tools import (
    APP_GRANT_PREFIX,
    MAX_SCHEDULE_APPS,
    MAX_SCHEDULE_TOOLS,
    ScheduleTools,
    check_schedule_tools,
    clean_apps,
    needs_apps,
)
from src.audit_helpers import log_safe
from src.human_turn import HumanTurnRefused, verified_human_turn
from src.repositories import (
    agent_runs_repo,
    agent_schedule_proposals_repo,
    agent_schedules_repo,
    agents_repo,
    chat_session_repo,
    users_repo,
)
from src.repositories.agent_schedule_proposals_pg import ProposalRefusal
from src.scheduler import describe_schedule, next_due_at, resolve_zone

router = APIRouter(
    prefix="/api/v1",
    tags=["agent-schedule-proposals"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)

PROPOSAL_TTL = timedelta(hours=24)
MAX_PENDING_PER_AGENT = 5
NEXT_RUNS_SHOWN = 3
RECENT_PROPOSALS_SHOWN = 10
WEB_SURFACES = frozenset({"web"})
TERM_FIELDS = ("name", "schedule", "timezone", "prompt")
AUDIT_ACTION = {
    "create": "agent_schedules.create",
    "update": "agent_schedules.update",
    "pause": "agent_schedules.update",
    "resume": "agent_schedules.update",
    "delete": "agent_schedules.delete",
}
INVERSE_ACTION = {"create": "delete", "update": "update", "pause": "resume", "resume": "pause", "delete": "create"}

_MESSAGES = {
    "not_your_agent": "Only the owner of an agent can ask it to propose a schedule, in their own chat with it.",
    "human_turn_required": (
        "A schedule can be proposed only while the owner is typing to the agent in a web chat, "
        "not from a scheduled, triggered, delegated or API run."
    ),
    "agent_not_found": "This agent is not available.",
    "default_agent": "A default agent cannot have schedules.",
    "agent_is_draft": "This agent is still a draft. Mark it ready first, then ask again.",
    "agent_paused": "This agent is paused. Resume it first, then ask again.",
    "too_many_pending_proposals": (
        f"There are already {MAX_PENDING_PER_AGENT} schedule proposals waiting for the owner. "
        "Ask them to confirm or decline those first."
    ),
    "proposal_not_found": "Schedule proposal not found.",
    "proposal_expired": "This proposal has expired. Ask the agent to propose the schedule again.",
    "proposal_declined": "This proposal was declined.",
    "proposal_already_applied": "This proposal was already confirmed.",
    "proposal_superseded": "A newer proposal replaced this one. Use the newer card.",
    "schedule_limit": f"The agent already has the maximum of {MAX_SCHEDULES_PER_AGENT} schedules.",
    "schedule_name_taken": (
        "Another schedule of this agent already has this name. Decline this card and ask the agent for a different name."
    ),
    "schedule_name_exists": (
        "A schedule with this name already exists. Do not create it again: propose an update of the existing "
        "schedule with its schedule_id."
    ),
    "schedule_changed": (
        "This schedule changed after the agent made this proposal, so nothing was applied. "
        "Ask the agent again and it will propose the change on the current version."
    ),
    "schedule_not_found": "This agent has no schedule with that id. List the schedules first.",
    "schedule_id_required": "Changing, pausing, resuming or deleting a schedule needs its schedule_id from the list.",
    "no_change": "The proposal would not change anything about this schedule.",
    "schedule_already_paused": "This schedule is already paused.",
    "schedule_not_paused": "This schedule is not paused.",
    "schedule_management_disabled": "Changing existing schedules from chat is not available on this instance.",
    "timezone_lookup_failed": "The owner's time zone could not be read. Try again in a moment.",
    "proposal_not_undoable": "Only a change that was applied can be undone.",
    "tools_required": (
        "List in `tools` every connected-service and built-in tool the schedule's runs will call, by the exact name in your "
        "tool list (an empty list when it calls none). The schedule runs when nobody is watching, so each tool is "
        "checked now and approved for those runs when the schedule is saved."
    ),
    "schedule_tools_blocked": (
        "This schedule would fail when nobody is watching: some of its tools cannot run then. `tools` names each "
        "one with the reason and what fixes it. Tell the person, resolve it with them (connect, sign in, ask an "
        "admin) or leave that step out of the schedule's prompt, then propose it again. Nothing was saved."
    ),
    "apps_required": (
        "A schedule that calls `data_app_table_append` must name in `apps` the slug of every hosted data app whose "
        "tables its runs append to. The schedule runs when nobody is watching, so each app is checked now and the "
        "agent is allowed to write to its tables when the schedule is saved."
    ),
    "apps_without_tool": (
        "`apps` names the data apps a schedule appends rows to, so it goes with `data_app_table_append` in `tools`. "
        "Add the tool, or leave `apps` out."
    ),
    "tools_check_failed": "The schedule's tools could not be checked right now, so nothing was saved. Try again.",
    "schedule_tools_changed": (
        "The tools this schedule needs changed after the agent proposed it, so nothing was applied. "
        "Ask the agent again and it will propose the schedule with what its runs need now."
    ),
}

_CONFIRM_MESSAGES = {
    "schedule_tools_blocked": (
        "Nothing was applied: this schedule's runs can no longer use a tool they need. Fix what is named below, "
        "then ask the agent to propose the schedule again."
    ),
}

_UNDO_MESSAGES = {
    "schedule_changed": (
        "This schedule changed after the change was applied, so Undo changed nothing. "
        "Change the schedule on the agent's page instead."
    ),
    "schedule_name_taken": (
        "Another schedule of this agent now has this name, so Undo changed nothing. Rename one of them first."
    ),
    "schedule_limit": (
        f"The agent already has the maximum of {MAX_SCHEDULES_PER_AGENT} schedules, so the deleted one "
        "could not be brought back."
    ),
}


def _err(status: int, code: str, message: str | None = None, **extra: Any) -> HTTPException:
    return HTTPException(
        status_code=status, detail={"code": code, "message": message or _MESSAGES.get(code, code), **extra}
    )


def _refusal(exc: ProposalRefusal, messages: dict[str, str] | None = None) -> HTTPException:
    return _err(exc.status, exc.code, (messages or {}).get(exc.code))


class ProposeScheduleRequest(BaseModel):
    action: Literal["create", "update", "pause", "resume", "delete"] = "create"
    schedule_id: str | None = None
    name: str | None = None
    schedule: str | None = None
    prompt: str | None = None
    timezone: str | None = None
    tools: list[str] | None = Field(default=None, max_length=MAX_SCHEDULE_TOOLS)
    apps: list[str] | None = Field(
        default=None,
        max_length=MAX_SCHEDULE_APPS,
        description="Slugs of the hosted data apps whose tables the schedule's runs append to; required with `data_app_table_append` in `tools`.",
    )


class ScheduleToolOut(BaseModel):
    key: str
    name: str
    source: str
    mutating: bool
    standing: bool = False
    implied: bool = False


class ScheduleTermsOut(BaseModel):
    name: str
    schedule: str
    schedule_label: str | None = None
    timezone: str
    prompt: str
    enabled: bool = True


class ScheduleProposalOut(BaseModel):
    id: str
    agent_id: str
    agent_name: str | None = None
    agent_slug: str | None = None
    action: str = "create"
    name: str
    schedule: str
    schedule_label: str | None = None
    timezone: str
    prompt: str
    status: str
    schedule_id: str | None = None
    target_schedule_id: str | None = None
    before: ScheduleTermsOut | None = None
    after: ScheduleTermsOut | None = None
    changed_fields: list[str] = []
    stale: bool = False
    session_id: str | None = None
    created_at: str
    expires_at: str
    decided_at: str | None = None
    applied_in_turn: bool = False
    undoable: bool = False
    undone_at: str | None = None
    next_runs: list[str] = []
    confirm_url: str | None = None
    tools: list[ScheduleToolOut] = []
    tools_granted: list[str] = []


class ConfirmScheduleProposalOut(BaseModel):
    proposal: ScheduleProposalOut
    schedule: ScheduleOut | None = None
    applied: bool


class UndoScheduleProposalOut(BaseModel):
    proposal: ScheduleProposalOut
    schedule: ScheduleOut | None = None
    undone: bool


class ScheduleLastRunOut(BaseModel):
    run_id: str
    status: str
    report_kind: str | None = None
    headline: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    needs_attention: bool = False
    attention_reason: str | None = None
    content_withheld: bool = False


class AgentScheduleListItemOut(BaseModel):
    id: str
    name: str
    schedule: str
    schedule_label: str | None = None
    timezone: str
    prompt: str
    enabled: bool
    next_run_at: str | None = None
    next_run_local: str | None = None
    last_run_at: str | None = None
    last_status: str | None = None
    last_run: ScheduleLastRunOut | None = None


class AgentScheduleListOut(BaseModel):
    agent_id: str
    agent_name: str | None = None
    owner_timezone: str
    schedules: list[AgentScheduleListItemOut]
    proposals: list[ScheduleProposalOut]


def confirm_link(proposal_id: str) -> str:
    from app.auth.public_url import pinned_public_base_url, shareable_origin

    path = f"/agents/schedule-proposals/{proposal_id}"
    origin = shareable_origin() or pinned_public_base_url()
    return f"{origin.rstrip('/')}{path}" if origin else path


def _snapshot(schedule_row: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": schedule_row["name"],
        "schedule": schedule_row["schedule"],
        "timezone": schedule_row.get("timezone") or "UTC",
        "prompt": schedule_row["prompt"],
        "enabled": bool(schedule_row["enabled"]),
    }


def _terms_view(terms: dict[str, Any]) -> dict[str, Any]:
    return {**terms, "schedule_label": describe_schedule(terms["schedule"], terms["timezone"])}


def _after_terms(row: dict[str, Any]) -> dict[str, Any] | None:
    action = row["action"]
    if action == "delete":
        return None
    before = row.get("before") or {}
    if action == "pause":
        enabled = False
    elif action == "resume":
        enabled = True
    elif action == "update":
        enabled = bool(before.get("enabled", True))
    else:
        enabled = True
    return {
        "name": row["name"],
        "schedule": row["schedule"],
        "timezone": row["timezone"],
        "prompt": row["prompt"],
        "enabled": enabled,
    }


def _changed_fields(row: dict[str, Any], after: dict[str, Any] | None) -> list[str]:
    before = row.get("before")
    if row["action"] in ("pause", "resume"):
        return ["enabled"]
    if row["action"] != "update" or before is None or after is None:
        return []
    return [field for field in TERM_FIELDS if before.get(field) != after.get(field)]


def _upcoming(schedule: str, timezone: str | None, anchor: datetime | None, now: datetime) -> list[datetime]:
    runs: list[datetime] = []
    last = (anchor or now).isoformat()
    for _ in range(NEXT_RUNS_SHOWN):
        following = next_due_at(schedule, last, now=now, tz=timezone)
        if following is None:
            break
        moment = following.astimezone(UTC)
        runs.append(moment)
        last = moment.isoformat()
        now = max(now, moment)
    return runs


def _next_runs(row: dict[str, Any], target: dict[str, Any] | None, after: dict[str, Any] | None) -> list[datetime]:
    now = datetime.now(UTC)
    if row["status"] == "applied":
        if target is None or not target.get("enabled"):
            return []
        return _upcoming(target["schedule"], target.get("timezone") or "UTC", target.get("last_run_at"), now)
    if row["status"] != "pending" or after is None or not after["enabled"]:
        return []
    anchor: datetime | None = None
    if row["action"] == "update" and target is not None:
        before = row.get("before") or {}
        cadence_changed = before.get("schedule") != after["schedule"] or before.get("timezone") != after["timezone"]
        anchor = None if cadence_changed else target.get("last_run_at")
    return _upcoming(after["schedule"], after["timezone"], anchor, now)


def _is_stale(row: dict[str, Any], target: dict[str, Any] | None) -> bool:
    if row["status"] != "pending" or row["action"] == "create":
        return False
    return target is None or target.get("config_revision") != row.get("expected_revision")


def _undoable(row: dict[str, Any], target: dict[str, Any] | None) -> bool:
    if row["status"] != "applied" or row.get("applied_revision") is None or not autonomous_agent_enabled():
        return False
    if row["action"] == "delete":
        return True
    return target is not None and target.get("config_revision") == row["applied_revision"]


def _live_target(row: dict[str, Any]) -> dict[str, Any] | None:
    if row["status"] == "pending" and row.get("target_schedule_id"):
        return agent_schedules_repo().get(row["target_schedule_id"])
    if row["status"] == "applied" and row["action"] != "delete" and row.get("schedule_id"):
        return agent_schedules_repo().get(row["schedule_id"])
    return None


def _view(row: dict[str, Any], agent: dict[str, Any] | None = None) -> dict[str, Any]:
    target = _live_target(row)
    after = _after_terms(row)
    stale = _is_stale(row, target)
    upcoming = [] if stale else _next_runs(row, target, after)
    agent = agent if agent is not None else (agents_repo().get_by_id(row["agent_id"]) or {})
    return {
        "id": row["id"],
        "agent_id": row["agent_id"],
        "agent_name": agent_display_name(agent),
        "agent_slug": agent.get("slug"),
        "action": row["action"],
        "name": row["name"],
        "schedule": row["schedule"],
        "schedule_label": describe_schedule(row["schedule"], row["timezone"]),
        "timezone": row["timezone"],
        "prompt": row["prompt"],
        "status": row["status"],
        "schedule_id": row["schedule_id"],
        "target_schedule_id": row.get("target_schedule_id"),
        "before": _terms_view(row["before"]) if row.get("before") else None,
        "after": _terms_view(after) if after else None,
        "changed_fields": _changed_fields(row, after),
        "stale": stale,
        "session_id": row.get("session_id"),
        "created_at": row["created_at"].isoformat(),
        "expires_at": row["expires_at"].isoformat(),
        "decided_at": row["decided_at"].isoformat() if row["decided_at"] else None,
        "applied_in_turn": bool(row.get("applied_in_turn")),
        "undoable": _undoable(row, target),
        "undone_at": row["undone_at"].isoformat() if row.get("undone_at") else None,
        "next_runs": [moment.isoformat() for moment in upcoming],
        "confirm_url": confirm_link(row["id"]) if row["status"] == "pending" else None,
        "tools": row.get("tool_grants") or [],
        "tools_granted": row.get("granted_keys") or [],
    }


def _owner_timezone(owner_user_id: str) -> str:
    from src.personal_agent.settings import instance_timezone, user_timezone

    try:
        own = user_timezone(owner_user_id)
    except SQLAlchemyError:
        raise _err(503, "timezone_lookup_failed") from None
    return own or instance_timezone()


def _resolve_timezone(explicit: str | None, owner_user_id: str) -> str:
    if explicit is not None and explicit.strip():
        return str(_validate_timezone(explicit))
    return _owner_timezone(owner_user_id)


def _audit(action: str, owner_id: str, proposal: dict[str, Any], extra: dict[str, Any] | None = None) -> None:
    log_safe(
        user_id=owner_id,
        action=action,
        resource=f"agent_schedule_proposal:{proposal['id']}",
        params={
            "agent_id": proposal["agent_id"],
            "session_id": proposal["session_id"],
            "proposal_id": proposal["id"],
            "timezone": proposal["timezone"],
            "proposal_action": proposal["action"],
            **(extra or {}),
        },
        result="success",
        client_kind="agent",
    )


def _admit(principal: tuple[str, str, str], action: str) -> tuple[str, str, dict[str, Any]]:
    session_id, caller_user_id, _email = principal
    owner = users_repo().get_by_id(caller_user_id)
    session = chat_session_repo().get_session(session_id)
    agent_id = str(getattr(session, "agent_id", None) or "")
    agent = agents_repo().get_by_id(agent_id) if agent_id else None
    if owner is None or agent is None or agent.get("deleted_at") is not None:
        raise _err(403, "not_your_agent")
    if str(agent.get("owner_user_id")) != str(caller_user_id):
        raise _err(403, "not_your_agent")
    try:
        verified_human_turn(owner, session_id, agent_id, WEB_SURFACES)
    except HumanTurnRefused as exc:
        raise _err(403, exc.code) from exc
    if action != "create" and not autonomous_agent_enabled():
        raise _err(409, "schedule_management_disabled")
    from app.chat.schedule_home import reports_in_chat

    blocked = agent_schedule_proposals_repo().agent_block_reason(
        agent_id, str(caller_user_id), action, default_allowed=reports_in_chat(agent)
    )
    if blocked is not None:
        raise _err(404 if blocked == "agent_not_found" else 409, blocked)
    return session_id, agent_id, agent


def _existing_terms(schedule_row: dict[str, Any]) -> dict[str, Any]:
    return {"schedule_id": schedule_row["id"], **_terms_view(_snapshot(schedule_row))}


def _name_exists(agent_id: str, name: str, except_id: str | None) -> HTTPException | None:
    existing = agent_schedules_repo().get_by_name(agent_id, name)
    if existing is None or existing["id"] == except_id:
        return None
    return _err(409, "schedule_name_exists", existing=_existing_terms(existing))


def _plan(body: ProposeScheduleRequest, agent_id: str, owner_id: str) -> dict[str, Any]:
    action = body.action
    if action == "create":
        terms = validate_schedule_terms(body.name or "", body.schedule or "", body.prompt or "", None)
        clash = _name_exists(agent_id, terms["name"], None)
        if clash is not None:
            raise clash
        return {
            "name": terms["name"],
            "schedule": terms["schedule"],
            "timezone": _resolve_timezone(body.timezone, owner_id),
            "prompt": terms["prompt"],
        }
    if not body.schedule_id:
        raise _err(400, "schedule_id_required")
    target = agent_schedules_repo().get(body.schedule_id)
    if target is None or target["agent_id"] != agent_id:
        raise _err(404, "schedule_not_found")
    current = _snapshot(target)
    if action == "pause" and not current["enabled"]:
        raise _err(409, "schedule_already_paused")
    if action == "resume" and current["enabled"]:
        raise _err(409, "schedule_not_paused")
    terms = dict(current)
    if action == "update":
        merged = validate_schedule_terms(
            body.name if body.name is not None else current["name"],
            body.schedule if body.schedule is not None else current["schedule"],
            body.prompt if body.prompt is not None else current["prompt"],
            body.timezone if body.timezone is not None and body.timezone.strip() else current["timezone"],
        )
        terms.update(
            name=merged["name"], schedule=merged["schedule"], prompt=merged["prompt"], timezone=merged["timezone"]
        )
        if body.tools is None and all(terms[field] == current[field] for field in TERM_FIELDS):
            raise _err(409, "no_change")
        clash = _name_exists(agent_id, terms["name"], target["id"])
        if clash is not None:
            raise clash
    return {
        "name": terms["name"],
        "schedule": terms["schedule"],
        "timezone": terms["timezone"],
        "prompt": terms["prompt"],
        "target_schedule_id": target["id"],
        "expected_revision": int(target.get("config_revision") or 1),
        "before": current,
    }


def _checked_tools(
    agent: dict[str, Any],
    owner_id: str,
    names: list[str],
    messages: dict[str, str] | None = None,
    apps: list[str] | None = None,
) -> ScheduleTools:
    checked = check_schedule_tools(agent, owner_id, names, apps)
    if checked.unchecked:
        raise _err(503, "tools_check_failed")
    if checked.blockers:
        message = (messages or {}).get("schedule_tools_blocked")
        raise _err(409, "schedule_tools_blocked", message, tools=checked.blockers)
    return checked


def _schedule_tools(body: ProposeScheduleRequest, agent: dict[str, Any], owner_id: str) -> dict[str, Any]:
    if body.action in ("pause", "resume", "delete"):
        return {}
    if body.tools is None:
        if body.action == "create":
            raise _err(400, "tools_required")
        if body.apps:
            raise _err(400, "apps_without_tool")
        return {}
    apps = clean_apps(body.apps)
    if apps and not needs_apps(body.tools):
        raise _err(400, "apps_without_tool")
    if needs_apps(body.tools) and not apps:
        raise _err(400, "apps_required")
    checked = _checked_tools(agent, owner_id, body.tools, apps=apps)
    return {"tool_names": checked.names, "tool_grants": checked.grants, "tool_apps": checked.apps}


def _recheck_tools(
    proposal: dict[str, Any], agent: dict[str, Any] | None, owner_id: str
) -> list[dict[str, Any]] | None:
    names = proposal.get("tool_names")
    if proposal["status"] != "pending" or names is None or agent is None:
        return None

    def added(grants: list[dict[str, Any]]) -> set[str]:
        return {str(grant["key"]) for grant in grants if not grant.get("standing") and not grant.get("implied")}

    shown = list(proposal.get("tool_grants") or [])
    read_sources = {grant.get("source_id") for grant in shown if grant.get("implied")}
    fresh = [
        grant
        for grant in _checked_tools(
            agent, owner_id, list(names), _CONFIRM_MESSAGES, apps=list(proposal.get("tool_apps") or [])
        ).grants
        if not grant.get("implied") or grant.get("source_id") in read_sources
    ]
    if not added(fresh) <= added(shown):
        raise _err(409, "schedule_tools_changed")
    return fresh


def _adds_grants(planned: dict[str, Any]) -> bool:
    return any(not grant.get("standing") for grant in planned.get("tool_grants") or [])


def _applies_at_once(owner_id: str, agent_id: str) -> bool:
    from app.api.agent_settings_level import level_for
    from app.chat import approval_level

    if not autonomous_agent_enabled():
        return False
    owner = users_repo().get_by_id(owner_id)
    if owner is None:
        return False
    return level_for(dict(owner), agent_id) in (approval_level.EVERYTHING, approval_level.EXCEPT_CRITICAL)


def _audit_app_writers(row: dict[str, Any], user_id: str, keys: list[str]) -> None:
    slugs = {
        str(grant["key"]): str(grant["name"])
        for grant in row.get("tool_grants") or []
        if str(grant["key"]).startswith(APP_GRANT_PREFIX)
    }
    for key in keys:
        log_safe(
            user_id=user_id,
            action="data_app.agent_access_set",
            resource=f"data_app:{slugs.get(key, key[len(APP_GRANT_PREFIX) :])}",
            params={
                "append_agents_added": 1,
                "agent_id": row["agent_id"],
                "via": "schedule_proposal",
                "proposal_id": row["id"],
            },
            result="success",
        )


def _settle_applied(agent: dict[str, Any] | None, row: dict[str, Any], user_id: str, extra: dict[str, Any]) -> None:
    from app.chat.schedule_home import home_schedules

    if agent is not None and row["action"] != "delete" and row["schedule_id"]:
        home_schedules(agent, row.get("session_id"), [str(row["schedule_id"])])
    granted = list(row.get("granted_keys") or [])
    approvals = [key for key in granted if not key.startswith(APP_GRANT_PREFIX)]
    if approvals:
        log_safe(
            user_id=user_id,
            action="agent.tool_approvals.update",
            resource=f"agent:{row['agent_id']}",
            params={
                "agent_id": row["agent_id"],
                "added": approvals,
                "removed": [],
                "proposal_id": row["id"],
                "schedule_id": row["schedule_id"],
            },
        )
    _audit_app_writers(row, user_id, [key for key in granted if key.startswith(APP_GRANT_PREFIX)])
    if row["action"] == "delete" and row["schedule_id"]:
        from app.services.agent_attention_notify import resolve_schedule_attention

        resolve_schedule_attention(str(row["schedule_id"]), "Schedule deleted")
    _audit(
        AUDIT_ACTION[row["action"]],
        user_id,
        row,
        {"created_via": "agent_proposal", "schedule_id": row["schedule_id"], "name": row["name"], **extra},
    )


def _apply_in_turn(
    action: str, planned: dict[str, Any], agent: dict[str, Any], owner_id: str, session_id: str
) -> dict[str, Any]:
    from app.chat.schedule_home import reports_in_chat

    try:
        row = agent_schedule_proposals_repo().create_applied(
            id=str(uuid.uuid4()),
            agent_id=str(agent["id"]),
            owner_user_id=owner_id,
            session_id=session_id,
            expires_at=datetime.now(UTC) + PROPOSAL_TTL,
            cap=MAX_SCHEDULES_PER_AGENT,
            schedule_id=str(uuid.uuid4()),
            default_allowed=reports_in_chat(agent),
            action=action,
            **planned,
        )
    except ProposalRefusal as exc:
        raise _refusal(exc) from exc
    _audit(
        "agent_schedule_proposals.create",
        owner_id,
        row,
        {"name": row["name"], "target_schedule_id": row.get("target_schedule_id"), "applied": True},
    )
    _settle_applied(agent, row, owner_id, {"applied_by": "live_turn"})
    return _view(row, agent)


@router.post("/agent-schedule-proposals", response_model=ScheduleProposalOut, status_code=201)
def propose_schedule(
    body: ProposeScheduleRequest,
    principal: tuple[str, str, str] = Depends(require_posting_session),
) -> dict:
    """Record a change to this agent's schedules that the agent proposes for its owner, from inside the owner's live web chat: `action` is `create` (default; needs `name`, `schedule`, `prompt`), `update` (needs `schedule_id` and at least one of `name`, `schedule`, `prompt`, `timezone`, `tools`), `pause`, `resume` or `delete` (each needs `schedule_id`). When the owner's approval level for this agent is Everything or Everything except critical (and the autonomous agent switch is on), the change is applied at once in the same transaction and the answer has `status: "applied"`, `applied_in_turn: true` and `undoable: true`: the chat shows it with Undo (`POST /api/v1/schedule-proposals/{id}/undo`), unless the change adds an approval or a data app write permission the agent does not hold yet: that always waits for the owner's button, whatever the level. Otherwise (Always ask, or new grants) the answer has `status: "pending"` and nothing changes until the owner presses the action button on the card in the chat or on the page at `confirm_url`. The agent and the owner come from the session, never from the body. A new schedule's time zone is the one given, else the owner's, else the instance default; an update keeps the schedule's own time zone unless one is given. `403 not_your_agent` for anyone but the agent's owner, `403 human_turn_required` for a scheduled, triggered, delegated, API or channel run, `409 agent_is_draft` / `agent_paused` / `default_agent` (a paused agent can still have schedules paused or deleted; a default agent is refused only where its chat cannot show scheduled runs, and a schedule confirmed from a default agent's chat reports its runs into that chat), `409 schedule_name_exists` (with the existing schedule's id and terms: propose an `update` of it), `409 no_change`, `409 schedule_already_paused` / `schedule_not_paused`, `409 schedule_management_disabled` (only `create` is allowed while the autonomous agent switch is off), `404 schedule_not_found`, `429 too_many_pending_proposals`. A `create` needs `tools`, and an `update` may give it (an `update` that gives only `tools` keeps the terms and settles the schedule's approvals): every connected-service and built-in tool the schedule's runs call, by its exact name (an empty list when it calls none). Each is checked the way a run nobody watches sees it; a tool that would ask is listed in the answer's `tools` and approved for the agent's unattended runs when the change is applied (`tools_granted` names the approvals that were new, and a tool an approval the agent already holds covers is listed with `standing: true` and adds nothing; Undo reverses the schedule change and keeps the approvals, which the owner manages in the agent's unattended approvals). `400 tools_required` without `tools` on a create, `409 schedule_tools_blocked` with `tools` (each `name`, `source`, `code`, `message`, `remedy`) when a tool can never run unattended (an action that always asks a person, a missing sign-in, no grant, a tool outside the agent's connections, a name two connections share, a tool that works only in a live chat, an unknown name), and `503 tools_check_failed`; nothing is recorded then. A schedule whose runs append rows to hosted data apps lists `data_app_table_append` in `tools` and names the apps' slugs in `apps` (`400 apps_required` without them, `400 apps_without_tool` for `apps` without the tool). Each app is checked as the owner (a published hosted app, agent access to data apps on, the owner able to edit it; else `409 schedule_tools_blocked` with `app_not_found`, `app_switch_off` or `app_not_editable`) and listed in the answer's `tools` as a data app (`key` `app_append:<app id>`); applying the change adds the agent to each app's write list (`standing: true` when it is already there, `tools_granted` names the ones added), which Undo keeps. An applied change can also be refused with `400 schedule_limit`, `409 schedule_name_taken`, `409 schedule_changed` or `409 schedule_tools_changed` (an approval it relies on was removed meanwhile), and then nothing was recorded. A newer proposal for the same schedule replaces older pending ones; sending the same proposal again within two minutes returns the pending one."""
    from app.chat.browser_zone import chat_schedule_zone

    caller_user_id = principal[1]
    session_id, agent_id, agent = _admit(principal, body.action)
    if body.action == "create":
        zone = chat_schedule_zone(body.timezone, str(caller_user_id), session_id, principal[2])
        body = body if zone == body.timezone else body.model_copy(update={"timezone": zone})
    planned = _plan(body, agent_id, str(caller_user_id))
    planned.update(_schedule_tools(body, agent, str(caller_user_id)))
    if not _adds_grants(planned) and _applies_at_once(str(caller_user_id), agent_id):
        return _apply_in_turn(body.action, planned, agent, str(caller_user_id), session_id)
    try:
        row, reused = agent_schedule_proposals_repo().create(
            id=str(uuid.uuid4()),
            agent_id=agent_id,
            owner_user_id=str(caller_user_id),
            session_id=session_id,
            expires_at=datetime.now(UTC) + PROPOSAL_TTL,
            max_pending=MAX_PENDING_PER_AGENT,
            action=body.action,
            **planned,
        )
    except ProposalRefusal as exc:
        raise _refusal(exc) from exc
    if not reused:
        _audit(
            "agent_schedule_proposals.create",
            str(caller_user_id),
            row,
            {"name": row["name"], "target_schedule_id": row.get("target_schedule_id")},
        )
    return _view(row, agent)


@router.get("/agent-schedule-proposals/schedules", response_model=AgentScheduleListOut)
def list_agent_schedules(principal: tuple[str, str, str] = Depends(require_reporting_session)) -> dict:
    """This agent's own schedules (id, name, cadence, time zone, prompt, paused or not, next and last run) with `last_run`, the newest run the schedule started (`run_id`, `status`, `report_kind`, `headline`, `started_at`, `finished_at`, `needs_attention`, `attention_reason`, `content_withheld`; null before its first run; the report and attention text are withheld, `content_withheld` true, for a run that did not run as the current owner, such as one from before the agent changed hands), and its recent schedule proposals with their state (`pending`, `applied`, `declined`, `expired`, `superseded`, `undone`), for the agent to read before it proposes any change, so it uses the real `schedule_id`. Admitted exactly like `POST /api/v1/agent-schedule-proposals`: the agent's owner in an open turn of their own web chat; `409 schedule_management_disabled` while the autonomous agent switch is off. `last_status` says only whether the scheduler handed the last tick to the queue (`enqueued`, `backlogged`) or could not; how that run went is `last_run`."""
    caller_user_id = str(principal[1])
    _session_id, agent_id, agent = _admit(principal, "list")
    owner_tz = _owner_timezone(caller_user_id)
    now = datetime.now(UTC)
    items = []
    rows = agent_schedules_repo().list_for_agent(agent_id)
    last_runs = agent_runs_repo().latest_for_triggers("schedule", [str(row["id"]) for row in rows])
    provenance_cache: dict[str, str | None] = {}
    for row in rows:
        timezone = row.get("timezone") or "UTC"
        upcoming = (
            next_due_at(
                row["schedule"],
                row["last_run_at"].isoformat() if row.get("last_run_at") else None,
                now=now,
                tz=timezone,
            )
            if row["enabled"]
            else None
        )
        local = None
        if upcoming is not None:
            zone = resolve_zone(owner_tz)
            local = upcoming.astimezone(zone).isoformat() if zone is not None else upcoming.astimezone(UTC).isoformat()
        items.append(
            {
                "id": row["id"],
                "name": row["name"],
                "schedule": row["schedule"],
                "schedule_label": describe_schedule(row["schedule"], timezone),
                "timezone": timezone,
                "prompt": row["prompt"],
                "enabled": bool(row["enabled"]),
                "next_run_at": upcoming.astimezone(UTC).isoformat() if upcoming is not None else None,
                "next_run_local": local,
                "last_run_at": row["last_run_at"].isoformat() if row.get("last_run_at") else None,
                "last_status": row.get("last_status"),
                "last_run": _last_run_view(last_runs.get(str(row["id"])), agent, provenance_cache),
            }
        )
    proposals = agent_schedule_proposals_repo().list_recent(agent_id, caller_user_id, RECENT_PROPOSALS_SHOWN)
    return {
        "agent_id": agent_id,
        "agent_name": agent_display_name(agent),
        "owner_timezone": owner_tz,
        "schedules": items,
        "proposals": [_view(p, agent) for p in proposals],
    }


def _last_run_view(
    run: dict[str, Any] | None, agent: dict[str, Any], cache: dict[str, str | None]
) -> dict[str, Any] | None:
    if run is None:
        return None
    from app.agent_run_access import ran_as_owner
    from src.agent_runs import needs_attention, run_report

    readable = ran_as_owner(run, agent, cache)
    report_kind, headline = run_report(run) if readable else (None, None)
    return {
        "run_id": str(run["id"]),
        "status": str(run["status"]),
        "report_kind": report_kind,
        "headline": headline,
        "started_at": run["started_at"].isoformat() if run.get("started_at") else None,
        "finished_at": run["finished_at"].isoformat() if run.get("finished_at") else None,
        "needs_attention": needs_attention(run),
        "attention_reason": run.get("attention_reason") if readable else None,
        "content_withheld": not readable,
    }


def owned_proposal(proposal_id: str, user_id: str) -> dict[str, Any] | None:
    row = agent_schedule_proposals_repo().get(proposal_id)
    if row is None or str(row["owner_user_id"]) != str(user_id):
        return None
    agent = agents_repo().get_by_id(str(row["agent_id"]))
    if agent is None or agent.get("deleted_at") is not None or str(agent.get("owner_user_id")) != str(user_id):
        return None
    return row


def _owned(proposal_id: str, user: dict) -> dict[str, Any]:
    row = owned_proposal(proposal_id, str(user["id"]))
    if row is None:
        raise _err(404, "proposal_not_found")
    return row


@router.get("/schedule-proposals/{proposal_id}", response_model=ScheduleProposalOut)
def get_schedule_proposal(proposal_id: str, user: dict = Depends(require_human_credential)) -> dict:
    """One schedule proposal an agent made for the caller: its `action` (`create`, `update`, `pause`, `resume`, `delete`), the exact terms before and after, the next run times after the change in its time zone, whether the schedule `stale`d since the proposal and its state (`pending`, `applied`, `declined`, `expired`, `superseded` or `undone`), whether it was applied at once in the owner's turn (`applied_in_turn`) and whether Undo can still apply (`undoable`). Anyone but the owner gets `404 proposal_not_found`."""
    return _view(_owned(proposal_id, user))


@router.post(
    "/schedule-proposals/{proposal_id}/confirm",
    response_model=ConfirmScheduleProposalOut,
    dependencies=[Depends(require_session_token)],
)
def confirm_schedule_proposal(proposal_id: str, user: dict = Depends(require_human_credential)) -> dict:
    """Apply the change a proposal describes (create, update, pause, resume or delete a schedule), running unattended as the caller. Only the owner's own browser session can do this: a chat or agent sandbox credential, a personal access token and an MCP connector token are all refused. Confirming twice returns the recorded outcome and changes nothing more. `409 schedule_changed` when the schedule was edited or deleted after the proposal, `409 proposal_expired` / `proposal_declined` / `proposal_superseded` / `schedule_name_taken` / `schedule_management_disabled`, `400 schedule_limit`. A pending proposal that names its tools is checked again first: `409 schedule_tools_blocked` with `tools` when one of them can no longer run unattended (a connection signed out, a grant removed), `409 schedule_tools_changed` when its runs would now need an approval the card did not show, and `503 tools_check_failed`; nothing is applied then."""
    existing = _owned(proposal_id, user)
    if existing["status"] == "pending" and existing["action"] != "create" and not autonomous_agent_enabled():
        raise _err(409, "schedule_management_disabled")
    from app.chat.schedule_home import reports_in_chat

    agent = agents_repo().get_by_id(str(existing["agent_id"]))
    fresh = _recheck_tools(existing, agent, str(user["id"]))
    try:
        row, applied = agent_schedule_proposals_repo().confirm(
            proposal_id,
            str(user["id"]),
            MAX_SCHEDULES_PER_AGENT,
            str(uuid.uuid4()),
            default_allowed=reports_in_chat(agent),
            tool_grants=fresh,
        )
    except ProposalRefusal as exc:
        raise _refusal(exc) from exc
    if applied:
        _settle_applied(agent, row, str(user["id"]), {"confirmed_by_user_id": str(user["id"])})
    schedule = None
    if row["action"] != "delete" and row["schedule_id"]:
        schedule = agent_schedules_repo().get(row["schedule_id"])
    return {"proposal": _view(row), "schedule": _serialize(schedule) if schedule else None, "applied": applied}


@router.post(
    "/schedule-proposals/{proposal_id}/decline",
    response_model=ScheduleProposalOut,
    dependencies=[Depends(require_session_token)],
)
def decline_schedule_proposal(proposal_id: str, user: dict = Depends(require_human_credential)) -> dict:
    """Decline a schedule proposal; nothing changes. Only the owner's own browser session can do this. Declining twice is harmless; `409 proposal_already_applied` once it was applied."""
    _owned(proposal_id, user)
    try:
        row = agent_schedule_proposals_repo().decline(proposal_id, str(user["id"]))
    except ProposalRefusal as exc:
        raise _refusal(exc) from exc
    _audit("agent_schedule_proposals.decline", str(user["id"]), row)
    return _view(row)


@router.post(
    "/schedule-proposals/{proposal_id}/undo",
    response_model=UndoScheduleProposalOut,
    dependencies=[Depends(require_session_token)],
)
def undo_schedule_proposal(proposal_id: str, user: dict = Depends(require_human_credential)) -> dict:
    """Undo a schedule change applied from a proposal, at once in the owner's live turn or after a confirm: a created schedule is deleted, a change gets its earlier terms back, a pause is resumed and a resume paused, a deleted schedule is created again from the terms it had (as a new schedule with a new id). It is one transaction that checks the schedule is still exactly as the change left it. Only the owner's own browser session can do this: a chat or agent sandbox credential, a personal access token and an MCP connector token are all refused. Undoing twice returns the recorded outcome and changes nothing more. `409 schedule_changed` when the schedule was edited, paused, resumed or deleted after the change, `409 proposal_not_undoable` for a proposal that was not applied, `409 schedule_name_taken`, `409 schedule_management_disabled`, `400 schedule_limit`."""
    existing = _owned(proposal_id, user)
    if not autonomous_agent_enabled():
        raise _err(409, "schedule_management_disabled")
    from app.chat.schedule_home import reports_in_chat

    agent = agents_repo().get_by_id(str(existing["agent_id"]))
    try:
        row, undone = agent_schedule_proposals_repo().undo(
            proposal_id,
            str(user["id"]),
            MAX_SCHEDULES_PER_AGENT,
            str(uuid.uuid4()),
            default_allowed=reports_in_chat(agent),
        )
    except ProposalRefusal as exc:
        raise _refusal(exc, _UNDO_MESSAGES) from exc
    if undone:
        if row["action"] == "create" and row["schedule_id"]:
            from app.services.agent_attention_notify import resolve_schedule_attention

            resolve_schedule_attention(str(row["schedule_id"]), "Schedule deleted")
        _audit(
            "agent_schedule_proposals.undo",
            str(user["id"]),
            row,
            {
                "schedule_id": row["schedule_id"],
                "name": row["name"],
                "undo_action": INVERSE_ACTION[row["action"]],
            },
        )
    schedule = None
    if row["action"] != "create" and row["schedule_id"]:
        schedule = agent_schedules_repo().get(row["schedule_id"])
    return {"proposal": _view(row), "schedule": _serialize(schedule) if schedule else None, "undone": undone}
