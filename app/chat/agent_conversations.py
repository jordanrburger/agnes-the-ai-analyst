from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from app.chat.types import ChatSession

MAIN_THREAD = "main"
MAIN_CONVERSATION_CODE = "main_conversation"
CONVERSATIONS_DISABLED_CODE = "agent_conversations_disabled"
AGENT_POSTS_HEADER = "[Messages your agent posted in this conversation since the last turn]"
AGENT_POST_MAX_CHARS = 2000
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
AGENT_ACCESS_REVOKED = "agent_access_revoked"


def conversations_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("agent_conversations"))


def require_conversations_enabled() -> None:
    if not conversations_enabled():
        raise HTTPException(status_code=409, detail={"code": CONVERSATIONS_DISABLED_CODE})


def is_main_conversation(session: Any) -> bool:
    return getattr(session, "agent_thread", None) == MAIN_THREAD


def refuse_main_conversation(session: Any) -> None:
    if is_main_conversation(session):
        raise HTTPException(status_code=409, detail={"code": MAIN_CONVERSATION_CODE})


def main_conversation_runnable(session: Any) -> bool:
    from src.repositories import agents_repo, users_repo

    users = users_repo()
    user = users.get_by_email(session.user_email) or users.get_by_email_ci(session.user_email)
    if user is None or not session.agent_id:
        return False
    agent = agents_repo().get_runnable_by_slug(user["id"], session.agent_id)
    return agent is not None and agent["id"] == session.agent_id and agent.get("deleted_at") is None


def conversation_view(session: ChatSession) -> dict:
    return {
        "session_id": session.id,
        "agent_id": session.agent_id,
        "message_count": session.message_count,
        "last_message_at": session.last_message_at,
        "agent_post_seq": session.thread_agent_post_seq,
        "read_seq": session.thread_read_seq,
        "unread": session.thread_agent_post_seq > session.thread_read_seq,
        "segment_started_at": session.thread_segment_started_at,
    }
