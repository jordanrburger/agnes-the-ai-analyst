from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator

from app.api.agent_conversations import MarkReadBody, _conversation_agent, _conversation_caller
from app.api.agent_runtime import refuse_paused_agent
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import _get_db, get_current_user
from app.auth.session_principal import PRINCIPAL_TYPES, AgentPrincipal
from app.chat.agent_conversations import (
    TOPIC_THREAD,
    max_open_topics,
    new_thread_session_id,
    normalize_topic_title,
    require_conversations_enabled,
    require_topics_enabled,
    thread_view,
)
from app.chat.agent_posting import PostTarget, post_to_agent_thread
from app.chat.types import ChatSession
from app.cursor import check_limit, decode_key_cursor, encode_key_cursor, raise_invalid_cursor
from src.audit_helpers import log_safe
from src.plain_text import is_plain_text
from src.repositories import agent_conversation_repo, agents_repo, chat_message_repo, chat_turns_repo
from src.repositories.agent_conversations_pg import TopicHasTask, TopicLimitReached, TopicNotFound, TurnRunning
from src.source_access import session_audience
from src.voice.instructions import (
    ACCESS_DENIED_MESSAGE,
    InstructionAccessDenied,
    InstructionsUnavailable,
    assert_email_may_use,
)

THREADS_MAX_PAGE_SIZE = 200

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1",
    tags=["agent-topics"],
    dependencies=[
        Depends(require_agent_profiles_enabled),
        Depends(require_conversations_enabled),
        Depends(require_topics_enabled),
    ],
)


class ThreadOut(BaseModel):
    session_id: str
    kind: str
    title: str | None = None
    agent_id: str
    message_count: int
    last_message_at: datetime | None = None
    agent_post_seq: int
    read_seq: int
    unread: bool
    closed_at: datetime | None = None
    created_by: str | None = None
    agent_slug: str | None = None


class ThreadListOut(BaseModel):
    source: Literal["server"] = "server"
    data: list[ThreadOut]
    has_more: bool
    next_cursor: str | None = None


def _validated_topic_title(value: str) -> str:
    if not is_plain_text(value.strip()):
        raise ValueError("title must be plain text (no line breaks, control or invisible formatting characters)")
    title = normalize_topic_title(value)
    if not title:
        raise ValueError("title must not be blank")
    return title


class CreateTopicBody(BaseModel):
    title: str | None = Field(default=None, max_length=400)

    @field_validator("title")
    @classmethod
    def _title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validated_topic_title(value)


class ContinueBody(BaseModel):
    through_turn_id: str = Field(min_length=1, max_length=200)
    title: str | None = Field(default=None, max_length=400)

    @field_validator("title")
    @classmethod
    def _title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validated_topic_title(value)


class ContinueOut(ThreadOut):
    copied: int


class UpdateThreadBody(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=400)
    closed: bool | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validated_topic_title(value)


class AgentPostBody(BaseModel):
    text: str = Field(min_length=1)
    topic_id: str | None = None
    new_topic_title: str | None = None
    key: str | None = None
    sources: list[str] = Field(default_factory=list)
    final: bool = False


class AgentPostOut(BaseModel):
    session_id: str
    message_id: str
    seq: int
    replayed: bool
    topic_created: bool
    title: str | None = None


def _owned_thread(session_id: str, user: dict):
    thread = agent_conversation_repo().get_thread(session_id)
    if thread is None or thread.user_email != user["email"] or not thread.agent_id:
        raise HTTPException(status_code=404, detail={"code": "thread_not_found"})
    agent = agents_repo().get_runnable_by_slug(user["id"], thread.agent_id)
    if agent is None or agent["id"] != thread.agent_id or agent.get("deleted_at") is not None:
        raise HTTPException(status_code=404, detail={"code": "thread_not_found"})
    return thread, agent


def _owned_thread_dep(session_id: str, user: dict = Depends(_conversation_caller)):
    thread, agent = _owned_thread(session_id, user)
    return user, thread, agent


def _thread_key(thread: ChatSession) -> tuple[int, datetime, str]:
    return (1 if thread.agent_thread == "main" else 0, thread.started_at, thread.id)


