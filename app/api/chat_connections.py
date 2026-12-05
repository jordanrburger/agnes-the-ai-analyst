from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.agent_topics import require_posting_session
from app.auth.access import require_admin_not_agent_token
from app.auth.agent_management import person_agent_credential
from app.auth.agent_surface_parity import require_session_or_own_person_credential
from app.auth.dependencies import get_current_user
from app.auth.session_principal import AgentPrincipal
from app.services import chat_connections as offers
from app.services.connection_access_notify import notify_admins, notify_requester, resolve_admin_notices
from src.agent_chat_setup.switch import DISABLED_CODE, available
from src.audit_helpers import log_safe
from src.repositories import connection_access_requests_repo, mcp_sources_repo, users_repo


def _require_available() -> None:
    if not available():
        raise HTTPException(status_code=404, detail={"code": DISABLED_CODE})


router = APIRouter(tags=["agents"])


def _err(code: str, status: int) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code})


def _person(user_id: str, email: str) -> dict[str, Any]:
    person = users_repo().get_by_id(user_id)
    if person is None or person.get("active") is False or str(person.get("email") or "").lower() != email.lower():
        raise _err("not_your_session", 403)
    return person


def _context(session_id: str, person: dict[str, Any], *, own_credential: bool = False) -> offers.ChatContext:
    context = offers.chat_context(session_id, person, own_credential=own_credential)
    if context is None:
        raise _err("not_your_session", 403)
    return context


def _caller_context(request: Request, session: str | None, user: Any) -> offers.ChatContext:
    if session and not isinstance(user, AgentPrincipal) and isinstance(user, dict):
        return _context(session, _person(str(user["id"]), str(user.get("email") or "")), own_credential=True)
    session_id, user_id, email = require_posting_session(request, user)
    return _context(session_id, _person(user_id, email))


def _browser_context(session: str, user: dict[str, Any]) -> offers.ChatContext:
    return _context(session, _person(str(user["id"]), str(user.get("email") or "")), own_credential=True)


def _agent_context(agent_id: str, user: dict[str, Any]) -> offers.ChatContext:
    from app.api.agents_admin import _load_agent

    person = _person(str(user["id"]), str(user.get("email") or ""))
    agent = _load_agent(agent_id, user, None, require_owner=False)
    return offers.ChatContext(session_id="", user=person, agent=agent, own_credential=True)


def _target_context(session: str | None, agent: str | None, user: dict[str, Any]) -> offers.ChatContext:
    if session:
        return _browser_context(session, user)
    if agent:
        return _agent_context(agent, user)
    raise _err("session_or_agent_required", 422)


class ConnectionOffer(BaseModel):
    source_id: str
    name: str
    logo: str | None = None
    state: Literal["connected", "sign_in_needed", "no_access", "requested"]
    sign_in: Literal["oauth", "secret", "none"]
    attached: bool


class ConnectionOffers(BaseModel):
    connections: list[ConnectionOffer]
    agent_name: str | None = None
    can_register: bool
    register_href: str


class ConnectionCard(BaseModel):
    kind: Literal[
        "connect", "attach", "ready", "not_in_agent", "request_access", "requested", "setup_needed", "not_registered"
    ]
    name: str
    logo: str | None = None
    source_id: str | None = None
    agent_id: str | None = None
    agent_name: str | None = None
    session_id: str
    href: str | None = None
    attach: bool = False
    redirect: bool = False
    oauth_setup_href: str | None = None
    admin: bool = False
    owner: bool = False


@router.get("/api/v1/chat-connections", response_model=ConnectionOffers)
def list_chat_connections(
    request: Request,
    session: str | None = None,
    agent: str | None = None,
    user: Any = Depends(get_current_user),
) -> dict[str, Any]:
    """Every registered connection for the person of a chat, with its state for them and whether the chat's agent uses it.

    `state`: `connected` (usable now), `sign_in_needed` (the person may use it but has not signed in), `no_access`
    (registered, not shared with a group the person is in) or `requested` (an access request is waiting for an
    admin). A chat acts without the person's admin rights, so the state is the same for an admin as for anyone
    else, whoever asks.
    `attached` is true when the chat's agent already uses it. Called by the `connections_list` tool with the chat
    session's credential, or from the browser with `?session=<conversation id>`. Behind the `agent_chat_setup`
    switch (`404 agent_chat_setup_disabled`). `?agent=<agent id>` lists them for one
    agent the person may use, with the person's own credential (CLI login token, personal token, Claude connector)."""
    _require_available()
    if agent and not session:
        context = _agent_context(agent, person_agent_credential(request, user))
    else:
        context = _caller_context(request, session, user)
    return {
        "connections": offers.connection_offers(context),
        "agent_name": offers.agent_display_name(context.agent),
        "can_register": offers.person_is_admin(context.user),
        "register_href": offers.REGISTER_HREF,
    }


