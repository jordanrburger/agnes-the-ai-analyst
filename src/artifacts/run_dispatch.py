from __future__ import annotations

import asyncio
import contextlib
import contextvars
import copy
import functools
import json
import threading
import time
from concurrent.futures import Future
from datetime import UTC, datetime
from typing import Any, Awaitable, Callable, Iterator, NamedTuple, TypeVar

from src import mcp_call_timings

Forward = Callable[..., Awaitable[Any]]
R = TypeVar("R")
Identity = Callable[[dict[str, Any], str], str | None]
SourceOf = Callable[[str], dict[str, Any] | None]

_KEYED = ("caller_user_id", "caller_agent_id", "reader_credential_only", "max_text_bytes")
_SOURCE_REVISION = ("url", "auth_method", "scope", "enabled", "updated_at")
_PER_CALLER = frozenset({*_KEYED, "sessions"})
_PAGE_CONTEXT = ("agent_id", "reader_credential_only", "reader_only", "max_response_bytes")
_UTF8_MAX = 4
_RETAINED_FACTOR = 7
_NOT_SHARED = object()
_ACTIVE: contextvars.ContextVar[SharedDispatch | None] = contextvars.ContextVar("artifact_run_dispatch", default=None)
_PAUSED: contextvars.ContextVar[bool] = contextvars.ContextVar("artifact_run_dispatch_paused", default=False)
_REUSED: contextvars.ContextVar[list[datetime] | None] = contextvars.ContextVar(
    "artifact_run_dispatch_reused", default=None
)
_WALK: contextvars.ContextVar[_Recording | _Replay | None] = contextvars.ContextVar(
    "artifact_run_dispatch_walk", default=None
)


class WalkRestart(BaseException):
    pass


class _Page(NamedTuple):
    page_key: str
    key: str
    result: Any
    fetched_at: datetime


def _retained_bytes(result: Any) -> int:
    size = getattr(result, "response_bytes", None)
    if not isinstance(size, int) or isinstance(size, bool):
        size = _UTF8_MAX * len(str(getattr(result, "text", "") or ""))
    return _RETAINED_FACTOR * size


def _credential_identity(source: dict[str, Any], user_id: str) -> str | None:
    from src.artifacts.fetch_live import credential_identity

    return credential_identity(source, user_id)


def _tool_source(tool_id: str) -> dict[str, Any] | None:
    from src.repositories import mcp_sources_repo, tool_registry_repo

    from src import refresh_auth_cache

    tool = refresh_auth_cache.tool(tool_registry_repo(), tool_id)
    return refresh_auth_cache.mcp_source(mcp_sources_repo(), tool["source_id"]) if tool is not None else None


def _utf8(text: str) -> int:
    return len(text.encode("utf-8"))


