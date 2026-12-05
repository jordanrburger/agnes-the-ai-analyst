from __future__ import annotations

import copy
import re
import sys
from collections.abc import AsyncIterator, Callable, Hashable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from functools import lru_cache, wraps
from typing import Any, Concatenate, ParamSpec, TypeGuard, TypeVar

from fastapi import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

T = TypeVar("T")
P = ParamSpec("P")
S = TypeVar("S")


class _ReadStore(dict[Hashable, Any]):
    def __init__(self) -> None:
        super().__init__()
        self.open = True
        self.switched_on: bool | None = None
        self.generation = 0
        self.nested: list[dict[Hashable, Any]] = []
        self.closed_tables: set[str] = set()
        self.entry_tables: dict[Hashable, frozenset[str]] = {}

    def clear(self) -> None:
        self.generation += 1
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

    def decide(self) -> bool:
        if self.switched_on is None:
            self.switched_on = True
            from app.switches import switch_value

            if not switch_value("request_read_memo"):
                self.switched_on = False
                self.close()
        return self.switched_on

    def lookup(self, key: Hashable, compute: Callable[[], T], tables: frozenset[str] | None) -> T:
        if self.switched_on is None:
            self.decide()
        if not self.caches(tables):
            return compute()
        if key in self:
            found: T = self[key]
            return found
        generation = self.generation
        value = compute()
        if self.caches(tables) and self.generation == generation:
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
        self.generation += 1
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


def _install(store: dict[Hashable, Any]) -> Token[dict[Hashable, Any] | None]:
    reads = _request_read_store()
    if reads is not None:
        reads.nested.append(store)
    return _memo.set(store)


def _live_read_store(store: object) -> TypeGuard[_ReadStore]:
    return isinstance(store, _ReadStore) and store.decide()


@contextmanager
def request_memo() -> Iterator[dict[Hashable, Any]]:
    current = _memo.get()
    if _live_read_store(current):
        yield current
        return
    store: dict[Hashable, Any] = {}
    token = _install(store)
    try:
        yield store
    finally:
        _memo.reset(token)


@contextmanager
def ensure_request_memo() -> Iterator[None]:
    if _live_read_store(_memo.get()) or active():
        yield
        return
    with request_memo():
        yield


@contextmanager
def operation_memo() -> Iterator[None]:
    current = _memo.get()
    if isinstance(current, _OperationStore) or _live_read_store(current):
        yield
        return
    token = _install(_OperationStore())
    try:
        yield
    finally:
        _memo.reset(token)


@contextmanager
def isolated_request_memo() -> Iterator[None]:
    store: dict[Hashable, Any] = {}
    reads = _request_read_store()
    token = _install(store)
    try:
        yield
    finally:
        _memo.reset(token)
        store.clear()
        if reads is not None:
            reads.nested[:] = [held for held in reads.nested if held is not store]


@contextmanager
def without_request_memo() -> Iterator[None]:
    token = _memo.set(None)
    try:
        yield
    finally:
        _memo.reset(token)


_NO_REPOSITORY = object()


def _factory_backing() -> tuple[_Identity, _Identity]:
    pg = sys.modules.get("src.db_pg")
    duck = sys.modules.get("src.db")
    return (
        _Identity(getattr(pg, "_engine", None) if pg is not None else None),
        _Identity(getattr(duck, "_system_db_conn", None) if duck is not None else None),
    )


def _repository_key(key: Hashable, on: object) -> Hashable | None:
    if on is _NO_REPOSITORY:
        return (key, _factory_backing())
    backing = _backing_store(on)
    return None if backing is None else (key, backing)


def memoized(
    key: Hashable,
    compute: Callable[[], T],
    *,
    tables: Iterable[str] | None = None,
    on: object = _NO_REPOSITORY,
) -> T:
    store = _memo.get()
    if store is None:
        return compute()
    keyed = _repository_key(key, on)
    if keyed is None:
        return compute()
    key = keyed
    if isinstance(store, _ReadStore):
        return store.lookup(key, compute, _tables(tables))
    if key in store:
        found: T = store[key]
        return found
    reads = _request_reads.get()
    generation = reads.generation if reads is not None else 0
    value = compute()
    if reads is None or reads.generation == generation:
        store[key] = value
    return value


def memoized_read(
    key: Hashable,
    compute: Callable[[], T],
    *,
    tables: Iterable[str] | None = None,
    on: object = _NO_REPOSITORY,
) -> T:
    store = _memo.get()
    if not isinstance(store, _ReadStore):
        return compute()
    keyed = _repository_key(key, on)
    if keyed is None:
        return compute()
    return store.lookup(keyed, compute, _tables(tables))


