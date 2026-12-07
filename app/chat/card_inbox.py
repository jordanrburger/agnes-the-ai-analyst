from __future__ import annotations

from app.instance_config import get_instance_brand_short
import asyncio
import heapq
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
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
# How long a card raised while the person is watching the chat waits before it
# also shows in their Inbox. Answering in the chat inside this window keeps it
# out of the Inbox entirely; leaving the chat shows it after LEAVE_GRACE_S.
IN_CHAT_INBOX_DELAY_S = 5 * 60
# The wait never runs into the card's own expiry: it still reaches the Inbox
# with this long left to answer (a default 5-minute approval shows after 4).
INBOX_ANSWER_WINDOW_S = 60
# A page reload or a network blip drops the chat socket for a moment; only a
# person still away after this long has left the chat.
LEAVE_GRACE_S = 10
FALLBACK_TTL_S = 30 * 60
DURABLE_TTL_S = 30 * 24 * 60 * 60
TOMBSTONE_TTL_S = FALLBACK_TTL_S
CLOSED_CAP = 65536
HEAP_SLACK = 64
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


def _now() -> datetime:
    return datetime.now(UTC)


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
    if frame.get("durable"):
        return DURABLE_TTL_S
    timeout = frame.get("timeout_seconds")
    if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and timeout > 0:
        return int(timeout)
    return FALLBACK_TTL_S


def _inbox_wait(lifetime: int, watching: bool) -> int:
    if not watching:
        return GRACE_S
    return max(GRACE_S, min(IN_CHAT_INBOX_DELAY_S, lifetime - INBOX_ANSWER_WINDOW_S))


def _agent_name(user_id: str, chat_id: str) -> tuple[str, str | None]:
    from app.chat.agent_display import resolve_agent_display
    from src.repositories import chat_session_repo

    try:
        session = chat_session_repo().get_session(chat_id)
    except Exception:
        logger.warning("chat card inbox: session lookup failed for %s", chat_id, exc_info=True)
        return get_instance_brand_short(), None
    if session is None:
        return get_instance_brand_short(), None
    title = getattr(session, "title", None) or None
    agent_id = getattr(session, "agent_id", None)
    if not agent_id:
        return get_instance_brand_short(), title
    display = resolve_agent_display(user_id, [agent_id]).get(agent_id)
    if display is None or display.is_default or not display.name:
        return get_instance_brand_short(), title
    return display.name, title


def record_card(card: PendingCard, closed: Callable[[], bool] = lambda: False) -> None:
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
    if closed():
        return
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


def reveal_card(card: PendingCard, at: datetime) -> None:
    from src.repositories import RequiresPostgresBackend, notifications_inbox_repo

    try:
        repo = notifications_inbox_repo()
    except RequiresPostgresBackend:
        return
    repo.show_open_by(INBOX_KINDS[card.kind], card_event_key(card.chat_id, card.kind, card.request_id), at)


def _watching(live: LiveSession, recipient: str) -> bool:
    from app.chat.push_notify import interactive_emails

    if not getattr(live, "sinks", None):
        return False
    return recipient.strip().lower() in interactive_emails(live)


def close_card(kind: str, target_id: str, resolution: str, closed_at: datetime) -> None:
    from app.notifications import resolve_target_notifications

    resolve_target_notifications(INBOX_KINDS[kind], TARGET_TYPE, target_id, resolution, resolved_at=closed_at)


class _ExpiringKeys:
    def __init__(self, cap: int | None = None) -> None:
        self._until: dict[str, datetime] = {}
        self._heap: list[tuple[datetime, str]] = []
        self._cap = cap

    def __contains__(self, key: str) -> bool:
        return key in self._until

    def get(self, key: str) -> datetime | None:
        return self._until.get(key)

    def add(self, key: str, until: datetime) -> None:
        current = self._until.get(key)
        if current is not None and current >= until:
            return
        self._until[key] = until
        heapq.heappush(self._heap, (until, key))
        while self._cap is not None and len(self._until) > self._cap:
            self._pop()
        self._compact()

    def discard(self, key: str) -> None:
        self._until.pop(key, None)
        self._compact()

    def _compact(self) -> None:
        if len(self._heap) > 2 * len(self._until) + HEAP_SLACK:
            self._heap = [(until, key) for key, until in self._until.items()]
            heapq.heapify(self._heap)

    def forget_until(self, now: datetime) -> None:
        while self._heap and self._heap[0][0] <= now:
            self._pop()

    def _pop(self) -> None:
        until, key = heapq.heappop(self._heap)
        if self._until.get(key) == until:
            del self._until[key]

    def __len__(self) -> int:
        return len(self._until)