@router.get("/agents/{agent_id}/threads", response_model=ThreadListOut)
def list_agent_threads(
    include_closed: bool = False,
    closed_only: bool = False,
    limit: int = 50,
    cursor: str | None = None,
    resolved: tuple[dict, dict] = Depends(_conversation_agent),
) -> dict:
    """One page of the caller's main conversation and topics with this agent, the main conversation first, then by creation, newest first: `{data, has_more, next_cursor}`. Closed topics only with `include_closed`, or only closed ones with `closed_only`. `limit` is 1 to 200 (default 50); carry `next_cursor` back verbatim as `cursor`."""
    user, agent = resolved
    check_limit(limit, THREADS_MAX_PAGE_SIZE)
    if limit < 1:
        raise HTTPException(status_code=400, detail={"error": "invalid_query", "message": "limit must be at least 1"})
    mode = "closed" if closed_only else "all" if include_closed else "open"
    after = None
    if cursor:
        try:
            key = decode_key_cursor(cursor, parts=4)
            if key is None or key[0] != mode:
                raise ValueError("cursor of another list")
            after = (int(key[1]), datetime.fromisoformat(key[2]), key[3])
        except ValueError:
            raise_invalid_cursor()
    repo = agent_conversation_repo()
    visible: list[ChatSession] = []
    while True:
        rows = repo.list_threads(
            user["email"],
            agent["id"],
            include_closed=include_closed,
            closed_only=closed_only,
            limit=limit + 1,
            after=after,
        )
        hidden = session_audience.hidden_ids_under_view_as(rows, user)
        visible.extend(row for row in rows if row.id not in hidden)
        if len(visible) > limit or len(rows) <= limit:
            break
        after = _thread_key(rows[-1])
    more = len(visible) > limit
    page = visible[:limit]
    next_cursor = None
    if more and page:
        rank, started_at, last_id = _thread_key(page[-1])
        next_cursor = encode_key_cursor([mode, str(rank), started_at.isoformat(), last_id])
    return {
        "source": "server",
        "data": [{**thread_view(thread), "agent_slug": agent["slug"]} for thread in page],
        "has_more": more,
        "next_cursor": next_cursor,
    }


@router.get("/agent-threads/{session_id}", response_model=ThreadOut)
def get_agent_thread(resolved: tuple[dict, object, dict] = Depends(_owned_thread_dep)) -> dict:
    """One of the caller's own threads by id, main conversation or topic; `404 thread_not_found` for any thread that is not theirs."""
    user, thread, agent = resolved
    if session_audience.hidden_under_view_as(thread, user):
        raise HTTPException(status_code=404, detail={"code": "thread_not_found"})
    return {**thread_view(thread), "agent_slug": agent["slug"]}


@router.post("/agents/{agent_id}/topics", response_model=ThreadOut, status_code=201)
def create_agent_topic(
    body: CreateTopicBody,
    resolved: tuple[dict, dict] = Depends(_conversation_agent),
) -> dict:
    """Open a topic with this agent: `409 topic_limit_reached` when the caller already has the configured number of open topics with it."""
    user, agent = resolved
    refuse_paused_agent(agent, user.get("id"))
    try:
        assert_email_may_use(user["email"], agent["id"])
        topic = agent_conversation_repo().create_topic(
            session_id=new_thread_session_id(),
            main_session_id=new_thread_session_id(),
            user_email=user["email"],
            agent_id=agent["id"],
            title=body.title,
            created_by="person",
            limit=max_open_topics(),
        )
    except InstructionAccessDenied as exc:
        raise HTTPException(status_code=403, detail={"code": exc.code, "message": ACCESS_DENIED_MESSAGE}) from exc
    except InstructionsUnavailable as exc:
        raise HTTPException(status_code=503, detail={"code": exc.code, "message": exc.message}) from exc
    except TopicLimitReached as exc:
        raise HTTPException(status_code=409, detail={"code": "topic_limit_reached", "limit": exc.limit}) from exc
    except RuntimeError as exc:
        if str(exc) != "chat.enabled is false":
            raise
        raise HTTPException(status_code=503, detail={"code": "chat_disabled"}) from exc
    return thread_view(topic)


