from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

from sqlalchemy.engine import Connection

log = logging.getLogger(__name__)

POST_KEY = "personal_agent:{}"
NOTICE_POST_KEY = "personal_agent_notice:{}"


def enabled() -> bool:
    from app.chat.agent_conversations import conversations_enabled

    return conversations_enabled()


def link(session_id: str) -> str:
    return f"/chat?session={quote(session_id, safe='')}"


def _person(user_id: str) -> tuple[str, str] | None:
    from src.repositories import personal_agents_repo, users_repo

    binding = personal_agents_repo().get(user_id)
    user = users_repo().get_by_id(user_id)
    if not binding or not user or not user.get("email"):
        return None
    return str(user["email"]), str(binding["agent_id"])


def _new_session_id() -> str | None:
    from app.chat.config import load_chat_config
    from app.chat.manager import engine_session_id
    from app.secrets import _state_dir

    return engine_session_id(load_chat_config(_state_dir() / "instance.yaml"))


def resolve_main(user_id: str) -> str | None:
    person = _person(user_id)
    if person is None:
        return None
    email, agent_id = person
    try:
        from src.repositories import agent_conversation_repo
        from src.voice.instructions import assert_email_may_use

        assert_email_may_use(email, agent_id)
        session, _ = agent_conversation_repo().ensure_main(
            user_email=email, agent_id=agent_id, session_id=_new_session_id()
        )
    except Exception:
        log.warning("personal agent: no main conversation to deliver into", exc_info=True)
        return None
    return session.id


def still_bound(user_id: str, session_id: str) -> bool:
    from src.repositories import agent_conversation_repo
    from src.voice.instructions import InstructionAccessDenied, assert_email_may_use

    person = _person(user_id)
    if person is None:
        return False
    email, agent_id = person
    try:
        assert_email_may_use(email, agent_id)
    except InstructionAccessDenied:
        return False
    main = agent_conversation_repo().get_main(email, agent_id)
    return main is not None and main.id == session_id


def post(conn: Connection, session_id: str, client_msg_id: str, content: str) -> Any:
    from src.repositories import agent_conversation_repo

    return agent_conversation_repo().append_agent_post(
        conn, session_id=session_id, content=content, client_msg_id=client_msg_id
    )
