from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.api.chat_channel_contributions import require_shared_context_enabled
from app.api.chat_channels import _channel_ctx, _person, require_channels_enabled
from app.auth.access import require_agent_profiles_enabled
from src.audit_helpers import log_safe
from src.chat_channels import collaborative as cs
from src.chat_channels import config as channel_config
from src.chat_channels import contributions as cc
from src.repositories import chat_channels_pg as pg
from src.request_memo import request_memo_scope

DISABLED_CODE = "collaborative_sessions_disabled"
MANAGER_ROLES = (pg.ROLE_OWNER, pg.ROLE_MANAGER)


def require_collaborative_sessions_enabled() -> None:
    if not channel_config.collaborative_sessions_enabled():
        raise HTTPException(status_code=404, detail={"code": DISABLED_CODE})


router = APIRouter(
    prefix="/api/v1",
    tags=["collaborative-sessions"],
    dependencies=[
        Depends(request_memo_scope),
        Depends(require_channels_enabled),
        Depends(require_agent_profiles_enabled),
        Depends(require_shared_context_enabled),
        Depends(require_collaborative_sessions_enabled),
    ],
)


class PersonOut(BaseModel):
    user_id: str
    name: str | None = None
    email: str | None = None


class AgentOut(BaseModel):
    id: str
    slug: str | None = None
    name: str | None = None


class HarnessConnectionOut(BaseModel):
    id: str
    name: str
    tools: int


class HarnessOut(BaseModel):
    contribution_id: str
    usable: bool
    unusable_reason: str | None = None
    summary: str | None = None
    connections: list[HarnessConnectionOut] = Field(default_factory=list)
    tables: int = 0
    collections: int = 0
    skills: int = 0
    memory_notes: int = 0
    instructions: int = 0
    job_description: bool = False


class GuardRailsOut(BaseModel):
    markdown: str
    updated_at: datetime


class MemberOut(BaseModel):
    user_id: str
    name: str | None = None
    email: str | None = None
    role: str
    joined_at: datetime
    member_session_thread_id: str | None = None
    guard_rails: GuardRailsOut | None = None
    harness: HarnessOut | None = None


class InvitationOut(BaseModel):
    id: str
    session_id: str
    user_id: str
    name: str | None = None
    email: str | None = None
    invited_by: PersonOut
    message: str | None = None
    drafted_guard_rails: str | None = None
    status: str
    created_at: datetime
    answered_at: datetime | None = None


class SessionOut(BaseModel):
    id: str
    title: str
    goal: str
    agent: AgentOut
    my_role: str
    main_thread_id: str | None = None
    my_member_session_thread_id: str | None = None
    artifact_id: str | None = None
    source_conversation_id: str | None = None
    consent_text: str
    agent_allowed_in_channels: bool = False
    imported_messages: int | None = None
    members: list[MemberOut]
    invitations: list[InvitationOut]
    created_at: datetime
    archived: bool


class SessionSummaryOut(BaseModel):
    id: str
    title: str
    goal: str
    owner: PersonOut | None = None
    my_role: str
    member_count: int
    pending_invitations: int
    main_thread_id: str | None = None
    my_member_session_thread_id: str | None = None
    unread: int
    last_activity_at: datetime | None = None
    artifact_id: str | None = None
    source_conversation_id: str | None = None
    created_at: datetime
    archived: bool


class MyInvitationOut(BaseModel):
    id: str
    session_id: str
    title: str
    goal: str
    invited_by: PersonOut
    message: str | None = None
    drafted_guard_rails: str | None = None
    consent_text: str
    created_at: datetime


class SessionListOut(BaseModel):
    source: Literal["server"] = "server"
    sessions: list[SessionSummaryOut]
    invitations: list[MyInvitationOut]


class SessionMessageIn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=cs.IMPORTED_MESSAGE_MAX_CHARS)


