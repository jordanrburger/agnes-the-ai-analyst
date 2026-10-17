from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from urllib.parse import quote

from fastapi import HTTPException

from app.chat.agent_conversations import (
    TOPIC_CLOSED_CODE,
    main_conversation_runnable,
    max_open_topics,
    max_posts_per_run,
    new_thread_session_id,
    normalize_topic_title,
    topics_enabled,
)
from src.repositories.agent_conversations_pg import (
    OperationKeyConflict,
    OwnThread,
    PostRateLimited,
    ThreadPostResult,
    TopicClosed,
    TopicLimitReached,
    TopicNotFound,
)

logger = logging.getLogger(__name__)

POST_MAX_CHARS = 8000
OPERATION_KEY_MAX_CHARS = 128


@dataclass(frozen=True)
class PostTarget:
    topic_id: str | None = None
    new_topic_title: str | None = None

    def label(self) -> str:
        if self.topic_id is not None:
            return f"topic:{self.topic_id}"
        if self.new_topic_title is not None:
            return f"new_topic:{self.new_topic_title}"
        return "main"


def _error(status: int, code: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code})


def execution_identity(session_id: str) -> str:
    from app.chat.manager import get_current_chat_manager
    from src.repositories import agent_runs_repo

    run_id = agent_runs_repo().open_run_id_for_session(session_id)
    if run_id:
        return f"run:{run_id}"
    manager = get_current_chat_manager()
    turn_id = manager.executing_turn_id(session_id) if manager is not None else None
    if turn_id is None and manager is None:
        from app.chat.session_status import read_executing_turn

        turn_id = read_executing_turn(session_id)
    if turn_id:
        return f"turn:{turn_id}"
    raise _error(409, "post_requires_active_turn")


def _operation_key(key: str | None, target: PostTarget, text: str) -> str:
    if key:
        return hashlib.sha256(key.encode("utf-8")).hexdigest()
    return hashlib.sha256(f"{target.label()}\n{text}".encode()).hexdigest()


def _fingerprint(target: PostTarget, text: str) -> str:
    return hashlib.sha256(json.dumps({"target": target.label(), "text": text}, sort_keys=True).encode()).hexdigest()


def post_to_agent_thread(
    *,
    session_id: str,
    caller_email: str,
    caller_user_id: str,
    target: PostTarget,
    text: str,
    key: str | None,
    conn,
) -> ThreadPostResult:
    from app.auth.access import can_access
    from app.resource_types import ResourceType
    from src.repositories import agent_conversation_repo, chat_session_repo

    if not topics_enabled():
        raise _error(409, "agent_topics_disabled")
    content = text.strip()
    if not content:
        raise _error(422, "post_text_required")
    if len(content) > POST_MAX_CHARS:
        raise _error(422, "post_text_too_long")
    if key is not None and len(key) > OPERATION_KEY_MAX_CHARS:
        raise _error(422, "post_key_too_long")
    if target.topic_id is not None and target.new_topic_title is not None:
        raise _error(422, "post_one_target_only")
    new_title = None
    if target.new_topic_title is not None:
        new_title = normalize_topic_title(target.new_topic_title)
        if not new_title:
            raise _error(422, "topic_title_required")
        target = PostTarget(new_topic_title=new_title)

    session = chat_session_repo().get_session(session_id)
    if session is None or not session.agent_id:
        raise _error(409, "post_requires_agent_session")
    if session.is_co_session:
        raise _error(403, "post_requires_single_driver")
    if session.user_email.lower() != caller_email.lower():
        raise _error(403, "post_session_mismatch")
    if not main_conversation_runnable(session):
        raise _error(403, "agent_access_revoked")
    if not can_access(caller_user_id, ResourceType.CHAT.value, "chat", conn):
        raise _error(403, "chat_access_denied")

    producer_id = execution_identity(session_id)
    try:
        result = agent_conversation_repo().post_to_thread(
            producer_id=producer_id,
            operation_key=_operation_key(key, target, content),
            fingerprint=_fingerprint(target, content),
            from_session_id=session_id,
            user_email=session.user_email,
            agent_id=session.agent_id,
            content=content,
            topic_id=target.topic_id,
            new_topic_title=new_title,
            new_session_id=new_thread_session_id() if target.topic_id is None else "",
            new_main_session_id=new_thread_session_id() if new_title is not None else "",
            topic_limit=max_open_topics(),
            max_posts_per_run=max_posts_per_run(),
        )
    except OperationKeyConflict as exc:
        raise _error(409, "operation_key_conflict") from exc
    except TopicNotFound as exc:
        raise _error(404, "topic_not_found") from exc
    except TopicClosed as exc:
        raise _error(409, TOPIC_CLOSED_CODE) from exc
    except TopicLimitReached as exc:
        raise _error(409, "topic_limit_reached") from exc
    except PostRateLimited as exc:
        raise _error(429, "post_rate_limited") from exc
    except OwnThread as exc:
        raise _error(409, "post_own_thread") from exc
    except RuntimeError as exc:
        if str(exc) != "chat.enabled is false":
            raise
        raise _error(503, "chat_disabled") from exc
    if not result.replayed:
        announce_post(caller_user_id, result)
    return result


def announce_post(user_id: str, result: ThreadPostResult) -> None:
    from app.notifications import publish_notification

    payload = {
        "kind": "agent_post",
        "title": "New message from your agent",
        "body": result.thread.title or "",
        "event_key": f"agent_post:{result.message_id}",
        "url": f"/chat?session={quote(result.session_id, safe='')}",
    }
    try:
        publish_notification(user_id, payload, inbox=False)
    except Exception:
        logger.warning("agent post: live notification failed", exc_info=True)
