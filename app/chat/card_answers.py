from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

MAX_ANSWERS = 4096

FIRST = "first"
REPLAY = "replay"
CONFLICT = "conflict"
TAKEN = "taken"

Card = tuple[str, str, str]


@dataclass
class _Answer:
    sender: str
    key: str | None
    fingerprint: str
    result: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())


@dataclass(frozen=True)
class Answered:
    verdict: str
    result: Any = None


def definitely_unsent(result: Any) -> bool:
    if result.delivered:
        return False
    return result.reason is not None or str(result.outcome) == "no_destination"


class CardAnswers:
    def __init__(self, limit: int = MAX_ANSWERS) -> None:
        self._limit = limit
        self._pending: dict[Card, _Answer] = {}
        self._settled: OrderedDict[Card, _Answer] = OrderedDict()

    def _get(self, card: Card) -> _Answer | None:
        return self._pending.get(card) or self._settled.get(card)

    async def answer(
        self,
        card: Card,
        *,
        sender: str,
        key: str | None,
        fingerprint: str,
        deliver: Callable[[], Awaitable[Any]],
    ) -> Answered:
        sender = sender.strip().lower()
        while True:
            prior = self._get(card)
            if prior is None:
                break
            if key is not None and prior.key == key and prior.sender == sender:
                if prior.fingerprint != fingerprint:
                    return Answered(CONFLICT)
                return Answered(REPLAY, await asyncio.shield(prior.result))
            first = await asyncio.shield(prior.result)
            if self._get(card) is prior:
                return Answered(TAKEN, first)
        entry = _Answer(sender=sender, key=key, fingerprint=fingerprint)
        self._pending[card] = entry
        try:
            result = await deliver()
        except BaseException:
            from app.chat.manager import Delivery, DeliveryOutcome

            self._settle(card, entry, Delivery(DeliveryOutcome.FAILED), release=False)
            raise
        self._settle(card, entry, result, release=definitely_unsent(result))
        return Answered(FIRST, result)

    def _settle(self, card: Card, entry: _Answer, result: Any, *, release: bool) -> None:
        if not entry.result.done():
            entry.result.set_result(result)
        if self._pending.get(card) is entry:
            del self._pending[card]
        if release:
            return
        self._settled[card] = entry
        self._settled.move_to_end(card)
        while len(self._settled) > self._limit:
            self._settled.popitem(last=False)
