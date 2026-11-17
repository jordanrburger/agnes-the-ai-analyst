from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.people_gate import acting_user_id, refuse_shared_run, require_people, shared_run
from app.api.people_models import CapabilityIn, CapabilityList, CapabilityOut, CapabilityUpdate
from app.auth.agent_management import require_person_credential
from app.auth.dependencies import get_current_user
from app.notifications import resolve_notifications
from app.cursor import decode_offset, offset_envelope
from src.audit_helpers import log_safe
from src.people import capabilities as caps
from src.people.place import visible_agent_ids
from src.repositories import (
    agents_repo,
    capabilities_repo,
    capability_evidence_repo,
    help_records_repo,
    session_taxonomy_repo,
    users_repo,
)
from src.repositories.capabilities_pg import ACTIVE_STATES
from src.repository_errors import CapabilityNameTaken

NAME_MAX = 80
DESCRIPTION_MAX = 500
ALL_STATES = (*ACTIVE_STATES, "retired", "dismissed")

router = APIRouter(prefix="/api/directory", tags=["directory"])


def _refuse(status_code: int, code: str, message: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": code, "message": message, **extra})


def _reach(user: Any) -> tuple[dict[str, Any], set[str] | None]:
    from app.auth.session_principal import AgentPrincipal

    if isinstance(user, dict):
        return user, None
    acting = acting_user_id(user)
    caller = (users_repo().get_by_id(acting) if acting else None) or {}
    if isinstance(user, AgentPrincipal):
        visible = visible_agent_ids(str(caller.get("id") or "")) if caller else set()
        if shared_run(user):
            return {"email": caller.get("email")}, visible & visible_agent_ids(str(user.owner_user_id))
        return caller, visible
    return caller, set()


def _owned_agent(agent_id: str, user_id: str) -> dict[str, Any]:
    agent = agents_repo().get_by_id(agent_id)
    if (
        agent is None
        or agent.get("deleted_at") is not None
        or agent.get("is_default")
        or agent.get("owner_user_id") != user_id
    ):
        raise _refuse(403, "capability_holder_forbidden", "You can only declare Capabilities for agents you own.")
    return agent


def _name(value: str) -> str:
    name = value.strip()
    if not 1 <= len(name) <= NAME_MAX:
        raise _refuse(400, "capability_name_invalid", f"A Capability's name is 1 to {NAME_MAX} characters.")
    return name


def _description(value: str | None) -> str | None:
    text = (value or "").strip()
    if len(text) > DESCRIPTION_MAX:
        raise _refuse(
            400, "capability_description_invalid", f"A Capability's description is up to {DESCRIPTION_MAX} characters."
        )
    return text or None


def _topic(value: str | None) -> str | None:
    topic_id = (value or "").strip()
    if not topic_id:
        return None
    node = session_taxonomy_repo().node(topic_id)
    if node is None or node.get("level") != "topic" or node.get("status") not in ("active", "dormant"):
        raise _refuse(400, "capability_topic_unknown", "That Conversation Topic does not exist.")
    return topic_id


def _taken() -> HTTPException:
    return _refuse(409, "capability_name_taken", "You already hold a Capability with that name.")


def _held(capability_id: str, user_id: str) -> dict[str, Any]:
    row = capabilities_repo().get(capability_id)
    if row is not None:
        if row["holder_kind"] == "person" and row["holder_id"] == user_id:
            return row
        if row["holder_kind"] == "agent":
            agent = agents_repo().get_by_id(row["holder_id"])
            if agent is not None and agent.get("deleted_at") is None and agent.get("owner_user_id") == user_id:
                return row
    raise _refuse(404, "capability_not_found", "No such Capability of yours.")


def _closed(row: dict[str, Any]) -> HTTPException | None:
    if row["state"] in ("retired", "dismissed"):
        return _refuse(409, "capability_state_invalid", f"This Capability is {row['state']}.", reason=row["state"])
    return None


def _out(row: dict[str, Any], user_id: str) -> dict[str, Any]:
    found = caps.outputs([row], user_id)
    if not found:
        raise _refuse(404, "capability_not_found", "No such Capability of yours.")
    return found[0]


def _link_topic_evidence(row: dict[str, Any]) -> int:
    since = datetime.now(UTC) - timedelta(days=caps.LOOKBACK_DAYS)
    evidence = capability_evidence_repo().confirmed_for_holder(row["holder_kind"], row["holder_id"], since)
    ids = [
        e["id"]
        for e in evidence
        if e.get("capability_id") is None and row.get("topic_id") and e.get("topic_id") == row["topic_id"]
    ]
    linked = capability_evidence_repo().link(ids, row["id"]) if ids else 0
    if row["holder_kind"] != "person" or not row.get("topic_id"):
        return linked
    from src.people.evidence import confirmed_help, topics_for

    help_items = confirmed_help(row["holder_kind"], row["holder_id"], since, unlinked=True)
    topics = topics_for(help_items)
    for item in help_items:
        if topics.get(item["evidence_key"]) == row["topic_id"] and help_records_repo().set_capability(
            str(item["ref"]), row["id"]
        ):
            linked += 1
    return linked


@router.get("/capabilities", response_model=CapabilityList)
def find_capabilities(
    q: str = Query(default="", max_length=200, description="Words to find in a Capability's name or description."),
    person: str = Query(default="", max_length=320, description="Only this person's Capabilities, by email."),
    agent_id: str = Query(default="", max_length=64, description="Only this agent's Capabilities."),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None, description="`next_cursor` of the previous page."),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_people),
) -> dict:
    """Who can help with something: the declared, confirmed and stale Capabilities of people and of the agents you may run or own, confirmed ones first (by how many people who received the work confirmed it), then declared, then stale, and within that the holders nearest to you in the directory first. Every word of `q` must appear in the name or description (case and accents do not matter). `person` (an email) or `agent_id` keeps one holder. Everyone signed in sees a person's Capabilities, except members of the groups named in `people.hidden_groups`; an agent's only those who may run it; an agent session sees what its person sees, and an agent shared with you only what both you and its owner see, without anyone's topics or evidence kinds. Only the holder sees a Capability's topic and evidence kinds; nobody sees the evidence itself. It grants nothing. While the People section is switched off it answers `409 people_disabled`."""
    caller, visible = _reach(user)
    offset = decode_offset(cursor)
    found = caps.find(
        caller,
        q=q,
        person=person.strip() or None,
        agent_id=agent_id.strip() or None,
        limit=limit,
        offset=offset,
        visible_agents=visible,
    )
    return offset_envelope(found["items"], total=found["total"], offset=offset)


