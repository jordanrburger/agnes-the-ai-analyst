"""Postgres-backed app state.

This module is the Postgres equivalent of ``src/db.py::get_system_db()``
for everything that's *not* analytics. Repositories under
``src/repositories/*_pg.py`` import ``Base`` to declare models and
``get_engine`` / ``get_session`` to obtain a connection.

The engine is a process-wide singleton (matching the DuckDB pattern at
``src/db.py:937-959``); the first call creates the pool, subsequent
calls reuse it. ``dispose()`` tears it down — used by tests for
per-test isolation.

URL resolution priority:
  1. ``DATABASE_URL`` environment variable (preferred; 12-factor convention)
  2. ``AGNES_DB_URL`` environment variable (deprecated alias — logs a warning)

No defaulting to ``sqlite:///./tmp.db`` or similar — a missing URL is a
configuration error, not something to paper over.
"""

from __future__ import annotations

import ast
import asyncio
import collections
import contextlib
import contextvars
import dataclasses
import functools
import importlib
import json
import logging
import os
import re
import sys
import threading
import time
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any, Iterator, NamedTuple, Optional, TypedDict

import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from src.audit_context import auto_correlation_id
from src.brain_testing.context import every_test_run
from src.observability import worker_load


class Base(DeclarativeBase):
    """Declarative base for every Postgres-backed model in Agnes.

    SQLAlchemy 2.0 style — models use ``Mapped[...]`` + ``mapped_column``.
    Alembic's ``target_metadata`` in ``migrations/env.py`` is bound to
    ``Base.metadata``; autogenerate compares against it.
    """


def compare_column_type(
    _context: object,
    _inspected_column: object,
    _metadata_column: object,
    inspected_type: object,
    metadata_type: object,
) -> bool | None:
    """Alembic ``compare_type`` hook: a model type that accepts more than one backend type says so itself."""
    matches = getattr(metadata_type, "matches_backend", None)
    if matches is None:
        return None
    return not matches(inspected_type)


MIGRATION_OWNED_INDEXES = frozenset(
    {
        ("corpus_files", "idx_corpus_files_filename_trgm"),
        ("corpus_files", "idx_corpus_files_path_trgm"),
        ("corpus_files", "idx_corpus_files_filename_raw_trgm"),
    }
)


def include_schema_object(obj: object, name: str | None, type_: str, reflected: bool, compare_to: object) -> bool:
    if type_ != "index":
        return True
    table = getattr(getattr(obj, "table", None), "name", None)
    return (table, name) not in MIGRATION_OWNED_INDEXES


_engine: Optional[sa.Engine] = None
_session_factory: Optional[sessionmaker] = None
_lock = threading.Lock()


def _forget_engine_after_fork() -> None:
    global _engine, _session_factory, _lock
    _lock = threading.Lock()
    if _engine is not None:
        _engine.dispose(close=False)
    _engine = None
    _session_factory = None


os.register_at_fork(after_in_child=_forget_engine_after_fork)


def _resolve_url() -> str:
    """Return the Postgres URL using fallback chain:

      1. ``instance.yaml::database.url`` (admin-controlled, runtime-mutable).
      2. ``DATABASE_URL`` env var (12-factor convention).
      3. ``AGNES_DB_URL`` env var (deprecated alias — warning logged).

    Raises RuntimeError when no URL is configured.
    """
    import logging

    logger = logging.getLogger(__name__)

    # 1. instance.yaml
    try:
        from src.db_state_machine import read_backend_state

        _state, yaml_url = read_backend_state()
        if yaml_url:
            return yaml_url
    except Exception:
        # State module may be unavailable during early startup; fall
        # through to env vars.
        pass

    # 2. DATABASE_URL
    db_url = os.environ.get("DATABASE_URL")
    if db_url:
        return db_url

    # 3. AGNES_DB_URL (legacy)
    legacy = os.environ.get("AGNES_DB_URL")
    if legacy:
        logger.warning("AGNES_DB_URL is deprecated — rename to DATABASE_URL (12-factor convention)")
        return legacy

    raise RuntimeError(
        "Postgres URL is unset: set instance.yaml::database.url via /api/admin/db/migrate, or set DATABASE_URL env var"
    )


#: Conservative defaults matching Cloud SQL's per-instance connection caps —
#: unchanged from before these env vars existed, so a deployment that never
#: sets any of them is byte-for-byte unaffected.
_DEFAULT_POOL_SIZE = 5
_DEFAULT_MAX_OVERFLOW = 10
_DEFAULT_POOL_TIMEOUT_S = 30

_POOL_SIZE_ENV = "AGNES_PG_POOL_SIZE"
_MAX_OVERFLOW_ENV = "AGNES_PG_MAX_OVERFLOW"
_POOL_TIMEOUT_ENV = "AGNES_PG_POOL_TIMEOUT_S"
_INTERACTIVE_LANE_SLOTS = 2

#: Ceiling for the extraction-worker-role pool_size DEFAULT computed below —
#: not a hard cap on `AGNES_PG_POOL_SIZE` itself, which an operator may set
#: explicitly to any value. Matches the sane-ceiling posture of the other
#: per-lane concurrency caps this repo already ships
#: (`connectors/sharepoint/facts_extraction.py::MAX_CONCURRENCY`,
#: `app/worker/runtime.py::_MAX_EXTRACTION_CONCURRENCY`).
_EXTRACTION_ROLE_POOL_SIZE_CAP = 64