@router.get("/api/v1/chat-connections/card", response_model=ConnectionCard)
def chat_connection_card(
    request: Request,
    source_id: str = "",
    service: str = "",
    session: str | None = None,
    user: Any = Depends(get_current_user),
) -> dict[str, Any]:
    """The card a chat shows for one connection, by `source_id` or by a service name (`service`).

    `kind`: `connect` (sign in; `href` starts it and returns to the chat; when the connection takes a token but its
    service can sign in with OAuth, `oauth_setup_href` is set for an admin and opens the source in MCP sources
    where that is set up: another source at the same endpoint that already signs in with OAuth, else this one when
    its endpoint is a catalog service that signs in with OAuth; an admin who paused Admin mode in this browser
    gets none),
    `attach` (connected, the agent does not
    use it yet), `ready`, `not_in_agent` (connected, but the agent belongs to someone else and does not use it),
    `request_access` (ask an admin; with `admin` true the person is an admin who can approve their own request
    now, which leaves out an admin who paused Admin mode in this browser; `admin` is only ever set for the
    person's own credential, never for the chat's, which cannot know the browser's Admin mode), `requested`,
    `setup_needed` (the person is an admin, the connection is not shared with them, and its member access or
    tools have to be set up before a card can give access; with `admin` true `href` opens that setup, and for an
    admin who paused Admin mode in this browser `admin` is false and `href` is where they turn it back on; the
    chat's credential always gets `admin` true), or
    `not_registered` (no such service; `admin` says whether the person can add it at `href`). The state is the
    one the chat has: a chat acts without the person's admin rights, so an admin needs access through a group
    like everyone else. Called by the `connection_offer` tool and by the card itself in the browser with
    `?session=`."""
    _require_available()
    if not source_id.strip() and not service.strip():
        raise _err("source_or_service_required", 422)
    context = _caller_context(request, session, user)
    wanted = source_id.strip()
    offer = offers.find_offer(offers.connection_offers(context, wanted or None), wanted, service)
    return offers.card(context, offer, service or source_id)


def _reachable_offer(context: offers.ChatContext, source_id: str) -> dict[str, Any]:
    offer = offers.find_offer(offers.connection_offers(context, source_id), source_id, "")
    if offer is None:
        raise _err("mcp_source_not_found", 404)
    return offer


@router.put("/api/v1/chat-connections/{source_id}/agent", response_model=ConnectionCard)
def attach_chat_connection(
    source_id: str,
    session: str | None = None,
    agent: str | None = None,
    user: dict = Depends(require_session_or_own_person_credential),
) -> dict[str, Any]:
    """Let the chat's agent use a connection the person can use, at once. The person's click on the card in their
    own browser; only the agent's owner (`403 not_agent_owner`), only a connection they may use (`403 not_granted`).
    Undo with DELETE on the same path. `?agent=<agent id>` instead of `?session=`
    attaches it to one agent, also with the person's CLI login token or personal token (`agnes agent connection
    attach`); never a Claude connector or an agent run."""
    _require_available()
    context = _target_context(session, agent, user)
    if not context.owns_agent:
        raise _err("not_agent_owner", 403)
    offer = _reachable_offer(context, source_id)
    if offer["state"] not in (offers.CONNECTED, offers.SIGN_IN_NEEDED):
        raise _err("not_granted", 403)
    offers.attach(context, source_id)
    refreshed = (
        offers.chat_context(session, context.user, own_credential=True)
        if session
        else _agent_context(agent or "", user)
    ) or context
    return offers.card(refreshed, _reachable_offer(refreshed, source_id), "")


@router.delete("/api/v1/chat-connections/{source_id}/agent", status_code=204)
def detach_chat_connection(
    source_id: str,
    session: str | None = None,
    agent: str | None = None,
    user: dict = Depends(require_session_or_own_person_credential),
) -> Response:
    """Undo of the PUT: the chat's agent stops using the connection. Owner only (`403 not_agent_owner`). Takes
    `?agent=` like the PUT. Removes only that connection, also one an admin deleted or no longer shares with the
    owner, and leaves the agent's other access as it is. With `?agent=` it is plain agent management, like
    `PUT /api/v1/agents/{agent_id}`, so it works whether or not agent chat setup is available; with `?session=`
    it needs agent chat setup like the rest of this router."""
    if session:
        _require_available()
    context = _target_context(session, agent, user)
    if not context.owns_agent:
        raise _err("not_agent_owner", 403)
    offers.detach(context, source_id)
    return Response(status_code=204)


class AccessRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=200)
    session_id: str | None = Field(default=None, max_length=200)


class AccessRequestOut(BaseModel):
    id: str
    source_id: str
    status: str
    created: bool


