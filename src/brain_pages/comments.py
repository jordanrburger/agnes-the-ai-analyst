from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from src.artifacts.pages import home_page_id

logger = logging.getLogger(__name__)

PENDING = "pending"
STRUCTURE = "structure"
CORRECTION = "correction"
NEW_KNOWLEDGE = "new_knowledge"
NONE = "none"
CAPTURE_PREFIX = "artcomment:"
ITEM_ACTIVE = "active"
TOO_MANY = 429
COMMENT_ORIGIN = "comment"
LIMIT_REPLY = (
    "Agnes did not record this comment: you reached today's limit for corrections from Brain pages. "
    "Please try again tomorrow."
)


class DailyLimit(Exception):
    pass


def capture_id(thread_id: str, item_id: str | None = None) -> str:
    if item_id is None:
        return f"{CAPTURE_PREFIX}{thread_id}"
    return f"{CAPTURE_PREFIX}{thread_id}:{item_id}"


def _flat(text: Any) -> str:
    return " ".join(str(text or "").split())


def _enabled() -> bool:
    from src.brain_pages.sync import enabled

    return enabled()


def _brain_id() -> str | None:
    from app.auth.system_users import brain_user_id

    return brain_user_id()


def _repo() -> Any:
    from src.repositories import brain_pages_repo

    return brain_pages_repo()


def _request_settle() -> None:
    from src.brain_pages.settle import request_settle

    request_settle()


def page_items(repo: Any, topic_id: str) -> list[dict]:
    from src.brain_pages.load import org_reader
    from src.repositories import memory_items_repo

    items = memory_items_repo()
    found = (items.get(row["item_id"], reader=org_reader()) for row in repo.assignments_for_topic(topic_id))
    return [dict(item) for item in found if item and item.get("status") == ITEM_ACTIVE]


def withdrawn(thread: Mapping[str, Any]) -> bool:
    author = thread.get("author_user_id")
    return (
        thread.get("status") == "dismissed"
        and author is not None
        and str(thread.get("status_by") or "") == str(author)
    )


def note_of(thread: Mapping[str, Any]) -> str:
    from src.corporate_memory.item_reports import NOTE_MAX_CHARS

    title, body = _flat(thread.get("title")), _flat(thread.get("body"))
    return (f"{title}: {body}" if title and body else title or body)[:NOTE_MAX_CHARS]


def record_correction(item: Mapping[str, Any], *, user_id: str, note: str, thread_id: str) -> dict | None:
    from src.corporate_memory.item_reports import ReportRefused, report_item

    try:
        return report_item(
            item,
            user_id=user_id,
            note=note,
            capture_id=capture_id(thread_id, str(item["id"])),
            source_ref=thread_id,
        )
    except ReportRefused as exc:
        if exc.status_code == TOO_MANY:
            raise DailyLimit from exc
        return None


def record_new_knowledge(subject: str, *, user_id: str, note: str, thread_id: str) -> dict | None:
    from app.worker import kinds_corporate_memory
    from src.corporate_memory import item_reports
    from src.corporate_memory.explicit_capture import prepare_statement
    from src.repositories import memory_signals_repo
    from src.repositories.memory_signals_pg import ARTIFACT_COMMENT_SOURCE, ORIGIN_EXPLICIT_CAPTURE, DirectCapReached

    prepared = prepare_statement(note)
    try:
        signal = memory_signals_repo().record_direct_capped(
            cap=item_reports.REPORTS_PER_DAY,
            since=datetime.now(UTC) - timedelta(days=1),
            per_source=True,
            origin=ORIGIN_EXPLICIT_CAPTURE,
            source=ARTIFACT_COMMENT_SOURCE,
            thread_id=thread_id,
            user_id=user_id,
            subject=subject or prepared.subject,
            statement=prepared.statement,
            pii_findings=prepared.pii_findings,
            confirmed_by_user=True,
            capture_id=capture_id(thread_id),
            source_ref=thread_id,
            signal_kind=item_reports.REPORT_SIGNAL_KIND,
        )
    except DirectCapReached as exc:
        raise DailyLimit from exc
    if signal is None:
        return None
    kinds_corporate_memory.enqueue_direct_improvement()
    return signal


def receives(user_id: str, item: Mapping[str, Any]) -> bool:
    from src.brain_pages.panel import receives as panel_receives

    return panel_receives({"id": user_id}, item)


def on_comment(artifact: Mapping[str, Any], thread: Mapping[str, Any], actor: Any) -> str | None:
    from app.auth.system_users import is_brain_artifact

    brain = _brain_id()
    if brain is None or not is_brain_artifact(artifact):
        return None
    user_id = str(thread.get("author_user_id") or "")
    thread_id = str(thread.get("id") or "")
    if not user_id or not thread_id or user_id == brain:
        return None
    if (thread.get("origin") or COMMENT_ORIGIN) != COMMENT_ORIGIN or not _enabled():
        return None
    artifact_id = str(artifact["id"])
    repo = _repo()
    if repo.topic_by_artifact(artifact_id) is None and repo.area_by_artifact(artifact_id) is None:
        logger.info("brain pages: comment %s is on a Brain artifact %s with no page or space", thread_id, artifact_id)
        return None
    if not note_of(thread):
        return None
    if not repo.link_comment(
        thread_id=thread_id, artifact_id=artifact_id, page_id=home_page_id(artifact_id), kind=PENDING
    ):
        return None
    _request_settle()
    return PENDING
