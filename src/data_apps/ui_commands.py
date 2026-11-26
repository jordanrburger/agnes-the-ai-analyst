from __future__ import annotations

import asyncio
import uuid
from collections import deque
from dataclasses import dataclass, field
from time import monotonic
from typing import Any

COMMAND_TTL_S = 60.0
AGENT_WAIT_S = 15.0
VIEWER_SEEN_S = 6.0
QUEUE_LIMIT = 20
MAX_POLL_WAIT_S = 30.0
IDLE_SLOT_FORGET_S = 300.0

_Waiter = tuple[asyncio.AbstractEventLoop, "asyncio.Future[None]"]


class QueueFull(Exception):
    pass


@dataclass
class UiCommand:
    id: str
    target: str
    kind: str
    description: str
    destructive: bool
    parameters: dict[str, Any]
    agent: str
    created: float
    delivered: bool = False
    result: dict[str, Any] | None = None
    waiters: list[_Waiter] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "target": self.target,
            "kind": self.kind,
            "description": self.description,
            "destructive": self.destructive,
            "parameters": self.parameters,
            "agent": self.agent,
            "expires_in": round(max(0.0, AGENT_WAIT_S - (monotonic() - self.created)), 1),
        }


@dataclass
class _Slot:
    commands: deque[UiCommand] = field(default_factory=deque)
    pollers: list[_Waiter] = field(default_factory=list)
    last_poll: float | None = None


def _wake(waiters: list[_Waiter]) -> None:
    def _set(future: asyncio.Future[None]) -> None:
        if not future.done():
            future.set_result(None)

    for loop, future in waiters:
        try:
            loop.call_soon_threadsafe(_set, future)
        except RuntimeError:
            pass
    waiters.clear()


class UiCommandHub:
    def __init__(self) -> None:
        self._slots: dict[tuple[str, str], _Slot] = {}

    def _slot(self, user_id: str, slug: str) -> _Slot:
        return self._slots.setdefault((user_id, slug), _Slot())

    def _purge(self, slot: _Slot, now: float) -> None:
        for command in [c for c in slot.commands if now - c.created > COMMAND_TTL_S]:
            slot.commands.remove(command)
            _wake(command.waiters)

    def _forget_idle(self, now: float) -> None:
        for key, slot in list(self._slots.items()):
            self._purge(slot, now)
            quiet = slot.last_poll is None or now - slot.last_poll > IDLE_SLOT_FORGET_S
            if quiet and not slot.commands and not slot.pollers:
                del self._slots[key]

    def viewer_seen(self, user_id: str, slug: str) -> bool:
        slot = self._slots.get((user_id, slug))
        if slot is None:
            return False
        if slot.pollers:
            return True
        return slot.last_poll is not None and monotonic() - slot.last_poll <= VIEWER_SEEN_S

    def enqueue(
        self,
        user_id: str,
        slug: str,
        *,
        target: str,
        kind: str,
        description: str,
        destructive: bool,
        parameters: dict[str, Any],
        agent: str,
    ) -> UiCommand:
        now = monotonic()
        self._forget_idle(now)
        slot = self._slot(user_id, slug)
        if len(slot.commands) >= QUEUE_LIMIT:
            raise QueueFull
        command = UiCommand(
            id=uuid.uuid4().hex,
            target=target,
            kind=kind,
            description=description,
            destructive=destructive,
            parameters=dict(parameters),
            agent=agent,
            created=now,
        )
        slot.commands.append(command)
        _wake(slot.pollers)
        return command

    @staticmethod
    def _undelivered(slot: _Slot) -> list[UiCommand]:
        return [c for c in slot.commands if not c.delivered]

    def _take(self, slot: _Slot) -> list[dict[str, Any]]:
        taken = self._undelivered(slot)
        for command in taken:
            command.delivered = True
        return [c.public() for c in taken]

    async def poll(self, user_id: str, slug: str, wait: float) -> list[dict[str, Any]]:
        self._forget_idle(monotonic())
        slot = self._slot(user_id, slug)
        slot.last_poll = monotonic()
        self._purge(slot, slot.last_poll)
        if self._undelivered(slot) or wait <= 0:
            return self._take(slot)
        loop = asyncio.get_running_loop()
        future: asyncio.Future[None] = loop.create_future()
        entry: _Waiter = (loop, future)
        slot.pollers.append(entry)
        try:
            await asyncio.wait_for(future, timeout=min(wait, MAX_POLL_WAIT_S))
        except asyncio.TimeoutError:
            pass
        except asyncio.CancelledError:
            if entry in slot.pollers:
                slot.pollers.remove(entry)
            if not slot.pollers:
                slot.last_poll = None
            raise
        finally:
            if entry in slot.pollers:
                slot.pollers.remove(entry)
        now = monotonic()
        slot.last_poll = now
        self._purge(slot, now)
        return self._take(slot)

    def submit_result(self, user_id: str, slug: str, command_id: str, result: dict[str, Any]) -> bool:
        slot = self._slots.get((user_id, slug))
        if slot is None:
            return False
        self._purge(slot, monotonic())
        command = next((c for c in slot.commands if c.id == command_id and c.delivered), None)
        if command is None:
            return False
        command.result = result
        slot.commands.remove(command)
        _wake(command.waiters)
        return True

    async def wait_result(self, user_id: str, slug: str, command: UiCommand, timeout: float) -> dict[str, Any] | None:
        if command.result is None:
            loop = asyncio.get_running_loop()
            future: asyncio.Future[None] = loop.create_future()
            command.waiters.append((loop, future))
            try:
                await asyncio.wait_for(future, timeout=timeout)
            except asyncio.TimeoutError:
                pass
        if command.result is None:
            slot = self._slots.get((user_id, slug))
            if slot is not None and command in slot.commands:
                slot.commands.remove(command)
        return command.result


hub = UiCommandHub()
