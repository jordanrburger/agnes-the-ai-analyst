from __future__ import annotations

import asyncio
import contextlib
import contextvars
import copy
import json
import threading
from concurrent.futures import Future
from typing import Any, Awaitable, Callable, Iterator

Forward = Callable[..., Awaitable[Any]]
Identity = Callable[[dict[str, Any], str], str | None]

_KEYED = ("caller_user_id", "caller_agent_id", "reader_credential_only", "max_text_bytes")
_SOURCE_REVISION = ("url", "auth_method", "scope", "enabled", "updated_at")
_PER_CALLER = frozenset({*_KEYED, "sessions"})
_NOT_SHARED = object()
_ACTIVE: contextvars.ContextVar[SharedDispatch | None] = contextvars.ContextVar("artifact_run_dispatch", default=None)


def _credential_identity(source: dict[str, Any], user_id: str) -> str | None:
    from src.artifacts.fetch_live import credential_identity

    return credential_identity(source, user_id)


class SharedDispatch:
    def __init__(self, identity: Identity = _credential_identity) -> None:
        self._lock = threading.Lock()
        self._calls: dict[str, Future] = {}
        self._identity = identity

    def forwarding(self, forward: Forward) -> Forward:
        async def shared(source: dict[str, Any], tool_name: str, arguments: Any = None, **kwargs: Any) -> Any:
            key = await self._key(source, tool_name, arguments, kwargs)
            if key is None:
                return await forward(source, tool_name, arguments, **kwargs)
            with self._lock:
                pending = self._calls.get(key)
                leads = pending is None
                if pending is None:
                    pending = Future()
                    pending.set_running_or_notify_cancel()
                    self._calls[key] = pending
            if leads:
                return await self._lead(key, pending, forward, source, tool_name, arguments, kwargs)
            result = await asyncio.wrap_future(pending)
            if result is _NOT_SHARED:
                return await forward(source, tool_name, arguments, **kwargs)
            return await asyncio.to_thread(copy.deepcopy, result)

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
        try:
            kept = _NOT_SHARED if getattr(result, "is_error", False) else await asyncio.to_thread(copy.deepcopy, result)
        except Exception:
            kept = _NOT_SHARED
        except BaseException:
            self._drop(key, pending)
            raise
        if kept is _NOT_SHARED:
            self._drop(key, pending)
        else:
            pending.set_result(kept)
        return result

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
    dispatch = SharedDispatch()
    token = _ACTIVE.set(dispatch)
    try:
        yield dispatch
    finally:
        _ACTIVE.reset(token)
