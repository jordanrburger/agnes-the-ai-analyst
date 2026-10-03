"""Chat user memory — whether the feature exists on this instance right now.

Three things have to hold, and each is read on every call: the switch
(`features.chat_user_memory`, live), the Postgres app-state backend (the
feature's columns are Postgres-only under the A3 ratchet), and agent
profiles (the notebook belongs to the user's default agent).
"""

from __future__ import annotations

import logging
from typing import Any

from src.audit_helpers import log_safe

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
        if not claims.get("chat_session_id"):
            return {}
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
    from app.api.agent_memory import current_memory_config, write_memory

    return write_memory(cfg=current_memory_config(), **kwargs)


def session_agent_in_scope(session: Any, agent: dict[str, Any] | None, owner_user_id: Any) -> bool:
    """A plain solo session of the user's own default agent."""
    return bool(
        session is not None
        and not getattr(session, "is_co_session", False)
        and not getattr(session, "profile", None)
        and agent
        and agent.get("deleted_at") is None
        and agent.get("is_default")
        and owner_user_id is not None
        and str(agent.get("owner_user_id")) == str(owner_user_id)
    )


def memory_on_for(session: Any, agent: dict[str, Any]) -> bool:
    """Neither the conversation nor the user turned memory off."""
    return not getattr(session, "memory_off", False) and (agent.get("memory_write_mode") or "propose") != "off"


def _audit_refusal(code: str, claims: dict[str, Any]) -> None:
    log_safe(
        user_id=str(claims.get("sub") or ""),
        action="agent.memory.write",
        params={"agent_id": None, "session_id": str(claims.get("chat_session_id") or ""), "surface": "mcp"},
        result=f"denied:{code}",
        client_kind="agent",
    )


def _resolve_caller(authorization: str) -> tuple[dict[str, Any] | None, str | None, dict[str, Any]]:
    """({"user_id", "session_id", "session", "agent"}, None, claims) when this
    token may propose a note right now, otherwise (None, refusal code, claims)."""
    if not chat_user_memory_available():
        return None, "memory_unavailable", {}
    claims = _token_claims(authorization)
    session_id, subject = claims.get("chat_session_id"), claims.get("sub")
    if not session_id or not subject or claims.get("typ") not in (None, "session"):
        return None, "not_a_chat_session", claims
    session = _session(str(session_id))
    if session is None or getattr(session, "is_co_session", False):
        return None, "not_a_chat_session", claims
    agent_id = getattr(session, "agent_id", None)
    agent = _agent(agent_id) if agent_id else None
    if not session_agent_in_scope(session, agent, subject):
        return None, "not_your_notebook", claims
    if not _may_chat(str(subject)):
        return None, "chat_not_granted", claims
    if getattr(session, "memory_off", False):
        return None, "memory_off_for_session", claims
    return {"user_id": str(subject), "session_id": str(session_id), "session": session, "agent": agent}, None, claims


def caller_may_remember(authorization: str) -> bool:
    """Whether `remember` should be listed to this caller: the call would get
    past every check before the write, and memory is on for the conversation."""
    try:
        caller, _code, _claims = _resolve_caller(authorization)
        return caller is not None and memory_on_for(caller["session"], caller["agent"])
    except Exception:
        logger.exception("chat user memory: could not decide whether to list the tool; hiding it")
        return False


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

    caller, code, claims = _resolve_caller(authorization)
    if caller is None:
        _audit_refusal(str(code), claims)
        return {"ok": False, "code": code}
    agent = caller["agent"]
    try:
        written = _write(
            user_id=caller["user_id"],
            agent=agent,
            session=caller["session"],
            session_id=caller["session_id"],
            content=content,
            origin=(origin or "").strip() or "stated",
            reason=(reason or "").strip() or None,
            replaces=(replaces or "").strip() or None,
        )
    except MemoryWriteRefused as exc:
        return {"ok": False, "code": exc.code}
    return {"ok": True, **written, "agent_id": agent["id"]}


def _default_agent_of(user_id: str) -> dict[str, Any] | None:
    from src.repositories import agents_repo

    for agent in agents_repo().list_for_user(user_id):
        if agent.get("is_default"):
            return agent
    return None


def _notes_a_new_conversation_would_load(agent_id: str) -> int:
    from app.chat.agent_profile import _MEMORY_BUDGET_CHARS, select_in_budget
    from src.repositories import agent_memories_repo

    in_budget, _shadowed = select_in_budget(agent_memories_repo().list_active(agent_id), _MEMORY_BUDGET_CHARS)
    return len(in_budget)


def composer_state(user_id: str) -> dict[str, Any]:
    """{"on": bool, "notes": int} for the chat page: whether this user's new
    conversations use memory, and how many saved notes one would load."""
    off = {"on": False, "notes": 0}
    if not chat_user_memory_available():
        return off
    try:
        agent = _default_agent_of(user_id)
        if agent is None:
            return {"on": True, "notes": 0}
        if (agent.get("memory_write_mode") or "propose") == "off":
            return off
        return {"on": True, "notes": _notes_a_new_conversation_would_load(agent["id"])}
    except Exception:
        logger.exception("chat user memory: composer state could not be resolved")
        return off
