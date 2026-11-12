from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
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
from app.chat.sources import extract_block, is_claim_source, parse_claims, strip_block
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
SOURCES_MAX = 20
SOURCE_MAX_CHARS = 200
SOURCES_HEADING = "**Sources**"
NOTIFY_TITLE_MAX_CHARS = 150
NOTIFY_FALLBACK_TITLE = "New message from your agent"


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


_SOURCE_MARKUP = re.compile(r"([\\\[\]()<>*_`#|~!@])")
_SOURCE_SCHEME = re.compile(r"(?i)\b(https?|ftp|mailto|tel|data|javascript):")
_SOURCE_LEADING = re.compile(r"^(?:([-+])|(\d+)([.)]))")
_SOURCE_WWW = re.compile(r"(?i)\bwww\.")


def _plain_source(item: object) -> str:
    text = _SOURCE_MARKUP.sub(r"\\\1", " ".join(str(item).split()))
    text = _SOURCE_SCHEME.sub(lambda m: f"{m.group(1)}\\:", text)
    text = _SOURCE_LEADING.sub(lambda m: f"\\{m.group(1)}" if m.group(1) else f"{m.group(2)}\\{m.group(3)}", text)
    return _SOURCE_WWW.sub(lambda m: m.group(0)[:3] + "\\.", text)


def render_with_sources(text: str, sources: list[str] | None) -> str:
    content = text.strip()
    submitted = list(sources or [])
    if len(submitted) > SOURCES_MAX:
        raise _error(422, "post_sources_invalid")
    entries = [" ".join(str(item).split()) for item in submitted]
    entries = [item for item in entries if item]
    if not entries:
        return content
    if any(len(item) > SOURCE_MAX_CHARS for item in entries):
        raise _error(422, "post_sources_invalid")
    claims = [item.replace("`", "") for item in entries if is_claim_source(item)]
    own_block = extract_block(content)
    if own_block is not None:
        content = strip_block(content).strip()
        claims = [line for line in own_block.splitlines() if line.strip()] + claims
    named = {claim.ref.casefold() for claim in parse_claims("\n".join(claims))}
    others = [
        item for item in entries if not is_claim_source(item) and item.replace("`", "").strip().casefold() not in named
    ]
    parts = [content]
    if others:
        parts.append(f"{SOURCES_HEADING}\n" + "\n".join(f"- {_plain_source(item)}" for item in others))
    if claims:
        parts.append("```sources\n" + "\n".join(claims) + "\n```")
    return "\n\n".join(parts)


def unattended_run_id(producer_id: str) -> str | None:
    from src.agent_runs import UNATTENDED_TRIGGER_KINDS
    from src.repositories import agent_runs_repo

    if not producer_id.startswith("run:"):
        return None
    run_id = producer_id[len("run:") :]
    run = agent_runs_repo().get(run_id)
    if run is None or run.get("trigger_kind") not in UNATTENDED_TRIGGER_KINDS:
        return None
    return run_id


def notify_enabled() -> bool:
    from app.switches import switch_value

    return topics_enabled() and bool(switch_value("autonomous_agent"))


