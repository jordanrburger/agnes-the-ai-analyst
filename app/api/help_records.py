from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StringConstraints

from app.api.people_gate import acting_user_id, refuse_shared_run, require_capabilities
from app.api.people_models import AgentRefOut, CapabilityOut, PersonRefOut
from app.auth.access import request_agent_id
from app.auth.agent_management import PERSON_CREDENTIAL_REQUIRED, require_person_credential
from src.directory.names import display_name, with_directory_names
from app.auth.dependencies import get_current_user
from app.auth.session_binding import request_chat_session_id
from app.cursor import decode_offset, offset_envelope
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
    capability: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] | None = Field(
        default=None,
        description="One of your own or your owner's Capabilities this help belongs to, by name; an unknown name is ignored.",
    )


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
    capability: CapabilityOut | None = Field(default=None, description="The Capability this help belongs to.")


class HelpRecordList(BaseModel):
    data: list[HelpRecordOut]
    has_more: bool
    next_cursor: str | None = None
    total: int


class HelpRecordDecision(BaseModel):
    decision: Literal["confirm", "decline", "hide"]
    capability_id: str | None = Field(
        default=None, description="With confirm: the agent's or its owner's Capability this help was about."
    )
    new_capability: str | None = Field(
        default=None,
        description="With confirm: something else, as a name of 1 to 80 characters; the owner is asked to accept it.",
    )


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
    return {"email": str(info.get("email") or ""), "user_id": user_id, "name": display_name(info.get("name"), None)}


def _capabilities(rows: list[dict[str, Any]], caller_id: str) -> dict[str, dict[str, Any]]:
    from src.people.capabilities import outputs, visible_rows
    from src.repositories import capabilities_repo

    repo = capabilities_repo()
    found = [
        c for c in (repo.get(cid) for cid in sorted({r["capability_id"] for r in rows if r.get("capability_id")})) if c
    ]
    allowed = {c["id"] for c in visible_rows(found, caller_id)}
    shown = [c for c in found if c["id"] in allowed]
    return {c["id"]: c for c in outputs(shown, caller_id)}


def _out(rows: list[dict[str, Any]], caller_id: str) -> list[dict[str, Any]]:
    people = _people([r["helper_user_id"] for r in rows] + [r["helped_user_id"] for r in rows])
    agents = _agents([r["agent_id"] for r in rows])
    capabilities = _capabilities(rows, caller_id)
    out = [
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
            "capability": capabilities.get(r.get("capability_id") or ""),
        }
        for r in rows
    ]
    with_directory_names(ref for item in out for ref in (item["helper"], item["helped"]))
    return out


def _helped_person(user: Any) -> str:
    from src.repositories import users_repo
    from src.service_accounts import is_person

    helped = acting_user_id(user)
    account = users_repo().get_by_id(helped) if helped else None
    if not account or not is_person(account) or account.get("deactivated_at") is not None:
        raise _refuse(403, "help_agent_required", "Only an agent records help, for the person it runs for.")
    return str(helped)


def _holder_capabilities(agent_id: str, owner_id: str) -> list[dict[str, Any]]:
    from src.repositories import capabilities_repo
    from src.repositories.capabilities_pg import LISTED_STATES

    holders = [("agent", agent_id), ("person", owner_id)]
    found = capabilities_repo().for_holders(holders, LISTED_STATES)
    return [row for pair in holders for row in found.get(pair, [])]


def _named_capability(name: str | None, agent_id: str, owner_id: str) -> str | None:
    from src.people.text import fold

    wanted = fold(name)
    if not wanted:
        return None
    for row in _holder_capabilities(agent_id, owner_id):
        if fold(row["name"]) == wanted:
            return str(row["id"])
    return None


def _decided_capability(body: HelpRecordDecision, found: dict[str, Any]) -> tuple[str | None, str | None]:
    from src.people.capabilities import MAX_ACTIVE
    from src.people.text import fold
    from src.repositories import capabilities_repo
    from src.repositories.capabilities_pg import ACTIVE_STATES

    if body.decision != "confirm":
        return None, None
    if body.capability_id:
        if body.capability_id not in {
            r["id"] for r in _holder_capabilities(found["agent_id"], found["helper_user_id"])
        }:
            raise _refuse(
                400,
                "capability_evidence_choice_invalid",
                "Pick one of the agent's or its owner's active Capabilities, or none.",
            )
        return body.capability_id, None
    if body.new_capability is None:
        return None, None
    name = " ".join(body.new_capability.split())
    if not 1 <= len(name) <= 80:
        raise _refuse(400, "capability_name_invalid", "A Capability name is 1 to 80 characters.")
    owner = found["helper_user_id"]
    repo = capabilities_repo()
    taken = repo.for_holders([("person", owner)], ACTIVE_STATES).get(("person", owner), [])
    if any(fold(r["name"]) == fold(name) for r in taken):
        raise _refuse(409, "capability_name_taken", "They already have a Capability with this name.")
    if repo.count_active("person", owner) >= MAX_ACTIVE:
        raise _refuse(409, "capability_limit", "They already have the most active Capabilities one person can hold.")
    return None, name


def _same_name(owner_id: str, name: str) -> dict[str, Any] | None:
    from src.people.text import fold
    from src.repositories import capabilities_repo
    from src.repositories.capabilities_pg import ACTIVE_STATES

    held = capabilities_repo().for_holders([("person", owner_id)], ACTIVE_STATES).get(("person", owner_id), [])
    return next((r for r in held if fold(r["name"]) == fold(name)), None)


