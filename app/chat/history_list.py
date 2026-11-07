from __future__ import annotations

import logging
import re
from collections.abc import Collection
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from app.chat.auto_title import fallback_title
from app.chat.types import ConversationHead, Surface

logger = logging.getLogger(__name__)

_NOT_WORD = re.compile(r"[\W_]+", re.UNICODE)
_OLDEST = datetime.min.replace(tzinfo=UTC)


def read_heads(repo: Any, sessions: list[Any]) -> dict[str, ConversationHead] | None:
    reader = getattr(repo, "conversation_heads", None)
    if reader is None:
        return None
    if not sessions:
        return {}
    try:
        return reader([s.id for s in sessions])
    except Exception:
        logger.exception("chat history: reading conversation heads failed")
        return None


def default_agent_ids(user_id: str | None) -> frozenset[str]:
    if not user_id:
        return frozenset()
    try:
        from app.chat.user_memory import default_agent_of

        agent = default_agent_of(user_id)
    except Exception:
        logger.exception("chat history: reading the default agent failed")
        return frozenset()
    return frozenset({agent["id"]}) if agent and agent.get("id") else frozenset()


def answered(head: ConversationHead | None) -> bool:
    return head is not None and head.last_speaker == "assistant"


def _question_key(text: str) -> str:
    return _NOT_WORD.sub(" ", text.lower()).strip()


def _recency(s: Any) -> datetime:
    stamp = s.last_message_at or s.started_at
    if stamp is None:
        return _OLDEST
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)


def _mergeable(s: Any, head: ConversationHead | None, plain_agents: Collection[str]) -> bool:
    if head is None or head.questions != 1 or s.pinned_at is not None:
        return False
    if s.surface != Surface.WEB or s.is_co_session:
        return False
    if s.agent_id is not None and s.agent_id not in plain_agents:
        return False
    return not any(
        getattr(s, field, None) for field in ("profile", "profile_subject_id", "delegated_from", "agent_thread")
    )


def _repeat_key(s: Any, head: ConversationHead | None, plain_agents: Collection[str]) -> tuple | None:
    if head is None or not _mergeable(s, head, plain_agents):
        return None
    key = _question_key(head.first_question)
    if not key:
        return None
    return (
        bool(s.archived),
        s.user_email,
        s.agent_id,
        s.surface,
        s.profile,
        s.profile_subject_id,
        s.origin,
        key,
    )


def _asked(s: Any, heads: dict[str, ConversationHead]) -> bool:
    head = heads.get(s.id)
    return s.pinned_at is not None or (head is not None and head.questions > 0)


def curate_history(
    sessions: list[Any],
    heads: dict[str, ConversationHead] | None,
    *,
    keep_unasked: bool = False,
    collapse_repeats: bool = True,
    plain_agents: Collection[str] = (),
) -> list[Any]:
    if heads is None:
        return sessions
    kept = sessions if keep_unasked else [s for s in sessions if _asked(s, heads)]
    newest: dict[tuple, Any] = {}
    for s in kept if collapse_repeats else ():
        key = _repeat_key(s, heads.get(s.id), plain_agents)
        if key is not None and (key not in newest or _recency(s) > _recency(newest[key])):
            newest[key] = s
    out = []
    for s in kept:
        key = _repeat_key(s, heads.get(s.id), plain_agents) if collapse_repeats else None
        if key is not None and newest[key] is not s:
            continue
        head = heads.get(s.id)
        if not (s.title or "").strip() and head is not None:
            title = fallback_title(head.first_question)
            if title:
                s = replace(s, title=title)
        out.append(s)
    return out