@router.post("/api/v1/connection-access-requests", response_model=AccessRequestOut, status_code=201)
def create_connection_access_request(
    body: AccessRequestBody,
    response: Response,
    user: dict = Depends(require_session_or_own_person_credential),
) -> dict[str, Any]:
    """Ask the admins for access to a registered connection the person may not use yet. Every admin gets an Inbox
    item to approve or decline; a repeat while one is pending returns it (`200`, `created: false`).
    `409 already_granted` when the person can already use it in a chat (admin rights do not count there). Also with the
    person's CLI login token or personal token (`agnes agent connection request-access`)."""
    _require_available()
    person = _person(str(user["id"]), str(user.get("email") or ""))
    session_id = body.session_id
    if session_id and offers.chat_context(session_id, person) is None:
        raise _err("not_your_session", 403)
    source = mcp_sources_repo().get(body.source_id)
    if source is None or not source.get("enabled", True):
        raise _err("mcp_source_not_found", 404)
    if (
        offers.find_offer(
            offers.connection_offers(_offer_context(person, session_id), body.source_id), body.source_id, ""
        )
        is None
    ):
        raise _err("mcp_source_not_found", 404)
    if offers.grants_access(body.source_id, person):
        raise _err("already_granted", 409)
    request, created = connection_access_requests_repo().create(
        source_id=body.source_id, requested_by=str(person["id"]), session_id=session_id
    )
    if created:
        log_safe(
            user_id=str(person["id"]),
            action="connection.access_request.create",
            resource=request["id"],
            params={"source_id": body.source_id},
        )
    else:
        response.status_code = 200
    notify_admins(request, offers.display_name(source), person)
    return {"id": request["id"], "source_id": request["source_id"], "status": request["status"], "created": created}


def _offer_context(person: dict[str, Any], session_id: str | None) -> offers.ChatContext:
    context = offers.chat_context(session_id, person) if session_id else None
    return context or offers.ChatContext(session_id=session_id or "", user=person, agent=None)


class AccessDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "decline"]


class AccessDecisionOut(BaseModel):
    id: str
    status: str
    group_id: str | None = None
    group_name: str | None = None


@router.patch("/api/admin/connection-access-requests/{request_id}", response_model=AccessDecisionOut)
def decide_connection_access_request(
    request_id: str,
    body: AccessDecisionBody,
    user: dict = Depends(require_admin_not_agent_token),
) -> dict[str, Any]:
    """Approve or decline a connection access request. The first decision wins: approving claims the request,
    grants access, then marks it approved, and a failure puts it back to pending (an approval left by a crash can be
    taken over by another approval after two minutes). Approve adds the person to the
    group `Connection: <name> (<source id>)` and that group to the source's member access, so they get exactly
    what member access gives and an admin removes it there. `409 member_access_required` when the source has no
    member access or no enabled tools; the request then stays pending. The person gets an Inbox notice that links back to their chat. `404` when missing or already decided."""
    _require_available()
    repo = connection_access_requests_repo()
    pending = repo.get(request_id)
    if pending is None:
        raise _err("connection_access_request_not_found", 404)
    source = mcp_sources_repo().get(pending["source_id"])
    requester = users_repo().get_by_id(pending["requested_by"])
    if source is None or requester is None:
        raise _err("connection_access_request_not_found", 404)
    admin_id = str(user["id"])
    claimed = repo.claim(
        request_id, status="approving" if body.decision == "approve" else "declined", decided_by=admin_id
    )
    if claimed is None:
        raise _err("connection_access_request_not_found", 404)
    decided = claimed
    group = None
    if body.decision == "approve":
        try:
            if not offers.grants_access(pending["source_id"], requester):
                group = offers.grant_through_member_access(source, requester, admin_id)
                if group is None:
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "code": "member_access_required",
                            "message": "Check this connection's member access in MCP sources (turned on, and including its `Connection:` group), then approve again.",
                        },
                    )
            finished = repo.finish(
                request_id,
                decided_by=admin_id,
                claimed_at=claimed["decided_at"],
                granted_group_id=group["id"] if group else None,
            )
        except BaseException:
            repo.release(request_id, admin_id, claimed["decided_at"])
            raise
        if finished is None:
            raise _err("connection_access_request_not_found", 404)
        decided = finished
    status = decided["status"]
    log_safe(
        user_id=str(user["id"]),
        action="connection.access_request.decide",
        resource=request_id,
        params={
            "decision": status,
            "source_id": pending["source_id"],
            "requested_by": pending["requested_by"],
            "group_id": decided.get("granted_group_id"),
        },
    )
    name = offers.display_name(source)
    resolve_admin_notices(decided, "Approved" if status == "approved" else "Declined", str(user["id"]))
    notify_requester(decided, name, status == "approved")
    return {
        "id": decided["id"],
        "status": decided["status"],
        "group_id": group["id"] if group else None,
        "group_name": group.get("name") if group else None,
    }
