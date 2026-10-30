from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.chat_channel_contributions import _seat, require_shared_context_enabled
from app.api.chat_channels import require_channels_enabled
from app.api.collaborative_sessions import require_collaborative_sessions_enabled
from app.auth.access import require_agent_profiles_enabled
from src.audit_helpers import log_safe
from src.chat_channels import contributions as cc
from src.chat_channels import member_sessions as ms
from src.chat_channels.collaborative import CollaborativeError
from src.request_memo import request_memo_scope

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

TEXT_MAX_CHARS = 100_000


class PersonRefOut(BaseModel):
    user_id: str
    name: str


class SessionMessageOut(BaseModel):
    id: str
    seq: int
    author_kind: str
    author: str
    body: str
    created_at: datetime
    from_thread_id: str | None = None
    from_session: str | None = None
    on_behalf_of: str | None = None
    reply_to_message_id: str | None = None


class SessionChangesOut(BaseModel):
    thread_id: str
    user_id: str | None = None
    name: str | None = None
    read_seq: int
    last_seq: int
    new: int
    omitted: int
    messages: list[SessionMessageOut]


class MemberRequestOut(BaseModel):
    id: str
    user_id: str
    name: str
    text: str
    status: str
    created_by_turn_id: str | None = None
    created_at: datetime
    done_at: datetime | None = None


class ChangesOut(BaseModel):
    source: Literal["server"] = "server"
    channel_id: str
    member: PersonRefOut
    member_session_thread_id: str | None = None
    main: SessionChangesOut | None = None
    member_sessions: list[SessionChangesOut]
    requests: list[MemberRequestOut]
    text: str


class MemberRequestListOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[MemberRequestOut]


class MemberSessionOut(BaseModel):
    source: Literal["server"] = "server"
    thread_id: str
    user_id: str
    name: str
    last_seq: int
    messages: list[SessionMessageOut]


class SeatEventsOut(BaseModel):
    source: Literal["server"] = "server"
    thread_id: str
    after_seq: int
    last_seq: int
    more: bool
    waited_ms: int
    timed_out: bool
    messages: list[SessionMessageOut]
    text: str


class TurnRefOut(BaseModel):
    id: str
    status: str


class CrossSessionOut(BaseModel):
    thread_id: str
    message: SessionMessageOut
    turn: TurnRefOut | None = None
    no_turn_reason: str | None = None


class RequestCreatedOut(CrossSessionOut):
    request: MemberRequestOut


class PostToMainBody(BaseModel):
    text: str = Field(min_length=1, max_length=TEXT_MAX_CHARS)


class MessageSessionBody(BaseModel):
    user_id: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=TEXT_MAX_CHARS)


class RequestCreateBody(BaseModel):
    user_id: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=ms.REQUEST_TEXT_MAX_CHARS)


def _error(status: int, code: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, **extra})


def _from(exc: CollaborativeError) -> HTTPException:
    return _error(exc.status, exc.code, **exc.detail)


def _collab_seat(seat: tuple[Any, dict] = Depends(_seat)) -> tuple[Any, dict, dict]:
    from src.repositories import chat_channel_repo

    principal, channel = seat
    if not cc.is_collaborative(channel):
        raise _error(409, "channel_not_collaborative")
    thread = chat_channel_repo().get_thread(principal.thread_id)
    if thread is None or thread["channel_id"] != channel["id"]:
        raise _error(404, "channel_thread_not_found")
    return principal, channel, thread


def _member_of(thread: dict) -> str:
    member = thread.get("member_session_user_id")
    if not member:
        raise _error(409, "main_session_has_no_member")
    return str(member)


def _main_only(channel: dict, thread: dict) -> None:
    if thread["id"] != channel.get("main_thread_id"):
        raise _error(409, "main_session_only")


