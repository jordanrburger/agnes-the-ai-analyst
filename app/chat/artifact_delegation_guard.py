from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException

from app.chat.artifact_chat import is_artifact_profile

logger = logging.getLogger(__name__)

__all__ = [
    "AGENT_DELEGATION_TOOL_NAMES",
    "deny_in_artifact_conversation",
    "session_is_artifact_conversation",
    "token_is_artifact_conversation",
    "token_is_chat_session_without_agent_ask",
]

AGENT_DELEGATION_TOOL_NAMES: frozenset[str] = frozenset({"agent_ask"})


def session_is_artifact_conversation(session_id: str | None) -> bool:
    if not session_id:
        return False
    try:
        from src.repositories import chat_session_repo

        session = chat_session_repo().get_session(str(session_id))
    except Exception:
        logger.exception("artifact conversation lookup failed; treating the session as an artifact conversation")
        return True
    if session is None:
        return False
    return is_artifact_profile(getattr(session, "profile", None))


def token_is_artifact_conversation(token: str | None) -> bool:
    if not token:
        return False
    try:
        from app.auth.jwt import verify_token

        payload = verify_token(token.removeprefix("Bearer ").strip()) or {}
    except Exception:  # noqa: BLE001
        return False
    return session_is_artifact_conversation(payload.get("chat_session_id"))


def token_is_chat_session_without_agent_ask(token: str | None) -> bool:
    if not token:
        return False
    try:
        from app.auth.jwt import verify_token

        payload = verify_token(token.removeprefix("Bearer ").strip()) or {}
    except Exception:  # noqa: BLE001
        return False
    session_id = payload.get("chat_session_id")
    if not session_id:
        return False
    try:
        from app.chat.profiles import DATA_APP_ASK_SLUG, DATA_APP_DISCUSS_SLUG
        from app.instance_config import get_agent_data_app_access_enabled
        from src.repositories import chat_session_repo

        session = chat_session_repo().get_session(str(session_id))
    except Exception:
        logger.exception("chat session lookup failed; hiding agent_ask")
        return True
    if session is None:
        return False
    profile = getattr(session, "profile", None)
    if profile == DATA_APP_ASK_SLUG:
        return False
    if profile == DATA_APP_DISCUSS_SLUG:
        return not get_agent_data_app_access_enabled()
    return True


def deny_in_artifact_conversation(request: Any) -> None:
    session_id = getattr(getattr(request, "state", None), "chat_session_id", None)
    if session_is_artifact_conversation(session_id):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "not_available_in_artifact_conversation",
                "message": "A conversation about an artifact does not hand work to other agents.",
            },
        )
