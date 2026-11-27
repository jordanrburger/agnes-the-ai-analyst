from __future__ import annotations

import copy
import re
from collections.abc import AsyncIterator, Callable, Hashable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import Any, Concatenate, ParamSpec, TypeVar

from fastapi import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

T = TypeVar("T")
P = ParamSpec("P")
S = TypeVar("S")


class _ReadStore(dict[Hashable, Any]):
    def __init__(self) -> None:
        super().__init__()
        self.open = True
        self.closed_tables: set[str] = set()
        self.entry_tables: dict[Hashable, frozenset[str]] = {}

    def clear(self) -> None:
        super().clear()
        self.entry_tables.clear()

    def close(self) -> None:
        self.open = False
        self.clear()

    def caches(self, tables: frozenset[str] | None) -> bool:
        if not self.open:
            return False
        if not tables:
            return True
        return not any(table.startswith(prefix) for prefix in tables for table in self.closed_tables)

    def lookup(self, key: Hashable, compute: Callable[[], T], tables: frozenset[str] | None) -> T:
        if not self.caches(tables):
            return compute()
        if key in self:
            found: T = self[key]
            return found
        value = compute()
        if self.caches(tables):
            self[key] = value
            if tables:
                self.entry_tables[key] = tables
        return value

    def note_write(self, tables: Iterable[str] | None) -> None:
        if tables is None:
            self.close()
            return
        written = {table.lower() for table in tables}
        if not written:
            return
        self.closed_tables |= written
        for key in list(self):
            prefixes = self.entry_tables.get(key)
            if prefixes is None or any(table.startswith(prefix) for prefix in prefixes for table in written):
                self.pop(key, None)
                self.entry_tables.pop(key, None)


class _OperationStore(dict[Hashable, Any]):
    pass


_memo: ContextVar[dict[Hashable, Any] | None] = ContextVar("request_memo", default=None)
_request_reads: ContextVar[_ReadStore | None] = ContextVar("request_read_memo", default=None)


def _tables(tables: Iterable[str] | None) -> frozenset[str] | None:
    return frozenset(tables) if tables is not None else None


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


def memoized(key: Hashable, compute: Callable[[], T], *, tables: Iterable[str] | None = None) -> T:
    store = _memo.get()
    if store is None:
        return compute()
    if isinstance(store, _ReadStore):
        return store.lookup(key, compute, _tables(tables))
    if key not in store:
        store[key] = compute()
    found: T = store[key]
    return found


def memoized_read(key: Hashable, compute: Callable[[], T], *, tables: Iterable[str] | None = None) -> T:
    store = _memo.get()
    if not isinstance(store, _ReadStore):
        return compute()
    return store.lookup(key, compute, _tables(tables))


def memoized_repo_read(
    *tables: str,
) -> Callable[[Callable[Concatenate[S, P], T]], Callable[Concatenate[S, P], T]]:
    prefixes = frozenset(tables)

    def decorate(read: Callable[Concatenate[S, P], T]) -> Callable[Concatenate[S, P], T]:
        name = read.__name__

        @wraps(read)
        def wrapped(self: S, /, *args: P.args, **kwargs: P.kwargs) -> T:
            store = _memo.get()
            if not isinstance(store, _ReadStore) or kwargs.get("conn") is not None:
                return read(self, *args, **kwargs)
            key = (
                "repo_read",
                type(self).__module__,
                type(self).__qualname__,
                name,
                args,
                tuple(sorted(kwargs.items())),
            )
            try:
                hash(key)
            except TypeError:
                return read(self, *args, **kwargs)
            if not store.caches(prefixes):
                return read(self, *args, **kwargs)
            if key in store:
                found: T = copy.deepcopy(store[key])
                return found
            value = read(self, *args, **kwargs)
            if store.caches(prefixes):
                store[key] = copy.deepcopy(value)
                store.entry_tables[key] = prefixes
            return value

        return wrapped

    return decorate