class ChatCardInbox:
    def __init__(self) -> None:
        self._open = _ExpiringKeys()
        self._closed = _ExpiringKeys(CLOSED_CAP)
        self._cards: dict[str, dict[str, PendingCard]] = {}
        self._leave_checks: dict[str, asyncio.Task] = {}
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
        now = _now()
        self._forget_expired(now)
        key = card_target_id(live.chat_id, kind, str(request_id))
        if key in self._open or key in self._closed:
            return
        lifetime = _deadline(frame)
        card = PendingCard(
            chat_id=live.chat_id,
            kind=kind,
            request_id=str(request_id),
            recipient_email=recipient,
            visible_after=now + timedelta(seconds=_inbox_wait(lifetime, _watching(live, recipient))),
            expires_at=now + timedelta(seconds=lifetime),
        )
        self._open.add(key, card.expires_at)
        self._cards.setdefault(live.chat_id, {})[key] = card
        self._schedule(key, partial(record_card, card, partial(self._closed.__contains__, key)), insert=True)

    def card_resolved(self, live: LiveSession, frame: dict) -> None:
        kind = RESOLVED_FRAMES.get(str(frame.get("type") or ""))
        request_id = frame.get("request_id")
        if kind is None or not request_id:
            return
        closed_at = _now()
        self._forget_expired(closed_at)
        key = card_target_id(live.chat_id, kind, str(request_id))
        keep_until = max(
            closed_at + timedelta(seconds=TOMBSTONE_TTL_S),
            self._open.get(key) or closed_at,
            self._closed.get(key) or closed_at,
        )
        self._open.discard(key)
        self._cards.get(live.chat_id, {}).pop(key, None)
        self._closed.add(key, keep_until)
        resolution = resolution_for(kind, frame.get("decision"))
        self._schedule(key, partial(close_card, kind, key, resolution, closed_at), insert=False)

    def card_retired(self, live: LiveSession, frame_type: str, request_id: str) -> None:
        self.card_resolved(live, {"type": frame_type, "request_id": request_id, "decision": ENDED})

    def cards_retired(self, live: LiveSession) -> None:
        for request_id, card in list(live.pending_approvals.items()):
            if card.get("parked"):
                continue
            self.card_retired(live, "approval_resolved", str(request_id))
        for request_id in list(live.pending_questions):
            self.card_retired(live, "question_resolved", str(request_id))

    def cards_if_recipient_absent(self, live: LiveSession) -> None:
        if not self._hidden_from_absent(live, _now()):
            return
        running = self._leave_checks.get(live.chat_id)
        if running is not None and not running.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._reveal_after_leave_grace(live))
        self._leave_checks[live.chat_id] = task
        self._tasks.add(task)
        task.add_done_callback(partial(self._leave_check_settled, live.chat_id))

    def _hidden_from_absent(self, live: LiveSession, now: datetime) -> list[tuple[str, PendingCard]]:
        self._forget_expired(now)
        return [
            (key, card)
            for key, card in self._cards.get(live.chat_id, {}).items()
            if card.visible_after > now and not _watching(live, card.recipient_email)
        ]

    async def _reveal_after_leave_grace(self, live: LiveSession) -> None:
        await asyncio.sleep(LEAVE_GRACE_S)
        now = _now()
        for key, card in self._hidden_from_absent(live, now):
            shown = replace(card, visible_after=now)
            self._cards[live.chat_id][key] = shown
            self._schedule(key, partial(reveal_card, shown, now), insert=True)

    def _leave_check_settled(self, chat_id: str, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if self._leave_checks.get(chat_id) is task:
            self._leave_checks.pop(chat_id, None)

    def _forget_expired(self, now: datetime) -> None:
        self._open.forget_until(now)
        self._closed.forget_until(now)
        for chat_id, cards in list(self._cards.items()):
            for key in [key for key in cards if key not in self._open]:
                del cards[key]
            if not cards:
                del self._cards[chat_id]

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
