"""Chat user memory — whether the feature exists on this instance right now.

Three things have to hold, and each is read on every call: the switch
(`features.chat_user_memory`, live), the Postgres app-state backend (the
feature's columns are Postgres-only under the A3 ratchet), and agent
profiles (the notebook belongs to the user's default agent).
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def chat_user_memory_available() -> bool:
    try:
        from app.instance_config import get_agent_profiles_enabled
        from app.switches import switch_value
        from src.repositories import use_pg

        return bool(switch_value("chat_user_memory")) and bool(use_pg()) and bool(get_agent_profiles_enabled())
    except Exception:
        logger.exception("chat user memory: availability could not be resolved; treating it as unavailable")
        return False


def _token_claims(authorization: str) -> dict[str, Any]:
    from app.auth.jwt import verify_token
    from app.auth.pat_resolver import resolve_token_to_user
    from app.auth.session_principal import PRINCIPAL_TYPES

    token = (authorization or "").removeprefix("Bearer ").strip()
    if not token:
        return {}
    try:
        claims = verify_token(token) or {}
        user, _reason = resolve_token_to_user(None, token)
    except Exception:
        logger.exception("chat user memory: token could not be verified")
        return {}
    if not isinstance(user, dict) or isinstance(user, PRINCIPAL_TYPES):
        return {}
    if str(user.get("id")) != str(claims.get("sub")):
        return {}
    return claims


def _may_chat(user_id: str) -> bool:
    try:
        from app.auth.access import can_access
        from app.resource_types import ResourceType

        return bool(can_access(user_id, ResourceType.CHAT.value, "chat", None))
    except Exception:
        logger.exception("chat user memory: chat grant could not be resolved; refusing")
        return False


def _session(session_id: str) -> Any:
    from src.repositories import chat_session_repo

    return chat_session_repo().get_session(session_id)


def _agent(agent_id: str) -> dict[str, Any] | None:
    from src.repositories import agents_repo

    return agents_repo().get_by_id(agent_id)


def _write(**kwargs: Any) -> dict[str, Any]:
    from app.api.agent_memory import write_memory
    from app.chat.config import load_chat_config
    from app.secrets import _state_dir

    return write_memory(cfg=load_chat_config(_state_dir() / "instance.yaml"), **kwargs)


def remember_from_chat(
    authorization: str,
    *,
    content: str,
    origin: str = "stated",
    reason: str = "",
    replaces: str = "",
) -> dict[str, Any]:
    """Propose a note from the chat session the caller's token was minted for.

    The session is read from the token's ``chat_session_id`` claim — present
    only on tokens Agnes minted for a chat session — and never from an
    argument, so a call can only ever write into the notebook of the session
    that is making it. The token's subject must own that session's agent,
    and the agent must be the user's default one.
    """
    from app.api.agent_memory import MemoryWriteRefused

    def refused(code: str) -> dict[str, Any]:
        return {"ok": False, "code": code}

    if not chat_user_memory_available():
        return refused("memory_unavailable")
    claims = _token_claims(authorization)
    session_id, subject = claims.get("chat_session_id"), claims.get("sub")
    if not session_id or not subject or claims.get("typ") not in (None, "session"):
        return refused("not_a_chat_session")
    session = _session(str(session_id))
    if session is None or getattr(session, "is_co_session", False):
        return refused("not_a_chat_session")
    agent_id = getattr(session, "agent_id", None)
    agent = _agent(agent_id) if agent_id else None
    if (
        not agent
        or agent.get("deleted_at") is not None
        or not agent.get("is_default")
        or str(agent.get("owner_user_id")) != str(subject)
    ):
        return refused("not_your_notebook")
    if not _may_chat(str(subject)):
        return refused("chat_not_granted")
    if getattr(session, "memory_off", False):
        return refused("memory_off_for_session")
    try:
        written = _write(
            user_id=str(subject),
            agent=agent,
            session=session,
            session_id=str(session_id),
            content=content,
            origin=(origin or "").strip() or None,
            reason=(reason or "").strip() or None,
            replaces=(replaces or "").strip() or None,
        )
    except MemoryWriteRefused as exc:
        return refused(exc.code)
    return {"ok": True, **written, "agent_id": agent["id"]}
