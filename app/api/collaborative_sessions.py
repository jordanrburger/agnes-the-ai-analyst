from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.api.chat_channel_contributions import require_shared_context_enabled
from app.api.chat_channels import _channel_ctx, _person, require_channels_enabled
from app.auth.access import require_agent_profiles_enabled
from src.audit_helpers import WindowedAuditGate, log_safe
from src.chat_channels import collaborative as cs
from src.chat_channels import config as channel_config
from src.chat_channels import contributions as cc
from src.repositories import chat_channels_pg as pg
from src.request_memo import request_memo_scope

DISABLED_CODE = "collaborative_sessions_disabled"
READ_AUDIT_WINDOW_SECONDS = 300
_READ_GATE = WindowedAuditGate(window_s=READ_AUDIT_WINDOW_SECONDS)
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


class HarnessScope(BaseModel):
    """What a member lends: the connections they picked by id (their read-only tools only), whether their tables and collections, and whether their Store skills. Nothing is lent that is not picked."""

    connections: list[str] = Field(default_factory=list, max_length=50)
    data: bool = False
    skills: bool = False


class HarnessOptionsOut(BaseModel):
    source: Literal["server"] = "server"
    decision_function_ready: bool = True
    connections: list[HarnessConnectionOut] = Field(default_factory=list)
    tables: int = 0
    collections: int = 0
    skills: int = 0


class HarnessUseOut(BaseModel):
    id: str
    tool: str
    request: str
    status: str
    decision: str | None = None
    reason: str | None = None
    asker: PersonOut | None = None
    turn_id: str | None = None
    created_at: datetime


class HarnessUsesOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[HarnessUseOut]


class HarnessOut(BaseModel):
    contribution_id: str
    usable: bool
    unusable_reason: str | None = None
    summary: str | None = None
    connections: list[HarnessConnectionOut] = Field(default_factory=list)
    tables: int = 0
    collections: int = 0
    skills: int = 0
    scope: HarnessScope | None = None


class GuardRailsOut(BaseModel):
    markdown: str
    updated_at: datetime
    scope: HarnessScope | None = None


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
    my_sharing_rules: str | None = None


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
    scope: HarnessScope | None = None


class CollaborativeSessionInviteBody(BaseModel):
    invitees: list[str] = Field(min_length=1, max_length=cs.INVITEES_MAX)
    message: str | None = Field(default=None, max_length=cs.INVITE_MESSAGE_MAX_CHARS)


class InvitationsOut(BaseModel):
    invitations: list[InvitationOut]


class AcceptBody(BaseModel):
    guard_rails: str | None = Field(default=None, max_length=cs.GUARD_RAILS_MAX_CHARS)
    consent: bool = False
    scope: HarnessScope | None = None


class DeclineOut(BaseModel):
    id: str
    status: str


class GuardRailsBody(BaseModel):
    markdown: str = Field(min_length=1, max_length=cs.GUARD_RAILS_MAX_CHARS)
    scope: HarnessScope | None = None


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
    decided_by: str | None = None
    overturned: bool = False
    created_at: datetime
    answered_at: datetime | None = None


class QuestionListOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[QuestionOut]


class GuardRailAnswerBody(BaseModel):
    decision: Literal["allow", "refuse"]
    note: str | None = Field(default=None, max_length=cs.INVITE_MESSAGE_MAX_CHARS)