class SharedDispatch:
    def __init__(
        self, identity: Identity = _credential_identity, max_bytes: int | None = None, source: SourceOf = _tool_source
    ) -> None:
        self._lock = threading.Lock()
        self._calls: dict[str, Future] = {}
        self._identity = identity
        self._source = source
        self._max_bytes = max_bytes
        self._stored = 0
        self._waiting: dict[str, int] = {}
        self._walks: dict[str, Future] = {}

    async def walk(self, key: str, run: Callable[[], Awaitable[R]], complete: Callable[[R], bool]) -> R:
        with self._lock:
            pending = self._walks.get(key)
            leads = pending is None and (self._max_bytes is None or self._stored < self._max_bytes)
            if leads:
                pending = Future()
                pending.set_running_or_notify_cancel()
                self._walks[key] = pending
        if pending is None:
            return await run()
        if leads:
            recording = _Recording(self, key, pending)
            published = False
            token = _WALK.set(recording)
            try:
                result = await run()
                published = complete(result)
                return result
            finally:
                _WALK.reset(token)
                recording.finish(published)
        waiting = time.monotonic()
        pages = await asyncio.wrap_future(pending)
        if pages is not None:
            token = _WALK.set(_Replay(self, pages, time.monotonic() - waiting))
            try:
                return await run()
            except WalkRestart:
                pass
            finally:
                _WALK.reset(token)
        return await run()

    def forwarding(self, forward: Forward) -> Forward:
        async def shared(source: dict[str, Any], tool_name: str, arguments: Any = None, **kwargs: Any) -> Any:
            walk = _WALK.get()
            if walk is not None:
                return await walk.forward(forward, source, tool_name, arguments, kwargs)
            if _PAUSED.get():
                return await forward(source, tool_name, arguments, **kwargs)
            key = await self._key(source, tool_name, arguments, kwargs)
            if key is None:
                return await forward(source, tool_name, arguments, **kwargs)
            with self._lock:
                pending = self._calls.get(key)
                leads = pending is None
                full = leads and self._max_bytes is not None and self._stored >= self._max_bytes
                if leads and not full:
                    pending = Future()
                    pending.set_running_or_notify_cancel()
                    self._calls[key] = pending
                elif pending is not None and not pending.done():
                    self._waiting[key] = self._waiting.get(key, 0) + 1
            if full or pending is None:
                return await forward(source, tool_name, arguments, **kwargs)
            if leads:
                return await self._lead(key, pending, forward, source, tool_name, arguments, kwargs)
            with mcp_call_timings.step("follower_wait_ms"):
                stored = await asyncio.wrap_future(pending)
            if stored is _NOT_SHARED:
                return await forward(source, tool_name, arguments, **kwargs)
            answer, fetched_at = stored
            reused = _REUSED.get()
            if reused is not None:
                reused.append(fetched_at)
            return await asyncio.to_thread(copy.deepcopy, answer)

        return shared

    async def _lead(
        self,
        key: str,
        pending: Future,
        forward: Forward,
        source: dict[str, Any],
        tool_name: str,
        arguments: Any,
        kwargs: dict[str, Any],
    ) -> Any:
        try:
            result = await forward(source, tool_name, arguments, **kwargs)
        except BaseException:
            self._drop(key, pending)
            raise
        fetched_at = datetime.now(UTC)
        try:
            kept = await asyncio.to_thread(self._keep, key, pending, result)
        except Exception:
            kept = _NOT_SHARED
        except BaseException:
            self._drop(key, pending)
            raise
        if kept is _NOT_SHARED:
            self._drop(key, pending)
            return result
        if not self._reserve(kept[1]):
            self._forget(key, pending)
        pending.set_result((kept[0], fetched_at))
        with self._lock:
            if self._calls.get(key) is pending:
                self._waiting.pop(key, None)
        return result

    def _keep(self, key: str, pending: Future, result: Any) -> Any:
        if getattr(result, "is_error", False) or getattr(result, "too_large", False):
            return _NOT_SHARED
        size = _retained_bytes(result)
        with self._lock:
            unkept = self._max_bytes is not None and self._stored + size > self._max_bytes
            if unkept and not self._waiting.get(key):
                if self._calls.get(key) is pending:
                    del self._calls[key]
                return _NOT_SHARED
        return copy.deepcopy(result), size

    def _reserve(self, size: int) -> bool:
        with self._lock:
            if self._max_bytes is not None and self._stored + size > self._max_bytes:
                return False
            self._stored += size
            return True

    def _release(self, size: int) -> None:
        with self._lock:
            self._stored = max(0, self._stored - size)

    def _drop(self, key: str, pending: Future) -> None:
        self._forget(key, pending)
        pending.set_result(_NOT_SHARED)

    def _forget(self, key: str, pending: Future) -> None:
        with self._lock:
            if self._calls.get(key) is pending:
                del self._calls[key]
                self._waiting.pop(key, None)

    def _page_credential(self, tool_id: str, user_id: str) -> tuple[dict[str, Any], str] | None:
        source = self._source(tool_id)
        if not isinstance(source, dict) or not source.get("id"):
            return None
        credential = self._identity(source, user_id)
        return (source, credential) if credential else None

    async def page_key(self, tool_id: str, arguments: Any, ctx: Any) -> str | None:
        user_id = getattr(getattr(ctx, "authority", None), "user_id", None)
        if not user_id:
            return None
        try:
            read = functools.partial(contextvars.copy_context().run, self._page_credential, tool_id, str(user_id))
            found = await asyncio.get_running_loop().run_in_executor(getattr(ctx, "executor", None), read)
        except Exception:
            return None
        if found is None:
            return None
        source, credential = found
        try:
            return json.dumps(
                [
                    str(source["id"]),
                    [str(source.get(name)) for name in _SOURCE_REVISION],
                    credential,
                    tool_id,
                    arguments or {},
                    str(user_id),
                    *(getattr(ctx, name, None) for name in _PAGE_CONTEXT),
                ],
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError):
            return None

    async def _key(self, source: Any, tool_name: str, arguments: Any, kwargs: dict[str, Any]) -> str | None:
        source_id = source.get("id") if isinstance(source, dict) else None
        user_id = kwargs.get("caller_user_id")
        if not source_id or not user_id or kwargs.get("before_call") is not None:
            return None
        if set(kwargs) - _PER_CALLER - {"before_call"}:
            return None
        try:
            credential = await asyncio.to_thread(self._identity, source, str(user_id))
        except Exception:
            return None
        if not credential:
            return None
        try:
            return json.dumps(
                [
                    str(source_id),
                    [str(source.get(name)) for name in _SOURCE_REVISION],
                    credential,
                    tool_name,
                    arguments or {},
                    *(kwargs.get(name) for name in _KEYED),
                ],
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError):
            return None


