from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Hashable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import Any, ParamSpec, TypeVar

from fastapi import Request

T = TypeVar("T")
P = ParamSpec("P")


class _ReadStore(dict[Hashable, Any]):
    open = True


class _OperationStore(dict[Hashable, Any]):
    pass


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
def operation_memo() -> Iterator[None]:
    if isinstance(_memo.get(), _OperationStore):
        yield
        return
    token = _memo.set(_OperationStore())
    try:
        yield
    finally:
        _memo.reset(token)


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


def memoized_read(key: Hashable, compute: Callable[[], T]) -> T:
    store = _memo.get()
    if not isinstance(store, _ReadStore) or not store.open:
        return compute()
    if key in store:
        found: T = store[key]
        return found
    value = compute()
    if store.open:
        store[key] = value
    return value


def end_memoized_reads() -> None:
    store = _memo.get()
    if isinstance(store, _ReadStore):
        store.open = False
        store.clear()


def ends_memoized_reads(write: Callable[P, T]) -> Callable[P, T]:
    @wraps(write)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return write(*args, **kwargs)
        finally:
            end_memoized_reads()

    return wrapped


def clear() -> None:
    store = _memo.get()
    if store is not None:
        store.clear()


def active() -> bool:
    store = _memo.get()
    return store is not None and not isinstance(store, _OperationStore)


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


async def read_memo_scope(request: Request) -> AsyncIterator[None]:
    if request.method not in ("GET", "HEAD"):
        yield
        return
    store = _ReadStore()
    _memo.set(store)
    try:
        yield
    finally:
        store.open = False
        _memo.set(None)
