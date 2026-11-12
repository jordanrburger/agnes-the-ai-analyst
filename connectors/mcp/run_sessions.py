from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Hashable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

CLOSE_TIMEOUT_S = 5.0
FAILURE_GRACE_S = 1.0


class _Relay:
    def __init__(self, probe: Any) -> None:
        self.current = probe

    @property
    def phase(self) -> str:
        return self.current.phase

    @phase.setter
    def phase(self, value: str) -> None:
        self.current.phase = value

    async def on_response(self, response: Any) -> None:
        await self.current.on_response(response)


Opener = Callable[[_Relay], AbstractAsyncContextManager[Any]]


@dataclass(eq=False)
class _Entry:
    slot: Hashable
    credential: str
    relay: _Relay
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    done: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[None] | None = None
    session: Any = None
    failure: BaseException | None = None

    @property
    def usable(self) -> bool:
        return self.session is not None and not self.stop.is_set() and not self.done.is_set()


class RunSessions:
    def __init__(self, *, close_timeout_s: float = CLOSE_TIMEOUT_S, failure_grace_s: float = FAILURE_GRACE_S) -> None:
        self._idle: dict[tuple[Hashable, str], list[_Entry]] = {}
        self._opening: dict[tuple[Hashable, str], asyncio.Lock] = {}
        self._live: set[_Entry] = set()
        self._closed = False
        self._close_timeout_s = close_timeout_s
        self._failure_grace_s = failure_grace_s
        self.opened = 0

    @asynccontextmanager
    async def checkout(self, slot: Hashable, credential: str, opener: Opener, probe: Any) -> AsyncIterator[Any]:
        if self._closed:
            raise RuntimeError("the run's MCP sessions are closed")
        self._drop_other_credentials(slot, credential)
        key = (slot, credential)
        entry = self._take_idle(key)
        if entry is None:
            lock = self._opening.setdefault(key, asyncio.Lock())
            async with lock:
                entry = self._take_idle(key)
                if entry is None:
                    entry = await self._open(slot, credential, opener, probe)
        entry.relay.current = probe
        clean = False
        try:
            yield entry.session
            clean = True
        except Exception:
            entry.stop.set()
            failure = await self._keeper_failure(entry)
            if failure is not None:
                raise failure from None
            raise
        finally:
            if clean and entry.usable and not self._closed:
                self._idle.setdefault(key, []).append(entry)
            else:
                entry.stop.set()

    def _take_idle(self, key: tuple[Hashable, str]) -> _Entry | None:
        idle = self._idle.get(key) or []
        while idle:
            entry = idle.pop()
            if entry.usable:
                return entry
            entry.stop.set()
        return None

    def _drop_other_credentials(self, slot: Hashable, credential: str) -> None:
        for key in [key for key in self._idle if key[0] == slot and key[1] != credential]:
            for entry in self._idle.pop(key):
                entry.stop.set()

    async def _open(self, slot: Hashable, credential: str, opener: Opener, probe: Any) -> _Entry:
        entry = _Entry(slot=slot, credential=credential, relay=_Relay(probe))
        self._live.add(entry)
        entry.task = asyncio.create_task(self._keep(entry, opener), name="mcp-run-session")
        self.opened += 1
        try:
            await entry.ready.wait()
        except BaseException:
            entry.stop.set()
            raise
        if entry.session is None:
            failure = entry.failure or RuntimeError("the MCP session could not be opened")
            raise failure
        return entry

    async def _keep(self, entry: _Entry, opener: Opener) -> None:
        try:
            async with opener(entry.relay) as session:
                entry.session = session
                entry.ready.set()
                await entry.stop.wait()
        except Exception as exc:
            entry.failure = exc
        finally:
            entry.done.set()
            entry.ready.set()
            self._live.discard(entry)

    async def _keeper_failure(self, entry: _Entry) -> BaseException | None:
        if not entry.done.is_set():
            try:
                await asyncio.wait_for(entry.done.wait(), self._failure_grace_s)
            except TimeoutError:
                return None
        return entry.failure

    async def aclose(self) -> None:
        self._closed = True
        self._idle.clear()
        entries = list(self._live)
        for entry in entries:
            entry.stop.set()
        tasks = [entry.task for entry in entries if entry.task is not None and not entry.task.done()]
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=self._close_timeout_s)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.wait(pending, timeout=self._close_timeout_s)
