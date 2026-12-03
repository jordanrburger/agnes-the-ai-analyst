from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING, Any

from app.chat import approval_level
from app.chat.types import SessionState
from src.push import presence
from src.push.config import apns_enabled
from src.push.text import clip
from src.redaction import scrub
from src.secret_masking import mask_secret_headers
from src.secret_redact import redact_text
from src.push.service import (
    CARD_KINDS,
    KIND_ANSWER,
    KIND_APPROVAL,
    KIND_QUESTION,
    PushIntent,
    card_resolved,
    eligible_surface,
)

if TYPE_CHECKING:
    from app.chat.manager import LiveSession

logger = logging.getLogger(__name__)

CARD_FRAME_KINDS = {"approval_request": KIND_APPROVAL, "question_request": KIND_QUESTION}
RESOLVED_FRAME_TYPES = frozenset({"approval_resolved", "question_resolved"})
SUMMARY_MAX_CHARS = 120
TARGET_MAX_CHARS = 60
_KEY_LIKE = re.compile(r"(?=[\w\-]*\d)(?=[\w\-]*[A-Za-z])[\w\-]{16,}")


def _safe_text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    bounded = value[: 4 * limit]
    masked = mask_secret_headers(bounded)
    text = masked if isinstance(masked, str) else bounded
    return clip(_KEY_LIKE.sub("[redacted]", redact_text(scrub(text, limit=4 * limit))), limit)


def _own_tool(tool: Any) -> str | None:
    if not isinstance(tool, str) or not tool.startswith("mcp__"):
        return None
    parts = tool.split("__", 2)
    if len(parts) != 3 or parts[1] not in approval_level.FIRST_PARTY_SERVERS or "." in parts[2]:
        return None
    return parts[2]


def approval_summary(frame: dict) -> str | None:
    tool = frame.get("tool")
    own = _own_tool(tool)
    entry = approval_level.NOTIFICATION_DECIDABLE.get(own) if own else None
    if entry is None:
        words = " ".join(approval_level.bare_name(tool).replace("_", " ").replace("-", " ").split())
        return _safe_text(f"{words[:1].upper()}{words[1:]}", SUMMARY_MAX_CHARS) or None
    key = approval_level.NOTIFICATION_TARGETS.get(own or "")
    arguments = approval_level.frame_arguments(frame) if key else None
    target = _safe_text(arguments.get(key), TARGET_MAX_CHARS) if arguments else ""
    label = f"{entry[0]} \u201c{target}\u201d" if target else entry[0]
    return clip(label, SUMMARY_MAX_CHARS)


def interactive_emails(live: LiveSession) -> set[str]:
    return {
        entry.participant_email.strip().lower()
        for entry in live.sinks
        if getattr(entry.sink, "supports_approvals", False) and entry.participant_email
    }


def _store_presence(chat_id: str, emails: set[str]) -> None:
    for email in emails:
        presence.mark_present(chat_id, email)


def _drop_presence(chat_id: str, emails: set[str]) -> None:
    for email in emails:
        presence.clear_present(chat_id, email)


def _enqueue(email: str, intent: PushIntent) -> None:
    from app.notifications import enqueue_push_for_email

    enqueue_push_for_email(email, intent)