@router.get("/me/capabilities", response_model=CapabilityList)
def list_my_capabilities(
    agent_id: str = Query(default="", max_length=64, description="Only this agent of yours."),
    state: Literal["proposed", "declared", "confirmed", "stale", "retired", "dismissed"] | None = Query(
        default=None, description="Only Capabilities in this state."
    ),
    limit: int = Query(default=200, ge=1, le=200),
    cursor: str | None = Query(default=None, description="`next_cursor` of the previous page."),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_people),
) -> dict:
    """Your own Capabilities and your agents', in every state (proposals to accept or dismiss, retired and dismissed ones included), newest first. `agent_id` keeps one of your agents; `state` keeps one state. An agent session lists its person's own and its own agent's; an agent shared with you answers `403 person_credential_required`. While the People section is switched off it answers `409 people_disabled`."""
    refuse_shared_run(user, "Capabilities in every state")
    offset = decode_offset(cursor)
    caller, visible = _reach(user)
    user_id = str(caller.get("id") or "")
    owned = (
        {
            a["id"]
            for a in agents_repo().list_for_user(user_id)
            if a.get("deleted_at") is None and not a.get("is_default")
        }
        if user_id
        else set()
    )
    if visible is not None:
        owned &= visible
    holders: list[tuple[str, str]] = [("agent", a) for a in sorted(owned)]
    if agent_id.strip():
        if agent_id.strip() not in owned:
            raise _refuse(403, "capability_holder_forbidden", "That agent is not one of yours.")
        holders = [("agent", agent_id.strip())]
    elif user_id:
        holders.insert(0, ("person", user_id))
    states = (state,) if state else ALL_STATES
    found = capabilities_repo().for_holders(holders, states)
    rows = sorted(
        (r for group in found.values() for r in group),
        key=lambda r: (r.get("created_at") or datetime.min.replace(tzinfo=UTC), r["id"]),
        reverse=True,
    )
    items = caps.outputs(rows, user_id)
    return offset_envelope(items[offset : offset + limit], total=len(items), offset=offset)


@router.post("/me/capabilities", response_model=CapabilityOut, status_code=201)
def declare_capability(
    body: CapabilityIn,
    user: dict = Depends(require_person_credential),
    _gate: None = Depends(require_people),
) -> dict:
    """Declare a Capability: one kind of work you, or one of your agents (`agent_id`), can be asked for. A name of 1 to 80 characters, an optional description up to 500 and an optional Conversation Topic. It shows as declared, not yet confirmed by anyone, until people who received the work confirm it. Refusals: `400 capability_name_invalid`, `400 capability_topic_unknown`, `403 capability_holder_forbidden` (not your agent), `409 capability_name_taken` (you already hold one by that name), `409 capability_limit` (50 active per holder). Only a person declares, in the web UI, with their own token or through their own connector; an agent run answers 403. While the People section is switched off it answers `409 people_disabled`."""
    user_id = str(user.get("id") or "")
    holder_kind, holder_id = "person", user_id
    if body.agent_id and body.agent_id.strip():
        holder_kind, holder_id = "agent", _owned_agent(body.agent_id.strip(), user_id)["id"]
    name = _name(body.name)
    description = _description(body.description)
    topic_id = _topic(body.topic_id)
    repo = capabilities_repo()
    if repo.count_active(holder_kind, holder_id) >= caps.MAX_ACTIVE:
        raise _refuse(409, "capability_limit", f"A holder has at most {caps.MAX_ACTIVE} active Capabilities.")
    try:
        row = repo.create(
            {
                "holder_kind": holder_kind,
                "holder_id": holder_id,
                "name": name,
                "description": description,
                "topic_id": topic_id,
                "state": "declared",
                "confirmed_by_holder_at": datetime.now(UTC),
                "created_by_user_id": user_id,
            }
        )
    except CapabilityNameTaken as exc:
        raise _taken() from exc
    log_safe(
        user_id=user_id,
        action="capability.declare",
        resource=f"capability:{row['id']}",
        params={"capability_id": row["id"], "holder_kind": holder_kind, "holder_id": holder_id},
    )
    return _out(row, user_id)


