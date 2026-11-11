"""Fork / invite / join-ticket / leave / fork-to-private co-presence endpoints.

All endpoints:
  - are RBAC-gated (deny_principal for co-session tokens; ownership/membership
    checks for invite/join/leave/fork).
  - are audited via write_audit.
  - implement SR-8 (summary seed, no blind clone) and SR-9 (join gate).

App-state accessors mirror app/api/chat.py:
  _get_repo(request)    → ChatRepository from request.app.state.chat_repo
  _get_manager(request) → ChatManager from request.app.state.chat_manager
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, JsonValue, PlainSerializer, WithJsonSchema

from app.auth.access import can_access, require_chat_access
from app.auth.dependencies import _get_db, refuse_driving_another_session
from app.chat.agent_conversations import refuse_agent_thread
from app.chat.artifact_chat import is_artifact_bound
from app.chat.workflow_designer import is_designer_session
from app.chat.session_principal_guard import deny_principal
from app.resource_types import ResourceType
from app.serialization import encode_datetime
from src.repositories import users_repo
from src.source_access import session_audience
from src.source_access.session_origin import inherited_origin

router = APIRouter(prefix="/api/chat", tags=["chat-copresence"])


class InviteBody(BaseModel):
    invitee_email: str


_Stamp = (
    Annotated[
        datetime,
        PlainSerializer(encode_datetime, return_type=str, when_used="json"),
        WithJsonSchema({"type": "string", "format": "date-time"}),
    ]
    | str
)


class CoSessionToolCall(BaseModel):
    """A stored ``{tool, args}`` entry, or the marker an interrupted turn stores in place of one."""

    model_config = ConfigDict(extra="allow")

    tool: str | None = None
    args: dict[str, JsonValue] | None = None
    interrupted: bool | None = None
    reason: str | None = None


class CoSessionMessage(BaseModel):
    id: str
    role: str
    content: str | None = None
    tool_calls: list[CoSessionToolCall] | None = None
    sender_email: str | None = None
    created_at: _Stamp | None = None


class CoSessionInvited(BaseModel):
    session_id: str
    is_co_session: Literal[True]


class CoSessionJoinTicket(BaseModel):
    """A one-shot ticket for the participant join WebSocket at ``ws``."""

    ticket: str
    ws: str


class CoSessionLeft(BaseModel):
    ok: Literal[True]


class CoSessionForked(BaseModel):
    session_id: str


def _get_repo(request: Request):
    """Return the ChatRepository from app state (mirrors chat.py)."""
    repo = getattr(request.app.state, "chat_repo", None)
    if repo is None:
        raise HTTPException(503, "chat repository not available")
    return repo


def _get_manager(request: Request):
    """Return the ChatManager from app state (mirrors chat.py)."""
    mgr = getattr(request.app.state, "chat_manager", None)
    if mgr is None:
        raise HTTPException(
            status_code=503,
            detail={"kind": "chat_disabled", "hint": "Operator must enable chat.enabled in instance.yaml"},
        )
    return mgr


def _engine_session_id(request: Request):
    """A caller-owned uuid when the instance runs the embedded engine, else None.

    A fork is a session CREATOR. `chat.provider: kai-agent` needs every session
    id to be a uuid, and a fork that mints the repo's `chat_<hex>` on such an
    instance produces a row that can never spawn — co-drive would be dead on
    arrival, telling the user the conversation "predates" a provider it is
    seconds younger than. Reads the manager's own config so the decision is
    made in exactly one place (`app.chat.manager.engine_session_id`).

    Degrades to None when chat is not configured: this is called on paths that
    already resolved a manager, so that only happens in tests.
    """
    from app.chat.manager import engine_session_id

    mgr = getattr(request.app.state, "chat_manager", None)
    cfg = getattr(mgr, "_config", None)
    return engine_session_id(cfg) if cfg is not None else None


@router.get("/{session_id}/messages", response_model=list[CoSessionMessage], response_model_exclude_unset=True)
def co_session_messages(
    session_id: str,
    request: Request,
    user=Depends(require_chat_access),
):
    """List messages for a co-session.  Accessible to any live participant
    who STILL holds CHAT access (membership alone is not enough — a revoked
    CHAT grant must take effect immediately, even mid-session)."""
    deny_principal(user)
    repo = _get_repo(request)
    s = repo.get_session(session_id)
    if s is None:
        raise HTTPException(404, "session not found")
    # Allow if caller owns or is a participant
    is_participant = False
    if s.is_co_session:
        parts = repo.get_session_participants(session_id)
        is_participant = any(p.user_email == user["email"] and p.left_at is None for p in parts)
    if s.user_email != user["email"] and not is_participant:
        raise HTTPException(403, "not a participant of this session")
    msgs = repo.list_messages(session_id)
    return [
        {
            "id": m.id,
            "role": m.role,
            "content": m.content,
            "tool_calls": m.tool_calls,
            "sender_email": m.sender_email,
            # Raw datetime — app/serialization.py labels it `+00:00` on the
            # wire; .isoformat() here bypassed that and shipped a naive
            # string the browser mis-parsed as local time.
            "created_at": m.created_at,
        }
        for m in msgs
    ]


@router.post("/{session_id}/invite", response_model=CoSessionInvited)
def invite(
    session_id: str,
    body: InviteBody,
    request: Request,
    user=Depends(require_chat_access),
    conn=Depends(_get_db),
):
    """Fork S0 into a co-session and invite body.invitee_email.

    Requires: caller owns S0; invitee independently has CHAT access.
    Seed: intersection summary only (SR-8 — no raw clone).
    Audited.
    """
    deny_principal(user)
    repo = _get_repo(request)
    s0 = repo.get_session(session_id)
    if s0 is None or s0.user_email != user["email"]:
        raise HTTPException(403, "only the owner can invite")
    refuse_agent_thread(s0)
    if is_artifact_bound(s0) or is_designer_session(s0):
        # An `artifact-companion` transcript — and an artifact-bound Discuss
        # conversation's (#2983) — is private to the reader who
        # opened it (Ask Agnes phase 2, B10): no invite and no co-session
        # conversion, so neither an artifact editor nor a pin owner can
        # reach another reader's conversation through co-presence. The
        # explicit "Open in full chat" flow (a NEW session) ships separately.
        raise HTTPException(status_code=409, detail={"error": "companion_session"})
    inv_row = users_repo().get_by_email_ci((body.invitee_email or "").strip())
    if inv_row is None:
        raise HTTPException(403, "invitee not found or lacks chat access")
    inv_user_id = inv_row["id"]
    # Everything persisted downstream must be the RESOLVED account's address,
    # never the spelling the inviter typed. Participation is checked with plain
    # string equality (co_session_messages / join_ticket / leave here, the WS
    # join re-verification in app/api/chat.py and app/chat/manager.py) and
    # compute_grant_intersection resolves participants exactly and fails
    # closed — so a case-variant invite would look like it worked and then 403
    # the invitee on every single operation.
    invitee_email = inv_row["email"]
    if inv_user_id == user["id"] or invitee_email == user["email"]:
        raise HTTPException(
            status_code=422,
            detail={"error": "invitee_is_you", "message": "You can't invite yourself to your own chat."},
        )
    if not can_access(inv_user_id, ResourceType.CHAT.value, "chat", conn):
        raise HTTPException(403, "invitee lacks chat access")
    session_audience.mark_shared(session_id, user["id"])

    # SR-8: seed with a summary, never a raw clone.
    from app.chat.copresence_summary import build_intersection_summary

    seed = build_intersection_summary(session_id, [user["email"], invitee_email])

    s1 = repo.fork_session_as_co_session(
        source_id=session_id,
        owner_email=user["email"],
        owner_user_id=user["id"],
        invitee_email=invitee_email,
        invitee_user_id=inv_user_id,
        seed_summary=seed,
        session_id=_engine_session_id(request),
        origin=inherited_origin(session_id),
    )

    from app.chat.audit import write_audit

    # F2d (audit-full-coverage plan, Task 6): renamed from the legacy
    # "co_session_fork" action — see src.audit_events.LEGACY_ALIASES for the
    # read-side mapping so historical rows still classify correctly.
    write_audit(
        user_email=user["email"],
        action="chat.copresence.invite",
        details={"source": session_id, "co_session": s1.id, "invitee": invitee_email},
    )
    return {"session_id": s1.id, "is_co_session": True}


@router.post("/{session_id}/join-ticket", response_model=CoSessionJoinTicket)
def join_ticket(
    session_id: str,
    request: Request,
    user=Depends(require_chat_access),
    conn=Depends(_get_db),
):
    """Issue a short-lived WS ticket for a live participant of a co-session.

    SR-9: only a user with an active (left_at IS NULL) participant row
    can obtain a ticket.  Strangers receive 403.

    The ticket is an opaque secret (same coordination-backed ticket
    mechanism as the primary stream path) carrying
    (session_id, participant_email).  The WS join
    route /api/chat/sessions/{id}/join consumes it, re-verifies
    participant membership (SR-9), and calls add_sink.
    """
    deny_principal(user)
    refuse_driving_another_session(request, user, session_id)
    repo = _get_repo(request)
    parts = repo.get_session_participants(session_id)
    if not any(p.user_email == user["email"] and p.left_at is None for p in parts):
        raise HTTPException(403, "not a live participant")
    session_audience.refuse_if_private(session_id, user["id"])
    from app.api.chat import _issue_ticket

    from app.auth.critical_actions import is_person_credential

    ticket = _issue_ticket(session_id, user["email"], by_person=is_person_credential(request, user))
    from app.chat.audit import write_audit

    write_audit(
        user_email=user["email"],
        action="chat.copresence.join",
        details={"session_id": session_id},
    )
    return {
        "ticket": ticket,
        "ws": f"/api/chat/sessions/{session_id}/join?ticket={ticket}",
    }


def _leaving_role(request: Request, session_id: str, user_email: str) -> Literal["owner", "participant"]:
    repo = _get_repo(request)
    s = repo.get_session(session_id)
    if s is None:
        raise HTTPException(404, "session not found")
    if s.user_email == user_email:
        return "owner"
    if s.is_co_session and any(
        p.user_email == user_email and p.left_at is None for p in repo.get_session_participants(session_id)
    ):
        return "participant"
    raise HTTPException(403, "not a participant of this session")


@router.post("/{session_id}/leave", response_model=CoSessionLeft)
async def leave(
    session_id: str,
    request: Request,
    user=Depends(require_chat_access),
    conn=Depends(_get_db),
):
    """Leave a co-session.  Owner leave kills the session; collaborator leave
    triggers the narrowed-intersection respawn (SR-7).
    """
    deny_principal(user)
    role = await asyncio.to_thread(_leaving_role, request, session_id, user["email"])
    if role == "owner":
        await _get_manager(request).kill(session_id, reason="owner_leave")
    else:
        await _get_manager(request).leave_session(session_id, user["email"])
    from app.chat.audit import write_audit

    write_audit(
        user_email=user["email"],
        action="chat.copresence.leave",
        details={"session_id": session_id, "role": role},
    )
    return {"ok": True}


@router.post("/{session_id}/fork", response_model=CoSessionForked)
def fork(
    session_id: str,
    request: Request,
    user=Depends(require_chat_access),
    conn=Depends(_get_db),
):
    """Fork a co-session into a private session for the calling participant.

    Copies the full co-session transcript (governed by the caller's own grants).
    Only available to live (left_at IS NULL) participants.
    """
    deny_principal(user)
    repo = _get_repo(request)
    parts = repo.get_session_participants(session_id)
    if not any(p.user_email == user["email"] and p.left_at is None for p in parts):
        raise HTTPException(403, "not a participant")
    source = repo.get_session(session_id)
    if source is not None and source.user_email != user["email"]:
        session_audience.refuse_if_private(session_id, user["id"])
    new_id = repo.fork_co_session_to_private(
        source_session_id=session_id,
        owner_email=user["email"],
        session_id=_engine_session_id(request),
        origin=inherited_origin(session_id),
    )
    return {"session_id": new_id}