def signal_cancelled_task_runs(topic_session_id: str) -> None:
    from src.agent_tasks.commands import signal_topic_cancels

    try:
        signal_topic_cancels(topic_session_id)
    except Exception:
        logger.warning(
            "agent topic %s: signalling cancelled task runs failed; the sweep retries", topic_session_id, exc_info=True
        )


def update_topic_for(request: Request, session_id: str, *, title: str | None, closed: bool | None):
    from app.api.chat import turn_status

    repo = chat_message_repo()
    manager = getattr(request.app.state, "chat_manager", None)
    try:
        updated = agent_conversation_repo().update_topic(
            session_id,
            title=title,
            closed=closed,
            turn_in_flight=lambda: turn_status(manager, repo, session_id).in_flight,
            limit=max_open_topics(),
        )
        if closed:
            signal_cancelled_task_runs(session_id)
        return updated
    except TopicNotFound as exc:
        raise HTTPException(status_code=404, detail={"code": "thread_not_found"}) from exc
    except TurnRunning as exc:
        raise HTTPException(status_code=409, detail={"code": "turn_running"}) from exc
    except TopicLimitReached as exc:
        raise HTTPException(status_code=409, detail={"code": "topic_limit_reached", "limit": exc.limit}) from exc


def close_topic_for(request: Request, session_id: str):
    from app.api.chat import turn_status

    repo = chat_message_repo()
    manager = getattr(request.app.state, "chat_manager", None)
    try:
        closed = agent_conversation_repo().close_topic(
            session_id, turn_in_flight=lambda: turn_status(manager, repo, session_id).in_flight
        )
        signal_cancelled_task_runs(session_id)
        return closed
    except TopicNotFound as exc:
        raise HTTPException(status_code=404, detail={"code": "thread_not_found"}) from exc
    except TurnRunning as exc:
        raise HTTPException(status_code=409, detail={"code": "turn_running"}) from exc


def reopen_topic_for(session_id: str):
    try:
        return agent_conversation_repo().reopen_topic(session_id, limit=max_open_topics())
    except TopicNotFound as exc:
        raise HTTPException(status_code=404, detail={"code": "thread_not_found"}) from exc
    except TopicLimitReached as exc:
        raise HTTPException(status_code=409, detail={"code": "topic_limit_reached", "limit": exc.limit}) from exc


@router.patch("/agent-threads/{session_id}", response_model=ThreadOut)
def update_agent_thread(
    body: UpdateThreadBody,
    request: Request,
    resolved: tuple[dict, object, dict] = Depends(_owned_thread_dep),
) -> dict:
    """Rename a topic and/or close or reopen it; `409 turn_running` while a turn is running in it, `409 topic_limit_reached` when reopening would pass the open-topic limit, and `409 main_conversation` for the main conversation."""
    _user, thread, _agent = resolved
    if thread.agent_thread != TOPIC_THREAD:
        raise HTTPException(status_code=409, detail={"code": "main_conversation"})
    if body.title is None and body.closed is None:
        raise HTTPException(status_code=422, detail={"code": "nothing_to_update"})
    updated = update_topic_for(request, thread.id, title=body.title, closed=body.closed)
    return {**thread_view(updated), "agent_slug": _agent["slug"]}


