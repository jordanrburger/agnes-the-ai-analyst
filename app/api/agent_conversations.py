from __future__ import annotations

from datetime import datetime
from typing import Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.api.agent_runtime import OWNER_CREDENTIAL_REQUIRED, refuse_paused_agent
from app.auth.access import can_access, require_agent_profiles_enabled
from app.auth.dependencies import _get_db, get_current_user
from app.auth.pat_resolver import agent_id_from_request
from app.auth.session_principal import PRINCIPAL_TYPES
from app.chat.agent_conversations import (
    CONVERSATIONS_DISABLED_CODE,
    conversation_view,
    conversations_enabled,
    message_preview,
    require_conversations_enabled,
    topics_enabled,
)
from app.chat.manager import get_current_chat_manager
from app.instance_config import get_simple_agents_list_enabled
from app.resource_types import ResourceType
from src.agent_runnable import runnable_agent_ids
from src.personal_agent.provisioning import personal_agent_ids
from src.repositories import agent_conversation_repo, agents_repo
from src.repositories.agent_conversations_pg import MainSummary
from src.request_memo import request_memo_scope
from src.source_access import session_audience
from src.voice.instructions import InstructionAccessDenied, InstructionsUnavailable

router = APIRouter(
    prefix="/api/v1",
    tags=["agent-conversations"],
    dependencies=[
        Depends(request_memo_scope),
        Depends(require_agent_profiles_enabled),
    ],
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
    memory_off: bool = False


class RailTopicOut(BaseModel):
    session_id: str
    title: str | None = None
    last_message_at: datetime | None = None
    agent_post_seq: int
    read_seq: int
    unread: bool
    created_by: str | None = None


class RailConversationOut(BaseModel):
    session_id: str
    agent_id: str
    agent_slug: str
    agent_name: str
    is_default: bool
    is_personal_agent: bool
    last_message_at: datetime | None = None
    agent_post_seq: int
    read_seq: int
    unread: bool
    topics: list[RailTopicOut] = Field(default_factory=list)
    last_message_preview: str | None = None
    last_message_role: Literal["user", "assistant"] | None = None
    last_inbound_at: datetime | None = None


class EnsuredConversationOut(ConversationOut):
    created: bool


def _home_or_disabled(user: dict) -> str:
    from src.personal_agent.conversation import listed_home_agent_id

    home = listed_home_agent_id(str(user["id"]))
    if home is None:
        raise HTTPException(status_code=409, detail={"code": CONVERSATIONS_DISABLED_CODE})
    return home


def _conversation_agent(
    agent_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> tuple[dict, dict]:
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail=OWNER_CREDENTIAL_REQUIRED)
    enabled = conversations_enabled()
    if agent_id_from_request(request) is not None:
        if not enabled:
            raise HTTPException(status_code=409, detail={"code": CONVERSATIONS_DISABLED_CODE})
        raise HTTPException(status_code=403, detail={"code": "agent_pat_not_allowed"})
    home = None if enabled else _home_or_disabled(user)
    agent = agents_repo().get_runnable_by_slug(user["id"], agent_id)
    if home is not None and (agent is None or str(agent["id"]) != home):
        raise HTTPException(status_code=409, detail={"code": CONVERSATIONS_DISABLED_CODE})
    if agent is None or agent.get("deleted_at") is not None:
        raise HTTPException(status_code=404, detail={"code": "agent_not_found"})
    if not can_access(user["id"], ResourceType.CHAT.value, "chat", conn):
        raise HTTPException(status_code=403, detail={"code": "chat_access_denied"})
    return user, agent


def _conversation_caller(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail=OWNER_CREDENTIAL_REQUIRED)
    if agent_id_from_request(request) is not None:
        raise HTTPException(status_code=403, detail={"code": "agent_pat_not_allowed"})
    if not can_access(user["id"], ResourceType.CHAT.value, "chat", conn):
        raise HTTPException(status_code=403, detail={"code": "chat_access_denied"})
    return user


@router.get(
    "/agent-conversations",
    response_model=list[RailConversationOut],
    dependencies=[Depends(require_conversations_enabled)],
)
def list_agent_conversations(user: dict = Depends(_conversation_caller)) -> list[dict]:
    """The caller's main conversations, one per agent they can still run, with the unread marker. With agent topics on, each row also lists the agent's open topics and `unread` is true when the main conversation or any open topic has an unread post."""
    agents = agents_repo()
    repo = agent_conversation_repo()
    topics_by_agent: dict[str, list[dict]] = {}
    if topics_enabled():
        for topic in repo.list_open_topics_for_user(user["email"]):
            topics_by_agent.setdefault(topic.agent_id, []).append(
                {
                    "session_id": topic.id,
                    "title": topic.title,
                    "last_message_at": topic.last_message_at,
                    "agent_post_seq": topic.thread_agent_post_seq,
                    "read_seq": topic.thread_read_seq,
                    "unread": topic.thread_agent_post_seq > topic.thread_read_seq,
                    "created_by": topic.thread_created_by,
                }
            )
    rows: list[dict] = []
    main = repo.list_main_for_user(user["email"])
    agents_by_id = agents.get_by_ids(sorted({s.agent_id for s, _ in main if s.agent_id}))
    runnable = runnable_agent_ids(user["id"], agents_by_id)
    personal_ids = personal_agent_ids(sorted(runnable))
    summaries = repo.main_summaries_for_user(user["email"]) if get_simple_agents_list_enabled() else {}
    for session, unread in main:
        if session_audience.hidden_under_view_as(session, user):
            continue
        agent = agents_by_id.get(session.agent_id) if session.agent_id in runnable else None
        if agent is None or agent.get("deleted_at") is not None:
            continue
        topics = topics_by_agent.get(session.agent_id, [])
        rows.append(
            {
                "session_id": session.id,
                "agent_id": agent["id"],
                "agent_slug": agent["slug"],
                "agent_name": agent["name"],
                "is_default": bool(agent.get("is_default")),
                "is_personal_agent": agent["id"] in personal_ids,
                "last_message_at": session.last_message_at,
                "agent_post_seq": session.thread_agent_post_seq,
                "read_seq": session.thread_read_seq,
                "unread": unread or any(topic["unread"] for topic in topics),
                "topics": topics,
                **_summary_fields(summaries.get(session.id)),
            }
        )
    return rows


def _summary_fields(summary: MainSummary | None) -> dict:
    if summary is None:
        return {}
    return {
        "last_message_preview": message_preview(summary.last_text) if summary.last_text else None,
        "last_message_role": summary.last_role if summary.last_text else None,
        "last_inbound_at": summary.last_inbound_at,
    }


@router.get("/agents/{agent_id}/conversation", response_model=ConversationOut)
def get_agent_conversation(
    resolved: tuple[dict, dict] = Depends(_conversation_agent),
) -> dict:
    """The caller's main conversation with this agent; `404 conversation_not_found` when there is none yet."""
    user, agent = resolved
    session = agent_conversation_repo().get_main(user["email"], agent["id"])
    if session is None:
        raise HTTPException(status_code=404, detail={"code": "conversation_not_found"})
    return conversation_view(session)


@router.post(
    "/agents/{agent_id}/conversation",
    response_model=EnsuredConversationOut,
    responses={201: {"model": EnsuredConversationOut, "description": "The conversation was created by this call."}},
)
async def ensure_agent_conversation(
    response: Response,
    resolved: tuple[dict, dict] = Depends(_conversation_agent),
) -> dict:
    """Return the caller's main conversation with this agent: `201` when this call created it, `200` when it already existed."""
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
    if created:
        response.status_code = 201
    return {**conversation_view(session), "created": created}


@router.post("/agents/{agent_id}/conversation/read", response_model=ConversationOut)
def mark_agent_conversation_read(
    body: MarkReadBody,
    resolved: tuple[dict, dict] = Depends(_conversation_agent),
) -> dict:
    """Record that the caller has read the agent's posts up to `seq`; only ever moves forward."""
    user, agent = resolved
    repo = agent_conversation_repo()
    session = repo.get_main(user["email"], agent["id"])
    if session is None:
        raise HTTPException(status_code=404, detail={"code": "conversation_not_found"})
    repo.mark_read(session.id, body.seq)
    refreshed = repo.get_main(user["email"], agent["id"])
    assert refreshed is not None
    return conversation_view(refreshed)


@router.post("/agents/{agent_id}/conversation/unread", response_model=ConversationOut)
def mark_agent_conversation_unread(
    resolved: tuple[dict, dict] = Depends(_conversation_agent),
) -> dict:
    """Mark the caller's conversation with this agent unread again, so the Agents list shows its unread dot until the caller opens it."""
    if not get_simple_agents_list_enabled():
        raise HTTPException(status_code=404, detail={"code": "not_found"})
    user, agent = resolved
    repo = agent_conversation_repo()
    session = repo.get_main(user["email"], agent["id"])
    if session is None:
        raise HTTPException(status_code=404, detail={"code": "conversation_not_found"})
    repo.mark_unread(session.id)
    refreshed = repo.get_main(user["email"], agent["id"])
    assert refreshed is not None
    return conversation_view(refreshed)