def _operation_key(key: str | None) -> str:
    if key:
        return hashlib.sha256(key.encode("utf-8")).hexdigest()
    return uuid.uuid4().hex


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
    sources: list[str] | None = None,
    final: bool = False,
) -> ThreadPostResult:
    from app.auth.access import can_access
    from app.resource_types import ResourceType
    from src.repositories import agent_conversation_repo, chat_session_repo

    if not topics_enabled():
        raise _error(409, "agent_topics_disabled")
    if not text.strip():
        raise _error(422, "post_text_required")
    content = render_with_sources(text, sources)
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

    touched = getattr(session, "knowledge_repository_touched_at", None) is not None
    producer_id = execution_identity(session_id)
    task_result = _task_post(
        producer_id,
        caller_user_id=caller_user_id,
        final=final,
        target=target,
        text=content,
        sources=sources,
        withhold_title=touched,
    )
    if task_result is not None:
        if touched:
            _carry_repository_mark(task_result.session_id)
        return task_result
    repo = agent_conversation_repo()
    notify_run = unattended_run_id(producer_id) if notify_enabled() else None
    try:
        with repo.engine.begin() as tx:
            result = repo.post_to_thread_on(
                tx,
                producer_id=producer_id,
                operation_key=_operation_key(key),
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
            if notify_run is not None and not result.replayed:
                _enqueue_slack_link(tx, caller_user_id, notify_run, result, fixed_title=touched)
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
    if touched:
        _carry_repository_mark(result.session_id)
    if not result.replayed:
        announce_post(caller_user_id, result, withhold_title=touched)
        if notify_run is not None:
            kick_notify_sweep()
    return result


def _carry_repository_mark(thread_session_id: str) -> None:
    from src.source_access.session_audience import mark_repository_touched

    mark_repository_touched([thread_session_id])


def _task_post(
    producer_id: str,
    *,
    caller_user_id: str,
    final: bool,
    target: PostTarget,
    text: str,
    sources: list[str] | None,
    withhold_title: bool = False,
) -> ThreadPostResult | None:
    from src.agent_tasks.commands import TaskRefusal, deliver_result
    from src.repositories import agent_tasks_repo

    run_id = producer_id[len("run:") :] if producer_id.startswith("run:") else None
    bound = bool(run_id) and agent_tasks_repo().task_for_run(run_id) is not None
    if not bound and not final:
        return None
    if not bound:
        raise _error(409, "post_final_requires_task")
    if not final:
        raise _error(409, "task_run_posts_result_only")
    if target.topic_id is not None or target.new_topic_title is not None:
        raise _error(422, "post_final_has_fixed_target")
    if not any(" ".join(str(item).split()) for item in (sources or [])):
        raise _error(422, "post_final_requires_sources")
    try:
        delivery = deliver_result(run_id=run_id, content=text)
    except TaskRefusal as exc:
        raise _error(exc.status, exc.code) from exc
    from src.repositories import agent_conversation_repo

    thread = agent_conversation_repo().get_thread(delivery.session_id)
    if thread is None:
        raise _error(409, "topic_not_found")
    result = ThreadPostResult(
        session_id=delivery.session_id,
        message_id=delivery.message_id,
        seq=delivery.seq,
        replayed=delivery.replayed,
        topic_created=False,
        thread=thread,
        title=delivery.title,
    )
    if not result.replayed:
        announce_post(caller_user_id, result, withhold_title=withhold_title)
    return result


def _enqueue_slack_link(tx, user_id: str, run_id: str, result: ThreadPostResult, *, fixed_title: bool = False) -> None:
    from app.chat.agent_notify import link_for
    from src.repositories import agent_notify_outbox_repo

    title = (
        NOTIFY_FALLBACK_TITLE
        if fixed_title
        else " ".join((result.title or "").split())[:NOTIFY_TITLE_MAX_CHARS] or NOTIFY_FALLBACK_TITLE
    )
    agent_notify_outbox_repo().enqueue_on(
        tx,
        key=f"post:{run_id}:{result.session_id}",
        user_id=user_id,
        title=title,
        url=link_for(result.session_id),
        thread_session_id=result.session_id,
    )


def kick_notify_sweep() -> None:
    from app.chat.agent_notify import enqueue_sweep

    try:
        enqueue_sweep()
    except Exception:
        logger.warning("agent post: could not queue the notification sweep", exc_info=True)


def announce_post(user_id: str, result: ThreadPostResult, *, withhold_title: bool = False) -> None:
    from app.notifications import publish_notification

    payload = {
        "kind": "agent_post",
        "title": "New message from your agent",
        "body": "" if withhold_title else result.thread.title or "",
        "event_key": f"agent_post:{result.message_id}",
        "url": f"/chat?session={quote(result.session_id, safe='')}",
    }
    try:
        publish_notification(user_id, payload, inbox=False)
    except Exception:
        logger.warning("agent post: live notification failed", exc_info=True)
