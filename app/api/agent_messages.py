from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.agent_topics import require_posting_session
from app.auth.access import require_agent_profiles_enabled
from app.chat import agent_message_delivery
from app.chat.manager import get_current_chat_manager
from src.agent_messages.service import MessageRefused

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1",
    tags=["agent-messages"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)


class AgentMessageBody(BaseModel):
    to: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1)


class AgentMessageOut(BaseModel):
    status: str
    to: str
    agent_id: str
    conversation_id: str
    note: str


@router.post("/agent-messages", response_model=AgentMessageOut)
async def send_agent_message(
    body: AgentMessageBody, principal: tuple[str, str, str] = Depends(require_posting_session)
) -> dict:
    """Send a message to another agent from the running agent's conversation, asynchronously: the call returns at once and the reply, if any, arrives later as a new message in the calling conversation. `to` is an agent (slug, id or name) the person owns or may use, a colleague's agent, or a colleague by name or email (their own agent answers when their Sharing Rules allow it); when the calling conversation was opened by another agent's message, `to` naming that agent replies into its conversation. The receiving agent sees the message as if its person wrote it, marked as from the sending agent. The sender is the calling session, never the body. Refusals: `422 to_required|message_empty|message_too_long`, `403 requires_agent_session`, `409 agent_not_runnable` (with `candidates`) / `colleague_not_accepting` / `colleague_ambiguous` / `session_private` / `companion_session` / `agent_paused` / `budget_exhausted`, `429 agent_message_limit` / `recipient_busy`."""
    session_id, caller_user_id, caller_email = principal
    try:
        return await agent_message_delivery.send(
            get_current_chat_manager(),
            session_id=session_id,
            caller_user_id=caller_user_id,
            caller_email=caller_email,
            to=body.to,
            message=body.message,
        )
    except MessageRefused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail()) from exc