class ExternalSessionIn(BaseModel):
    """A Claude Code or Codex session to start the main session from: the tool, its session id and its user and assistant messages in order."""

    tool: Literal["claude_code", "codex"]
    session_id: str = Field(min_length=1, max_length=150, pattern=r"^[A-Za-z0-9_\-]+$")
    messages: list[SessionMessageIn] = Field(min_length=1, max_length=cs.IMPORTED_MESSAGES_MAX)


class CreateBody(BaseModel):
    conversation_id: str | None = Field(default=None, min_length=1, max_length=200)
    session: ExternalSessionIn | None = None
    title: str = Field(min_length=1, max_length=400)
    goal: str | None = Field(default=None, max_length=cs.GOAL_MAX_CHARS)
    invitees: list[str] = Field(default_factory=list, max_length=cs.INVITEES_MAX)
    message: str | None = Field(default=None, max_length=cs.INVITE_MESSAGE_MAX_CHARS)
    guard_rails: str = Field(min_length=1, max_length=cs.GUARD_RAILS_MAX_CHARS)
    artifact_id: str | None = Field(default=None, max_length=200)
    consent: bool = False


class InviteBody(BaseModel):
    invitees: list[str] = Field(min_length=1, max_length=cs.INVITEES_MAX)
    message: str | None = Field(default=None, max_length=cs.INVITE_MESSAGE_MAX_CHARS)


class InvitationsOut(BaseModel):
    invitations: list[InvitationOut]


class AcceptBody(BaseModel):
    guard_rails: str | None = Field(default=None, max_length=cs.GUARD_RAILS_MAX_CHARS)
    consent: bool = False


class DeclineOut(BaseModel):
    id: str
    status: str


class GuardRailsBody(BaseModel):
    markdown: str = Field(min_length=1, max_length=cs.GUARD_RAILS_MAX_CHARS)


class QuestionOut(BaseModel):
    id: str
    session_id: str
    lender: PersonOut
    asker: PersonOut | None = None
    contribution_id: str | None = None
    turn_id: str | None = None
    thread_id: str | None = None
    tool: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    description: str | None = None
    mutating: bool = False
    asking_message: str | None = None
    reason: str | None = None
    proposal: str | None = None
    status: str
    note: str | None = None
    created_at: datetime
    answered_at: datetime | None = None


class QuestionListOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[QuestionOut]


class AnswerBody(BaseModel):
    decision: Literal["allow", "refuse"]
    note: str | None = Field(default=None, max_length=cs.INVITE_MESSAGE_MAX_CHARS)


class AnswerOut(BaseModel):
    question: QuestionOut
    retry_turn: dict[str, Any] | None = None
    retry_refusal: str | None = None


def _error(status: int, code: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, **extra})


def _from(exc: cs.CollaborativeError) -> HTTPException:
    return _error(exc.status, exc.code, **exc.detail)


def _audit(user: dict, action: str, channel_id: str, params: dict) -> None:
    log_safe(user_id=user["id"], action=action, resource=f"chat_channel:{channel_id}", params=params)


def _session(session_id: str, user: dict) -> tuple[dict, dict]:
    try:
        channel, member, _items = _channel_ctx(session_id, user, require_readable=False)
    except HTTPException as exc:
        if isinstance(exc.detail, dict) and exc.detail.get("code") == "channel_not_found":
            raise _error(404, "collaborative_session_not_found") from exc
        raise
    if not cc.is_collaborative(channel):
        raise _error(404, "collaborative_session_not_found")
    return channel, member


def _require_manager(member: dict) -> None:
    if member["role"] not in MANAGER_ROLES:
        raise _error(403, "channel_role_required", required=sorted(MANAGER_ROLES))


def _require_open(channel: dict) -> None:
    if channel.get("archived_at") is not None:
        raise _error(409, "channel_archived")


