from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any

from app.chat.conversation_link import conversation_url
from app.chat.types import Surface

if TYPE_CHECKING:
    from app.chat.manager import LiveSession

logger = logging.getLogger(__name__)

TARGET_TYPE = "chat_card"
APPROVAL = "approval"
QUESTION = "question"
INBOX_KINDS = {APPROVAL: "chat_approval", QUESTION: "chat_question"}
CARD_FRAMES = {"approval_request": APPROVAL, "question_request": QUESTION}
RESOLVED_FRAMES = {"approval_resolved": APPROVAL, "question_resolved": QUESTION}
ENDED = "ended"
GRACE_S = 5
FALLBACK_TTL_S = 30 * 60
CLOSED_MEMORY = 4096
DEFAULT_NAME = "Agnes"
_ASKS = {APPROVAL: "Needs your approval", QUESTION: "Needs your answer"}
_RESOLUTIONS = {
    APPROVAL: {
        "allow": "Approved",
        "allow_session": "Approved",
        "deny": "Denied",
        "timeout": "Timed out",
        "cancelled": "Cancelled",
        ENDED: "Conversation ended",
    },
    QUESTION: {
        "answered": "Answered",
        "dismissed": "Dismissed",
        "timeout": "Timed out",
        "cancelled": "Cancelled",
        ENDED: "Conversation ended",
    },
}


def card_target_id(chat_id: str, kind: str, request_id: str) -> str:
    return f"{chat_id}:{kind}:{request_id}"


def card_event_key(chat_id: str, kind: str, request_id: str) -> str:
    return f"chatcard:{card_target_id(chat_id, kind, request_id)}"


def resolution_for(kind: str, decision: Any) -> str:
    return _RESOLUTIONS[kind].get(str(decision or ""), "Closed")


@dataclass(frozen=True)
class PendingCard:
    chat_id: str
    kind: str
    request_id: str
    recipient_email: str
    visible_after: datetime
    expires_at: datetime

    @property
    def target_id(self) -> str:
        return card_target_id(self.chat_id, self.kind, self.request_id)


def _deadline(frame: dict) -> int:
    timeout = frame.get("timeout_seconds")
    if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and timeout > 0:
        return int(timeout)
    return FALLBACK_TTL_S


def _agent_name(user_id: str, chat_id: str) -> tuple[str, str | None]:
    from app.chat.agent_display import resolve_agent_display
    from src.repositories import chat_session_repo

    try:
        session = chat_session_repo().get_session(chat_id)
    except Exception:
        logger.warning("chat card inbox: session lookup failed for %s", chat_id, exc_info=True)
        return DEFAULT_NAME, None
    if session is None:
        return DEFAULT_NAME, None
    title = getattr(session, "title", None) or None
    agent_id = getattr(session, "agent_id", None)
    if not agent_id:
        return DEFAULT_NAME, title
    display = resolve_agent_display(user_id, [agent_id]).get(agent_id)
    if display is None or display.is_default or not display.name:
        return DEFAULT_NAME, title
    return display.name, title


def record_card(card: PendingCard) -> None:
    from app.notifications import record_in_inbox
    from src.push.service import resolve_recipient
    from src.repositories import RequiresPostgresBackend, notifications_inbox_repo

    try:
        notifications_inbox_repo()
    except RequiresPostgresBackend:
        return
    user = resolve_recipient(card.recipient_email)
    if user is None:
        return
    user_id = str(user["id"])
    name, session_title = _agent_name(user_id, card.chat_id)
    record_in_inbox(
        user_id,
        {
            "kind": INBOX_KINDS[card.kind],
            "title": f"{name}: {_ASKS[card.kind]}",
            "body": session_title,
            "event_key": card_event_key(card.chat_id, card.kind, card.request_id),
            "url": conversation_url(card.chat_id),
            "target_type": TARGET_TYPE,
            "target_id": card.target_id,
        },
        visible_after=card.visible_after,
        expires_at=card.expires_at,
    )


def close_card(kind: str, target_id: str, resolution: str) -> None:
    from app.notifications import resolve_target_notifications

    resolve_target_notifications(INBOX_KINDS[kind], TARGET_TYPE, target_id, resolution)


class ChatCardInbox:
    def __init__(self) -> None:
        self._open: dict[str, datetime] = {}
        self._closed: OrderedDict[str, None] = OrderedDict()
        self._chains: dict[str, asyncio.Task] = {}
        self._tasks: set[asyncio.Task] = set()

    def card_pending(self, live: LiveSession, frame: dict, recipient: str | None) -> None:
        kind = CARD_FRAMES.get(str(frame.get("type") or ""))
        request_id = frame.get("request_id")
        if kind is None or not request_id or not recipient:
            return
        if getattr(live, "channel_seat", False):
            return
        if str(getattr(live.surface, "value", live.surface) or "") == Surface.API.value:
            return
        pending = live.pending_approvals if kind == APPROVAL else live.pending_questions
        if request_id not in pending:
            return
        now = datetime.now(UTC)
        self._forget_expired(now)
        key = card_target_id(live.chat_id, kind, str(request_id))
        if key in self._open or key in self._closed:
            return
        card = PendingCard(
            chat_id=live.chat_id,
            kind=kind,
            request_id=str(request_id),
            recipient_email=recipient,
            visible_after=now + timedelta(seconds=GRACE_S),
            expires_at=now + timedelta(seconds=_deadline(frame)),
        )
        self._open[key] = card.expires_at
        self._schedule(key, partial(record_card, card), insert=True)

    def card_resolved(self, live: LiveSession, frame: dict) -> None:
        kind = RESOLVED_FRAMES.get(str(frame.get("type") or ""))
        request_id = frame.get("request_id")
        if kind is None or not request_id:
            return
        key = card_target_id(live.chat_id, kind, str(request_id))
        self._open.pop(key, None)
        self._closed[key] = None
        self._closed.move_to_end(key)
        while len(self._closed) > CLOSED_MEMORY:
            self._closed.popitem(last=False)
        self._schedule(key, partial(close_card, kind, key, resolution_for(kind, frame.get("decision"))), insert=False)

    def card_retired(self, live: LiveSession, frame_type: str, request_id: str) -> None:
        self.card_resolved(live, {"type": frame_type, "request_id": request_id, "decision": ENDED})

    def _forget_expired(self, now: datetime) -> None:
        for key in [key for key, expires_at in self._open.items() if expires_at <= now]:
            self._open.pop(key, None)

    def _schedule(self, key: str, work: Callable[[], None], *, insert: bool) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._run(key, self._chains.get(key), work, insert))
        self._chains[key] = task
        self._tasks.add(task)
        task.add_done_callback(partial(self._settled, key))

    def _settled(self, key: str, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if self._chains.get(key) is task:
            self._chains.pop(key, None)

    async def _run(self, key: str, previous: asyncio.Task | None, work: Callable[[], None], insert: bool) -> None:
        if previous is not None:
            await asyncio.wait({previous})
        if insert and key in self._closed:
            return
        try:
            await asyncio.to_thread(work)
        except Exception:
            logger.warning("chat card inbox write failed for %s", key, exc_info=True)
