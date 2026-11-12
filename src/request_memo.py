from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Hashable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, TypeVar

from fastapi import Request

T = TypeVar("T")

_memo: ContextVar[dict[Hashable, Any] | None] = ContextVar("request_memo", default=None)


@contextmanager
def request_memo() -> Iterator[dict[Hashable, Any]]:
    token = _memo.set({})
    try:
        yield _memo.get()
    finally:
        _memo.reset(token)


@contextmanager
def ensure_request_memo() -> Iterator[None]:
    if active():
        yield
        return
    with request_memo():
        yield


@contextmanager
def without_request_memo() -> Iterator[None]:
    token = _memo.set(None)
    try:
        yield
    finally:
        _memo.reset(token)


def memoized(key: Hashable, compute: Callable[[], T]) -> T:
    store = _memo.get()
    if store is None:
        return compute()
    if key not in store:
        store[key] = compute()
    return store[key]


def clear() -> None:
    store = _memo.get()
    if store is not None:
        store.clear()


def active() -> bool:
    return _memo.get() is not None


def prime(key: Hashable, value: Any) -> None:
    store = _memo.get()
    if store is not None:
        store[key] = value


async def request_memo_scope(request: Request) -> AsyncIterator[None]:
    if request.method not in ("GET", "HEAD"):
        yield
        return
    _memo.set({})
    try:
        yield
    finally:
        _memo.set(None)