@router.post("/collaborative-sessions", response_model=SessionOut, status_code=201)
def create_collaborative_session(body: CreateBody, user: dict = Depends(_person)) -> dict:
    """Promote one of the caller's conversations, or a Claude Code or Codex session (`session`: its tool, session id and user and assistant messages; `source_conversation_id` becomes `<tool>:<session id>`), into a Collaborative Session; with neither, the main session starts empty. Giving both is `422 promote_source_ambiguous`. A Collaborative Session is a contributed channel of kind `collaborative_session` whose main session starts with the conversation's transcript (each imported message carries `imported_from_conversation_id`), with the caller as owner lending their whole harness under their own `guard_rails` (required, Markdown, no secrets), their member session, and one pending invitation per invitee (emails or user ids, at most 20, each notified in their inbox and by Slack or Telegram where linked). The agent is the conversation's agent when the caller may run it and its owner allows channels, else the caller's default agent, which is allowed in channels on the spot (`agent_allowed_in_channels`). `goal` defaults to the title; `artifact_id` must be one the conversation wrote. `consent` must be true. The conversation stays as it is. `404 conversation_not_found`, `409 conversation_not_promotable` (a co-session, a channel seat or an agent's conversation, with `reason`), `409 conversation_already_promoted` with `collaborative_session_id`, `409 collaborative_session_agent_unavailable`, `422 guard_rails_required|guard_rails_too_long|guard_rails_contains_secret`, `422 contribution_consent_required`, `422 invitee_not_found|invitee_lacks_chat|invitee_is_you|too_many_invitees` naming the `invitee`, `422 artifact_not_in_conversation`."""
    try:
        result = cs.promote(
            user,
            conversation_id=body.conversation_id,
            title=body.title,
            goal=body.goal,
            invitees=body.invitees,
            message=body.message,
            guard_rails=body.guard_rails,
            artifact_id=body.artifact_id,
            consent=body.consent,
            session=body.session.model_dump() if body.session else None,
        )
    except cs.CollaborativeError as exc:
        raise _from(exc) from exc
    channel = result["channel"]
    _audit(
        user,
        "collaborative_session.create",
        channel["id"],
        {
            "conversation_id": body.conversation_id,
            "source": channel.get("source_conversation_id"),
            "agent_id": channel["agent_id"],
            "imported_messages": result["imported"],
            "invitations": len(result["invitations"]),
            "artifact_id": body.artifact_id,
            "agent_allowed_in_channels": result["agent_allowed_in_channels"],
        },
    )
    return cs.detail_view(
        channel,
        user,
        agent_allowed_in_channels=result["agent_allowed_in_channels"],
        imported_messages=result["imported"],
    )


@router.get("/collaborative-sessions", response_model=SessionListOut)
def list_collaborative_sessions(conversation_id: str | None = None, user: dict = Depends(_person)) -> dict:
    """The caller's Collaborative Sessions (the ones they are a member of, newest first, each with its unread count across the main session and every member session) and the invitations waiting for them, each with the drafted guard rails and the consent text to show before accepting. `conversation_id` narrows the sessions to the ones promoted from that conversation."""
    return cs.list_view(user, conversation_id=conversation_id)


@router.get("/collaborative-sessions/{session_id}", response_model=SessionOut)
def get_collaborative_session(session_id: str, user: dict = Depends(_person)) -> dict:
    """One Collaborative Session for a member: its agent, main session, artifact, every member with their role, member session, guard rails and lent harness resolved now (`usable`, `unusable_reason` and what it holds), and the invitations. `404 collaborative_session_not_found` for a non-member, an invitee who has not accepted included."""
    channel, _member = _session(session_id, user)
    return cs.detail_view(channel, user)