def _request_read_store() -> _ReadStore | None:
    store = _request_reads.get()
    if store is not None:
        return store
    current = _memo.get()
    return current if isinstance(current, _ReadStore) else None


def end_memoized_reads() -> None:
    store = _request_read_store()
    if store is not None:
        store.close()


def ends_memoized_reads(write: Callable[P, T]) -> Callable[P, T]:
    @wraps(write)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return write(*args, **kwargs)
        finally:
            end_memoized_reads()

    return wrapped


_KEYWORD = re.compile(r"[A-Za-z]+")
_TARGET = re.compile(
    r"\b(?:INSERT\s+INTO|UPDATE|MERGE\s+INTO)\s+(?:ONLY\s+)?(?:\"?[A-Za-z_][\w$]*\"?\.)?\"?([A-Za-z_][\w$]*)\"?",
    re.IGNORECASE,
)
_READ_KEYWORDS = frozenset({"SELECT", "SHOW", "SET", "RESET", "SAVEPOINT", "RELEASE", "BEGIN", "COMMIT", "ROLLBACK"})
_ROW_LOCK = re.compile(r"\bFOR\s+(?:NO\s+KEY\s+)?(?:UPDATE|SHARE)\b", re.IGNORECASE)
_REMOVES_ROWS = re.compile(r"\b(?:DELETE|TRUNCATE)\b", re.IGNORECASE)


def written_tables(statement: str) -> set[str] | None:
    first = _KEYWORD.search(statement)
    keyword = first.group(0).upper() if first else ""
    if keyword in _READ_KEYWORDS and (keyword != "SELECT" or not _ROW_LOCK.search(statement)):
        return set()
    if keyword not in ("INSERT", "UPDATE", "MERGE", "WITH", "SELECT") or _REMOVES_ROWS.search(statement):
        return None
    targets = {match.group(1).lower() for match in _TARGET.finditer(statement)}
    if targets or keyword in ("WITH", "SELECT"):
        return targets
    return None


def note_statement(statement: str) -> None:
    store = _request_read_store()
    if store is None or not store.open:
        return
    store.note_write(written_tables(statement))


def note_cursor_execute(
    conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool
) -> None:
    note_statement(statement)


def clear() -> None:
    store = _memo.get()
    if store is not None:
        store.clear()
    reads = _request_reads.get()
    if reads is not None and reads is not store:
        reads.clear()


def active() -> bool:
    store = _memo.get()
    if isinstance(store, _ReadStore):
        return store.open
    return store is not None and not isinstance(store, _OperationStore)


def prime(key: Hashable, value: Any, *, tables: Iterable[str] | None = None) -> None:
    store = _memo.get()
    if isinstance(store, _ReadStore):
        prefixes = _tables(tables)
        if store.caches(prefixes):
            store[key] = value
            if prefixes:
                store.entry_tables[key] = prefixes
        return
    if store is not None:
        store[key] = value


async def request_memo_scope(request: Request) -> AsyncIterator[None]:
    if request.method not in ("GET", "HEAD"):
        yield
        return
    if isinstance(_memo.get(), _ReadStore):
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
    current = _memo.get()
    if isinstance(current, _ReadStore) and current.open:
        yield
        return
    store = _ReadStore()
    _memo.set(store)
    _request_reads.set(store)
    try:
        yield
    finally:
        store.close()
        _memo.set(None)
        _request_reads.set(None)


class ReadMemoMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") not in ("GET", "HEAD"):
            await self.app(scope, receive, send)
            return
        store = _ReadStore()
        memo_token = _memo.set(store)
        reads_token = _request_reads.set(store)

        async def send_closing(message: Message) -> None:
            if message["type"] == "http.response.start":
                store.close()
            await send(message)

        try:
            await self.app(scope, receive, send_closing)
        finally:
            store.close()
            _request_reads.reset(reads_token)
            _memo.reset(memo_token)
