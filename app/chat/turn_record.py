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


def session_delivery_id(chat_id: str) -> str:
    return f"session:{chat_id}"


def user_delivery_id(user_email: str) -> str:
    return f"user:{user_email.lower()}"


def _postgres() -> bool:
    from src.repositories import use_pg

    return bool(use_pg())


def _corporate_memory_subjects(session: Any) -> list[str]:
    from app.chat.memory_rules import delivered_memory_refs

    return [f"{item_id}:{revision}" for item_id, revision in delivered_memory_refs(session)]


def _note_subjects(session: Any) -> list[str]:
    agent_id = getattr(session, "agent_id", None)
    if not agent_id:
        return []
    from app.chat import agent_profile
    from app.chat.session_memory import personal_notes_unbudgeted
    from src.repositories import agents_repo

    agent_row = agents_repo().get_by_id(agent_id, include_managed=True)
    if not agent_row:
        return []
    memories = agent_profile.active_memories_for_readers(agent_row, agent_profile.memory_reader_ids(session))
    return [str(note["id"]) for note in [*memories, *personal_notes_unbudgeted(session)]]


def _push_not_tracked(session: Any) -> bool:
    from app.auth.scoring_identity import is_scoring_runner
    from src.corporate_memory.check_sessions import is_check_runner

    user_email = getattr(session, "user_email", None)
    return is_check_runner(user_email) or is_scoring_runner(user_email)


def pushed_content(session: Any) -> PushedContent:
    if not _postgres() or _push_not_tracked(session):
        return UNKNOWN_PUSH
    try:
        files = set(dependencies.file_rows(SubjectKind.MEMORY_REVISION, _corporate_memory_subjects(session)))
        files.update(dependencies.file_rows(SubjectKind.AGENT_MEMORY, _note_subjects(session)))
    except Exception:
        logger.warning("sharepoint turn record: pushed content unreadable for session %s", session.id, exc_info=True)
        return UNKNOWN_PUSH
    return PushedContent(files=tuple(sorted(files)), known=True)


def _accumulate(subject_id: str, pushed: PushedContent) -> None:
    kind = SubjectKind.CHAT_DELIVERY
    try:
        dependencies.add(kind, subject_id, [])
        if not pushed.known:
            turn_marks.fail_subject(kind, subject_id)
            return
        turn_marks.add_subject_files(kind, subject_id, pushed.files)
    except Exception:
        logger.warning("sharepoint turn record: delivery %s not recorded", subject_id, exc_info=True)
        try:
            turn_marks.fail_subject(kind, subject_id)
        except Exception:
            logger.warning("sharepoint turn record: delivery %s left without a record", subject_id, exc_info=True)


def _propagate_to_open_turns(session_ids: list[str], pushed: PushedContent) -> None:
    for session_id in session_ids:
        try:
            turn_id = turn_marks.open_turn_id(session_id)
            if turn_id is None:
                continue
            if not pushed.known:
                turn_marks.fail_turn(turn_id)
            else:
                turn_marks.add_files(turn_id, pushed.files)
        except Exception:
            logger.warning("sharepoint turn record: open turn of %s not updated", session_id, exc_info=True)


def record_delivery(session: Any) -> None:
    if not _postgres():
        return
    pushed = pushed_content(session)
    _accumulate(session_delivery_id(str(session.id)), pushed)
    _propagate_to_open_turns([str(session.id)], pushed)