@router.get("/channel-seat/collab/changes", response_model=ChangesOut)
def seat_session_changes(seat: tuple[Any, dict, dict] = Depends(_collab_seat)) -> dict:
    """For the session's agent in a member session only (a seat token): what changed since the member last looked. `main` holds the main session's messages after the member's read mark, `member_sessions` the other members' sessions with messages after the member's read marks, `requests` the open requests the main session addressed to this member, and `text` the same as prose. A thread the member never read gives its last 50 messages; each thread gives at most its 50 newest, `omitted` counts the rest. Each message carries `from_thread_id` / `from_session` and `on_behalf_of` when another session's agent sent it. `409 main_session_has_no_member` in the main session, `409 channel_not_collaborative`."""
    _principal, channel, thread = seat
    member = _member_of(thread)
    changes = ms.changes_since(channel, member)
    return {"source": "server", **changes, "text": ms.render(changes)}


@router.get("/channel-seat/collab/requests", response_model=MemberRequestListOut)
def seat_member_requests(seat: tuple[Any, dict, dict] = Depends(_collab_seat)) -> dict:
    """For the session's agent only: the open requests the main session addressed to this member session's member, oldest first. In the main session: every open request of the session."""
    _principal, channel, thread = seat
    member = thread.get("member_session_user_id")
    return {"source": "server", "data": ms.list_requests(channel, user_id=str(member) if member else None)}


@router.get("/channel-seat/collab/events", response_model=SeatEventsOut)
async def seat_events_wait(
    after_seq: int | None = Query(default=None, ge=0),
    wait: int = Query(default=0, ge=0, le=ms.EVENTS_WAIT_MAX_SECONDS),
    seat: tuple[Any, dict, dict] = Depends(_collab_seat),
) -> dict:
    """For the session's agent inside a turn (a seat token): the messages that arrived in this session's thread after `after_seq`, written by someone other than this agent (a member, another session's agent, the main session, a system note shown to members), oldest first and at most 50. Waits up to `wait` seconds (0 to 90) for the first one and answers as soon as one arrives; `timed_out` says nothing came. Without `after_seq` the cursor is the message that started this turn, so a bare call asks what arrived since the turn began. `last_seq` is the cursor to pass next time; `more` says the thread holds further messages past it. `text` is the same as prose, fenced as untrusted content. `409 channel_not_collaborative`."""
    principal, channel, thread = seat
    cursor = after_seq if after_seq is not None else await asyncio.to_thread(ms.turn_cursor, thread, principal.turn_id)
    asked = cursor
    started = time.monotonic()
    deadline = started + wait
    while True:
        events = await asyncio.to_thread(ms.events_since, channel, thread, cursor)
        if events["messages"]:
            break
        cursor = events["last_seq"]
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        await asyncio.sleep(min(1.0, remaining))
    events["after_seq"] = asked
    return {
        "source": "server",
        **events,
        "waited_ms": int((time.monotonic() - started) * 1000),
        "timed_out": not events["messages"],
        "text": ms.render_events(events),
    }


@router.get("/channel-seat/collab/member-sessions/{user_id}", response_model=MemberSessionOut)
def seat_member_session_read(
    user_id: str,
    limit: int = Query(default=ms.READ_LIMIT_DEFAULT, ge=1, le=ms.READ_LIMIT_MAX),
    seat: tuple[Any, dict, dict] = Depends(_collab_seat),
) -> dict:
    """For the session's agent only: the newest `limit` messages (default 50, at most 200) of a member's member session, oldest first. Every member reads every member session. `404 member_session_not_found`."""
    principal, channel, _thread = seat
    try:
        out = ms.member_session_read(channel, user_id, limit)
    except CollaborativeError as exc:
        raise _from(exc) from exc
    log_safe(
        user_id=principal.actor_user_id,
        action="collaborative_session.member_session_read",
        resource=f"chat_channel:{channel['id']}",
        params={"member_user_id": user_id, "turn_id": principal.turn_id},
    )
    return {"source": "server", **out}