def _int_env(name: str, default: int) -> int:
    """``int(os.environ[name])``, or ``default`` when unset/unparseable —
    never raises on a typo'd env value."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _clamped_int(raw: object, *, default: int, lo: int, hi: int) -> int:
    try:
        value = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return max(lo, min(value, hi))


def _extraction_worker_pool_size_hint() -> Optional[int]:
    """Best-effort sizing hint for the pool_size DEFAULT on a process running the
    ``extraction`` worker lane. Returns ``None`` when this process is not
    running that lane (every other role/process — api, gateway, a
    single-process all-in-one deployment — is unaffected and keeps
    :data:`_DEFAULT_POOL_SIZE`) or when nothing can be resolved.

    Live finding (2026-09): an extraction-worker replica running 2
    concurrent facts-extraction passes (32 threads each) alongside 4
    SharePoint crawls, all sharing ONE engine, exhausted the default
    5+10-connection pool 30 times in 10 minutes — 44 documents failed
    facts ingest with ``TimeoutError``, and 27 facts-LLM-cache lookups
    fell through to a paid model call the cache should have answered. A
    corpus-extraction slot and a facts-extraction pass each hold a
    connection for their whole run, not per-statement, so the
    conservative default (sized for short-lived request-scoped
    connections) starves under this shape of load.

    Reads the SAME knobs ``app/worker/runtime.py::_extraction_concurrency``
    and ``connectors/sharepoint/facts_extraction.py::resolve_concurrency``
    read (``AGNES_EXTRACTION_CONCURRENCY``/``extraction.concurrency``,
    ``extraction.facts.concurrency``) directly, rather than importing those
    modules: ``src/db_pg.py`` is imported by nearly every process at
    startup, often before the worker/connector layers are safe to import,
    so this stays self-contained and simply falls back to the
    conservative default on any resolution failure — it never raises and
    never blocks engine creation."""
    lanes = {t.strip() for t in os.environ.get("AGNES_WORKER_LANES", "").split(",") if t.strip()}
    if "extraction" not in lanes:
        return None

    try:
        from app.instance_config import get_value
    except Exception:
        return None

    extraction_raw = os.environ.get("AGNES_EXTRACTION_CONCURRENCY")
    if extraction_raw is None:
        try:
            extraction_raw = get_value("extraction", "concurrency", default=1)
        except Exception:
            extraction_raw = 1
    extraction_n = _clamped_int(extraction_raw, default=1, lo=1, hi=24)

    try:
        facts_raw = get_value("extraction", "facts", "concurrency", default=3)
    except Exception:
        facts_raw = 3
    facts_n = _clamped_int(facts_raw, default=3, lo=1, hi=64)

    return min(extraction_n + facts_n + _INTERACTIVE_LANE_SLOTS, _EXTRACTION_ROLE_POOL_SIZE_CAP)


def _resolve_pool_settings() -> tuple[int, int, int]:
    """``(pool_size, max_overflow, pool_timeout_s)`` for ``create_engine``.

    ``AGNES_PG_POOL_SIZE`` / ``AGNES_PG_MAX_OVERFLOW`` /
    ``AGNES_PG_POOL_TIMEOUT_S`` override the conservative defaults (5 / 10 /
    30s, unchanged) outright when set. When ``AGNES_PG_POOL_SIZE`` is UNSET
    and this process is running the ``extraction`` worker lane
    (``AGNES_WORKER_LANES`` — see ``app/worker/runtime.py``), ``pool_size``
    instead defaults to that lane's own sizing hint (see
    :func:`_extraction_worker_pool_size_hint`) — every other process keeps
    the plain default."""
    pool_size_raw = os.environ.get(_POOL_SIZE_ENV)
    if pool_size_raw is not None:
        pool_size = _int_env(_POOL_SIZE_ENV, _DEFAULT_POOL_SIZE)
    else:
        pool_size = _extraction_worker_pool_size_hint() or _DEFAULT_POOL_SIZE
    max_overflow = _int_env(_MAX_OVERFLOW_ENV, _DEFAULT_MAX_OVERFLOW)
    pool_timeout = _int_env(_POOL_TIMEOUT_ENV, _DEFAULT_POOL_TIMEOUT_S)
    return pool_size, max_overflow, pool_timeout


_LOOP_RESERVED_CONNECTIONS = 2
_THREAD_SLOT = "agnes_thread_slot"
_CONNECTION_HOLD = "agnes_connection_hold"
_HOLD_CALLER_FRAMES = 3
_HOLD_REPORT_INTERVAL_S = 60.0
_HOLD_WAITING = "waiting"
_HOLD_CONNECTING = "connecting"
_HOLD_HELD = "held"
_HOLD_PHASES = (_HOLD_HELD, _HOLD_CONNECTING, _HOLD_WAITING)
_HOLD_FRAMEWORK_MODULES = frozenset(
    {
        "anyio",
        "asyncio",
        "concurrent",
        "contextlib",
        "fastapi",
        "functools",
        "sqlalchemy",
        "starlette",
        "threading",
        "uvicorn",
    }
)


_reserved_loop: asyncio.AbstractEventLoop | None = None
_connection_wait_sink: contextvars.ContextVar[Any] = contextvars.ContextVar("pg_connection_wait_sink", default=None)


def set_connection_wait_sink(sink: Any) -> contextvars.Token:
    return _connection_wait_sink.set(sink)


def reset_connection_wait_sink(token: contextvars.Token) -> None:
    _connection_wait_sink.reset(token)


def _report_connection_wait(sink: Any, seconds: float) -> None:
    try:
        sink.pg_waited(seconds)
    except Exception:
        logging.getLogger(__name__).debug("db_pg: a connection wait could not be reported", exc_info=True)


def reserve_connections_for_running_loop() -> None:
    global _reserved_loop
    _reserved_loop = asyncio.get_running_loop()


def _on_reserved_loop() -> bool:
    try:
        return asyncio.get_running_loop() is _reserved_loop
    except RuntimeError:
        return False


class _FirstComeSlots:
    def __init__(self, count: int) -> None:
        self._free = count
        self._lock = threading.RLock()
        self._waiters: collections.deque[threading.Event] = collections.deque()

    def acquire(self, timeout: float) -> bool:
        with self._lock:
            if self._free > 0 and not self._waiters:
                self._free -= 1
                return True
            granted = threading.Event()
            self._waiters.append(granted)
        if granted.wait(timeout):
            return True
        with self._lock:
            if granted.is_set():
                return True
            self._waiters.remove(granted)
            return False

    def release(self) -> None:
        with self._lock:
            if self._waiters:
                self._waiters.popleft().set()
            else:
                self._free += 1


def _connection_callers() -> tuple[str, ...]:
    callers: list[str] = []
    frame: types.FrameType | None = sys._getframe(1)
    while frame is not None and len(callers) < _HOLD_CALLER_FRAMES:
        module = str(frame.f_globals.get("__name__", ""))
        if module != __name__ and module.partition(".")[0] not in _HOLD_FRAMEWORK_MODULES:
            callers.append(f"{module}.{frame.f_code.co_name}:{frame.f_lineno}")
        frame = frame.f_back
    return tuple(callers)


@dataclasses.dataclass(eq=False)
class _ConnectionHold:
    since: float
    thread: str
    request_id: str | None
    callers: tuple[str, ...]
    phase: str = _HOLD_WAITING


def _hold_groups(holds: list[_ConnectionHold], now: float) -> str:
    groups: dict[tuple[str, str], list[_ConnectionHold]] = {}
    for hold in holds:
        groups.setdefault((hold.phase, " < ".join(hold.callers) or "unknown"), []).append(hold)
    ordered = sorted(groups.items(), key=lambda item: (_HOLD_PHASES.index(item[0][0]), -len(item[1])))
    return "; ".join(
        f"{phase} {len(members)}x {callers} (oldest {now - min(h.since for h in members):.1f}s)"
        for (phase, callers), members in ordered
    )


class _ConnectionHolds:
    def __init__(self) -> None:
        self._holds: set[_ConnectionHold] = set()
        self._lock = threading.RLock()
        self._last_report: float | None = None

    def begin(self) -> _ConnectionHold:
        hold = _ConnectionHold(
            since=time.monotonic(),
            thread=threading.current_thread().name,
            request_id=auto_correlation_id(),
            callers=_connection_callers(),
        )
        with self._lock:
            self._holds.add(hold)
        return hold

    def end(self, hold: _ConnectionHold) -> None:
        with self._lock:
            self._holds.discard(hold)

    def report_exhaustion(self, *, capacity: int) -> None:
        now = time.monotonic()
        with self._lock:
            if self._last_report is not None and now - self._last_report < _HOLD_REPORT_INTERVAL_S:
                return
            self._last_report = now
            holds = list(self._holds)
        holds.sort(key=lambda hold: hold.since)
        logging.getLogger(__name__).warning(
            "database connection wait timed out, capacity %d: %s",
            capacity,
            _hold_groups(holds, now),
            extra={
                "connection_capacity": capacity,
                "connection_holds": [
                    {
                        "phase": hold.phase,
                        "seconds": round(now - hold.since, 1),
                        "thread": hold.thread,
                        "request_id": hold.request_id,
                        "callers": hold.callers,
                    }
                    for hold in holds
                ],
            },
        )


class LoopReservedQueuePool(sa.pool.QueuePool):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._connection_holds = _ConnectionHolds()
        self._thread_slots: _FirstComeSlots | None = None
        if self._max_overflow >= 0:
            capacity = self.size() + self._max_overflow
            self._thread_slots = _FirstComeSlots(max(capacity - _LOOP_RESERVED_CONNECTIONS, 1))

    def connect(self) -> sa.pool.PoolProxiedConnection:
        holds = self._connection_holds
        hold = holds.begin()
        sink = _connection_wait_sink.get()
        asked = time.monotonic() if sink is not None else 0.0
        try:
            connection = self._connect_under_hold(hold)
        except sa.exc.TimeoutError:
            holds.end(hold)
            holds.report_exhaustion(capacity=self.size() + max(self._max_overflow, 0))
            if worker_load.active():
                worker_load.pool_timed_out(hold.since, self.checkedout(), self._load_capacity())
            raise
        except BaseException:
            holds.end(hold)
            raise
        finally:
            if sink is not None:
                _report_connection_wait(sink, time.monotonic() - asked)
        if worker_load.active():
            worker_load.pool_acquired(hold.since, self.checkedout(), self._load_capacity())
        record_info = connection.record_info
        if record_info is None:
            holds.end(hold)
        else:
            hold.phase = _HOLD_HELD
            record_info[_CONNECTION_HOLD] = functools.partial(holds.end, hold)
        return connection

    def _load_capacity(self) -> int:
        return self.size() + self._max_overflow if self._max_overflow >= 0 else -1

    def _connect_under_hold(self, hold: _ConnectionHold) -> sa.pool.PoolProxiedConnection:
        slots = self._thread_slots
        if slots is None or _reserved_loop is None or _on_reserved_loop():
            hold.phase = _HOLD_CONNECTING
            return super().connect()
        timeout = max(self._timeout, 0)
        budget = statement_budget_ms()
        if budget is not None:
            timeout = min(timeout, budget / 1000)
        if not slots.acquire(timeout=timeout):
            raise sa.exc.TimeoutError(
                f"no database connection is free off the app's event loop; the pool keeps "
                f"{_LOOP_RESERVED_CONNECTIONS} for that loop, timed out after {timeout:g}s",
                code="3o7r",
            )
        hold.phase = _HOLD_CONNECTING
        try:
            connection = super().connect()
        except BaseException:
            slots.release()
            raise
        record_info = connection.record_info
        if record_info is None:
            slots.release()
        else:
            record_info[_THREAD_SLOT] = slots
        return connection


@sa.event.listens_for(LoopReservedQueuePool, "checkin")
def _release_connection_on_checkin(dbapi_connection, connection_record) -> None:
    end_hold = connection_record.record_info.pop(_CONNECTION_HOLD, None)
    if end_hold is not None:
        end_hold()
    slots = connection_record.record_info.pop(_THREAD_SLOT, None)
    if slots is not None:
        slots.release()


@sa.event.listens_for(LoopReservedQueuePool, "detach")
def _release_connection_on_detach(dbapi_connection, connection_record) -> None:
    _release_connection_on_checkin(dbapi_connection, connection_record)


_statement_deadline: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "agnes_pg_statement_deadline", default=None
)
_statement_cap_ms: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "agnes_pg_statement_cap_ms", default=None
)


@contextlib.contextmanager
def _narrowed(var: contextvars.ContextVar[Any], own: float | None) -> Iterator[None]:
    token = var.set(min((v for v in (var.get(), own) if v is not None), default=None))
    try:
        yield
    finally:
        var.reset(token)


@contextlib.contextmanager
def bounded_statements(timeout_ms: int) -> Iterator[None]:
    own = time.monotonic() + int(timeout_ms) / 1000 if int(timeout_ms) > 0 else None
    with _narrowed(_statement_deadline, own):
        yield


@contextlib.contextmanager
def capped_statements(timeout_ms: int) -> Iterator[None]:
    with _narrowed(_statement_cap_ms, int(timeout_ms) if int(timeout_ms) > 0 else None):
        yield


def statement_budget_ms() -> int | None:
    deadline = _statement_deadline.get()
    cap = _statement_cap_ms.get()
    if deadline is None:
        return cap
    remaining = max(0, int((deadline - time.monotonic()) * 1000))
    return remaining if cap is None else min(remaining, cap)


STATEMENT_BOUND_SQLSTATES = frozenset({"55P03", "57014"})


def exceeded_statement_bound(exc: BaseException) -> bool:
    return getattr(getattr(exc, "orig", exc), "sqlstate", None) in STATEMENT_BOUND_SQLSTATES


def _apply_statement_bound(conn, cursor, statement, parameters, context, executemany) -> None:
    remaining = statement_budget_ms()
    if remaining is None:
        return
    timeout_ms = max(1, remaining)
    try:
        with cursor.connection.cursor() as setter:
            setter.execute(
                f"SELECT set_config('lock_timeout', '{timeout_ms}', true),"
                f" set_config('statement_timeout', '{timeout_ms}', true)"
            )
    except Exception:
        logging.getLogger(__name__).debug("db_pg: the statement bound was not applied", exc_info=True)


_bound_connection: contextvars.ContextVar[sa.Connection | None] = contextvars.ContextVar(
    "agnes_pg_bound_connection", default=None
)


@contextlib.contextmanager
def bound_connection(conn: sa.Connection) -> Iterator[None]:
    token = _bound_connection.set(conn)
    try:
        yield
    finally:
        _bound_connection.reset(token)


_after_commit: contextvars.ContextVar[list[Callable[[], None]] | None] = contextvars.ContextVar(
    "agnes_pg_after_commit", default=None
)


@contextlib.contextmanager
def bound_transaction() -> Iterator[None]:
    if _after_commit.get() is not None:
        with get_engine().begin() as conn, bound_connection(conn):
            yield
        return
    callbacks: list[Callable[[], None]] = []
    token = _after_commit.set(callbacks)
    try:
        with get_engine().begin() as conn, bound_connection(conn):
            yield
    finally:
        _after_commit.reset(token)
    for callback in callbacks:
        try:
            callback()
        except Exception:
            logging.getLogger(__name__).warning("db_pg: an after-commit callback failed", exc_info=True)


def after_commit(callback: Callable[[], None]) -> None:
    pending = _after_commit.get()
    if pending is None:
        callback()
    else:
        pending.append(callback)


class _Borrowed:
    def __init__(self, conn: sa.Connection) -> None:
        self._conn = conn
        self._savepoint: sa.NestedTransaction | None = None

    def __enter__(self) -> sa.Connection:
        self._savepoint = self._conn.begin_nested()
        return self._conn

    def __exit__(self, exc_type: type[BaseException] | None, *exc: object) -> bool:
        savepoint, self._savepoint = self._savepoint, None
        if savepoint is not None and savepoint.is_active:
            if exc_type is None:
                savepoint.commit()
            else:
                savepoint.rollback()
        return False

    def close(self) -> None:
        return None

    def __getattr__(self, name: str):
        return getattr(self._conn, name)


class _BoundAwareEngine(sa.Engine):
    def _bound(self) -> sa.Connection | None:
        bound = _bound_connection.get()
        if bound is not None and bound.engine is self and not bound.closed:
            return bound
        return None

    def connect(self):
        bound = self._bound()
        if bound is not None:
            return _Borrowed(bound)
        return super().connect()

    @contextlib.contextmanager
    def begin(self) -> Iterator[sa.Connection]:
        bound = self._bound()
        if bound is None:
            with super().begin() as conn:
                yield conn
            return
        with bound.begin_nested():
            yield bound


def _install_bound_awareness(engine: sa.Engine) -> None:
    if type(engine) is sa.Engine:
        engine.__class__ = _BoundAwareEngine


def install_statement_bounds(engine: sa.Engine) -> None:
    if not sa.event.contains(engine, "before_cursor_execute", _apply_statement_bound):
        sa.event.listen(engine, "before_cursor_execute", _apply_statement_bound)


def _pin_session_time_zone(dbapi_connection, connection_record) -> None:
    with dbapi_connection.cursor() as cursor:
        cursor.execute("SET TIME ZONE 'UTC'")
    dbapi_connection.commit()


def create_pg_engine(url: str | sa.URL, **kwargs: Any) -> sa.Engine:
    engine = sa.create_engine(url, hide_parameters=True, **kwargs)
    sa.event.listen(engine, "connect", _pin_session_time_zone)
    from src.brain_testing import guard as brain_test_guard

    brain_test_guard.install(engine)
    from src.request_memo import (
        note_checkin,
        note_commit,
        note_cursor_execute,
        note_cursor_executed,
        note_rollback,
        note_savepoint_rollback,
    )

    sa.event.listen(engine, "before_cursor_execute", note_cursor_execute)
    sa.event.listen(engine, "after_cursor_execute", note_cursor_executed)
    sa.event.listen(engine, "commit", note_commit)
    sa.event.listen(engine, "rollback", note_rollback)
    sa.event.listen(engine, "rollback_savepoint", note_savepoint_rollback)
    sa.event.listen(engine.pool, "checkin", note_checkin)
    return engine


def get_engine() -> sa.Engine:
    """Return the process-wide Engine, creating it on first call.

    Connection pool sizing is ``AGNES_PG_POOL_SIZE`` / ``AGNES_PG_MAX_OVERFLOW``
    / ``AGNES_PG_POOL_TIMEOUT_S`` (defaults 5 / 10 / 30s, unchanged — see
    :func:`_resolve_pool_settings`), conservative to match Cloud SQL's
    per-instance connection caps by default, sized larger automatically on
    an extraction-worker process. Repository code holding sessions for long
    stretches should still chunk work and release.
    """
    import logging

    global _engine, _session_factory
    with _lock:
        if _engine is None:
            url = _resolve_url()
            pool_size, max_overflow, pool_timeout = _resolve_pool_settings()
            _engine = create_pg_engine(
                url,
                future=True,
                poolclass=LoopReservedQueuePool,
                pool_size=pool_size,
                max_overflow=max_overflow,
                pool_timeout=pool_timeout,
                pool_pre_ping=True,
            )
            logging.getLogger(__name__).info(
                "src.db_pg: Postgres engine created (pool_size=%d, max_overflow=%d, pool_timeout=%ds)",
                pool_size,
                max_overflow,
                pool_timeout,
            )
            install_statement_bounds(_engine)
            _session_factory = sessionmaker(bind=_engine, future=True, expire_on_commit=False)
            # Attach the dev debug-toolbar query capture (idempotent; a no-op on
            # every non-debug request and in prod — see app/debug/postgres_panel.py).
            try:
                from app.debug.postgres_panel import instrument_engine

                instrument_engine(_engine)
            except Exception:
                pass
        _install_bound_awareness(_engine)
        return _engine


#: Env escape hatch — set to ``1`` to skip the startup Alembic revision
#: check and boot anyway. For emergency boots only (e.g. an operator
#: needs the app up to reach the admin UI / API and apply migrations by
#: hand). Mirrors the manual workaround in issue #636.
_SKIP_REVISION_CHECK_ENV = "AGNES_SKIP_PG_REVISION_CHECK"

#: Set to ``0`` to disable startup auto-migration and keep the fail-closed
#: behavior of ``assert_pg_at_head`` — for deployments whose pipeline owns
#: migrations (compose ``migrate`` one-shot, CI). Default is on: the PG
#: backend self-migrates at startup exactly like the DuckDB ladder does on
#: connect (issue #636).
_AUTO_MIGRATE_ENV = "AGNES_PG_AUTO_MIGRATE"

#: Fixed application-wide advisory-lock key serializing the startup
#: auto-migration across replicas (app + any sibling container sharing the
#: DB). Arbitrary constant — must simply never be reused for another lock
#: in this codebase.
_PG_MIGRATE_LOCK_KEY = 636_636_636_636


def _alembic_config():
    """Build the Alembic ``Config`` bound to this repo's ``alembic.ini``.

    ``script_location`` is set explicitly to the repo's ``migrations/``
    dir (matching ``migrations/env.py`` + the test fixtures) so the
    resolution is robust regardless of the process cwd at boot.
    """
    from pathlib import Path

    from alembic.config import Config

    repo_root = Path(__file__).resolve().parent.parent
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "migrations"))
    return cfg


_SCRIPT_DIRECTORY_LOCK = threading.Lock()


@functools.lru_cache(maxsize=1)
def _build_script_directory():
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(_alembic_config())


def _script_directory():
    if _build_script_directory.cache_info().currsize:
        return _build_script_directory()
    with _SCRIPT_DIRECTORY_LOCK:
        return _build_script_directory()


class _PgRevisions(NamedTuple):
    current: frozenset[str]
    heads: frozenset[str]
    unknown: frozenset[str]
    at_head: bool

    @property
    def db_ahead(self) -> bool:
        return bool(self.unknown)


def _revision_closure(script, revisions) -> frozenset[str]:
    closure: set[str] = set()
    for revision in revisions:
        closure.update(rev.revision for rev in script.iterate_revisions(revision, "base"))
    return frozenset(closure)


def _revisions_label(revisions) -> str:
    return ", ".join(repr(r) for r in sorted(revisions))


def _pg_revisions() -> _PgRevisions:
    import sqlalchemy as sa

    engine = get_engine()
    with engine.connect() as conn:
        try:
            rows = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalars().all()
        except sa.exc.ProgrammingError as exc:
            if getattr(exc.orig, "sqlstate", None) != "42P01":
                raise
            rows = []

    current = frozenset(rows)
    script = _script_directory()
    heads = frozenset(script.get_heads())

    known = _revision_closure(script, heads)
    unknown = current - known

    at_head = bool(current) and not unknown and _revision_closure(script, current) == known
    return _PgRevisions(current, heads, unknown, at_head)


def _is_dated_revision_id(revision_id: str) -> bool:
    prefix = revision_id[:6]
    return len(revision_id) > 7 and revision_id[6] == "_" and prefix.isdigit()


def _revision_number_prefix(revision_id: str) -> Optional[int]:
    """Return the leading 4-digit numeric prefix of a strict ``NNNN_name``
    revision id (e.g. ``77`` for ``"0077_ontology_drafts"``), or ``None``
    when the id doesn't follow that shape (a raw hex id from a botched
    manual stamp, or any other id this repo never generated).
    """
    prefix = revision_id[:4]
    if len(revision_id) < 5 or revision_id[4] != "_" or not prefix.isdigit():
        return None
    return int(prefix)


def _numbered_head_ref(heads: frozenset[str]) -> str:
    def numbered_key(revision_id: str) -> tuple[int, str]:
        return (_revision_number_prefix(revision_id) or -1, revision_id)

    if all(_revision_number_prefix(head) is not None for head in heads):
        return max(heads, key=numbered_key)
    shipped = (r.revision for r in _script_directory().walk_revisions("base", "heads"))
    return max((*heads, *shipped), key=numbered_key)


def _unknown_revision_is_stranded(current: str, head: str) -> Optional[bool]:
    """Classify a DB revision this image's ``ScriptDirectory`` doesn't know.

    Returns ``True`` when the id's numeric prefix proves it CANNOT have come
    from a newer image (its prefix is <= this image's head prefix) — i.e. it
    was shipped once, under this exact string, and later renumbered or
    deleted out from under a database that had already applied it (issue
    #2086). Such a database is STRANDED, not ahead: no image, past or
    future, ships a script under that id any more.

    Returns ``False`` when the prefix is strictly greater than head's — the
    ordinary app-rollback case (a newer image already migrated past this
    one; rolling forward again is the fix).

    Returns ``None`` when either id's prefix cannot be parsed — this repo's
    numbering convention doesn't cover every historical id (a manually
    stamped hex value, for instance), and guessing either way risks sending
    an operator to the wrong remedy with false confidence.
    """
    if _is_dated_revision_id(current):
        return False
    current_prefix = _revision_number_prefix(current)
    head_prefix = _revision_number_prefix(head)
    if current_prefix is None or head_prefix is None:
        return None
    return current_prefix <= head_prefix


class _RenumberedRevisionRepair(TypedDict):
    """One ``RENUMBERED_REVISION_REPAIRS`` entry — see that map's docstring."""

    apply: tuple[str, ...]
    stamp: str


#: Registered repairs for a database stamped at a shipped-then-renumbered
#: revision id (issue #2086). Keyed by the STRANDED id — the string some
#: already-migrated database may still have in ``alembic_version``.
#: ``"apply"`` lists, in order, the CURRENT revision module(s) whose
#: ``upgrade()`` reproduces the DDL the stranded id's chain never applied
#: (the migration(s) that were inserted BEFORE it when it got renumbered);
#: ``"stamp"`` is the id that occupies the stranded id's old position in
#: the CURRENT chain — what ``alembic_version`` is re-stamped to once that
#: DDL has landed, since a database that has both is schema-equivalent to
#: one that walked the current chain in the current order.
CATALOGED_REVISION_REPAIRS: dict[str, _RenumberedRevisionRepair] = {
    "0077_facts_ingest_runs": _RenumberedRevisionRepair(
        apply=("0077_ontology_drafts",),
        stamp="0078_facts_ingest_runs",
    ),
    "0179_source_user_credentials": _RenumberedRevisionRepair(
        apply=(
            "0179_agent_runs_attention_tool",
            "0180_artifact_decisions",
            "0181_artifact_comment_mentions",
            "0182_artifact_search_links",
            "0183_artifact_search_reindex",
        ),
        stamp="0184_source_user_credentials",
    ),
    "0180_source_user_credentials": _RenumberedRevisionRepair(
        apply=(
            "0180_artifact_decisions",
            "0181_artifact_comment_mentions",
            "0182_artifact_search_links",
            "0183_artifact_search_reindex",
        ),
        stamp="0184_source_user_credentials",
    ),
    "0181_chat_session_origin": _RenumberedRevisionRepair(
        apply=(
            "0180_artifact_decisions",
            "0181_artifact_comment_mentions",
            "0182_artifact_search_links",
            "0183_artifact_search_reindex",
        ),
        stamp="0185_chat_session_origin",
    ),
    "0181_source_user_credentials": _RenumberedRevisionRepair(
        apply=(
            "0181_artifact_comment_mentions",
            "0182_artifact_search_links",
            "0183_artifact_search_reindex",
        ),
        stamp="0184_source_user_credentials",
    ),
    "0182_chat_session_origin": _RenumberedRevisionRepair(
        apply=(
            "0181_artifact_comment_mentions",
            "0182_artifact_search_links",
            "0183_artifact_search_reindex",
        ),
        stamp="0185_chat_session_origin",
    ),
    "0182_source_user_credentials": _RenumberedRevisionRepair(
        apply=(
            "0182_artifact_search_links",
            "0183_artifact_search_reindex",
        ),
        stamp="0184_source_user_credentials",
    ),
    "0183_chat_session_origin": _RenumberedRevisionRepair(
        apply=(
            "0182_artifact_search_links",
            "0183_artifact_search_reindex",
        ),
        stamp="0185_chat_session_origin",
    ),
}


RENUMBERED_REPAIRS_DIR = Path(__file__).resolve().parent.parent / "migrations" / "renumbered"


def load_renumbered_revision_repairs(directory: Path) -> dict[str, _RenumberedRevisionRepair]:
    repairs: dict[str, _RenumberedRevisionRepair] = {}
    for path in sorted(directory.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        repairs[path.stem] = _RenumberedRevisionRepair(apply=tuple(data["apply"]), stamp=data["stamp"])
    return repairs


RENUMBERED_REVISION_REPAIRS: dict[str, _RenumberedRevisionRepair] = {
    **load_renumbered_revision_repairs(RENUMBERED_REPAIRS_DIR),
    **CATALOGED_REVISION_REPAIRS,
}


def assert_pg_at_head() -> None:
    """Fail closed unless the Postgres DB is at the head Alembic revision.

    The DuckDB backend self-migrates on every connect (``src/db.py``
    ladder via ``get_system_db``); the Postgres backend does NOT —
    ``alembic upgrade head`` runs only from the compose ``migrate``
    one-shot and the ``/api/admin/db/migrate`` flow, both one-time. A
    fresh image that expects a newer revision against a PG stamped at an
    older one boots "healthy" but 500s every write touching a post-stamp
    column (issue #636). This converts that silent drift into an
    operator-visible boot refusal.

    Reads the DB's revision rows (a plain ``SELECT`` from
    ``alembic_version`` via ``_pg_revisions()``) and the script heads, and
    decides "at head" by revision closure so a database on several parallel
    heads passes (#4441). Raises ``RuntimeError`` when it is not at head
    (including the never-stamped case) naming both sides and the manual
    remediation. A no-op when it is.

    A revision unknown to this image's scripts (``_pg_revisions()``'s
    ``db_ahead``) is further split by ``_unknown_revision_is_stranded``:
    a STRANDED database (a shipped id later renumbered/deleted out from
    under it — issue #2086) gets a distinct message naming the id and
    pointing at ``RENUMBERED_REVISION_REPAIRS`` / the docs/migrations.md
    runbook, never the AHEAD wording — rolling the app image forward or
    backward does not fix a stranded database, and telling an operator to
    do so wastes a deploy cycle finding that out. This function never
    applies a repair itself; only ``ensure_pg_at_head()`` does.

    Honors the ``AGNES_SKIP_PG_REVISION_CHECK=1`` escape hatch for
    emergency boots. This check is PG-only by design — DuckDB needs no
    equivalent because it self-migrates.
    """
    import logging

    logger = logging.getLogger(__name__)

    if os.environ.get(_SKIP_REVISION_CHECK_ENV) == "1":
        logger.warning(
            "%s=1 — skipping the Postgres Alembic revision check. "
            "The DB may be behind the app's expected schema; writes to "
            "newer columns/tables may 500. Apply `python -m app.db_migrate` "
            "(or the compose `migrate` one-shot) and unset this flag.",
            _SKIP_REVISION_CHECK_ENV,
        )
        return

    revisions = _pg_revisions()

    if revisions.at_head:
        return

    heads = revisions.heads
    head = _revisions_label(heads)

    if revisions.db_ahead:
        current = sorted(revisions.unknown)[0]
        head_ref = _numbered_head_ref(heads)
        stranded = _unknown_revision_is_stranded(current, head_ref)

        if stranded:
            raise RuntimeError(
                f"Postgres schema is stamped at Alembic revision {current!r}, "
                "which this image's migration scripts do not contain — but "
                f"its numbering ({current[:4]!r} <= this image's head "
                f"{head_ref[:4]!r}) rules out an app rollback, since no newer "
                "image could ship a lower-numbered head. This id existed in "
                "an earlier release's migration chain and was renumbered or "
                "removed since it shipped (issue #2086): the database is "
                "STRANDED, not AHEAD — no image, old or new, ships a script "
                "under this exact id any more, so rolling the app image "
                "forward or backward will not fix it. Check "
                f"RENUMBERED_REVISION_REPAIRS in src/db_pg.py for a "
                f"registered repair for {current!r} (ensure_pg_at_head() "
                "applies it automatically at startup), and see "
                'docs/migrations.md -> "A database stranded by a renumbered '
                'revision" for the manual recovery recipe if none is '
                "registered yet. Set AGNES_SKIP_PG_REVISION_CHECK=1 to boot "
                "anyway (emergency only)."
            )

        stranded_hint = (
            " (this id also doesn't follow this repo's NNNN_name numbering, "
            "so it could instead be a database stranded by a past "
            "renumbering — issue #2086 — rather than a genuine rollback; "
            "check RENUMBERED_REVISION_REPAIRS in src/db_pg.py for a "
            "registered repair before assuming a rollback)"
            if stranded is None
            else ""
        )
        raise RuntimeError(
            "Postgres schema is AHEAD of the application: the DB is at "
            f"Alembic revision {current!r}, which this image's migration "
            f"scripts do not contain (its head is {head}) — typically an "
            "app rollback after a newer image already migrated (issue "
            f"#636){stranded_hint}. Roll the app image forward to one that "
            "knows this revision (preferred), or restore the DB backup "
            "matching this image. Set AGNES_SKIP_PG_REVISION_CHECK=1 to "
            "boot anyway (emergency only)."
        )

    current_label = _revisions_label(revisions.current) if revisions.current else "'<none — never stamped>'"
    raise RuntimeError(
        "Postgres schema is behind the application: the DB is at Alembic "
        f"revision {current_label} but this image expects head {head}. "
        "Writes touching columns/tables added after the DB's revision will "
        "fail (issue #636). Apply the pending migrations before serving:\n"
        "  - one-shot:  python -m app.db_migrate\n"
        "  - compose:   docker compose -f docker-compose.postgres.yml run --rm migrate\n"
        "Set AGNES_SKIP_PG_REVISION_CHECK=1 to boot anyway (emergency only)."
    )


#: SQLSTATEs meaning "the object this DDL statement would create already
#: exists" — duplicate table/index (Postgres treats an index as a relation
#: too, same code as a table), duplicate column, and the generic
#: duplicate-object class (named constraint, type, …). Caught ONLY while
#: applying a ``RENUMBERED_REVISION_REPAIRS`` entry's DDL, so a previous
#: half-applied repair attempt (crashed between statements) or a manual
#: operator fix (per the docs/migrations.md recipe) does not crash the boot
#: loop on retry.
_ALREADY_EXISTS_SQLSTATES = frozenset({"42P07", "42701", "42710"})
_INSUFFICIENT_PRIVILEGE_SQLSTATE = "42501"


_REPAIR_AWAITS_SCHEMA_CHECK = "agnes: schema check pending after repairing: "
_DEFERRED_INDEXES_IN_MARKER = " ; deferred indexes: "
_DATA_STATEMENT = re.compile(
    r"^\s*(?:(?:INSERT|UPDATE|DELETE|TRUNCATE|MERGE)\b|WITH\b.*\b(?:INSERT|UPDATE|DELETE)\b)",
    re.IGNORECASE | re.DOTALL,
)


def _run_revision_skipping_existing_objects(migration_ctx: Any, rev_id: str, upgrade: Callable[[], None]) -> None:
    import logging

    from alembic.ddl.base import AddColumn
    from alembic.operations import Operations
    from sqlalchemy.schema import AddConstraint

    logger = logging.getLogger(__name__)
    impl = migration_ctx.impl
    conn = migration_ctx.connection
    run_statement = impl._exec
    existing_columns: set[tuple[str, str]] = set()
    skipped_any = False

    def refuse_data_statement_after_a_skip(_conn: Any, _cursor: Any, sql: str, *_rest: Any) -> None:
        if skipped_any and _DATA_STATEMENT.match(sql):
            raise RuntimeError(
                f"revision {rev_id!r} found part of its schema already there and then runs a data statement "
                f"that may already have run: {sql.strip()[:120]}"
            )

    def run_statement_unless_it_already_exists(statement: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal skipped_any
        if (
            isinstance(statement, AddConstraint)
            and isinstance(statement.element, sa.ForeignKeyConstraint)
            and statement.element.name is None
            and {(statement.element.table.name, key) for key in statement.element.column_keys} <= existing_columns
        ):
            return None
        try:
            with conn.begin_nested():
                return run_statement(statement, *args, **kwargs)
        except sa.exc.ProgrammingError as exc:
            if getattr(exc.orig, "sqlstate", None) not in _ALREADY_EXISTS_SQLSTATES:
                raise
            if isinstance(statement, AddColumn):
                existing_columns.add((statement.table_name, statement.column.name))
            skipped_any = True
            logger.warning("Renumbered-revision repair: %r skips what already exists: %s", rev_id, exc.orig)
            return None

    impl._exec = run_statement_unless_it_already_exists
    sa.event.listen(conn, "before_cursor_execute", refuse_data_statement_after_a_skip)
    try:
        with Operations.context(migration_ctx):
            upgrade()
    finally:
        sa.event.remove(conn, "before_cursor_execute", refuse_data_statement_after_a_skip)


def _pending_repair_marker(conn: sa.Connection) -> tuple[list[str], set[str]]:
    comment = conn.execute(sa.text("SELECT obj_description(to_regclass('alembic_version'), 'pg_class')")).scalar()
    if not comment or not comment.startswith(_REPAIR_AWAITS_SCHEMA_CHECK):
        return [], set()
    repaired, _separator, deferred = comment.removeprefix(_REPAIR_AWAITS_SCHEMA_CHECK).partition(
        _DEFERRED_INDEXES_IN_MARKER
    )
    return repaired.split(), set(deferred.split())


def _repairs_awaiting_schema_check(conn: sa.Connection) -> list[str]:
    return _pending_repair_marker(conn)[0]


def _pending_repair_marker_text(repaired: list[str], deferred: set[str]) -> str:
    marker = f"{_REPAIR_AWAITS_SCHEMA_CHECK}{' '.join(repaired)}"
    if deferred:
        marker += f"{_DEFERRED_INDEXES_IN_MARKER}{' '.join(sorted(deferred))}"
    return marker


def _upgrade_recording_deferred_indexes(module: Any, deferred: set[str]) -> Callable[[], None]:
    rule = getattr(module, "deferred_indexes", None)
    if rule is None:
        return module.upgrade

    def record_what_the_upgrade_defers(bind: sa.Connection) -> set[str]:
        names = set(rule(bind))
        deferred.update(names)
        return names

    def upgrade() -> None:
        module.deferred_indexes = record_what_the_upgrade_defers
        try:
            module.upgrade()
        finally:
            module.deferred_indexes = rule

    return upgrade


def _schema_gap_names(diff: Any) -> tuple[str, list[str]]:
    if isinstance(diff, list):
        op, _schema, table, column, *_rest = diff[0]
        return f"{op} {table}.{column}", [table, column]
    op, item = diff[0], diff[-1]
    if isinstance(item, sa.Table):
        return f"{op} {item.name}", [item.name]
    if isinstance(item, (sa.ForeignKeyConstraint, sa.UniqueConstraint)):
        columns = list(item.columns.keys())
        return f"{op} {item.table.name}({', '.join(columns)})", [item.table.name, *columns]
    return f"{op} {item.table.name}.{item.name}", [item.table.name, item.name]


def _names_in_upgrade_code(source: str) -> set[str]:
    tree = ast.parse(source)
    tree.body = [node for node in tree.body if getattr(node, "name", None) != "downgrade"]
    docstrings = {
        id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str) or id(node) in docstrings:
            continue
        foreign_key_target = "." in node.value and not re.search(r"\s", node.value)
        if not foreign_key_target:
            names.update(re.findall(r"\w+", node.value))
    return names


def _schema_gaps_in_replayed_revisions(conn: sa.Connection, repaired: list[str], deferred: set[str]) -> list[str]:
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    importlib.import_module("src.models")
    script = ScriptDirectory.from_config(_alembic_config())
    named_by_revision = [
        _names_in_upgrade_code(Path(script.get_revision(rev_id).path).read_text(encoding="utf-8"))
        for stranded in repaired
        if stranded in RENUMBERED_REVISION_REPAIRS
        for rev_id in RENUMBERED_REVISION_REPAIRS[stranded]["apply"]
    ]
    migration_ctx = MigrationContext.configure(conn, opts={"compare_type": True, "compare_server_default": True})
    gaps = []
    for diff in compare_metadata(migration_ctx, Base.metadata):
        if (diff[0][0] if isinstance(diff, list) else diff[0]).startswith("remove_"):
            continue
        if diff[0] == "add_index" and diff[1].name in deferred:
            continue
        description, names = _schema_gap_names(diff)
        if any(named.issuperset(names) for named in named_by_revision):
            gaps.append(description)
    return sorted(gaps)


def _finish_repair_schema_check(engine: sa.Engine, repaired: list[str], deferred: set[str]) -> None:
    with engine.begin() as conn:
        gaps = _schema_gaps_in_replayed_revisions(conn, repaired, deferred)
        if gaps:
            raise RuntimeError(
                f"The repair of renumbered revision(s) {', '.join(repaired)} left the schema short of what those "
                f"revisions create: {'; '.join(gaps)}. Refusing to serve on it. Add what is listed by hand or "
                "restore a backup; this check runs on every boot until it passes. See docs/migrations.md -> "
                '"When the boot refuses after a repair". Set AGNES_SKIP_PG_REVISION_CHECK=1 to boot anyway '
                "(emergency only)."
            )
    try:
        with engine.begin() as conn:
            conn.execute(sa.text("COMMENT ON TABLE alembic_version IS NULL"))
    except sa.exc.ProgrammingError as exc:
        if getattr(exc.orig, "sqlstate", None) != _INSUFFICIENT_PRIVILEGE_SQLSTATE:
            raise
        logging.getLogger(__name__).warning(
            "The schema check after repairing %s passed, but this database role cannot clear its marker on "
            "alembic_version, so the check runs again on the next boot. Boot or run `python -m app.db_migrate` "
            "once as the role that owns alembic_version to clear it.",
            ", ".join(repaired),
        )


def _finish_pending_repair_schema_check(engine: sa.Engine) -> None:
    with engine.connect() as conn:
        repaired, deferred = _pending_repair_marker(conn)
    if repaired:
        _finish_repair_schema_check(engine, repaired, deferred)


def _apply_renumbered_revision_repair(engine: sa.Engine, current: str) -> None:
    """Repair a database stamped at a shipped-then-renumbered id (#2086).

    Applies each ``RENUMBERED_REVISION_REPAIRS[current]["apply"]`` revision's
    ``upgrade()`` against a real connection, then atomically re-stamps
    ``alembic_version`` to the entry's ``stamp`` id. Called only from
    ``ensure_pg_at_head()``, under ``_PG_MIGRATE_LOCK_KEY`` — never from
    ``assert_pg_at_head()``, which only names this repair.

    Each ``upgrade()`` is bound to the connection via
    ``MigrationContext.configure(conn)`` + ``Operations.context(ctx)`` — the
    same mechanism ``alembic upgrade`` uses internally to install the global
    ``alembic.op`` proxy a revision module's ``upgrade()`` body calls into —
    run directly against the target revision's module rather than through
    ``alembic upgrade <rev>``, because that command resolves its *starting*
    point from the DB's own stamped revision, which here is the stranded id
    ``ScriptDirectory`` cannot locate at all.

    Raises ``RuntimeError`` if the final re-stamp does not affect exactly
    one row (expected to always affect exactly one — callers hold
    ``_PG_MIGRATE_LOCK_KEY`` for the whole operation, so a concurrent writer
    changing ``current`` from under it is not the ordinary case).
    """
    import logging

    from alembic.runtime.environment import EnvironmentContext
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    logger = logging.getLogger(__name__)
    repair = RENUMBERED_REVISION_REPAIRS[current]
    apply_ids = repair["apply"]
    stamp_id = repair["stamp"]

    logger.warning(
        "Postgres alembic_version is stamped at %r, a revision id that "
        "shipped in an earlier release and was renumbered to %r since "
        "(issue #2086). Applying the registered repair: running %s, then "
        "re-stamping to %r.",
        current,
        stamp_id,
        ", ".join(apply_ids),
        stamp_id,
    )

    config = _alembic_config()
    script = ScriptDirectory.from_config(config)
    with engine.begin() as conn:
        already_repaired, deferred = _pending_repair_marker(conn)
        for rev_id in apply_ids:
            module = script.get_revision(rev_id).module
            migration_ctx = MigrationContext.configure(conn, environment_context=EnvironmentContext(config, script))
            _run_revision_skipping_existing_objects(
                migration_ctx, rev_id, _upgrade_recording_deferred_indexes(module, deferred)
            )

        repaired = [*already_repaired, current]
        conn.execute(
            sa.text(f"COMMENT ON TABLE alembic_version IS '{_pending_repair_marker_text(repaired, deferred)}'")
        )
        result = conn.execute(
            sa.text("UPDATE alembic_version SET version_num = :new WHERE version_num = :old"),
            {"new": stamp_id, "old": current},
        )
        if result.rowcount != 1:
            raise RuntimeError(
                f"Renumbered-revision repair for {current!r} applied its DDL "
                f"but could not re-stamp alembic_version to {stamp_id!r} "
                f"(matched {result.rowcount} row(s), expected exactly 1) — "
                "refusing to continue on a schema whose applied DDL and "
                "stamped revision may now disagree."
            )


@every_test_run()
def ensure_pg_at_head() -> None:
    """Bring the Postgres schema to the head Alembic revision at startup.

    Part 2 of issue #636. ``assert_pg_at_head`` turned silent
    write-breakage into a boot refusal; on deployments with no migrate
    step that refusal is a crash-loop on every release carrying a
    migration. This closes the loop — when the DB is BEHIND, apply the
    pending migrations in-process, mirroring the DuckDB ladder's
    self-migration on connect (``src/db.py``).

    Safety properties:

    - **AHEAD stays fail-closed.** A revision unknown to this image AND not
      covered by a registered repair means either an app rollback after a
      newer image migrated, or a stranded database with no repair on file
      yet; auto-rollback is never safe and an unregistered repair cannot be
      guessed, so this delegates to ``assert_pg_at_head`` and refuses to
      boot.
    - **A registered renumbering repair (issue #2086) is applied
      automatically.** When the DB's stamped revision matches a
      ``RENUMBERED_REVISION_REPAIRS`` key exactly, the repair runs (see
      ``_apply_renumbered_revision_repair``) before the normal
      behind-head upgrade, under the same advisory lock and re-check
      discipline as that upgrade. ``assert_pg_at_head`` itself never does
      this — it only names the repair.
    - **Replica-safe.** The upgrade (and any repair) runs under a
      session-scoped Postgres advisory lock (``_PG_MIGRATE_LOCK_KEY``) and
      re-checks the revision after acquiring it, so concurrent replicas
      serialize and the late acquirer no-ops instead of double-applying.
    - **Opt-out.** ``AGNES_PG_AUTO_MIGRATE=0`` restores the fail-closed
      check for pipeline-controlled deployments;
      ``AGNES_SKIP_PG_REVISION_CHECK=1`` still skips everything
      (emergency boots).
    - **Fail-closed on error.** If the upgrade itself fails (broken
      migration, missing DDL privileges), the boot aborts with the
      original remediation guidance — never serve on a half-migrated
      schema.
    """
    import logging

    logger = logging.getLogger(__name__)

    if os.environ.get(_SKIP_REVISION_CHECK_ENV) == "1":
        assert_pg_at_head()  # logs the skip warning and returns
        return
    if os.environ.get(_AUTO_MIGRATE_ENV, "1") == "0":
        assert_pg_at_head()
        _finish_pending_repair_schema_check(get_engine())
        return

    revisions = _pg_revisions()
    if revisions.unknown - RENUMBERED_REVISION_REPAIRS.keys():
        assert_pg_at_head()
        return
    engine = get_engine()
    with engine.connect() as conn:
        repair_check_pending = bool(_repairs_awaiting_schema_check(conn))
    if (
        not (revisions.current & RENUMBERED_REVISION_REPAIRS.keys())
        and (revisions.at_head or revisions.db_ahead)
        and not repair_check_pending
    ):
        assert_pg_at_head()  # no-op, or the AHEAD/STRANDED refusal
        return

    with engine.connect() as lock_conn:
        lock_conn.execute(
            sa.text("SELECT pg_advisory_lock(:key)"),
            {"key": _PG_MIGRATE_LOCK_KEY},
        )
        try:
            # Re-check under the lock — a sibling replica may have finished
            # the repair and/or upgrade while this one waited.
            revisions = _pg_revisions()
            if revisions.unknown - RENUMBERED_REVISION_REPAIRS.keys():
                assert_pg_at_head()
                return
            repairable = sorted(revisions.current & RENUMBERED_REVISION_REPAIRS.keys())
            for current in repairable:
                try:
                    _apply_renumbered_revision_repair(engine, current)
                except Exception as exc:
                    raise RuntimeError(
                        f"Automatic repair of renumbered revision {current!r} "
                        f"failed ({exc}); refusing to serve on a database "
                        "whose repair may be half-applied (issue #2086). "
                        'See docs/migrations.md -> "A database stranded by '
                        'a renumbered revision" for the manual recovery '
                        "recipe. Set AGNES_SKIP_PG_REVISION_CHECK=1 to boot "
                        "anyway (emergency only)."
                    ) from exc
            if repairable:
                # The repair re-stamped alembic_version to a real, known
                # id (the map's "stamp") — recompute so the ordinary
                # behind-head branch below picks up from there.
                revisions = _pg_revisions()

            if not revisions.at_head and not revisions.db_ahead:
                logger.warning(
                    "Postgres schema is behind the application (%s -> %s) — "
                    "auto-applying pending Alembic migrations (set %s=0 to "
                    "disable and fail closed instead; issue #636).",
                    _revisions_label(revisions.current) if revisions.current else "<never stamped>",
                    _revisions_label(revisions.heads),
                    _AUTO_MIGRATE_ENV,
                )
                from alembic import command

                cfg = _alembic_config()
                # migrations/env.py resolves the URL from cfg.attributes
                # first — pass the app-resolved URL explicitly so overlay
                # (instance.yaml) deployments work without DATABASE_URL in
                # the environment, and keep env.py's hands off the app's
                # already-configured logging.
                cfg.attributes["sqlalchemy.url"] = _resolve_url()
                cfg.attributes["configure_logger"] = False
                try:
                    command.upgrade(cfg, "heads")
                except Exception as exc:
                    raise RuntimeError(
                        "Automatic Alembic upgrade to head failed "
                        f"({exc}); refusing to serve on a half-migrated "
                        "schema (issue #636). Apply the migrations "
                        "manually:\n"
                        "  - one-shot:  python -m app.db_migrate\n"
                        "  - compose:   docker compose -f "
                        "docker-compose.postgres.yml run --rm migrate\n"
                        "Set AGNES_SKIP_PG_REVISION_CHECK=1 to boot anyway "
                        "(emergency only)."
                    ) from exc
                logger.warning("Postgres schema auto-migrated to head %s.", _revisions_label(revisions.heads))
            _finish_pending_repair_schema_check(engine)
        finally:
            lock_conn.execute(
                sa.text("SELECT pg_advisory_unlock(:key)"),
                {"key": _PG_MIGRATE_LOCK_KEY},
            )

    assert_pg_at_head()


def dispose_engine() -> None:
    """Dispose the singleton engine + clear the cache.

    Next ``get_engine()`` call will re-resolve the URL and rebuild the
    engine. Called by ``POST /api/admin/db/migrate`` after a successful
    backend flip to make new repository operations land on the new
    backend without an app restart (though the app DOES restart on
    most migrations — this is a defence-in-depth runtime path).
    """
    global _engine, _session_factory
    with _lock:
        if _engine is not None:
            _engine.dispose()
            _engine = None
        _session_factory = None


@contextlib.contextmanager
def get_session() -> Iterator[Session]:
    """Yield a Session bound to the singleton engine.

    Commits or rolls back at exit; the session is always closed. Use
    this when you need transactional repository work.
    """
    get_engine()
    assert _session_factory is not None
    session = _session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def dispose() -> None:
    """Drop the singleton engine and clear the session factory.

    Call between test runs or after a config reload. Production code
    does NOT call this on normal request paths — it's reserved for
    explicit lifecycle events.
    """
    global _engine, _session_factory
    with _lock:
        if _engine is not None:
            _engine.dispose()
        _engine = None
        _session_factory = None


#: Session-scoped PG advisory lock id for the startup seed block —
#: "AGNS" packed as an int, distinct from ``_PG_MIGRATE_LOCK_KEY``.
_SEED_LEASE_ID = 0x41474E53


def _lease_use_pg() -> bool:
    from src.repositories import use_pg

    return use_pg()


@contextlib.contextmanager
def seed_lease() -> Iterator[None]:
    """Serialize the startup seed block across concurrently-booting replicas.

    Several replicas can reach the lifespan's seed block at once on a
    Postgres backend (e.g. a rolling deploy or a cold multi-replica
    boot). The seeds themselves are idempotent, but running them
    unserialized invites duplicate-insert races on tables without a
    unique constraint to lean on. This wraps the block in a session-scoped
    Postgres advisory lock: losers block until the winner finishes, then
    run the (idempotent) seeds themselves rather than skipping them —
    correctness over throughput, and startup-only so the extra latency
    is a one-time cost.

    No-op on the DuckDB backend — Task 2's startup guard already
    restricts DuckDB app-state to a single process, so there is nothing
    to serialize.

    ``pg_advisory_lock``/``pg_advisory_unlock`` are *session*-scoped, not
    transaction-scoped — the lock lives as long as the connection, not the
    transaction wrapping the call that took it. So each is followed by an
    explicit ``commit()``: under SQLAlchemy 2.x "commit as you go" the first
    ``execute()`` on a fresh connection auto-begins a transaction, and
    without the commit that transaction (and the snapshot it pins via
    ``pg_stat_activity.backend_xmin``) would stay open for the entire
    guarded block — blocking autovacuum database-wide from reclaiming any
    row version created while the lease was held, no matter how long that
    is. The mutual exclusion itself is unaffected: the lock is not released
    by the commit, only the transaction is.
    """
    if not _lease_use_pg():
        yield
        return
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(sa.text("SELECT pg_advisory_lock(:key)"), {"key": _SEED_LEASE_ID})
        conn.commit()
        try:
            yield
        finally:
            conn.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": _SEED_LEASE_ID})
            conn.commit()


#: Session-scoped PG advisory lock id for the orchestrator rebuild critical
#: section — "AGNT" packed as an int, distinct from ``_SEED_LEASE_ID`` and
#: ``_PG_MIGRATE_LOCK_KEY``.
_REBUILD_LEASE_ID = 0x41474E54


@contextlib.contextmanager
def rebuild_lease() -> Iterator[None]:
    """Serialize ``SyncOrchestrator.rebuild()``/``rebuild_source()`` across processes.

    In a role-split topology (a dedicated ``api`` process handling
    ``/api/sync/trigger`` + the Jira webhook, and a separate ``worker``
    process running enqueued jobs) both processes can independently reach
    the orchestrator's rebuild critical section. ``SyncOrchestrator``'s
    ``_rebuild_lock`` (a ``threading.Lock``) only serializes rebuilds
    *within* one process — it is invisible across processes — so a
    job-triggered rebuild in the worker and an HTTP-triggered rebuild in
    the api process can concurrently ATTACH/swap ``analytics.duckdb``,
    which is the known DuckDB corruption class this repo guards against
    elsewhere (see ``docs/architecture.md``).

    This wraps the rebuild critical section in a session-scoped Postgres
    advisory lock, blocking (not failing) until the current holder
    finishes, so the caller can just wait its turn: the in-process
    ``_rebuild_lock`` still runs first (cheap, avoids reaching Postgres
    when nothing outside this process can contend), and this lease adds
    the cross-process guarantee.

    No-op on the DuckDB backend — DuckDB app-state deployments are
    single-process (Task 2's startup guard), so there is no second
    process to serialize against.

    ``pg_advisory_lock``/``pg_advisory_unlock`` are *session*-scoped, not
    transaction-scoped — the lock lives as long as the connection, not the
    transaction wrapping the call that took it. So each is followed by an
    explicit ``commit()``: under SQLAlchemy 2.x "commit as you go" the first
    ``execute()`` on a fresh connection auto-begins a transaction, and
    without the commit that transaction (and the snapshot it pins via
    ``pg_stat_activity.backend_xmin``) would stay open for the entire
    guarded rebuild — blocking autovacuum database-wide from reclaiming any
    row version created while the lease was held. Mutual exclusion is
    unaffected: the lock is not released by the commit, only the
    transaction is.
    """
    if not _lease_use_pg():
        yield
        return
    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(sa.text("SELECT pg_advisory_lock(:key)"), {"key": _REBUILD_LEASE_ID})
        conn.commit()
        try:
            yield
        finally:
            conn.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": _REBUILD_LEASE_ID})
            conn.commit()


#: Session-scoped PG advisory lock id for the knowledge-packaging worker job
#: handler — "AGNV" packed as an int, distinct from every lease id above.
_KNOWLEDGE_PACKAGING_LEASE_ID = 0x41474E56


@contextlib.contextmanager
def knowledge_packaging_lease() -> Iterator[bool]:
    """Non-blocking, session-scoped Postgres advisory lock guarding the
    ``knowledge-packaging`` worker job handler (TCRD-296 synthesis C.15).

    Belt-and-braces on top of the primary safeguard, which is the job
    queue's own idempotency-keyed enqueue (``jobs_repo().enqueue(...,
    idempotency_key="knowledge-packaging")`` — see
    ``app/api/admin.py::run_knowledge_packaging``): that dedupe already
    prevents a SECOND ``knowledge-packaging`` job row from ever being
    queued while one is ``'queued'``/``'running'``. This lock instead
    guards the narrower gap dedup doesn't cover — e.g. a stray manual
    enqueue via ``POST /api/jobs`` (no idempotency key required there), or
    two worker replicas' lane slots racing to claim two DIFFERENT job rows
    that both ended up runnable. ``pg_try_advisory_lock`` (non-blocking, not
    ``pg_advisory_lock``): a second concurrent handler should skip
    immediately and let the first run finish, not queue up behind it and
    then redo work the first run already covers.

    Yields ``True`` when the lock was acquired (caller should run its
    packaging pass) or ``False`` when another run already holds it (caller
    should skip, not wait). No-op (always yields ``True``) on the DuckDB
    backend — DuckDB app-state deployments are single-process already
    (Task 2's startup guard), so there is no second process to race.

    ``pg_try_advisory_lock``/``pg_advisory_unlock`` are *session*-scoped,
    not transaction-scoped — the lock lives as long as the connection, not
    the transaction wrapping the call that took it. So the acquisition is
    followed by an explicit ``commit()``: under SQLAlchemy 2.x "commit as
    you go" the first ``execute()`` on a fresh connection auto-begins a
    transaction, and without the commit that transaction (and the snapshot
    it pins via ``pg_stat_activity.backend_xmin``) would stay open for the
    entire packaging run — hours, in practice — blocking autovacuum
    database-wide from reclaiming any row version created while the lease
    was held. Mutual exclusion is unaffected: the lock is not released by
    the commit, only the transaction is.
    """
    if not _lease_use_pg():
        yield True
        return
    engine = get_engine()
    with engine.connect() as conn:
        acquired = bool(
            conn.execute(sa.text("SELECT pg_try_advisory_lock(:key)"), {"key": _KNOWLEDGE_PACKAGING_LEASE_ID}).scalar()
        )
        conn.commit()
        try:
            yield acquired
        finally:
            if acquired:
                conn.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": _KNOWLEDGE_PACKAGING_LEASE_ID})
                conn.commit()


#: Session-scoped PG advisory lock id for the conversation-export worker job
#: handler — "AGNU" packed as an int, distinct from every lease id above.
_CONVERSATION_EXPORT_LEASE_ID = 0x41474E55


@contextlib.contextmanager
def conversation_export_lease() -> Iterator[bool]:
    """Non-blocking, session-scoped Postgres advisory lock guarding the
    ``conversation-export`` worker job handler (design 2026-09-08 §3.12,
    Task 11) — the exact same belt-and-braces shape as
    :func:`knowledge_packaging_lease` above, for the exact same reason.

    Belt-and-braces on top of the primary safeguard, which is the job
    queue's own idempotency-keyed enqueue (``jobs_repo().enqueue(...,
    idempotency_key="conversation-export")`` — see
    ``services/scheduler/__main__.py``): that dedupe already prevents a
    SECOND ``conversation-export`` job row from ever being queued while one
    is ``'queued'``/``'running'``. This lock instead guards the narrower gap
    dedup doesn't cover — a stray manual enqueue via ``POST /api/jobs``, or
    two worker replicas' lane slots racing to claim two DIFFERENT job rows
    that both ended up runnable. Without it, two concurrent runs could each
    read the SAME watermark, send an overlapping batch to the destination
    endpoint, and then race to advance the watermark — harmless for an
    idempotent receiver, but needless duplicate egress and audit noise for
    everyone else.

    Yields ``True`` when the lock was acquired (caller should run its
    export pass) or ``False`` when another run already holds it (caller
    should skip, not wait). No-op (always yields ``True``) on the DuckDB
    backend — a ``conversation-export`` job never actually reaches this far
    there anyway, since the handler resolves ``llm_calls_repo()`` (PG-only)
    first and swallows the resulting ``RequiresPostgresBackend``.

    See :func:`knowledge_packaging_lease`'s docstring for why the
    acquisition is followed by an explicit ``commit()`` (session-scoped, not
    transaction-scoped locks under SQLAlchemy 2.x "commit as you go").
    """
    if not _lease_use_pg():
        yield True
        return
    engine = get_engine()
    with engine.connect() as conn:
        acquired = bool(
            conn.execute(sa.text("SELECT pg_try_advisory_lock(:key)"), {"key": _CONVERSATION_EXPORT_LEASE_ID}).scalar()
        )
        conn.commit()
        try:
            yield acquired
        finally:
            if acquired:
                conn.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": _CONVERSATION_EXPORT_LEASE_ID})
                conn.commit()


_SEMANTIC_MODEL_APPLY_LEASE_NAMESPACE = 0x41474E58

_semantic_model_apply_local_locks: dict[str, list] = {}

_semantic_model_apply_local_locks_guard = threading.Lock()


_semantic_model_apply_connection_slots: threading.BoundedSemaphore | None = None


class SemanticModelApplyLeaseBusy(TimeoutError):
    pass


class SemanticModelApplyLeaseUnavailable(ConnectionError):
    pass


def _semantic_model_apply_slots() -> threading.BoundedSemaphore:
    global _semantic_model_apply_connection_slots
    with _semantic_model_apply_local_locks_guard:
        if _semantic_model_apply_connection_slots is None:
            pool_size, max_overflow, _ = _resolve_pool_settings()
            _semantic_model_apply_connection_slots = threading.BoundedSemaphore(max(pool_size + max_overflow, 1))
        return _semantic_model_apply_connection_slots


def _remaining_seconds(deadline: float) -> float:
    return max(deadline - time.monotonic(), 0)


@contextlib.contextmanager
def _semantic_model_apply_local_lock(slug: str, wait_seconds: float) -> Iterator[None]:
    with _semantic_model_apply_local_locks_guard:
        entry = _semantic_model_apply_local_locks.setdefault(slug, [threading.Lock(), 0])
        entry[1] += 1
    try:
        if not entry[0].acquire(timeout=max(wait_seconds, 0)):
            raise SemanticModelApplyLeaseBusy(f"another apply of semantic model '{slug}' holds the lease")
        try:
            yield
        finally:
            entry[0].release()
    finally:
        with _semantic_model_apply_local_locks_guard:
            entry[1] -= 1
            if entry[1] == 0:
                del _semantic_model_apply_local_locks[slug]


@contextlib.contextmanager
def semantic_model_apply_lease(slug: str) -> Iterator[None]:
    wait_seconds = _resolve_pool_settings()[2]
    deadline = time.monotonic() + wait_seconds
    with _semantic_model_apply_local_lock(slug, wait_seconds):
        if not _lease_use_pg():
            yield
            return
        slots = _semantic_model_apply_slots()
        if not slots.acquire(timeout=_remaining_seconds(deadline)):
            raise SemanticModelApplyLeaseUnavailable(
                f"no lease connection is free for semantic model '{slug}'; too many applies are running"
            )
        try:
            lease_engine = create_pg_engine(
                get_engine().url,
                poolclass=sa.pool.NullPool,
                connect_args={"connect_timeout": max(int(_remaining_seconds(deadline)), 1)},
            )
            try:
                yield from _hold_semantic_model_apply_lease(lease_engine, slug, deadline, wait_seconds)
            finally:
                lease_engine.dispose()
        finally:
            slots.release()


def _hold_semantic_model_apply_lease(
    lease_engine: sa.Engine, slug: str, deadline: float, wait_seconds: float
) -> Iterator[None]:
    try:
        conn = lease_engine.connect()
    except sa.exc.DBAPIError as exc:
        raise SemanticModelApplyLeaseUnavailable(
            f"could not open a lease connection for semantic model '{slug}'"
        ) from exc
    with conn:
        if wait_seconds > 0 and _remaining_seconds(deadline) == 0:
            raise SemanticModelApplyLeaseUnavailable(
                f"opening a lease connection for semantic model '{slug}' used up the wait budget"
            )
        try:
            conn.exec_driver_sql(f"SET lock_timeout = {max(int(_remaining_seconds(deadline) * 1000), 1)}")
            conn.execute(
                sa.text("SELECT pg_advisory_lock(:ns, hashtext(:slug))"),
                {"ns": _SEMANTIC_MODEL_APPLY_LEASE_NAMESPACE, "slug": slug},
            )
            conn.commit()
        except sa.exc.DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == "55P03":
                raise SemanticModelApplyLeaseBusy(f"another apply of semantic model '{slug}' holds the lease") from None
            raise SemanticModelApplyLeaseUnavailable(f"could not take the lease for semantic model '{slug}'") from exc
        yield


_BIGQUERY_ENFORCEMENT_LEASE_ID = 0x41474E57

_BIGQUERY_ENFORCEMENT_LEASE_WAIT_SECONDS = 15.0

_BIGQUERY_ENFORCEMENT_LEASE_POLL_SECONDS = 0.1


class BigQueryEnforcementLeaseBusy(TimeoutError):
    pass


@contextlib.contextmanager
def bigquery_enforcement_lease() -> Iterator[None]:
    if not _lease_use_pg():
        yield
        return
    engine = get_engine()
    with engine.connect() as conn:
        deadline = time.monotonic() + _BIGQUERY_ENFORCEMENT_LEASE_WAIT_SECONDS
        while not conn.execute(
            sa.text("SELECT pg_try_advisory_lock(:key)"), {"key": _BIGQUERY_ENFORCEMENT_LEASE_ID}
        ).scalar():
            conn.commit()
            if time.monotonic() >= deadline:
                raise BigQueryEnforcementLeaseBusy("another BigQuery enforcement change holds the lease")
            time.sleep(_BIGQUERY_ENFORCEMENT_LEASE_POLL_SECONDS)
        conn.commit()
        try:
            yield
        finally:
            conn.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": _BIGQUERY_ENFORCEMENT_LEASE_ID})
            conn.commit()
