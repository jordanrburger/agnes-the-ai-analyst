from __future__ import annotations

import logging
import time
from typing import Any

import anyio.from_thread
from fastapi import Request
from fastapi.encoders import jsonable_encoder

logger = logging.getLogger(__name__)

FIRST_PAGE_LIMIT = 50


_NATIVE_SCALARS = (str, int, float, bool, type(None))


def _encode(value: Any) -> Any:
    kind = type(value)
    if kind in _NATIVE_SCALARS:
        return value
    if kind is dict:
        return {
            _encode(key): _encode(item)
            for key, item in value.items()
            if not (isinstance(key, str) and key.startswith("_sa"))
        }
    if kind is list:
        return [_encode(item) for item in value]
    return jsonable_encoder(value)


def inline_agent_open(request: Request, user: Any, agent_ref: str) -> dict | None:
    try:
        return _resolve(request, user, agent_ref)
    except Exception:
        logger.debug("chat inline open skipped", exc_info=True)
        return None


def _resolve(request: Request, user: Any, agent_ref: str) -> dict | None:
    from app.api.chat import _backward_page
    from app.auth.access import require_agent_profiles_enabled
    from app.auth.identity_fingerprint import fingerprint
    from app.auth.pat_resolver import agent_id_from_request
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.chat.agent_conversations import (
        conversation_view,
        is_agent_thread,
        main_conversation_runnable,
        require_conversations_enabled,
    )
    from src.repositories import agent_conversation_repo, agents_repo
    from src.source_access import session_audience
    from src.source_access.principal import is_view_as

    if isinstance(user, PRINCIPAL_TYPES) or is_view_as(user) or agent_id_from_request(request) is not None:
        return None
    require_agent_profiles_enabled()
    require_conversations_enabled()
    agent = agents_repo().get_runnable_by_slug(user["id"], agent_ref)
    if agent is None or agent.get("deleted_at") is not None or agent.get("is_default"):
        return None
    session = agent_conversation_repo().get_main(user["email"], agent["id"])
    if session is None or session.user_email != user["email"]:
        return None
    if session_audience.hidden_under_view_as(session, user):
        return None
    if is_agent_thread(session) and not main_conversation_runnable(session):
        return None

    async def first_page() -> dict:
        return await _backward_page(session, user, cursor=None, limit=FIRST_PAGE_LIMIT)

    history = anyio.from_thread.run(first_page)
    return _encode(
        {
            "agent_ref": agent_ref,
            "ident": fingerprint(user) or "",
            "generated_at": int(time.time() * 1000),
            "conversation": conversation_view(session),
            "history": history,
        }
    )