@router.post("/channel-seat/collab/post-to-main", response_model=CrossSessionOut, status_code=201)
def seat_post_to_main(body: PostToMainBody, seat: tuple[Any, dict, dict] = Depends(_collab_seat)) -> dict:
    """For the session's agent in a member session only: post `text` into the main session as a message from this member session (`from_thread_id` = this session, `on_behalf_of` = its member), and start a main-session turn with the member as its actor. Post only a text the member agreed to. The message is stored whatever happens to the turn: `turn` is null and `no_turn_reason` says why when no turn started (`channel_thread_busy`, `concurrency_cap`, `chat_disabled`, or an admission refusal); the main session's agent then sees it on its next turn. `409 main_session_has_no_member` in the main session, `409 main_session_missing`, `409 thread_closed`, `409 channel_archived`, `422 message_empty`, `422 message_too_long`."""
    principal, channel, thread = seat
    member = _member_of(thread)
    try:
        return ms.post_to_main(
            channel, member, body.text, turn_id=principal.turn_id, actor_user_id=principal.actor_user_id
        )
    except CollaborativeError as exc:
        raise _from(exc) from exc


@router.post("/channel-seat/collab/message-session", response_model=CrossSessionOut, status_code=201)
def seat_message_session(body: MessageSessionBody, seat: tuple[Any, dict, dict] = Depends(_collab_seat)) -> dict:
    """For the session's agent only: send `text` into the member session of member `user_id`, from this session (a member session or the main session). Nothing else in the target session changes. Its member is notified (`collaborative_session_message`) and the target session's agent gets a turn with that member as its actor, except when this turn was itself started by a message from another session: then the message lands without a turn (`no_turn_reason: "reply"`), so two sessions never answer each other in a loop. `no_turn_reason` also carries why an expected turn did not start. `404 member_not_found`, `409 member_session_not_found`, `422 message_to_own_session`, `409 thread_closed`, `409 channel_archived`, `422 message_empty`, `422 message_too_long`."""
    principal, channel, thread = seat
    try:
        return ms.message_session(
            channel,
            thread["id"],
            thread.get("member_session_user_id"),
            body.user_id,
            body.text,
            turn_id=principal.turn_id,
            actor_user_id=principal.actor_user_id,
        )
    except CollaborativeError as exc:
        raise _from(exc) from exc


@router.post("/channel-seat/collab/requests", response_model=RequestCreatedOut, status_code=201)
def seat_member_request_create(body: RequestCreateBody, seat: tuple[Any, dict, dict] = Depends(_collab_seat)) -> dict:
    """For the session's agent in the main session only: address a request to member `user_id` ("confirm the GCP numbers for September"). The request is stored open and reaches the member's session as a message from the main session, under the same turn and loop rule as `message-session`. Close it with `requests/{id}/done` once the member's session answered. `409 main_session_only`, `404 member_not_found`, `409 member_session_not_found`, `422 message_empty`, `422 message_too_long` (at most 2000 characters)."""
    principal, channel, thread = seat
    _main_only(channel, thread)
    try:
        return ms.create_request(
            channel, body.user_id, body.text, principal.turn_id, actor_user_id=principal.actor_user_id
        )
    except CollaborativeError as exc:
        raise _from(exc) from exc


@router.post("/channel-seat/collab/requests/{request_id}/done", response_model=MemberRequestOut)
def seat_member_request_done(request_id: str, seat: tuple[Any, dict, dict] = Depends(_collab_seat)) -> dict:
    """For the session's agent in the main session only: mark a member request done, when the answer from the member's session arrived. `409 main_session_only`, `404 request_not_found`, `409 request_not_open` with its `current_status`."""
    principal, channel, thread = seat
    _main_only(channel, thread)
    try:
        return ms.request_done(channel, request_id, turn_id=principal.turn_id, actor_user_id=principal.actor_user_id)
    except CollaborativeError as exc:
        raise _from(exc) from exc
