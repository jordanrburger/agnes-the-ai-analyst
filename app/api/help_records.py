from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StringConstraints

from app.api.people_gate import acting_user_id, require_capabilities
from app.api.people_models import AgentRefOut, PersonRefOut
from app.auth.access import request_agent_id
from app.auth.agent_management import PERSON_CREDENTIAL_REQUIRED, require_person_credential
from app.auth.dependencies import get_current_user
from app.auth.session_binding import request_chat_session_id
from app.cursor import MAX_OFFSET
from src.audit_helpers import log_safe
from src.repositories import HelpRateLimited

PER_HOUR = 20
PER_SESSION = 3
DECISION_STATES = {"confirm": "confirmed", "decline": "declined", "hide": "hidden"}
DECISION_RESOLUTIONS = {"confirm": "Confirmed", "decline": "Not really", "hide": "Hidden"}

router = APIRouter(prefix="/api/v1/help-records", tags=["help-records"])


class HelpRecordIn(BaseModel):
    what: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] = Field(
        description="One line, in the agent's own words, of what it did for the person it works for."
    )
    ref: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None
    run_id: Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)] | None = None


class HelpRecordOut(BaseModel):
    id: str
    helper: PersonRefOut
    helped: PersonRefOut
    agent: AgentRefOut
    what: str
    ref: str | None = None
    state: Literal["recorded", "confirmed", "declined", "hidden"]
    recorded_at: datetime
    decided_at: datetime | None = None
    session_id: str | None = None
    run_id: str | None = None
    you_are: Literal["helper", "helped"]


class HelpRecordList(BaseModel):
    items: list[HelpRecordOut]
    total: int


class HelpRecordDecision(BaseModel):
    decision: Literal["confirm", "decline", "hide"]


def _help_repo() -> Any:
    from src.repositories import help_records_repo

    return help_records_repo()


def _refuse(status_code: int, code: str, message: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": code, "message": message, **extra})


def _people(user_ids: list[str]) -> dict[str, dict[str, Any]]:
    from src.repositories import users_repo

    return users_repo().get_info_by_ids(sorted({u for u in user_ids if u}))


def _agents(agent_ids: list[str]) -> dict[str, dict[str, Any]]:
    from src.repositories import agents_repo

    return agents_repo().get_by_ids(sorted({a for a in agent_ids if a}))


def _person_ref(user_id: str, people: dict[str, dict[str, Any]]) -> dict[str, Any]:
    info = people.get(user_id) or {}
    return {"email": str(info.get("email") or ""), "user_id": user_id, "name": info.get("name")}


def _out(rows: list[dict[str, Any]], caller_id: str) -> list[dict[str, Any]]:
    people = _people([r["helper_user_id"] for r in rows] + [r["helped_user_id"] for r in rows])
    agents = _agents([r["agent_id"] for r in rows])
    return [
        {
            "id": r["id"],
            "helper": _person_ref(r["helper_user_id"], people),
            "helped": _person_ref(r["helped_user_id"], people),
            "agent": {"id": r["agent_id"], "name": str((agents.get(r["agent_id"]) or {}).get("name") or "")},
            "what": r["what"],
            "ref": r.get("ref"),
            "state": r["state"],
            "recorded_at": r["recorded_at"],
            "decided_at": r.get("decided_at"),
            "session_id": r.get("session_id"),
            "run_id": r.get("run_id"),
            "you_are": "helper" if r["helper_user_id"] == caller_id else "helped",
        }
        for r in rows
    ]


def _helped_person(user: Any) -> str:
    from src.repositories import users_repo
    from src.service_accounts import is_person

    helped = acting_user_id(user)
    account = users_repo().get_by_id(helped) if helped else None
    if not account or not is_person(account) or account.get("deactivated_at") is not None:
        raise _refuse(403, "help_agent_required", "Only an agent records help, for the person it runs for.")
    return str(helped)


def _notify(row: dict[str, Any], agent: dict[str, Any]) -> None:
    from app.notifications import publish_notification

    people = _people([row["helper_user_id"]])
    owner = _person_ref(row["helper_user_id"], people)
    owner_name = owner["name"] or owner["email"]
    publish_notification(
        row["helped_user_id"],
        {
            "kind": "help_record",
            "title": f"{agent.get('name') or 'An agent'} says it helped you: {row['what']}",
            "body": f"Confirm it and it counts on {owner_name}'s card. Only the two of you see what it says.",
            "event_key": f"help_record:{row['id']}",
            "url": f"/people/{quote(owner['email'], safe='')}",
            "target_type": "help_record",
            "target_id": row["id"],
        },
    )


@router.post("", response_model=HelpRecordOut, status_code=201)
def record_help(
    body: HelpRecordIn,
    request: Request,
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_capabilities),
    repo: Any = Depends(_help_repo),
) -> dict[str, Any]:
    """Record that an agent helped the person it runs for, in one line. Only an agent session can record (`403 help_agent_required` from a person's own credential); the helper is the agent's owner and the helped person is whoever drives the session, never the owner themself (`409 help_self`). At most 20 records reach one person an hour and 3 come from one session (`429 help_rate_limited` with `scope` `hour` or `session`; the record is NOT kept). The helped person gets a Needs-you item in their Inbox to confirm, decline or hide it; once confirmed it counts on the owner's card. Only the two of them ever see `what` and `ref`. While Capabilities are switched off on the instance it answers `409 capabilities_disabled`."""
    from src.repositories import agents_repo

    agent_id = request_agent_id(request, user)
    agent = agents_repo().get_by_id(agent_id) if agent_id else None
    if not agent or agent.get("deleted_at") is not None:
        raise _refuse(403, "help_agent_required", "Only an agent records help, for the person it runs for.")
    helped = _helped_person(user)
    helper = str(agent["owner_user_id"])
    if helper == helped:
        raise _refuse(409, "help_self", "An agent does not record help for its own owner.")
    try:
        row = repo.record(
            {
                "helper_user_id": helper,
                "helped_user_id": helped,
                "agent_id": agent["id"],
                "session_id": request_chat_session_id(request, user),
                "run_id": body.run_id or None,
                "what": " ".join(body.what.split()),
                "ref": body.ref or None,
            },
            since=datetime.now(UTC) - timedelta(hours=1),
            per_hour=PER_HOUR,
            per_session=PER_SESSION,
        )
    except HelpRateLimited as exc:
        where = "this hour" if exc.scope == "hour" else "in this session"
        raise _refuse(
            429, "help_rate_limited", f"Too many Help Records {where}; this one was NOT kept.", scope=exc.scope
        ) from exc
    log_safe(
        user_id=helped,
        action="help_record.record",
        resource=f"help_record:{row['id']}",
        params={"record_id": row["id"], "agent_id": agent["id"]},
    )
    _notify(row, agent)
    return _out([row], helped)[0]


