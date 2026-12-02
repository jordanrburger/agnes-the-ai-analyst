from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

NOTE_TIMEOUT_S = 8.0


def first_turn(messages: Sequence[Any] | None) -> bool:
    return messages is not None and not any(getattr(m, "role", None) == "assistant" for m in messages)


@dataclass(frozen=True)
class PageNote:
    text: str
    artifact_id: str
    refs: list[tuple[str, int]]
    user_id: str | None


def record_page_note(chat_id: str, note: PageNote) -> None:
    from src.corporate_memory.usage import CHAT_SOURCE, record_delivered

    try:
        record_delivered(chat_id, note.refs, user_id=note.user_id, source=CHAT_SOURCE)
    except Exception:
        logger.warning("brain pages: delivery of page %s to %s not recorded", note.artifact_id, chat_id, exc_info=True)
        return
    logger.info("brain pages: page %s pushed to conversation %s at its first turn", note.artifact_id, chat_id)


def page_note(chat_id: str, user_email: str | None, question: str) -> PageNote | None:
    from app.auth.scoring_identity import is_scoring_runner
    from app.auth.system_users import is_check_runner
    from src.corporate_memory.delivery import autopilot_on, delivery_enabled

    if not user_email or not question.strip() or not delivery_enabled() or not autopilot_on():
        return None
    if is_check_runner(user_email) or is_scoring_runner(user_email):
        return None
    from app.chat.session_memory import organisation_subject
    from src.brain_pages.delivery import best_page, matched_page_note, readable_pages
    from src.brain_pages.sync import enabled
    from src.repositories import chat_session_repo, users_repo

    if not enabled():
        return None
    session = chat_session_repo().get_session(chat_id)
    found = users_repo().get_by_email(user_email)
    owner = dict(found) if found else None
    subject = organisation_subject(session, owner) if session is not None and owner is not None else None
    if subject is None:
        return None
    page = best_page(readable_pages(subject), question)
    if page is None:
        return None
    return PageNote(
        text=matched_page_note(page),
        artifact_id=page.artifact_id,
        refs=page.refs(),
        user_id=str(owner["id"]) if owner else None,
    )
