from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from app.chat.card_inbox import CARD_FRAMES, ENDED, RESOLVED_FRAMES
from app.chat.client_surface import UNKNOWN_SURFACE

logger = logging.getLogger(__name__)

MAX_WRITES = 256
MAX_UNATTENDED = 4096
HUMAN_OUTCOMES = frozenset({"approved", "denied", "answered", "dismissed"})
UNATTENDED = "unattended"
_OUTCOMES = {
    "approval": {"allow": "approved", "allow_session": "approved", "deny": "denied"},
    "question": {"answered": "answered", "dismissed": "dismissed"},
}
_CLOSINGS = {"timeout": "timed_out", "cancelled": "cancelled", UNATTENDED: UNATTENDED, ENDED: ENDED}


def outcome_for(kind: str, decision: Any) -> str | None:
    named = str(decision or "")
    return _OUTCOMES[kind].get(named) or _CLOSINGS.get(named)


def _seconds(frame: dict) -> float | None:
    timeout = frame.get("timeout_seconds")
    if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and timeout > 0:
        return float(timeout)
    return None


def _write(method: str, fields: dict[str, Any]) -> None:
    from src.repositories import RequiresPostgresBackend, chat_card_facts_repo

    try:
        repo = chat_card_facts_repo()
    except RequiresPostgresBackend:
        return
    getattr(repo, method)(**fields)


class ChatCardFacts:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task] = set()
        self._unattended: OrderedDict[tuple[str, str], None] = OrderedDict()

    def card_raised(self, chat_id: str, frame: dict, raised_at: datetime) -> None:
        try:
            kind = CARD_FRAMES.get(str(frame.get("type") or ""))
            request_id = frame.get("request_id")
            if kind is None or not request_id or (chat_id, str(request_id)) in self._unattended:
                return
            seconds = _seconds(frame)
            self._schedule(
                "record_raised",
                session_id=chat_id,
                request_id=str(request_id),
                kind=kind,
                raised_at=raised_at,
                deadline=None if seconds is None else raised_at + timedelta(seconds=seconds),
            )
        except Exception:
            logger.warning("chat card fact not recorded for %s", chat_id, exc_info=True)

    def card_unattended(self, chat_id: str, request_id: str) -> None:
        self._unattended[(chat_id, request_id)] = None
        while len(self._unattended) > MAX_UNATTENDED:
            self._unattended.popitem(last=False)

    def card_resolved(self, chat_id: str, frame: dict, winner: Callable[[tuple[str, str, str]], str | None]) -> None:
        try:
            kind = RESOLVED_FRAMES.get(str(frame.get("type") or ""))
            request_id = frame.get("request_id")
            if kind is None or not request_id:
                return
            outcome = outcome_for(kind, frame.get("decision"))
            if outcome is None:
                return
            surface = winner((chat_id, kind, str(request_id))) if outcome in HUMAN_OUTCOMES else None
            if surface is None and (chat_id, str(request_id)) in self._unattended:
                outcome = UNATTENDED
            self._schedule(
                "record_outcome",
                session_id=chat_id,
                request_id=str(request_id),
                kind=kind,
                outcome=outcome,
                resolved_at=datetime.now(UTC),
                resolved_surface=(surface or UNKNOWN_SURFACE) if outcome in HUMAN_OUTCOMES else None,
                insert=outcome != UNATTENDED,
            )
        except Exception:
            logger.warning("chat card outcome not recorded for %s", chat_id, exc_info=True)

    def _schedule(self, method: str, **fields: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if len(self._tasks) >= MAX_WRITES:
            logger.warning("chat card facts: too many writes waiting, %s dropped", method)
            return
        task = loop.create_task(self._run(partial(_write, method, fields)))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, work: Callable[[], None]) -> None:
        try:
            await asyncio.to_thread(work)
        except Exception:
            logger.warning("chat card fact write failed", exc_info=True)