class GuardRailAnswerOut(BaseModel):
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
    """Promote one of the caller's conversations, or a Claude Code or Codex session (`session`: its tool, session id and user and assistant messages; `source_conversation_id` becomes `<tool>:<session id>`), into a Collaborative Session; with neither, the main session starts empty. Giving both is `422 promote_source_ambiguous`. A Collaborative Session is a contributed channel of kind `collaborative_session` whose main session starts with the conversation's transcript (each imported message carries `imported_from_conversation_id`), with the caller as owner lending the part of their harness they pick (`scope`) under their own `guard_rails` (required, Markdown, no secrets), their member session, and one pending invitation per invitee (emails or user ids, at most 20, each notified in their inbox and by Slack or Telegram where linked). The agent is the conversation's agent when the caller may run it and its owner allows channels, else the caller's default agent, which its owner must already allow in channels (`403 agent_not_allowed_in_channels` with `agent_slug` otherwise; promotion never changes that setting). `goal` defaults to the title; `artifact_id` must be one the conversation wrote. `consent` must be true. The conversation stays as it is. `404 conversation_not_found`, `409 conversation_not_promotable` (a co-session, a channel seat or an agent's conversation, with `reason`), `409 conversation_already_promoted` with `collaborative_session_id`, `409 collaborative_session_agent_unavailable`, `422 guard_rails_required|guard_rails_too_long|guard_rails_contains_secret`, `422 contribution_consent_required`, `422 invitee_not_found|invitee_lacks_chat|invitee_is_you|too_many_invitees` naming the `invitee`, `422 artifact_not_in_conversation`."""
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
            scope=body.scope.model_dump() if body.scope else None,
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
        },
    )
    return cs.detail_view(
        channel,
        user,
        imported_messages=result["imported"],
    )


@router.get("/collaborative-sessions", response_model=SessionListOut)
def list_collaborative_sessions(conversation_id: str | None = None, user: dict = Depends(_person)) -> dict:
    """The caller's Collaborative Sessions (the ones they are a member of, newest first, each with its unread count across the main session and the caller's own member session) and the invitations waiting for them, each with the drafted guard rails and the consent text to show before accepting. `conversation_id` narrows the sessions to the ones promoted from that conversation."""
    return cs.list_view(user, conversation_id=conversation_id)


@router.get("/collaborative-sessions/{session_id}", response_model=SessionOut)
def get_collaborative_session(session_id: str, user: dict = Depends(_person)) -> dict:
    """One Collaborative Session for a member: its agent, main session, artifact, every member with their role, member session, guard rails and lent harness resolved now (`usable`, `unusable_reason` and what it holds), and the invitations. `404 collaborative_session_not_found` for a non-member, an invitee who has not accepted included."""
    channel, _member = _session(session_id, user)
    if _READ_GATE.should_log((user["id"], channel["id"], "detail")):
        _audit(user, "collaborative_session.read", channel["id"], {})
    return cs.detail_view(channel, user)


@router.post("/collaborative-sessions/{session_id}/invitations", response_model=InvitationsOut, status_code=201)
def invite_to_collaborative_session(
    session_id: str, body: CollaborativeSessionInviteBody, user: dict = Depends(_person)
) -> dict:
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
    return {"invitations": cs.invitation_views(channel, rows, viewer_id=user["id"])}


