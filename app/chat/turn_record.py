from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

from src.sharepoint_access import dependencies, turn_marks
from src.sharepoint_access.dependencies import SubjectKind

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PushedContent:
    files: tuple[tuple[str, str], ...]
    known: bool
    at: float = 0.0
    links_user: bool = False


UNKNOWN_PUSH = PushedContent(files=(), known=False)
DELIVERY_TTL_SECONDS = 7 * 24 * 3600


def _delivery_key(chat_id: str) -> str:
    return f"chat:sp-pushed:{chat_id}"


def _user_delivery_key(user_email: str) -> str:
    return f"chat:sp-pushed-user:{user_email.lower()}"


def _postgres() -> bool:
    from src.repositories import use_pg

    return bool(use_pg())


def _corporate_memory_subjects(session: Any) -> list[str]:
    from app.chat.memory_rules import delivered_memory_refs

    return [f"{item_id}:{revision}" for item_id, revision in delivered_memory_refs(session)]


def _agent_memory_subjects(session: Any) -> list[str]:
    agent_id = getattr(session, "agent_id", None)
    if not agent_id:
        return []
    from app.chat import agent_profile
    from src.repositories import agents_repo

    agent_row = agents_repo().get_by_id(agent_id)
    if not agent_row:
        return []
    memories = agent_profile.active_memories_for_readers(agent_row, agent_profile.memory_reader_ids(session))
    return [str(memory["id"]) for memory in memories]


def _push_not_tracked(session: Any) -> bool:
    from src.corporate_memory.check_sessions import is_check_runner

    return bool(getattr(session, "is_co_session", False)) or is_check_runner(getattr(session, "user_email", None))


def pushed_content(session: Any) -> PushedContent:
    if not _postgres() or _push_not_tracked(session):
        return UNKNOWN_PUSH
    try:
        from app.chat.memory_rules import links_user_rules

        files = set(dependencies.file_rows(SubjectKind.MEMORY_REVISION, _corporate_memory_subjects(session)))
        files.update(dependencies.file_rows(SubjectKind.AGENT_MEMORY, _agent_memory_subjects(session)))
        links_user = links_user_rules(session)
    except Exception:
        logger.warning("sharepoint turn record: pushed content unreadable for session %s", session.id, exc_info=True)
        return UNKNOWN_PUSH
    return PushedContent(files=tuple(sorted(files)), known=True, at=time.time(), links_user=links_user)


def _encode(pushed: PushedContent) -> str:
    return json.dumps(
        {
            "known": pushed.known,
            "files": [list(f) for f in pushed.files],
            "at": pushed.at,
            "links_user": pushed.links_user,
        }
    )


def _decode(raw: str | None) -> PushedContent | None:
    data = json.loads(raw) if raw else None
    if not isinstance(data, dict):
        return None
    return PushedContent(
        files=tuple(tuple(f) for f in data.get("files") or []),
        known=bool(data.get("known")),
        at=float(data.get("at") or 0.0),
        links_user=bool(data.get("links_user")),
    )


def _union(a: PushedContent, b: PushedContent) -> PushedContent:
    return PushedContent(
        files=tuple(sorted(set(a.files) | set(b.files))),
        known=a.known and b.known,
        at=max(a.at, b.at),
        links_user=a.links_user or b.links_user,
    )


def _kv_get(key: str) -> PushedContent | None:
    try:
        from app.coordination.factory import coordination

        return _decode(coordination().kv_get(key))
    except Exception:
        logger.warning("sharepoint turn record: delivery %s unreadable", key, exc_info=True)
        return UNKNOWN_PUSH


def _kv_set(key: str, pushed: PushedContent) -> None:
    try:
        from app.coordination.factory import coordination

        coordination().kv_set(key, _encode(pushed), ttl_s=DELIVERY_TTL_SECONDS)
    except Exception:
        logger.warning("sharepoint turn record: delivery %s not published", key, exc_info=True)


def record_delivery(session: Any) -> PushedContent:
    pushed = pushed_content(session)
    if not pushed.at:
        pushed = PushedContent(files=pushed.files, known=pushed.known, at=time.time(), links_user=pushed.links_user)
    key = _delivery_key(str(session.id))
    earlier = _kv_get(key)
    if earlier is not None:
        pushed = _union(earlier, pushed)
    _kv_set(key, pushed)
    return pushed


def record_user_delivery(user_email: str) -> None:
    if not _postgres() or not user_email:
        return
    try:
        from app.chat.memory_rules import user_memory_refs

        subjects = [f"{item_id}:{revision}" for item_id, revision in user_memory_refs(user_email)]
        pushed = PushedContent(
            files=tuple(sorted(dependencies.file_rows(SubjectKind.MEMORY_REVISION, subjects))),
            known=True,
            at=time.time(),
        )
    except Exception:
        logger.warning("sharepoint turn record: user memory unreadable for %s", user_email, exc_info=True)
        pushed = PushedContent(files=(), known=False, at=time.time())
    _kv_set(_user_delivery_key(user_email), pushed)


async def on_spawn(live: Any, session: Any, *, materialized: bool) -> None:
    live.sp_pushed_content = await asyncio.to_thread(record_delivery, session) if materialized else None


def _delivered(live: Any) -> PushedContent:
    candidates = [c for c in (_kv_get(_delivery_key(str(live.chat_id))), getattr(live, "sp_pushed_content", None)) if c]
    if not candidates or any(not c.known and not c.at for c in candidates):
        return UNKNOWN_PUSH
    pushed = candidates[0]
    for other in candidates[1:]:
        pushed = _union(pushed, other)
    if pushed.links_user:
        user = _kv_get(_user_delivery_key(str(getattr(live, "user_email", "") or "")))
        if user is not None:
            pushed = _union(pushed, user)
    return pushed


def on_open(live: Any) -> None:
    turn_id = getattr(live, "turn_id", None)
    if not turn_id or not _postgres():
        return
    pushed = _delivered(live)
    try:
        turn_marks.open_record(str(turn_id), pushed.files)
        if not pushed.known:
            turn_marks.fail_turn(str(turn_id))
    except Exception:
        logger.warning("sharepoint turn record: open failed for turn %s", turn_id, exc_info=True)
        try:
            turn_marks.fail_turn(str(turn_id))
        except Exception:
            logger.warning("sharepoint turn record: turn %s left without a record", turn_id, exc_info=True)


def _fold(parent_turn_id: str, child_session_id: str) -> None:
    try:
        child_turns = turn_marks.session_turn_ids(child_session_id)
        known = bool(child_turns) and all(turn_marks.turn_record_known(t) for t in child_turns)
        files = dependencies.file_rows(SubjectKind.CHAT_TURN, child_turns) if known else []
    except Exception:
        logger.warning("sharepoint turn record: delegate turns unreadable for %s", child_session_id, exc_info=True)
        known = False
    if not known:
        turn_marks.fail_turn(parent_turn_id)
        return
    turn_marks.add_files(parent_turn_id, files)


async def fold_child(parent_turn_id: str | None, child_session_id: str) -> None:
    from src.sharepoint_access.scope import sp_enforced_now

    if not _postgres():
        return
    enforced = await asyncio.to_thread(sp_enforced_now)
    try:
        if not parent_turn_id:
            raise turn_marks.TurnMarksUnavailable(child_session_id)
        await asyncio.to_thread(_fold, str(parent_turn_id), child_session_id)
    except turn_marks.TurnMarksUnavailable:
        if enforced:
            raise
        logger.warning("sharepoint turn record: delegation from %s left unrecorded", child_session_id)