@router.get("", response_model=HelpRecordList)
def list_help_records(
    as_: Literal["all", "helper", "helped"] = Query("all", alias="as"),
    state: Literal["recorded", "confirmed", "declined", "hidden"] | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_capabilities),
    repo: Any = Depends(_help_repo),
) -> dict[str, Any]:
    """Your Help Records, newest first: the ones your agents recorded for other people (`as=helper`), the ones agents recorded for you (`as=helped`), or both (`as=all`, the default). Filter by `state` (`recorded`, `confirmed`, `declined`, `hidden`). Nobody else's records are listed; an admin sees only the counts on a person's card. While Capabilities are switched off on the instance it answers `409 capabilities_disabled`."""
    caller = acting_user_id(user)
    if not caller:
        raise HTTPException(
            status_code=403,
            detail={"code": PERSON_CREDENTIAL_REQUIRED, "message": "Help Records are listed for one person."},
        )
    rows, total = repo.list_for(caller, as_=as_, state=state, limit=limit, offset=offset)
    return {"items": _out(rows, caller), "total": total}


@router.post("/{record_id}/decide", response_model=HelpRecordOut)
def decide_help_record(
    record_id: str,
    body: HelpRecordDecision,
    user: dict = Depends(require_person_credential),
    _gate: None = Depends(require_capabilities),
    repo: Any = Depends(_help_repo),
) -> dict[str, Any]:
    """Confirm, decline or hide a Help Record. Only the helped person confirms (`confirm`) or declines (`decline`), and only a record still `recorded` (`403 help_decide_forbidden`, `409 help_record_decided`); either of the two hides it (`hide`) from any state but `hidden`. A confirmed record counts on the owner's card for 90 days. Someone who is not one of the two gets `404 help_record_not_found`. An agent run cannot decide (`403 person_credential_required`). While Capabilities are switched off on the instance it answers `409 capabilities_disabled`."""
    caller = str(user["id"])
    found = repo.get(record_id)
    if not found or caller not in (found["helper_user_id"], found["helped_user_id"]):
        raise _refuse(404, "help_record_not_found", "No Help Record of yours has this id.")
    if body.decision == "hide":
        expect: tuple[str, ...] = ("recorded", "confirmed", "declined")
    elif caller != found["helped_user_id"]:
        raise _refuse(403, "help_decide_forbidden", "Only the person who was helped confirms or declines it.")
    else:
        expect = ("recorded",)
    row = repo.decide(record_id, state=DECISION_STATES[body.decision], expect=expect)
    if row is None:
        raise _refuse(409, "help_record_decided", "This Help Record was already decided.")
    log_safe(
        user_id=caller,
        action="help_record.decide",
        resource=f"help_record:{record_id}",
        params={"record_id": record_id, "agent_id": row["agent_id"], "decision": body.decision},
    )
    from app.notifications import resolve_notifications

    resolve_notifications(f"help_record:{record_id}", DECISION_RESOLUTIONS[body.decision], by_user_id=caller)
    return _out([row], caller)[0]