def _linked_session_ids(user_email: str) -> list[str]:
    from datetime import UTC, datetime, timedelta

    from app.chat.memory_rules import links_user_rules
    from app.chat.turn_context import TURN_TTL_SECONDS
    from src.repositories import chat_session_repo

    repo = chat_session_repo()
    since = datetime.now(UTC) - timedelta(seconds=TURN_TTL_SECONDS + 3600)
    linked = []
    for session_id, agent_id in repo.recently_active_session_ids(user_email, since):
        try:
            if turn_marks.open_turn_id(str(session_id)) is None:
                continue
        except Exception:
            logger.warning("sharepoint turn record: open turn of %s unreadable", session_id, exc_info=True)
        if agent_id:
            try:
                if not links_user_rules(repo.get_session(session_id)):
                    continue
            except Exception:
                logger.warning(
                    "sharepoint turn record: workspace link unknown for session %s", session_id, exc_info=True
                )
        linked.append(str(session_id))
    return linked


def mark_user_delivery_pending(user_email: str) -> None:
    if not _postgres() or not user_email:
        return
    try:
        turn_marks.fail_subject(SubjectKind.CHAT_DELIVERY, user_delivery_id(user_email))
    except Exception:
        logger.warning("sharepoint turn record: user delivery %s not marked pending", user_email, exc_info=True)


def record_user_delivery_failed(user_email: str) -> None:
    if not _postgres() or not user_email:
        return
    try:
        turn_marks.fail_subject(SubjectKind.CHAT_DELIVERY, user_delivery_id(user_email))
    except Exception:
        logger.warning("sharepoint turn record: user delivery %s left without a record", user_email, exc_info=True)
    try:
        session_ids = _linked_session_ids(user_email)
    except Exception:
        logger.warning("sharepoint turn record: sessions of %s unreadable", user_email, exc_info=True)
        return
    _propagate_to_open_turns(session_ids, UNKNOWN_PUSH)


def record_user_delivery(user_email: str, *, delivered: bool = True) -> None:
    if not _postgres() or not user_email:
        return
    from app.chat import early_admission

    subject_id = user_delivery_id(user_email)
    kind = SubjectKind.CHAT_DELIVERY
    try:
        from app.chat.memory_rules import user_memory_refs

        early_admission.mark_startup("memory_refs_begin")
        refs = user_memory_refs(user_email) if delivered else []
        early_admission.mark_startup("memory_refs_done")
        subjects = [f"{item_id}:{revision}" for item_id, revision in refs]
        files = dependencies.file_rows(SubjectKind.MEMORY_REVISION, subjects)
        dependencies.record(kind, subject_id, files, anchor=True)
        pushed = PushedContent(files=tuple(sorted(files)), known=True)
    except Exception:
        logger.warning("sharepoint turn record: user memory delivery not recorded for %s", user_email, exc_info=True)
        pushed = UNKNOWN_PUSH
        try:
            turn_marks.fail_subject(kind, subject_id)
        except Exception:
            logger.warning("sharepoint turn record: user delivery %s left without a record", user_email, exc_info=True)
    early_admission.mark_startup("memory_fanout_begin")
    try:
        session_ids = _linked_session_ids(user_email)
    except Exception:
        logger.warning("sharepoint turn record: sessions of %s unreadable", user_email, exc_info=True)
        return
    _propagate_to_open_turns(session_ids, pushed)
    early_admission.mark_startup("memory_fanout_done")


def _links_user(session: Any) -> bool:
    from app.chat.memory_rules import links_user_rules

    try:
        return links_user_rules(session)
    except Exception:
        logger.warning("sharepoint turn record: workspace link unknown for session %s", session.id, exc_info=True)
        return True


async def on_spawn(live: Any, session: Any, *, materialized: bool) -> None:
    if not _postgres():
        return
    live.sp_links_user = await asyncio.to_thread(_links_user, session)
    if materialized:
        await asyncio.to_thread(record_delivery, session)


def on_open(live: Any) -> None:
    turn_id = getattr(live, "turn_id", None)
    if not turn_id or not _postgres():
        return
    user_subject = None
    if getattr(live, "sp_links_user", True):
        user_subject = user_delivery_id(str(getattr(live, "user_email", "") or ""))
    try:
        dependencies.open_chat_turn(str(turn_id), session_delivery_id(str(live.chat_id)), user_subject)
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