@router.put("/me/capabilities/{capability_id}", response_model=CapabilityOut)
def update_capability(
    capability_id: str,
    body: CapabilityUpdate,
    user: dict = Depends(require_person_credential),
    _gate: None = Depends(require_people),
) -> dict:
    """Edit one of your Capabilities (or your agent's): its name, description or Conversation Topic, and with `accept: true` take a proposed Capability as your own, which links the confirmed work behind its topic to it. A field left out keeps its value; an empty `topic_id` clears it. Refusals: `404 capability_not_found` (not yours), `400 capability_name_invalid`, `400 capability_topic_unknown`, `409 capability_name_taken`, `409 capability_state_invalid` with `reason` `not_proposed` (accept of a Capability that is not a proposal), `retired` or `dismissed`. Only a person edits; an agent run answers 403. While the People section is switched off it answers `409 people_disabled`."""
    user_id = str(user.get("id") or "")
    row = _held(capability_id, user_id)
    closed = _closed(row)
    if closed is not None:
        raise closed
    if body.accept and row["state"] != "proposed":
        raise _refuse(
            409, "capability_state_invalid", "Only a proposed Capability can be accepted.", reason="not_proposed"
        )
    fields: dict[str, Any] = {}
    if body.name is not None:
        fields["name"] = _name(body.name)
    if body.description is not None:
        fields["description"] = _description(body.description)
    if body.topic_id is not None:
        fields["topic_id"] = _topic(body.topic_id)
    if body.accept:
        fields["state"] = "declared"
        fields["confirmed_by_holder_at"] = datetime.now(UTC)
    if not fields:
        return _out(row, user_id)
    expect = ("proposed",) if body.accept else ACTIVE_STATES
    try:
        updated = capabilities_repo().update(capability_id, expect_states=expect, **fields)
    except CapabilityNameTaken as exc:
        raise _taken() from exc
    if updated is None:
        current = _held(capability_id, user_id)
        raise _closed(current) or _refuse(
            409, "capability_state_invalid", "Only a proposed Capability can be accepted.", reason="not_proposed"
        )
    linked = 0
    if body.accept:
        linked = _link_topic_evidence(updated)
        updated = caps.recompute(capability_id) or updated
    log_safe(
        user_id=user_id,
        action="capability.update",
        resource=f"capability:{capability_id}",
        params={"capability_id": capability_id, "fields": sorted(fields), "accepted": body.accept, "linked": linked},
    )
    if body.accept:
        resolve_notifications(f"capability_proposal:{capability_id}", "Accepted", by_user_id=user_id)
    return _out(updated, user_id)


@router.delete("/me/capabilities/{capability_id}", response_model=CapabilityOut)
def retire_capability(
    capability_id: str,
    user: dict = Depends(require_person_credential),
    _gate: None = Depends(require_people),
) -> dict:
    """Retire one of your Capabilities (or your agent's), or dismiss a proposed one. A retired Capability keeps its evidence and leaves every list but your own; a dismissed proposal is proposed again only when the work behind it doubles. Refusals: `404 capability_not_found` (not yours), `409 capability_state_invalid` with `reason` `retired` or `dismissed`. Only a person retires; an agent run answers 403. While the People section is switched off it answers `409 people_disabled`."""
    user_id = str(user.get("id") or "")
    row = _held(capability_id, user_id)
    closed = _closed(row)
    if closed is not None:
        raise closed
    target = "dismissed" if row["state"] == "proposed" else "retired"
    updated = capabilities_repo().update(capability_id, expect_states=(row["state"],), state=target)
    if updated is None:
        raise _closed(_held(capability_id, user_id)) or _refuse(
            409, "capability_state_invalid", "This Capability changed meanwhile; try again.", reason="retired"
        )
    log_safe(
        user_id=user_id,
        action="capability.retire",
        resource=f"capability:{capability_id}",
        params={"capability_id": capability_id, "from": row["state"], "to": target},
    )
    if row["state"] == "proposed":
        resolve_notifications(f"capability_proposal:{capability_id}", "Dismissed", by_user_id=user_id)
    return _out(updated, user_id)