@router.post("/collaborative-sessions/{session_id}/invitations", response_model=InvitationsOut, status_code=201)
def invite_to_collaborative_session(session_id: str, body: InviteBody, user: dict = Depends(_person)) -> dict:
    """Invite more people (owners and managers). Same invitee refusals as creation, plus `409 already_member` and `409 already_invited`, each naming the `invitee`."""
    channel, member = _session(session_id, user)
    _require_manager(member)
    _require_open(channel)
    try:
        people = cs.resolve_invitees(body.invitees, caller=user)
        rows = cs.invite(channel, user, people, body.message)
    except cs.CollaborativeError as exc:
        raise _from(exc) from exc
    _audit(user, "collaborative_session.invite", channel["id"], {"invitations": [r["id"] for r in rows]})
    return {"invitations": cs.invitation_views(channel, rows)}


@router.post("/collaborative-sessions/{session_id}/invitations/{invitation_id}/accept", response_model=SessionOut)
def accept_collaborative_session_invitation(
    session_id: str, invitation_id: str, body: AcceptBody, user: dict = Depends(_person)
) -> dict:
    """Accept an invitation: the caller joins as a member, their `guard_rails` are stored (left out: the drafted text as it is), their whole harness is lent as one `harness` contribution, their member session is created and the main session gets a `member_joined:<user_id>` note. `consent` must be true. `404 invitation_not_found` (not the caller's), `409 invitation_not_pending` with its `status`, `422 guard_rails_*`, `422 contribution_consent_required`, `422 member_lacks_chat`, `409 member_limit_reached`, `409 channel_archived`."""
    try:
        channel = cs.accept(
            invitation_id, user, session_id=session_id, guard_rails=body.guard_rails, consent=body.consent
        )
    except cs.CollaborativeError as exc:
        raise _from(exc) from exc
    _audit(user, "collaborative_session.accept", channel["id"], {"invitation_id": invitation_id})
    return cs.detail_view(channel, user)


@router.post("/collaborative-sessions/{session_id}/invitations/{invitation_id}/decline", response_model=DeclineOut)
def decline_collaborative_session_invitation(
    session_id: str, invitation_id: str, user: dict = Depends(_person)
) -> dict:
    """Decline an invitation. `404 invitation_not_found`, `409 invitation_not_pending`."""
    try:
        row = cs.decline(invitation_id, user, session_id=session_id)
    except cs.CollaborativeError as exc:
        raise _from(exc) from exc
    _audit(user, "collaborative_session.decline", row["channel_id"], {"invitation_id": invitation_id})
    return {"id": row["id"], "status": row["status"]}


@router.delete("/collaborative-sessions/{session_id}/invitations/{invitation_id}", status_code=204)
def cancel_collaborative_session_invitation(
    session_id: str, invitation_id: str, user: dict = Depends(_person)
) -> Response:
    """Cancel a pending invitation (the person who sent it, owners and managers). `404 invitation_not_found`, `409 invitation_not_pending`."""
    channel, member = _session(session_id, user)
    try:
        row = cs.cancel_invitation(channel, invitation_id, user, manager=member["role"] in MANAGER_ROLES)
    except cs.CollaborativeError as exc:
        raise _from(exc) from exc
    _audit(user, "collaborative_session.invitation_cancel", channel["id"], {"invitation_id": row["id"]})
    return Response(status_code=204)


@router.get("/collaborative-sessions/{session_id}/guard-rails/me", response_model=GuardRailsOut)
def get_my_collaborative_guard_rails(session_id: str, user: dict = Depends(_person)) -> dict:
    """The caller's guard rails document in this session: the rules every use of their harness is checked against."""
    channel, _member = _session(session_id, user)
    row = cs.my_guard_rails(channel, user)
    if row is None:
        raise _error(404, "guard_rails_not_found")
    return {"markdown": row["markdown"], "updated_at": row["updated_at"]}


@router.put("/collaborative-sessions/{session_id}/guard-rails/me", response_model=GuardRailsOut)
def put_my_collaborative_guard_rails(session_id: str, body: GuardRailsBody, user: dict = Depends(_person)) -> dict:
    """Replace the caller's guard rails document in this session; it applies from the next use of their harness. `422 guard_rails_required|guard_rails_too_long|guard_rails_contains_secret`."""
    channel, _member = _session(session_id, user)
    try:
        row = cs.put_guard_rails(channel, user, body.markdown)
    except cs.CollaborativeError as exc:
        raise _from(exc) from exc
    _audit(user, "collaborative_session.guard_rails_update", channel["id"], {"chars": len(row["markdown"])})
    return {"markdown": row["markdown"], "updated_at": row["updated_at"]}