@router.post("/collaborative-sessions/{session_id}/invitations/{invitation_id}/accept", response_model=SessionOut)
def accept_collaborative_session_invitation(
    session_id: str, invitation_id: str, body: AcceptBody, user: dict = Depends(_person)
) -> dict:
    """Accept an invitation: the caller joins as a member, their `guard_rails` are stored (left out: the drafted text as it is), the part of their harness they pick (`scope`) is lent as one `harness` contribution, their member session is created and the main session gets a `member_joined:<user_id>` note. `consent` must be true. `404 invitation_not_found` (not the caller's), `409 invitation_not_pending` with its `current_status` (also when two accepts race), `422 guard_rails_*`, `422 contribution_consent_required`, `422 member_lacks_chat`, `409 member_limit_reached`, `409 channel_archived`."""
    try:
        channel = cs.accept(
            invitation_id,
            user,
            session_id=session_id,
            guard_rails=body.guard_rails,
            consent=body.consent,
            scope=body.scope.model_dump() if body.scope else None,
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
    return {"markdown": row["markdown"], "updated_at": row["updated_at"], "scope": row["scope"]}


@router.put("/collaborative-sessions/{session_id}/guard-rails/me", response_model=GuardRailsOut)
def put_my_collaborative_guard_rails(session_id: str, body: GuardRailsBody, user: dict = Depends(_person)) -> dict:
    """Replace the caller's guard rails document in this session; it applies from the next use of their harness. `422 guard_rails_required|guard_rails_too_long|guard_rails_contains_secret`."""
    channel, _member = _session(session_id, user)
    try:
        row = cs.put_guard_rails(
            channel, user, body.markdown, body.scope.model_dump() if body.scope is not None else None
        )
    except cs.CollaborativeError as exc:
        raise _from(exc) from exc
    _audit(
        user,
        "collaborative_session.guard_rails_update",
        channel["id"],
        {"chars": len(row["markdown"]), "scope": row["scope"]},
    )
    return {"markdown": row["markdown"], "updated_at": row["updated_at"], "scope": row["scope"]}


@router.get("/collaborative-sessions/{session_id}/harness-uses", response_model=HarnessUsesOut)
def list_my_harness_uses(session_id: str, limit: int = 100, user: dict = Depends(_person)) -> dict:
    """Every use of the caller's lent harness in this session, newest first, at most 200: the tool, a short form of its arguments, the outcome (`done`, `blocked`, `error`), the guard-rail decision and its reason, and who asked. Only the lender sees this list."""
    channel, _member = _session(session_id, user)
    return {"data": cs.harness_uses(channel, user, limit=limit)}


@router.get("/me/harness-options", response_model=HarnessOptionsOut)
def get_my_harness_options(user: dict = Depends(_person)) -> dict:
    """What the caller could lend to a Collaborative Session right now, to pick their scope from: the connections they are signed in to with their read-only tool counts, how many tables and collections they can read, and how many Store skills they have."""
    from src.chat_channels import contributions as cc

    return cc.harness_options(user)


@router.get("/collaborative-sessions/{session_id}/guard-rail-questions", response_model=QuestionListOut)
def list_guard_rail_questions(
    session_id: str, status: str | None = None, mine: bool = True, user: dict = Depends(_person)
) -> dict:
    """The questions the decision function asked about uses of a lent harness, and the uses it refused (`decided_by: "classifier"`, status `refused`, which the lender can overturn with `…/answer`): by default the caller's own as a lender (`mine=false` adds the ones about the caller's own uses as an asker; a question carries the asker's message, so nobody else sees it), newest first, `status` one of `open`, `allowed`, `refused`, `cancelled`. Each carries the asker, the tool and its arguments, the decision function's reason and its `proposal` (the answer it expects the lender to give); `overturned` marks a refusal the lender allowed anyway."""
    channel, _member = _session(session_id, user)
    if not mine and _READ_GATE.should_log((user["id"], channel["id"], "questions")):
        _audit(user, "collaborative_session.questions_read", channel["id"], {"status": status})
    return {"source": "server", "data": cs.list_questions(channel, user, status=status, mine_only=mine)}


@router.post(
    "/collaborative-sessions/{session_id}/guard-rail-questions/{question_id}/answer", response_model=GuardRailAnswerOut
)
async def answer_guard_rail_question(
    session_id: str, question_id: str, body: GuardRailAnswerBody, user: dict = Depends(_person)
) -> dict:
    """The lender answers an open question: `allow` or `refuse`, with an optional `note`. The answer is kept as a precedent for later decisions on that lender's harness, the waiting call is closed, and the lender's answer goes into the main session as a message from their member session (the same path as `post_to_main`), which starts a main-session turn where the agent retries the use when it was allowed. A question the decision function refused (`decided_by: classifier`, status `refused`) is overturned the same way with `allow`: the lender takes the responsibility, the answer says so in the main session and the agent retries; `refuse` on it answers `409 question_not_open`. `404 question_not_found` (not the caller's), `409 question_not_open`. `retry_refusal` names why no turn started (`channel_thread_busy`, `chat_disabled`, …) when that happened."""
    import asyncio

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
        {
            "question_id": question_id,
            "decision": body.decision,
            "tool": view.get("tool"),
            "overturned": bool(view.get("overturned")),
        },
    )
    from src.chat_channels import member_sessions

    text = cs.retry_text(view, body.decision, body.note)
    try:
        result = await asyncio.to_thread(
            member_sessions.post_to_main, channel, user["id"], text, turn_id=None, actor_user_id=user["id"]
        )
    except cs.CollaborativeError as exc:
        return {"question": view, "retry_refusal": exc.code}
    return {"question": view, "retry_turn": result.get("turn"), "retry_refusal": result.get("no_turn_reason")}
