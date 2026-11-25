from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

from app.chat.card_inbox import CARD_FRAMES, ENDED, RESOLVED_FRAMES
from app.chat.client_surface import UNKNOWN_SURFACE

logger = logging.getLogger(__name__)

MAX_WRITES = 256
MAX_TRACKED = 4096
HUMAN_OUTCOMES = frozenset({"approved", "denied", "answered", "dismissed"})
UNATTENDED = "unattended"
_OUTCOMES = {
    "approval": {"allow": "approved", "allow_session": "approved", "deny": "denied"},
    "question": {"answered": "answered", "dismissed": "dismissed"},
}
_CLOSINGS = {
    "timeout": "timed_out",
    "cancelled": "cancelled",
    "superseded": "superseded",
    UNATTENDED: UNATTENDED,
    ENDED: ENDED,
}


def outcome_for(kind: str, decision: Any) -> str | None:
    named = str(decision or "")
    return _OUTCOMES[kind].get(named) or _CLOSINGS.get(named)


def _seconds(frame: dict) -> float | None:
    timeout = frame.get("timeout_seconds")
    if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and timeout > 0:
        return float(timeout)
    return None


def _raise_fields(frame: dict, raised_at: datetime) -> dict[str, Any]:
    seconds = _seconds(frame)
    return {"raised_at": raised_at, "deadline": None if seconds is None else raised_at + timedelta(seconds=seconds)}


def _write(method: str, fields: dict[str, Any]) -> None:
    from src.repositories import chat_card_facts_repo

    try:
        getattr(chat_card_facts_repo(), method)(**fields)
    except Exception:
        logger.warning("chat card fact write failed", exc_info=True)


class ChatCardFacts:
    def __init__(self) -> None:
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="card-facts")
        self._writes: set[Future] = set()
        self._open: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
        self._unattended: OrderedDict[tuple[str, str], None] = OrderedDict()

    def card_opening(self, chat_id: str, frame: dict, raised_at: datetime) -> None:
        request_id = frame.get("request_id")
        if CARD_FRAMES.get(str(frame.get("type") or "")) is None or not request_id:
            return
        self._open[(chat_id, str(request_id))] = _raise_fields(frame, raised_at)
        while len(self._open) > MAX_TRACKED:
            self._open.popitem(last=False)

    def card_raised(self, chat_id: str, frame: dict, raised_at: datetime) -> None:
        kind = CARD_FRAMES.get(str(frame.get("type") or ""))
        request_id = frame.get("request_id")
        if kind is None or not request_id or (chat_id, str(request_id)) in self._unattended:
            return
        self._submit(
            "record_raised",
            session_id=chat_id,
            request_id=str(request_id),
            kind=kind,
            **_raise_fields(frame, raised_at),
        )

    def card_parked(self, chat_id: str, frame: dict) -> None:
        request_id = frame.get("request_id")
        if not request_id:
            return
        self._submit("record_parked", session_id=chat_id, request_id=str(request_id), frame=frame)

    def parked_cards(self, chat_id: str) -> list[dict]:
        from src.repositories import chat_card_facts_repo, use_pg

        if not use_pg():
            return []
        self.flush(timeout=5.0)
        try:
            return list(chat_card_facts_repo().parked_cards(chat_id))
        except Exception:
            logger.warning("parked approvals could not be read for %s", chat_id, exc_info=True)
            return []

    def flush(self, timeout: float) -> None:
        from concurrent.futures import wait

        wait(list(self._writes), timeout=timeout)

    def card_unattended(self, chat_id: str, request_id: str) -> None:
        self._open.pop((chat_id, request_id), None)
        self._unattended[(chat_id, request_id)] = None
        while len(self._unattended) > MAX_TRACKED:
            self._unattended.popitem(last=False)

    def card_resolved(self, chat_id: str, frame: dict, winner: Callable[[tuple[str, str, str]], str | None]) -> None:
        kind = RESOLVED_FRAMES.get(str(frame.get("type") or ""))
        request_id = frame.get("request_id")
        if kind is None or not request_id or frame.get("remembered"):
            return
        outcome = outcome_for(kind, frame.get("decision"))
        answered_from = winner((chat_id, kind, str(request_id)))
        if outcome is None or (outcome == ENDED and answered_from is not None):
            return
        surface = answered_from if outcome in HUMAN_OUTCOMES else None
        key = (chat_id, str(request_id))
        raised = self._open.pop(key, None) or {}
        if surface is None and key in self._unattended:
            outcome = UNATTENDED
        self._submit(
            "record_outcome",
            session_id=chat_id,
            request_id=str(request_id),
            kind=kind,
            outcome=outcome,
            resolved_at=datetime.now(UTC),
            resolved_surface=(surface or UNKNOWN_SURFACE) if outcome in HUMAN_OUTCOMES else None,
            **raised,
        )

    def _submit(self, method: str, **fields: Any) -> None:
        from src.repositories import use_pg

        try:
            if not use_pg():
                return
            if len(self._writes) >= MAX_WRITES:
                logger.warning("chat card facts: too many writes waiting, %s dropped", method)
                return
            write = self._writer.submit(_write, method, fields)
            self._writes.add(write)
            write.add_done_callback(self._writes.discard)
        except Exception:
            logger.warning("chat card fact not recorded: %s", method, exc_info=True)

    async def close(self, timeout: float) -> None:
        writes = [asyncio.wrap_future(write) for write in list(self._writes)]
        if writes:
            await asyncio.wait(writes, timeout=max(timeout, 0.0))
        self._writer.shutdown(wait=False, cancel_futures=True)