class _Identity:
    __slots__ = ("target",)

    def __init__(self, target: object) -> None:
        self.target = target

    def __hash__(self) -> int:
        return id(self.target)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Identity) and other.target is self.target


def _is_backing(target: object) -> bool:
    module = type(target).__module__ or ""
    return module.startswith(("sqlalchemy.", "duckdb", "_duckdb")) or type(target).__name__ == "_BoundAwareEngine"


def _backing_store(repo: object) -> _Identity | None:
    if repo is None:
        return None
    if _is_backing(repo):
        return _Identity(repo)
    for attribute in ("_memo_backing", "_engine", "engine", "conn", "_conn"):
        target = vars(repo).get(attribute) if hasattr(repo, "__dict__") else None
        if target is not None:
            return _Identity(target)
    return None


def store_identity(repo: object) -> Hashable:
    return _backing_store(repo) or _Identity(repo)


def memoized_repo_read(
    *tables: str,
) -> Callable[[Callable[Concatenate[S, P], T]], Callable[Concatenate[S, P], T]]:
    prefixes = frozenset(tables)

    def decorate(read: Callable[Concatenate[S, P], T]) -> Callable[Concatenate[S, P], T]:
        name = read.__name__

        @wraps(read)
        def wrapped(self: S, /, *args: P.args, **kwargs: P.kwargs) -> T:
            store = _memo.get()
            if not isinstance(store, _ReadStore) or kwargs.get("conn") is not None or not store.decide():
                return read(self, *args, **kwargs)
            backing = _backing_store(self)
            if backing is None:
                return read(self, *args, **kwargs)
            key = (
                "repo_read",
                type(self).__module__,
                type(self).__qualname__,
                name,
                backing,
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
            generation = store.generation
            value = read(self, *args, **kwargs)
            if store.caches(prefixes) and store.generation == generation:
                store[key] = copy.deepcopy(value)
                store.entry_tables[key] = prefixes
            return value

        return wrapped

    return decorate


def _request_read_store() -> _ReadStore | None:
    store = _request_reads.get()
    if store is None:
        current = _memo.get()
        store = current if isinstance(current, _ReadStore) else None
    if store is None or store.switched_on is False:
        return None
    return store


def _clear_nested_store(reads: _ReadStore | None) -> None:
    if reads is None:
        return
    reads.generation += 1
    for store in reads.nested:
        store.clear()
    current = _memo.get()
    if current is not None and current is not reads:
        current.clear()


def end_memoized_reads() -> None:
    store = _request_read_store()
    if store is not None:
        store.close()
    _clear_nested_store(_request_reads.get())


def ends_memoized_reads(write: Callable[P, T]) -> Callable[P, T]:
    @wraps(write)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return write(*args, **kwargs)
        finally:
            end_memoized_reads()

    return wrapped


_SPECIAL = re.compile(r"--|/\*|'|\"|\$|\\|;|[^\x00-\x7f]")
_COMMENT_EDGE = re.compile(r"/\*|\*/")
_LINE_END = re.compile(r"[\r\n]")
_DOLLAR_TAG = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")
_TOKEN = re.compile(r'"[^"]+"|[A-Za-z_][A-Za-z0-9_$]*|\S')
_IDENT = re.compile(r'(?:[A-Za-z_][A-Za-z0-9_]*|"[^"]+")\Z')
_IDENT_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_$")
_READ_FIRST = frozenset(
    {"SELECT", "SHOW", "BEGIN", "START", "COMMIT", "END", "SAVEPOINT", "RELEASE", "SET", "RESET", "WITH"}
)
_WRITES = frozenset(
    {
        "INSERT",
        "UPDATE",
        "DELETE",
        "MERGE",
        "UPSERT",
        "TRUNCATE",
        "COPY",
        "CALL",
        "DO",
        "EXECUTE",
        "PREPARE",
        "CREATE",
        "ALTER",
        "DROP",
        "GRANT",
        "REVOKE",
        "LOCK",
        "VACUUM",
        "ANALYZE",
        "CLUSTER",
        "REINDEX",
        "REFRESH",
        "COMMENT",
        "SECURITY",
        "SHARE",
        "INTO",
        "IMPORT",
        "LISTEN",
        "NOTIFY",
        "DISCARD",
    }
)
_NOT_AN_IDENT = _WRITES | _READ_FIRST | {"ONLY", "FROM", "WHERE", "VALUES", "DEFAULT", "AS", "TABLE"}
_CACHED_UP_TO = 2048
REPOSITORY_FUNCTIONS = frozenset(
    {
        "agnes_brain_test_guard",
        "agnes_ops_label",
        "agnes_ops_model_label",
        "agnes_ops_window_start",
        "artifact_comment_threads_anchor_guard",
        "artifact_comment_threads_default_page",
        "artifact_page_versions_home_guard",
        "artifact_pages_identity_guard",
        "artifacts_create_home_page",
        "artifacts_import_state_guard",
        "bump_bigquery_enforcement_epoch",
        "client_session_events_mark_projection",
        "error_class",
        "fp",
        "issue_connector_event_on_comment",
        "issue_connector_event_on_responder",
        "issue_connector_event_on_status",
        "issue_connector_event_write",
        "json_key",
        "ncam_apply",
        "ncam_apply_claim_groups",
        "ncam_bindings_changed",
        "ncam_claims_changed",
        "ncam_file_deleting",
        "ncam_files_changed",
        "ncam_lock",
        "ncam_lock_claim_files",
        "ncam_lock_files",
        "ncam_move_files",
        "ncam_read_key",
        "ncam_rebuild",
        "ncam_truncated",
        "node_match_key_sources_purge",
        "numbers",
        "push_inbox_note_closure",
        "usage_days_mark_events_del",
        "usage_days_mark_events_ins",
        "usage_days_mark_events_upd",
        "usage_days_mark_summary_del",
        "usage_days_mark_summary_ins",
        "usage_days_mark_summary_upd",
        "usage_days_mark_turn_days_del",
        "usage_days_mark_turn_days_ins",
        "usage_days_mark_turn_days_upd",
        "withdraw_memory_item_links",
        "workflow_runs_record_finish",
    }
)


def _without_comments_and_literals(sql: str) -> str | None:
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        found = _SPECIAL.search(sql, i)
        if found is None:
            out.append(sql[i:])
            break
        start = found.start()
        out.append(sql[i:start])
        mark = found.group(0)
        if mark == "--":
            line_end = _LINE_END.search(sql, start)
            i = n if line_end is None else line_end.start()
            out.append(" ")
        elif mark == "/*":
            depth = 1
            i = start + 2
            while depth:
                edge = _COMMENT_EDGE.search(sql, i)
                if edge is None:
                    return None
                depth += 1 if edge.group(0) == "/*" else -1
                i = edge.end()
            out.append(" ")
        elif mark == "'":
            prefix = sql[start - 1] if start else ""
            escaped = prefix in ("e", "E") and (start < 2 or sql[start - 2] not in _IDENT_CHARS)
            if (prefix in _IDENT_CHARS or prefix == "&") and not escaped:
                return None
            i = start + 1
            while True:
                if i >= n:
                    return None
                ch = sql[i]
                if ch == "\\":
                    if not escaped:
                        return None
                    i += 2
                elif ch == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                    else:
                        i += 1
                        break
                else:
                    i += 1
            out.append(" '' ")
        elif mark == '"':
            if start and sql[start - 1] in _IDENT_CHARS | {"&"}:
                return None
            end = sql.find('"', start + 1)
            if end < 0 or end == start + 1 or (end + 1 < n and sql[end + 1] == '"'):
                return None
            body = sql[start + 1 : end]
            if "\\" in body or not body.isascii():
                return None
            out.append(sql[start : end + 1])
            i = end + 1
        elif mark == "$":
            tag = _DOLLAR_TAG.match(sql, start)
            if tag is None or (start and sql[start - 1] in _IDENT_CHARS):
                return None
            end = sql.find(tag.group(0), tag.end())
            if end < 0:
                return None
            out.append(" ")
            i = end + len(tag.group(0))
        elif mark == ";":
            if sql[start + 1 :].strip():
                return None
            i = n
        else:
            return None
    return "".join(out)


def _ident_at(tokens: list[str], at: int) -> tuple[str, int] | None:
    def one(index: int) -> str | None:
        if index >= len(tokens) or not _IDENT.match(tokens[index]):
            return None
        token = tokens[index]
        if token.startswith('"'):
            return token[1:-1].lower()
        if token.upper() in _NOT_AN_IDENT:
            return None
        return token.lower()

    name = one(at)
    if name is None:
        return None
    if at + 1 < len(tokens) and tokens[at + 1] == ".":
        table = one(at + 2)
        if table is None:
            return None
        return table, at + 3
    return name, at + 1


def _classify(statement: str) -> frozenset[str] | None:
    text = _without_comments_and_literals(statement)
    if text is None:
        return None
    tokens = _TOKEN.findall(text)
    if not tokens:
        return frozenset()
    words = [token.upper() if token[0].isalpha() or token[0] == "_" else "" for token in tokens]
    for at in range(len(tokens) - 1):
        if tokens[at + 1] == "(" and tokens[at].strip('"').lower() in REPOSITORY_FUNCTIONS:
            return None
    first = words[0]
    if first in _READ_FIRST:
        return frozenset() if not _WRITES.intersection(words) else None
    if first == "INSERT":
        if len(words) < 2 or words[1] != "INTO":
            return None
        target = _ident_at(tokens, 2)
    elif first == "UPDATE":
        target = _ident_at(tokens, 1)
    else:
        return None
    if target is None:
        return None
    table, after = target
    rest = words[after:]
    allowed: set[int] = {
        at
        for at, word in enumerate(rest)
        if word == "UPDATE" and rest[at - 3 : at + 3] == ["FOR", "NO", "KEY", "UPDATE", "SKIP", "LOCKED"]
    }
    if first == "INSERT" and "CONFLICT" in rest:
        conflict = rest.index("CONFLICT")
        for at in range(conflict + 1, len(rest) - 1):
            if rest[at] == "DO" and rest[at + 1] in ("UPDATE", "NOTHING"):
                allowed.update({at, at + 1})
                break
    if any(word in _WRITES and at not in allowed for at, word in enumerate(rest)):
        return None
    return frozenset({table})


@lru_cache(maxsize=4096)
def _classify_cached(statement: str) -> frozenset[str] | None:
    return _classify(statement)


def written_tables(statement: str) -> frozenset[str] | None:
    if len(statement) > _CACHED_UP_TO:
        return _classify(statement)
    return _classify_cached(statement)


_WROTE = "agnes_request_memo_wrote"
_EVERY_TABLE = "*"
_ENDS_TRANSACTION = re.compile(r"\s*(?:COMMIT|END)\b", re.IGNORECASE)


def _apply(verdict: frozenset[str] | None) -> None:
    store = _request_read_store()
    if store is None:
        return
    if store.open:
        store.note_write(verdict)
    _clear_nested_store(_request_reads.get())


def _mark(info: dict[Any, Any], verdict: frozenset[str] | None) -> None:
    held = info.get(_WROTE)
    if verdict is None or held == _EVERY_TABLE:
        info[_WROTE] = _EVERY_TABLE
    else:
        info[_WROTE] = frozenset(held or ()) | verdict


def _replay(info: dict[Any, Any], *, discard: bool = False) -> None:
    held = info.get(_WROTE)
    if held is None:
        return
    _apply(None if discard or held == _EVERY_TABLE else held)


def note_cursor_execute(
    conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool
) -> None:
    if _request_read_store() is None:
        return
    verdict = written_tables(statement)
    if verdict == frozenset():
        return
    _apply(verdict)
    _mark(conn.info, verdict)


def note_cursor_executed(
    conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool
) -> None:
    if _request_read_store() is None:
        return
    verdict = written_tables(statement)
    if verdict != frozenset():
        _apply(verdict)
    elif _ENDS_TRANSACTION.match(statement) and not conn.invalidated:
        _replay(conn.info)


def note_commit(conn: Any) -> None:
    if _request_read_store() is None or conn.invalidated:
        return
    _replay(conn.info)


def note_rollback(conn: Any) -> None:
    if _request_read_store() is None:
        return
    if conn.invalidated:
        _apply(None)
        return
    _replay(conn.info, discard=True)
    conn.info.pop(_WROTE, None)


def note_savepoint_rollback(conn: Any, name: str, context: Any) -> None:
    if _request_read_store() is None:
        return
    if conn.invalidated:
        _apply(None)
        return
    _replay(conn.info, discard=True)


def note_checkin(dbapi_connection: Any, connection_record: Any) -> None:
    if connection_record is None or _WROTE not in connection_record.info:
        return
    if _request_read_store() is not None:
        _replay(connection_record.info)
    connection_record.info.pop(_WROTE, None)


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
        return store.open and store.switched_on is not False
    return store is not None and not isinstance(store, _OperationStore)


def prime(key: Hashable, value: Any, *, tables: Iterable[str] | None = None, on: object = _NO_REPOSITORY) -> None:
    store = _memo.get()
    keyed = _repository_key(key, on)
    if keyed is None:
        return
    key = keyed
    if isinstance(store, _ReadStore):
        prefixes = _tables(tables)
        if store.decide() and store.caches(prefixes):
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
    _install({})
    try:
        yield
    finally:
        _memo.set(None)


async def read_memo_scope(request: Request) -> AsyncIterator[None]:
    if request.method not in ("GET", "HEAD"):
        yield
        return
    current = _memo.get()
    if isinstance(current, _ReadStore):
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
