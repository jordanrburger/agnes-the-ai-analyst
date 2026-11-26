from __future__ import annotations

import asyncio
import contextlib
import contextvars
import copy
import json
import threading
from concurrent.futures import Future
from datetime import UTC, datetime
from typing import Any, Awaitable, Callable, Iterator

Forward = Callable[..., Awaitable[Any]]
Identity = Callable[[dict[str, Any], str], str | None]

_KEYED = ("caller_user_id", "caller_agent_id", "reader_credential_only", "max_text_bytes")
_SOURCE_REVISION = ("url", "auth_method", "scope", "enabled", "updated_at")
_PER_CALLER = frozenset({*_KEYED, "sessions"})
_TEXT_FIELDS = ("text", "error_text", "error_document")
_NOT_SHARED = object()
_ACTIVE: contextvars.ContextVar[SharedDispatch | None] = contextvars.ContextVar("artifact_run_dispatch", default=None)
_PAUSED: contextvars.ContextVar[bool] = contextvars.ContextVar("artifact_run_dispatch_paused", default=False)
_REUSED: contextvars.ContextVar[list[datetime] | None] = contextvars.ContextVar(
    "artifact_run_dispatch_reused", default=None
)


def _retained_bytes(result: Any, limit: int | None) -> int:
    total = sum(len(str(getattr(result, name, "") or "").encode("utf-8")) for name in _TEXT_FIELDS)
    total += sum(len(getattr(image, "data", "") or "") for image in getattr(result, "images", ()) or ())
    data = getattr(result, "data", None)
    if data is not None:
        for chunk in json.JSONEncoder(default=str).iterencode(data):
            total += len(chunk.encode("utf-8"))
            if limit is not None and total > limit:
                break
    return total


def _credential_identity(source: dict[str, Any], user_id: str) -> str | None:
    from src.artifacts.fetch_live import credential_identity

    return credential_identity(source, user_id)


class SharedDispatch:
    def __init__(self, identity: Identity = _credential_identity, max_bytes: int | None = None) -> None:
        self._lock = threading.Lock()
        self._calls: dict[str, Future] = {}
        self._identity = identity
        self._max_bytes = max_bytes
        self._stored = 0

    def forwarding(self, forward: Forward) -> Forward:
        async def shared(source: dict[str, Any], tool_name: str, arguments: Any = None, **kwargs: Any) -> Any:
            if _PAUSED.get():
                return await forward(source, tool_name, arguments, **kwargs)
            key = await self._key(source, tool_name, arguments, kwargs)
            if key is None:
                return await forward(source, tool_name, arguments, **kwargs)
            with self._lock:
                pending = self._calls.get(key)
                leads = pending is None
                full = leads and not self._has_room(kwargs.get("max_text_bytes"))
                if leads and not full:
                    pending = Future()
                    pending.set_running_or_notify_cancel()
                    self._calls[key] = pending
            if full or pending is None:
                return await forward(source, tool_name, arguments, **kwargs)
            if leads:
                return await self._lead(key, pending, forward, source, tool_name, arguments, kwargs)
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
            kept = await asyncio.to_thread(self._keep, result)
        except Exception:
            kept = _NOT_SHARED
        except BaseException:
            self._drop(key, pending)
            raise
        if kept is not _NOT_SHARED and self._reserve(kept[1]):
            pending.set_result((kept[0], fetched_at))
        else:
            self._drop(key, pending)
        return result

    def _keep(self, result: Any) -> Any:
        if getattr(result, "is_error", False) or getattr(result, "too_large", False):
            return _NOT_SHARED
        with self._lock:
            room = None if self._max_bytes is None else self._max_bytes - self._stored
        size = _retained_bytes(result, room)
        if room is not None and size > room:
            return _NOT_SHARED
        return copy.deepcopy(result), size

    def _has_room(self, needed: Any) -> bool:
        if self._max_bytes is None:
            return True
        want = needed if isinstance(needed, int) and not isinstance(needed, bool) and needed > 0 else 1
        return self._max_bytes - self._stored >= want

    def _reserve(self, size: int) -> bool:
        with self._lock:
            if self._max_bytes is not None and self._stored + size > self._max_bytes:
                return False
            self._stored += size
            return True

    def _drop(self, key: str, pending: Future) -> None:
        with self._lock:
            self._calls.pop(key, None)
        pending.set_result(_NOT_SHARED)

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
