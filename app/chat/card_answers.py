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


class CardAnswers:
    def __init__(self, limit: int = MAX_ANSWERS) -> None:
        self._limit = limit
        self._answers: OrderedDict[tuple[str, str, str], _Answer] = OrderedDict()

    async def answer(
        self,
        card: tuple[str, str, str],
        *,
        sender: str,
        key: str | None,
        fingerprint: str,
        deliver: Callable[[], Awaitable[Any]],
    ) -> Answered:
        sender = sender.strip().lower()
        while True:
            prior = self._answers.get(card)
            if prior is None:
                break
            if key is not None and prior.key == key and prior.sender == sender:
                if prior.fingerprint != fingerprint:
                    return Answered(CONFLICT)
                return Answered(REPLAY, await asyncio.shield(prior.result))
            first = await asyncio.shield(prior.result)
            if first.delivered:
                return Answered(TAKEN, first)
            if self._answers.get(card) is prior:
                self._answers.pop(card, None)
        entry = _Answer(sender=sender, key=key, fingerprint=fingerprint)
        self._answers[card] = entry
        while len(self._answers) > self._limit:
            self._answers.popitem(last=False)
        try:
            result = await deliver()
        except BaseException:
            self._settle_failed(card, entry)
            raise
        entry.result.set_result(result)
        if not result.delivered and self._answers.get(card) is entry:
            self._answers.pop(card, None)
        return Answered(FIRST, result)

    def _settle_failed(self, card: tuple[str, str, str], entry: _Answer) -> None:
        from app.chat.manager import Delivery, DeliveryOutcome

        if not entry.result.done():
            entry.result.set_result(Delivery(DeliveryOutcome.FAILED))
        if self._answers.get(card) is entry:
            self._answers.pop(card, None)