class _Recording:
    def __init__(self, dispatch: SharedDispatch, key: str, pending: Future) -> None:
        self.dispatch = dispatch
        self._key = key
        self._pending = pending
        self._pages: list[_Page] = []
        self._reserved = 0
        self._spoiled = False
        self._page_key: str | None = None

    def admit(self, page_key: str | None) -> None:
        self._page_key = page_key

    async def forward(
        self, forward: Forward, source: dict[str, Any], tool_name: str, arguments: Any, kwargs: dict[str, Any]
    ) -> Any:
        page_key, self._page_key = self._page_key, None
        key = None if self._spoiled else await self.dispatch._key(source, tool_name, arguments, kwargs)
        result = await forward(source, tool_name, arguments, **kwargs)
        if self._spoiled:
            return result
        if key is None or page_key is None or getattr(result, "is_error", False) or getattr(result, "too_large", False):
            self._spoil()
            return result
        fetched_at = datetime.now(UTC)
        size = _retained_bytes(result) + _utf8(key) + _utf8(page_key)
        if not self.dispatch._reserve(size):
            self._spoil()
            return result
        self._reserved += size
        try:
            kept = await asyncio.to_thread(copy.deepcopy, result)
        except Exception:
            self._spoil()
            return result
        self._pages.append(_Page(page_key, key, kept, fetched_at))
        return result

    def _spoil(self) -> None:
        self._spoiled = True
        self._pages = []
        self.dispatch._release(self._reserved)
        self._reserved = 0

    def finish(self, published: bool) -> None:
        kept = published and not self._spoiled and bool(self._pages)
        if not kept:
            self._spoil()
            with self.dispatch._lock:
                if self.dispatch._walks.get(self._key) is self._pending:
                    del self.dispatch._walks[self._key]
        self._pending.set_result(tuple(self._pages) if kept else None)


class _Replay:
    def __init__(self, dispatch: SharedDispatch, pages: tuple[_Page, ...], waited_s: float = 0.0) -> None:
        self.dispatch = dispatch
        self._pages = pages
        self._next = 0
        self._waited_s = waited_s

    def admit(self, page_key: str | None) -> None:
        if page_key is None or self._next >= len(self._pages) or self._pages[self._next].page_key != page_key:
            raise WalkRestart("the shared walk does not match this fetch")

    async def forward(
        self, forward: Forward, source: dict[str, Any], tool_name: str, arguments: Any, kwargs: dict[str, Any]
    ) -> Any:
        key = await self.dispatch._key(source, tool_name, arguments, kwargs)
        if key is None or self._next >= len(self._pages) or self._pages[self._next].key != key:
            raise WalkRestart("the shared walk does not match this fetch")
        page = self._pages[self._next]
        self._next += 1
        timings = mcp_call_timings.current()
        if timings is not None and self._waited_s:
            timings.add("follower_wait_ms", self._waited_s)
            self._waited_s = 0.0
        reused = _REUSED.get()
        if reused is not None:
            reused.append(page.fetched_at)
        return await asyncio.to_thread(copy.deepcopy, page.result)


async def admit_page(tool_id: str, arguments: Any, ctx: Any) -> None:
    walk = _WALK.get()
    if walk is not None:
        walk.admit(await walk.dispatch.page_key(tool_id, arguments, ctx))


def active() -> SharedDispatch | None:
    return _ACTIVE.get()


@contextlib.contextmanager
def shared_dispatch() -> Iterator[SharedDispatch]:
    from app.instance_config import artifacts_limits

    dispatch = SharedDispatch(max_bytes=int(artifacts_limits()["max_fetch_run_bytes"]))
    token = _ACTIVE.set(dispatch)
    try:
        yield dispatch
    finally:
        _ACTIVE.reset(token)


@contextlib.contextmanager
def unshared() -> Iterator[None]:
    token = _PAUSED.set(True)
    try:
        yield
    finally:
        _PAUSED.reset(token)


@contextlib.contextmanager
def reused() -> Iterator[list[datetime]]:
    times: list[datetime] = []
    token = _REUSED.set(times)
    try:
        yield times
    finally:
        _REUSED.reset(token)