def _link_capability(
    row: dict[str, Any], caller: str, capability_id: str | None, new_name: str | None
) -> dict[str, Any]:
    from src.people.capabilities import recompute
    from src.repositories import capabilities_repo
    from src.repository_errors import CapabilityNameTaken

    if new_name is not None:
        try:
            created = capabilities_repo().create(
                {
                    "holder_kind": "person",
                    "holder_id": row["helper_user_id"],
                    "name": new_name,
                    "state": "proposed",
                    "created_by_user_id": caller,
                }
            )
        except CapabilityNameTaken:
            created = _same_name(row["helper_user_id"], new_name)
        if created is None:
            return row
        capability_id = str(created["id"])
    if capability_id is None:
        capability_id = row.get("capability_id")
        if capability_id is None:
            return row
    linked = _help_repo().set_capability(row["id"], capability_id) or row
    recompute(capability_id)
    return linked


def _notify(row: dict[str, Any], agent: dict[str, Any]) -> None:
    from app.notifications import publish_notification

    people = _people([row["helper_user_id"]])
    owner = _person_ref(row["helper_user_id"], people)
    with_directory_names([owner])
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
    """Record that an agent helped the person it runs for, in one line. Only an agent session can record (`403 help_agent_required` from a person's own credential); the helper is the agent's owner and the helped person is whoever drives the session, never the owner themself (`409 help_self`). At most 20 records reach one person an hour and 3 come from one session (`429 help_rate_limited` with `scope` `hour` or `session`; the record is NOT kept). The helped person gets a Needs-you item in their Inbox to confirm, decline or hide it; once confirmed it counts on the owner's card. Only the two of them ever see `what` and `ref`. `capability` names one of the agent's or its owner's Capabilities by name; an unknown name is ignored and none is ever created. While Capabilities are switched off on the instance it answers `409 capabilities_disabled`."""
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
                "capability_id": _named_capability(body.capability, agent["id"], helper),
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
    record_id: str | None = Query(None, alias="id", max_length=64),
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(None, description="`next_cursor` of the previous page."),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_capabilities),
    repo: Any = Depends(_help_repo),
) -> dict[str, Any]:
    """Your Help Records, newest first: the ones your agents recorded for other people (`as=helper`), the ones agents recorded for you (`as=helped`), or both (`as=all`, the default). Filter by `state` (`recorded`, `confirmed`, `declined`, `hidden`) or ask for one record by `id` (it answers an empty list when it is not yours). Nobody else's records are listed; an admin sees only the counts on a person's card. An agent run lists them only when its owner drives it: an agent shared with you answers `403 person_credential_required`. While Capabilities are switched off on the instance it answers `409 capabilities_disabled`."""
    refuse_shared_run(user, "Help Records")
    caller = acting_user_id(user)
    if not caller:
        raise HTTPException(
            status_code=403,
            detail={"code": PERSON_CREDENTIAL_REQUIRED, "message": "Help Records are listed for one person."},
        )
    offset = decode_offset(cursor)
    rows, total = repo.list_for(caller, as_=as_, state=state, limit=limit, offset=offset, record_id=record_id)
    return offset_envelope(_out(rows, caller), total=total, offset=offset)


@router.post("/{record_id}/decide", response_model=HelpRecordOut)
def decide_help_record(
    record_id: str,
    body: HelpRecordDecision,
    user: dict = Depends(require_person_credential),
    _gate: None = Depends(require_capabilities),
    repo: Any = Depends(_help_repo),
) -> dict[str, Any]:
    """Confirm, decline or hide a Help Record. Only the helped person confirms (`confirm`) or declines (`decline`), and only a record still `recorded` (`403 help_decide_forbidden`, `409 help_record_decided`); either of the two hides it (`hide`) from any state but `hidden`. A confirmed record counts on the owner's card for 90 days. With `confirm`, `capability_id` says which of the agent's or its owner's Capabilities it was about (else `400 capability_evidence_choice_invalid`), or `new_capability` names something else, which becomes a proposed Capability of the owner that they accept or dismiss (`400 capability_name_invalid`, `409 capability_name_taken`, `409 capability_limit`); without either, the Capability the agent named when recording stays. Someone who is not one of the two gets `404 help_record_not_found`. An agent run cannot decide (`403 person_credential_required`). While Capabilities are switched off on the instance it answers `409 capabilities_disabled`."""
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
    capability_id, new_capability = _decided_capability(body, found)
    row = repo.decide(record_id, state=DECISION_STATES[body.decision], expect=expect)
    if row is None:
        raise _refuse(409, "help_record_decided", "This Help Record was already decided.")
    if body.decision == "confirm":
        row = _link_capability(row, caller, capability_id, new_capability)
    elif body.decision == "hide" and row.get("capability_id"):
        from src.people.capabilities import recompute

        recompute(str(row["capability_id"]))
    log_safe(
        user_id=caller,
        action="help_record.decide",
        resource=f"help_record:{record_id}",
        params={"record_id": record_id, "agent_id": row["agent_id"], "decision": body.decision},
    )
    from app.notifications import resolve_notifications

    resolve_notifications(f"help_record:{record_id}", DECISION_RESOLUTIONS[body.decision], by_user_id=caller)
    return _out([row], caller)[0]