@router.get("/collaborative-sessions/{session_id}/guard-rail-questions", response_model=QuestionListOut)
def list_guard_rail_questions(
    session_id: str, status: str | None = None, mine: bool = True, user: dict = Depends(_person)
) -> dict:
    """The questions the decision function asked about uses of a lent harness: by default the caller's own as a lender (`mine=false` lists every member's, since every member reads everything), newest first, `status` one of `open`, `allowed`, `refused`, `cancelled`. Each carries the asker, the tool and its arguments, the decision function's reason and its `proposal` (the answer it expects the lender to give)."""
    channel, _member = _session(session_id, user)
    return {"source": "server", "data": cs.list_questions(channel, user, status=status, mine_only=mine)}


def _retry_thread(channel: dict, view: dict, user: dict) -> str | None:
    from src.repositories import chat_channel_repo

    thread = chat_channel_repo().get_thread(view["thread_id"]) if view.get("thread_id") else None
    if thread is not None and thread.get("member_session_user_id") in (None, user["id"]):
        return str(thread["id"])
    return channel.get("main_thread_id")


@router.post("/collaborative-sessions/{session_id}/guard-rail-questions/{question_id}/answer", response_model=AnswerOut)
async def answer_guard_rail_question(
    session_id: str, question_id: str, body: AnswerBody, user: dict = Depends(_person)
) -> dict:
    """The lender answers an open question: `allow` or `refuse`, with an optional `note`. The answer is kept as a precedent for later decisions on that lender's harness, the waiting call is closed, and the lender's answer is posted as their message into the session (the thread the question came from when the lender may write there, else the main session), which starts a turn where the agent retries the use when it was allowed. `404 question_not_found` (not the caller's), `409 question_not_open`. `retry_refusal` names why no turn started (`channel_thread_busy`, `chat_disabled`, …) when that happened."""
    import asyncio

    from app.api.chat_channels import _admit_mention, _store_message, _turn_dict
    from app.chat import channel_turns
    from app.chat.manager import get_current_chat_manager

    channel, _member = _session(session_id, user)
    try:
        view = await asyncio.to_thread(
            cs.answer_question, channel, user, question_id, decision=body.decision, note=body.note
        )
    except cs.CollaborativeError as exc:
        raise _from(exc) from exc
    _audit(
        user,
        "collaborative_session.guard_rail_answer",
        channel["id"],
        {"question_id": question_id, "decision": body.decision, "tool": view.get("tool")},
    )
    thread_id = await asyncio.to_thread(_retry_thread, channel, view, user)
    if not thread_id:
        return {"question": view, "retry_refusal": "no_thread"}
    text = cs.retry_text(view, body.decision, body.note)
    try:
        stored_channel, message, _mentions = await asyncio.to_thread(_store_message, thread_id, user, text, True)
    except HTTPException as exc:
        code = exc.detail.get("code") if isinstance(exc.detail, dict) else str(exc.detail)
        return {"question": view, "retry_refusal": str(code)}
    manager = get_current_chat_manager()
    if manager is None:
        return {"question": view, "retry_refusal": "chat_disabled"}
    try:
        turn = await asyncio.to_thread(_admit_mention, manager, thread_id, user, stored_channel, message)
    except HTTPException as exc:
        code = exc.detail.get("code") if isinstance(exc.detail, dict) else str(exc.detail)
        return {"question": view, "retry_refusal": str(code)}
    channel_turns.start_turn_task(manager, turn["id"])
    return {"question": view, "retry_turn": _turn_dict(turn)}
