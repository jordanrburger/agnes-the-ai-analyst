from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from src import repositories
from src.repositories.agent_job_protocol_pg import DISPATCHING, RUNNING, SETTLED_TURN_KINDS, TURN_INTERRUPTED

logger = logging.getLogger(__name__)

BINDING_LEASE_S = 180
OUTCOME_CANCEL_GRACE_S = 5.0
JOB_SESSION_BUSY_MESSAGE = (
    "This conversation is running a background agent job. Wait for it to finish, then send your message."
)
LIVE_BINDING_STATES = frozenset({DISPATCHING, RUNNING})


class BoundWrite(StrEnum):
    UNBOUND = "unbound"
    WRITTEN = "written"
    REJECTED = "rejected"


class JobSessionBusy(Exception):
    def __init__(self, chat_id: str, job_id: str) -> None:
        super().__init__(f"session {chat_id} belongs to agent job {job_id}, which has not finished yet")
        self.chat_id = chat_id
        self.job_id = job_id


class TakeoverDeferred(Exception):
    def __init__(self, chat_id: str) -> None:
        super().__init__(f"session {chat_id} is dispatching an agent job; retry shortly")
        self.chat_id = chat_id


@dataclass(frozen=True)
class BoundTurn:
    chat_id: str
    turn_id: str
    job_id: str
    generation: int
    owner_gateway: str | None


@dataclass(frozen=True)
class TurnEnvelope:
    chat_id: str
    turn_id: str
    job_id: str
    generation: int
    kind: str
    answer: str | None = None
    error_kind: str | None = None
    error_message: str | None = None
    unattended_denials: int | None = None
    unattended_denied_tool: str | None = None


OutcomeProcessor = Callable[[TurnEnvelope], Awaitable[None]]


async def leave_for_sweeper(envelope: TurnEnvelope) -> None:
    return None


_outcome_processor: OutcomeProcessor = leave_for_sweeper


def register_agent_job_outcome_processor(processor: OutcomeProcessor | None) -> None:
    global _outcome_processor
    _outcome_processor = processor or leave_for_sweeper


def agent_job_outcome_processor() -> OutcomeProcessor:
    return _outcome_processor


def protocol_repo() -> Any | None:
    try:
        return repositories.agent_job_protocol_repo()
    except repositories.RequiresPostgresBackend:
        return None


def bound_turn_from_row(row: Mapping[str, Any]) -> BoundTurn:
    return BoundTurn(
        chat_id=row["chat_id"],
        turn_id=row["turn_id"],
        job_id=row["job_id"],
        generation=int(row["generation"]),
        owner_gateway=row.get("owner_gateway"),
    )


async def open_binding_for_chat(chat_id: str) -> dict[str, Any] | None:
    repo = protocol_repo()
    if repo is None:
        return None
    return await asyncio.to_thread(repo.get_open_binding_for_chat, chat_id)


async def binding_for_turn(chat_id: str, turn_id: str) -> dict[str, Any] | None:
    repo = protocol_repo()
    if repo is None:
        return None
    return await asyncio.to_thread(repo.get_binding_for_turn, chat_id, turn_id)


async def refuse_if_job_session_busy(chat_id: str, turn_id: str | None) -> dict[str, Any] | None:
    try:
        row = await open_binding_for_chat(chat_id)
    except Exception:
        if turn_id is not None:
            raise
        logger.warning("agent job binding lookup for %s failed; delivering unbound", chat_id, exc_info=True)
        return None
    if row is not None and row["turn_id"] != turn_id:
        raise JobSessionBusy(chat_id, row["job_id"])
    return row


def record_envelope(envelope: TurnEnvelope) -> bool:
    repo = protocol_repo()
    if repo is None:
        return False
    return bool(
        repo.record_outcome(
            envelope.chat_id,
            envelope.turn_id,
            envelope.job_id,
            envelope.generation,
            envelope.kind,
            answer=envelope.answer,
            error_kind=envelope.error_kind,
            error_message=envelope.error_message,
            unattended_denials=envelope.unattended_denials,
            unattended_denied_tool=envelope.unattended_denied_tool,
        )
    )


class BoundTurns:
    def __init__(self) -> None:
        self._bound: dict[tuple[str, str], BoundTurn] = {}
        self._captured: dict[tuple[str, str], TurnEnvelope] = {}
        self.tasks: dict[tuple[str, int], asyncio.Task] = {}

    def get(self, chat_id: str, turn_id: str | None) -> BoundTurn | None:
        if not turn_id:
            return None
        return self._bound.get((chat_id, turn_id))

    def remember(self, bound: BoundTurn) -> None:
        self._bound[(bound.chat_id, bound.turn_id)] = bound

    def forget(self, chat_id: str, turn_id: str) -> None:
        self._bound.pop((chat_id, turn_id), None)
        self._captured.pop((chat_id, turn_id), None)

    def running_here(self, owner_gateway: str) -> list[BoundTurn]:
        return [
            bound
            for key, bound in self._bound.items()
            if key not in self._captured and bound.owner_gateway == owner_gateway
        ]

    def capture(self, envelope: TurnEnvelope) -> TurnEnvelope | None:
        key = (envelope.chat_id, envelope.turn_id)
        previous = self._captured.get(key)
        if previous is not None and (previous.kind in SETTLED_TURN_KINDS or envelope.kind == TURN_INTERRUPTED):
            return None
        self._captured[key] = envelope
        return envelope

    def captured(self, chat_id: str, turn_id: str) -> TurnEnvelope | None:
        return self._captured.get((chat_id, turn_id))

    def take(self, chat_id: str, turn_id: str) -> TurnEnvelope | None:
        envelope = self._captured.pop((chat_id, turn_id), None)
        if envelope is not None:
            self._bound.pop((chat_id, turn_id), None)
        return envelope
