from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from src.sharepoint_access import dependencies, turn_marks
from src.sharepoint_access.dependencies import SubjectKind

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PushedContent:
    files: tuple[tuple[str, str], ...]
    known: bool


UNKNOWN_PUSH = PushedContent(files=(), known=False)
_REFRESHES: set[asyncio.Task] = set()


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
        files = set(dependencies.file_rows(SubjectKind.MEMORY_REVISION, _corporate_memory_subjects(session)))
        files.update(dependencies.file_rows(SubjectKind.AGENT_MEMORY, _agent_memory_subjects(session)))
    except Exception:
        logger.warning("sharepoint turn record: pushed content unreadable for session %s", session.id, exc_info=True)
        return UNKNOWN_PUSH
    return PushedContent(files=tuple(sorted(files)), known=True)


async def on_spawn(live: Any, session: Any) -> None:
    live.sp_pushed_content = await asyncio.to_thread(pushed_content, session)


def on_open(live: Any) -> None:
    turn_id = getattr(live, "turn_id", None)
    if not turn_id or not _postgres():
        return
    pushed: PushedContent = getattr(live, "sp_pushed_content", None) or UNKNOWN_PUSH
    try:
        turn_marks.open_record(str(turn_id), pushed.files)
        if not pushed.known:
            turn_marks.fail_turn(str(turn_id))
    except Exception:
        logger.warning("sharepoint turn record: open failed for turn %s", turn_id, exc_info=True)
        _fail_quietly(str(turn_id))
        return
    _schedule_refresh(str(turn_id), str(live.chat_id))


def _fail_quietly(turn_id: str) -> None:
    try:
        turn_marks.fail_turn(turn_id)
    except Exception:
        logger.warning("sharepoint turn record: turn %s left without a record", turn_id, exc_info=True)


def _refresh_pushed(turn_id: str, chat_id: str) -> None:
    from src.repositories import chat_session_repo

    try:
        session = chat_session_repo().get_session(chat_id)
        pushed = pushed_content(session) if session is not None else UNKNOWN_PUSH
        if not pushed.known:
            turn_marks.fail_turn(turn_id)
            return
        turn_marks.add_files(turn_id, pushed.files)
    except Exception:
        logger.warning("sharepoint turn record: pushed content refresh failed for turn %s", turn_id, exc_info=True)
        _fail_quietly(turn_id)


def _schedule_refresh(turn_id: str, chat_id: str) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        _refresh_pushed(turn_id, chat_id)
        return
    task = loop.create_task(asyncio.to_thread(_refresh_pushed, turn_id, chat_id))
    _REFRESHES.add(task)
    task.add_done_callback(_REFRESHES.discard)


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
