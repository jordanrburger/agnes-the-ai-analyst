from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from app.chat.client_surface import UNKNOWN_SURFACE

MAX_ANSWERS = 4096
MAX_PENDING = 1024

FIRST = "first"
REPLAY = "replay"
CONFLICT = "conflict"
TAKEN = "taken"
BUSY = "busy"

Card = tuple[str, str, str]


@dataclass
class _Answer:
    sender: str
    key: str | None
    fingerprint: str
    surface: str
    result: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())
    sent: bool = False
    accepted: bool = False
    closed: bool = False
    reopened: bool = False


@dataclass(frozen=True)
class Answered:
    verdict: str
    result: Any = None


_SENDING: ContextVar[tuple[Card, _Answer] | None] = ContextVar("card_answer_sending", default=None)


def _own_entry(chat_id: str, request_id: str) -> _Answer | None:
    current = _SENDING.get()
    if current is None:
        return None
    card, entry = current
    return entry if card[0] == chat_id and card[2] == request_id else None


def mark_sending(chat_id: str, request_id: str) -> None:
    entry = _own_entry(chat_id, request_id)
    if entry is not None:
        entry.sent = True


def mark_accepted(chat_id: str, request_id: str) -> None:
    entry = _own_entry(chat_id, request_id)
    if entry is not None:
        entry.accepted = True


def definitely_unsent(result: Any) -> bool:
    if result.delivered:
        return False
    return result.reason is not None or str(result.outcome) == "no_destination"


def _uncertain(result: Any) -> bool:
    return not result.delivered and result.reason is None


class CardAnswers:
    def __init__(self, limit: int = MAX_ANSWERS, pending_limit: int = MAX_PENDING) -> None:
        self._limit = limit
        self._pending_limit = pending_limit
        self._pending: dict[Card, _Answer] = {}
        self._held: dict[Card, _Answer] = {}
        self._settled: OrderedDict[Card, _Answer] = OrderedDict()

    def _get(self, card: Card) -> _Answer | None:
        return self._pending.get(card) or self._held.get(card) or self._settled.get(card)

    def winning_surface(self, card: Card) -> str | None:
        entry = self._get(card)
        return entry.surface if entry is not None and entry.accepted else None

    async def replay(self, card: Card, *, sender: str, key: str | None, fingerprint: str) -> Answered | None:
        prior = self._get(card)
        if prior is None or key is None or prior.key != key or prior.sender != sender.strip().lower():
            return None
        if prior.fingerprint != fingerprint:
            return Answered(CONFLICT)
        return Answered(REPLAY, await asyncio.shield(prior.result))

    async def answer(
        self,
        card: Card,
        *,
        sender: str,
        key: str | None,
        fingerprint: str,
        deliver: Callable[[], Awaitable[Any]],
        surface: str = UNKNOWN_SURFACE,
    ) -> Answered:
        sender = sender.strip().lower()
        while True:
            replayed = await self.replay(card, sender=sender, key=key, fingerprint=fingerprint)
            if replayed is not None:
                return replayed
            prior = self._get(card)
            if prior is None:
                break
            first = await asyncio.shield(prior.result)
            if self._get(card) is prior:
                return Answered(TAKEN, first)
        if len(self._pending) >= self._pending_limit:
            return Answered(BUSY)
        entry = _Answer(sender=sender, key=key, fingerprint=fingerprint, surface=surface)
        self._pending[card] = entry
        token = _SENDING.set((card, entry))
        try:
            result = await deliver()
        except BaseException:
            from app.chat.manager import Delivery, DeliveryOutcome

            self._settle(card, entry, Delivery(DeliveryOutcome.FAILED), release=not entry.sent and not entry.accepted)
            raise
        finally:
            _SENDING.reset(token)
        self._settle(
            card,
            entry,
            result,
            release=not entry.accepted and (definitely_unsent(result) or (_uncertain(result) and not entry.sent)),
        )
        return Answered(FIRST, result)

    def _settle(self, card: Card, entry: _Answer, result: Any, *, release: bool) -> None:
        if not entry.result.done():
            entry.result.set_result(result)
        if self._pending.get(card) is entry:
            del self._pending[card]
        if release or entry.reopened:
            return
        if _uncertain(result):
            if not entry.closed:
                self._held[card] = entry
            return
        self._settled[card] = entry
        self._settled.move_to_end(card)
        while len(self._settled) > self._limit:
            self._settled.popitem(last=False)

    def reopen(self, chat_id: str, request_id: str) -> None:
        for kind in ("approval", "question"):
            card = (chat_id, kind, request_id)
            self._settled.pop(card, None)
            self._held.pop(card, None)
            pending = self._pending.get(card)
            if pending is not None:
                pending.reopened = True

    def card_closed(self, chat_id: str, request_id: str) -> None:
        for kind in ("approval", "question"):
            self._retire((chat_id, kind, request_id))

    def session_closed(self, chat_id: str) -> None:
        for card in [c for c in (*self._pending, *self._held) if c[0] == chat_id]:
            self._retire(card)

    def _retire(self, card: Card) -> None:
        self._held.pop(card, None)
        pending = self._pending.get(card)
        if pending is not None:
            pending.closed = True
