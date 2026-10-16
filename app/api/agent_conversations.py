"""Agent conversations: one main conversation per person and agent.

``POST /api/v1/agents/{agent_id}/conversation`` returns the caller's main
conversation with the agent and creates it on first use (idempotent, race-safe
through the partial unique index on ``chat_sessions``); ``GET`` reads it
without ever creating one; ``POST .../conversation/read`` records how far the
caller has read. The transcript itself is read and driven through the session
routes (``GET /api/v1/sessions/{session_id}`` with ``before``/``limit``,
``POST /api/v1/sessions/{session_id}/messages``), which admit a main
conversation to its owner only.

The path takes the agent's canonical id; the caller's own agent slug is
accepted in its place (resolved to the id before anything is stored), which
is how ``agnes chat <slug>`` addresses it.

Everything here answers ``409 agent_conversations_disabled`` while the
``agent_conversations`` switch is off.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.agent_runtime import refuse_paused_agent
from app.auth.access import can_access, require_agent_profiles_enabled
from app.auth.dependencies import _get_db, get_current_user
from app.auth.pat_resolver import agent_id_from_request
from app.auth.session_principal import PRINCIPAL_TYPES
from app.chat.agent_conversations import conversation_view, require_conversations_enabled
from app.chat.manager import get_current_chat_manager
from app.resource_types import ResourceType
from src.repositories import agent_conversation_repo, agents_repo
from src.voice.instructions import InstructionAccessDenied, InstructionsUnavailable

router = APIRouter(
    prefix="/api/v1",
    tags=["agent-conversations"],
    dependencies=[Depends(require_agent_profiles_enabled), Depends(require_conversations_enabled)],
)


class MarkReadBody(BaseModel):
    seq: int = Field(ge=0)


class ConversationOut(BaseModel):
    session_id: str
    agent_id: str
    message_count: int
    last_message_at: datetime | None = None
    agent_post_seq: int
    read_seq: int
    unread: bool
    segment_started_at: datetime | None = None


class EnsuredConversationOut(ConversationOut):
    created: bool


def _conversation_agent(
    agent_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> tuple[dict, dict]:
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail={"code": "agent_runtime_requires_owner_credential"})
    if agent_id_from_request(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "agent_pat_not_allowed"})
    agent = agents_repo().get_runnable_by_slug(user["id"], agent_id)
    if agent is None or agent.get("deleted_at") is not None:
        raise HTTPException(status_code=404, detail={"code": "agent_not_found"})
    if not can_access(user["id"], ResourceType.CHAT.value, "chat", conn):
        raise HTTPException(status_code=403, detail={"code": "chat_access_denied"})
    return user, agent


@router.get("/agents/{agent_id}/conversation", response_model=ConversationOut)
async def get_agent_conversation(
    resolved: tuple[dict, dict] = Depends(_conversation_agent),
) -> dict:
    """The caller's main conversation with this agent; `404 conversation_not_found` when there is none yet."""
    user, agent = resolved
    session = await asyncio.to_thread(agent_conversation_repo().get_main, user["email"], agent["id"])
    if session is None:
        raise HTTPException(status_code=404, detail={"code": "conversation_not_found"})
    return conversation_view(session)


@router.post("/agents/{agent_id}/conversation", response_model=EnsuredConversationOut)
async def ensure_agent_conversation(
    resolved: tuple[dict, dict] = Depends(_conversation_agent),
) -> dict:
    """Return the caller's main conversation with this agent, creating it on first use."""
    user, agent = resolved
    refuse_paused_agent(agent, user.get("id"))
    manager = get_current_chat_manager()
    if manager is None:
        raise HTTPException(status_code=503, detail={"code": "chat_disabled"})
    try:
        session, created = await manager.ensure_main_conversation(user_email=user["email"], agent_id=agent["id"])
    except InstructionAccessDenied as exc:
        raise HTTPException(status_code=403, detail={"code": exc.code, "message": str(exc)}) from exc
    except InstructionsUnavailable as exc:
        raise HTTPException(status_code=503, detail={"code": exc.code, "message": exc.message}) from exc
    except RuntimeError as exc:
        if str(exc) != "chat.enabled is false":
            raise
        raise HTTPException(status_code=503, detail={"code": "chat_disabled"}) from exc
    return {**conversation_view(session), "created": created}


@router.post("/agents/{agent_id}/conversation/read", response_model=ConversationOut)
async def mark_agent_conversation_read(
    body: MarkReadBody,
    resolved: tuple[dict, dict] = Depends(_conversation_agent),
) -> dict:
    """Record that the caller has read the agent's posts up to `seq`; only ever moves forward."""
    user, agent = resolved
    repo = agent_conversation_repo()
    session = await asyncio.to_thread(repo.get_main, user["email"], agent["id"])
    if session is None:
        raise HTTPException(status_code=404, detail={"code": "conversation_not_found"})
    await asyncio.to_thread(repo.mark_read, session.id, body.seq)
    refreshed = await asyncio.to_thread(repo.get_main, user["email"], agent["id"])
    assert refreshed is not None
    return conversation_view(refreshed)