class ChatPushNotifier:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task] = set()
        self._presence_marked: dict[str, set[str]] = {}
        self._presence_loops: dict[str, asyncio.Task] = {}

    def _wanted(self, live: LiveSession, recipient: str | None) -> bool:
        if not recipient or getattr(live, "channel_seat", False):
            return False
        if not eligible_surface(str(getattr(live.surface, "value", live.surface) or "")):
            return False
        if recipient.strip().lower() in interactive_emails(live):
            return False
        return apns_enabled()

    def _spawn(self, coro: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coro.close()
            return
        task = loop.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run_enqueue(self, email: str, intent: PushIntent) -> None:
        try:
            await asyncio.to_thread(_enqueue, email, intent)
        except Exception:
            logger.warning("push enqueue task failed for session %s", intent.session_id, exc_info=True)

    def answer_completed(self, live: LiveSession, turn_id: str, recipient: str | None) -> None:
        if recipient is None or not self._wanted(live, recipient):
            return
        self._spawn(self._run_enqueue(recipient, PushIntent(KIND_ANSWER, live.chat_id, turn_id)))

    def card_pending(self, live: LiveSession, frame: dict, recipient: str | None) -> None:
        kind = CARD_FRAME_KINDS.get(frame.get("type"))
        request_id = frame.get("request_id")
        if recipient is None or kind not in CARD_KINDS or not request_id:
            return
        pending = live.pending_approvals if kind == KIND_APPROVAL else live.pending_questions
        if request_id not in pending or not self._wanted(live, recipient):
            return
        timeout = frame.get("timeout_seconds")
        has_deadline = isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and timeout > 0
        approval = kind == KIND_APPROVAL
        intent = PushIntent(
            kind,
            live.chat_id,
            str(request_id),
            int(timeout) if has_deadline else None,
            decide=approval and frame.get("decidable") is True,
            summary=approval_summary(frame) if approval else None,
        )
        self._spawn(self._run_enqueue(recipient, intent))

    async def classify_card(self, live: LiveSession, frame: dict) -> None:
        if frame.get("type") != "approval_request":
            return
        frame["decidable"] = False
        if not frame.get("request_id"):
            return
        try:
            decidable = await asyncio.to_thread(approval_level.decidable_from_notification, frame)
        except Exception:
            logger.warning("approval classification failed for session %s", live.chat_id, exc_info=True)
            return
        frame["decidable"] = decidable is True

    def cards_if_recipient_absent(self, live: LiveSession, recipient: str | None) -> None:
        for frame in [*live.pending_approvals.values(), *live.pending_questions.values()]:
            self.card_pending(live, frame, recipient)

    def card_resolved(self, live: LiveSession, frame: dict) -> None:
        request_id = frame.get("request_id")
        if frame.get("type") not in RESOLVED_FRAME_TYPES or not request_id:
            return
        self._spawn(asyncio.to_thread(card_resolved, live.chat_id, str(request_id)))

    async def sync_presence(self, live: LiveSession) -> None:
        if getattr(live, "channel_seat", False) or not apns_enabled():
            return
        present = interactive_emails(live)
        gone = self._presence_marked.get(live.chat_id, set()) - present
        if present:
            self._presence_marked[live.chat_id] = present
            await asyncio.to_thread(_store_presence, live.chat_id, present)
            self._ensure_loop(live)
        else:
            self._presence_marked.pop(live.chat_id, None)
        if gone:
            await asyncio.to_thread(_drop_presence, live.chat_id, gone)

    def _ensure_loop(self, live: LiveSession) -> None:
        running = self._presence_loops.get(live.chat_id)
        if running is not None and not running.done():
            return
        self._presence_loops[live.chat_id] = asyncio.get_running_loop().create_task(self._presence_loop(live))

    async def _presence_loop(self, live: LiveSession) -> None:
        chat_id = live.chat_id
        failures = 0
        try:
            while True:
                delay = presence.PRESENCE_REFRESH_S if not failures else min(presence.PRESENCE_REFRESH_S, 2**failures)
                await asyncio.sleep(delay)
                try:
                    emails = interactive_emails(live) if live.state != SessionState.DEAD else set()
                    stale = self._presence_marked.get(chat_id, set()) - emails
                    if emails:
                        self._presence_marked[chat_id] = emails
                        await asyncio.to_thread(_store_presence, chat_id, emails)
                    else:
                        self._presence_marked.pop(chat_id, None)
                    if stale:
                        await asyncio.to_thread(_drop_presence, chat_id, stale)
                    failures = 0
                except asyncio.CancelledError:
                    raise
                except Exception:
                    failures += 1
                    logger.warning("push presence refresh failed for %s", chat_id, exc_info=True)
                    continue
                if not emails:
                    break
        finally:
            if self._presence_loops.get(chat_id) is asyncio.current_task():
                self._presence_loops.pop(chat_id, None)