@router.post("/agent-threads/{session_id}/continue", response_model=ContinueOut, status_code=201)
def continue_agent_thread(
    body: ContinueBody,
    request: Request,
    resolved: tuple[dict, ChatSession, dict] = Depends(_owned_thread_dep),
) -> dict:
    """Start a topic holding this conversation up to and including the answer of `through_turn_id`: `404 turn_not_found` when the turn is not in it, `409 turn_running` while that answer is being written, `409 session_restricted` for a conversation held as sensitive, `409 topic_limit_reached` at the open-topic limit."""
    from app.api.chat import turn_status
    from app.auth.session_sensitivity import chat_held
    from app.chat.context_clear import continued_marker_parts
    from app.chat.runtime_handoff import history_messages
    from app.chat.sandbox_uploads import rescope_referenced_uploads

    user, thread, agent = resolved
    refuse_paused_agent(agent, user.get("id"))
    repo = chat_message_repo()
    if not repo.has_turn(thread.id, body.through_turn_id):
        raise HTTPException(status_code=404, detail={"code": "turn_not_found"})
    turn = chat_turns_repo().get_turn(thread.id, body.through_turn_id)
    manager = getattr(request.app.state, "chat_manager", None)
    running = turn.get("outcome") is None if turn is not None else turn_status(manager, repo, thread.id).in_flight
    if running:
        raise HTTPException(status_code=409, detail={"code": "turn_running"})
    if chat_held(thread.id):
        raise HTTPException(status_code=409, detail={"code": "session_restricted"})
    messages = history_messages(repo, thread, through_turn_id=body.through_turn_id)
    answer = next((m for m in reversed(messages) if m.turn_id == body.through_turn_id), None)
    if answer is None:
        raise HTTPException(status_code=404, detail={"code": "turn_not_found"})
    source_title = thread.title if thread.agent_thread == TOPIC_THREAD and thread.title else agent["name"]
    try:
        assert_email_may_use(user["email"], agent["id"])
        topic, copied = agent_conversation_repo().continue_topic(
            session_id=new_thread_session_id(),
            main_session_id=new_thread_session_id(),
            user_email=user["email"],
            agent_id=agent["id"],
            title=body.title,
            limit=max_open_topics(),
            messages=messages,
            source_session_id=thread.id,
            marker_parts=continued_marker_parts(
                source_session_id=thread.id,
                source_message_id=answer.id,
                source_title=source_title,
                at=answer.created_at.isoformat(),
            ),
        )
    except InstructionAccessDenied as exc:
        raise HTTPException(status_code=403, detail={"code": exc.code, "message": ACCESS_DENIED_MESSAGE}) from exc
    except InstructionsUnavailable as exc:
        raise HTTPException(status_code=503, detail={"code": exc.code, "message": exc.message}) from exc
    except TopicLimitReached as exc:
        raise HTTPException(status_code=409, detail={"code": "topic_limit_reached", "limit": exc.limit}) from exc
    try:
        rescope_referenced_uploads(
            user["email"], (m.content for m in messages if m.role == "user"), topic.id, source_chat_id=thread.id
        )
    except Exception:
        logger.warning("continue topic %s: rescoping uploads from %s failed", topic.id, thread.id, exc_info=True)
    log_safe(
        user_id=user.get("id"),
        action="agent.topic.continue",
        resource=f"session:{topic.id}",
        params={
            "source_session_id": thread.id,
            "topic_id": topic.id,
            "through_turn_id": body.through_turn_id,
            "copied": copied,
        },
    )
    return {**thread_view(topic), "agent_slug": agent["slug"], "copied": copied}


@router.delete("/agent-threads/{session_id}", status_code=204)
async def delete_agent_thread(
    request: Request,
    resolved: tuple[dict, ChatSession, dict] = Depends(_owned_thread_dep),
) -> Response:
    """Delete a topic and its messages for good: `409 main_conversation` for the main conversation, `409 turn_running` while an answer is being written in it, `409 topic_has_task` when an agent task delivers into it (mark it done instead)."""
    from app.api.chat import _kill_quietly, _teardown_failed, fence_runs_before_teardown, turn_status
    from src.session_purge import PERMANENT_DELETE_KILL_REASON
    from src.session_purge import PurgeReport, purge_chat_sessions

    user, thread, _agent = resolved
    if thread.agent_thread != TOPIC_THREAD:
        raise HTTPException(status_code=409, detail={"code": "main_conversation"})
    manager = getattr(request.app.state, "chat_manager", None)
    if await asyncio.to_thread(lambda: turn_status(manager, chat_message_repo(), thread.id).in_flight):
        raise HTTPException(status_code=409, detail={"code": "turn_running"})
    if await asyncio.to_thread(lambda: agent_conversation_repo().topic_has_task(thread.id)):
        raise HTTPException(status_code=409, detail={"code": "topic_has_task"})
    await asyncio.to_thread(fence_runs_before_teardown, [thread.id])
    torn_down, why = await _kill_quietly(request, thread.id, reason=PERMANENT_DELETE_KILL_REASON, confirm=True)
    if not torn_down:
        raise _teardown_failed(why, operation="deleted")
    try:
        deleted = await asyncio.to_thread(lambda: agent_conversation_repo().delete_topic(thread.id))
    except TopicHasTask as exc:
        raise HTTPException(status_code=409, detail={"code": "topic_has_task"}) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail={"code": "thread_not_found"})
    report = PurgeReport()
    try:
        report = await asyncio.to_thread(purge_chat_sessions, [thread.id], user["id"])
    except Exception:
        logger.exception("delete topic: purging what was derived from %s failed", thread.id)
        report.failed.append("session_purge")
    await asyncio.to_thread(
        log_safe,
        user_id=user.get("id"),
        action="agent.topic.delete",
        resource=f"session:{thread.id}",
        params=report.as_params(),
        result="error" if report.failed else "success",
    )
    return Response(status_code=204)


@router.post("/agent-threads/{session_id}/read", response_model=ThreadOut)
def mark_agent_thread_read(
    body: MarkReadBody,
    resolved: tuple[dict, object, dict] = Depends(_owned_thread_dep),
) -> dict:
    """Record that the caller has read the agent's posts in this thread up to `seq`; only ever moves forward."""
    _user, thread, _agent = resolved
    agent_conversation_repo().mark_read(thread.id, body.seq)
    refreshed = agent_conversation_repo().get_thread(thread.id)
    assert refreshed is not None
    return thread_view(refreshed)


def _brokered_mcp_session_id(request: Request) -> str | None:
    from app.auth.dependencies import _request_credential

    _token, payload = _request_credential(request)
    if payload.get("typ") == "session" and payload.get("scope") in ("mcp-oauth", "chat"):
        return payload.get("chat_session_id") or None
    return None


def require_reporting_session(request: Request, user=Depends(get_current_user)) -> tuple[str, str, str]:
    if isinstance(user, AgentPrincipal):
        if not user.caller_user_id or not user.caller_email:
            raise HTTPException(status_code=403, detail={"code": "post_requires_resolved_caller"})
        return user.session_id, user.caller_user_id, user.caller_email
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail={"code": "post_requires_single_driver"})
    session_id = _brokered_mcp_session_id(request)
    if not session_id:
        raise HTTPException(status_code=403, detail={"code": "post_requires_agent_session"})
    return session_id, user["id"], user["email"]


def require_posting_session(request: Request, user=Depends(get_current_user)) -> tuple[str, str, str]:
    principal = require_reporting_session(request, user)
    from src.source_access.outside_text import REFUSAL_CODE, REFUSAL_MESSAGE, session_id_is_outside_text

    if session_id_is_outside_text(principal[0]):
        raise HTTPException(status_code=403, detail={"code": REFUSAL_CODE, "hint": REFUSAL_MESSAGE})
    return principal


@router.post("/agent-posts", response_model=AgentPostOut)
def create_agent_post(
    body: AgentPostBody,
    principal: tuple[str, str, str] = Depends(require_reporting_session),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Post a message from the running agent into the conversation of the person it runs for: their main conversation, a topic by id or a new topic. The person and agent come from the session, never from the body. `sources` are rendered as a Sources list under the text. `key` makes a retry safe; `409 topic_closed` for a closed topic and `409 post_own_thread` for the thread the turn is answering. A run that holds a task (`task_continue`) posts only its result, with `final: true`: it goes to the task's topic, needs at least one source, ends the task, and a repeat from the same run returns the same message with `replayed: true` (`409 task_run_posts_result_only` for anything else, `409 post_final_requires_task` for `final` from a run without a task, `422 post_final_requires_sources`)."""
    session_id, caller_user_id, caller_email = principal
    result = post_to_agent_thread(
        session_id=session_id,
        caller_email=caller_email,
        caller_user_id=caller_user_id,
        target=PostTarget(topic_id=body.topic_id, new_topic_title=body.new_topic_title),
        text=body.text,
        key=body.key,
        conn=conn,
        sources=body.sources,
        final=body.final,
    )
    return {
        "session_id": result.session_id,
        "message_id": result.message_id,
        "seq": result.seq,
        "replayed": result.replayed,
        "topic_created": result.topic_created,
        "title": result.title,
    }
