from __future__ import annotations

import copy
import logging
import threading
import time
from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, TypeVar

from src.request_memo import _NO_REPOSITORY, _repository_key

T = TypeVar("T")

log = logging.getLogger(__name__)

MAX_AGE_S = 600.0
SHARED = object()
UNLISTED = object()


class RefreshAuthCache:
    def __init__(self, principal: str, max_age_s: float = MAX_AGE_S) -> None:
        self.principal = principal
        self._deadline = time.monotonic() + max_age_s
        self._lock = threading.Lock()
        self._values: dict[Hashable, Any] = {}
        self._schemas: dict[Hashable, dict[str, Any]] = {}
        self._closed = False

    def _live(self) -> bool:
        if self._closed:
            return False
        if time.monotonic() >= self._deadline:
            self._closed = True
            self._values.clear()
            self._schemas.clear()
            return False
        return True

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._values.clear()
            self._schemas.clear()

    def tool_schema(self, namespace: Hashable, name: str) -> Any:
        with self._lock:
            if not self._live():
                return UNLISTED
            listed = self._schemas.get(namespace)
            if listed is None or name not in listed:
                return UNLISTED
            return copy.deepcopy(listed[name])

    def publish_tool_schemas(self, namespace: Hashable, schemas: dict[str, Any]) -> None:
        held = copy.deepcopy(schemas)
        with self._lock:
            if self._live():
                self._schemas[namespace] = held

    def lookup(self, key: Hashable, compute: Callable[[], T]) -> T:
        with self._lock:
            if not self._live():
                live = False
            elif key in self._values:
                found: T = copy.deepcopy(self._values[key])
                return found
            else:
                live = True
        value = compute()
        if not live:
            return value
        held = copy.deepcopy(value)
        with self._lock:
            if self._live() and key not in self._values:
                self._values[key] = held
        return value


_store: ContextVar[RefreshAuthCache | None] = ContextVar("refresh_auth_cache", default=None)
_bypass: ContextVar[bool] = ContextVar("refresh_auth_cache_bypass", default=False)


def _principal(viewer: Any) -> str | None:
    from src.source_access.principal import is_view_as, resolve_passthrough_human
    from src.source_access.refusals import SourceAccessRefusal

    if not isinstance(viewer, dict) or not viewer.get("id") or is_view_as(viewer):
        return None
    user_id = str(viewer["id"])
    try:
        human = resolve_passthrough_human(viewer)
    except SourceAccessRefusal:
        return None
    except Exception:
        log.warning("refresh authorization cache: could not resolve the reader, reading fresh", exc_info=True)
        return None
    return user_id if human.user_id == user_id else None


@contextmanager
def refresh_scope(viewer: Any) -> Iterator[None]:
    current = _store.get()
    principal = _principal(viewer)
    if current is not None and current.principal == principal:
        yield
        return
    store = RefreshAuthCache(principal) if principal is not None else None
    token = _store.set(store)
    try:
        yield
    finally:
        if store is not None:
            store.close()
        _store.reset(token)


@contextmanager
def without_refresh_cache() -> Iterator[None]:
    token = _bypass.set(True)
    try:
        yield
    finally:
        _bypass.reset(token)


def _schema_store(namespace: Hashable) -> RefreshAuthCache | None:
    store = _store.get()
    if store is None or _bypass.get() or namespace is None:
        return None
    try:
        hash(namespace)
    except TypeError:
        return None
    return store


def tool_schemas_cached(namespace: Hashable) -> bool:
    return _schema_store(namespace) is not None


def cached_tool_schema(namespace: Hashable, name: str) -> Any:
    store = _schema_store(namespace)
    return UNLISTED if store is None else store.tool_schema(namespace, name)


def publish_tool_schemas(namespace: Hashable, schemas: dict[str, Any]) -> None:
    store = _schema_store(namespace)
    if store is not None:
        store.publish_tool_schemas(namespace, schemas)


def refresh_cached(
    key: Hashable, compute: Callable[[], T], *, principal: object = SHARED, on: object = _NO_REPOSITORY
) -> T:
    store = _store.get()
    if store is None or _bypass.get():
        return compute()
    if principal is not SHARED and principal != store.principal:
        return compute()
    keyed = _repository_key(("refresh_auth", key), on)
    if keyed is None:
        return compute()
    try:
        hash(keyed)
    except TypeError:
        return compute()
    return store.lookup(keyed, compute)


def user_row(repo: Any, user_id: str) -> Any:
    return refresh_cached(("users.get_by_id", user_id), lambda: repo.get_by_id(user_id), principal=user_id, on=repo)


def group_by_name(repo: Any, name: str) -> Any:
    return refresh_cached(("user_groups.get_by_name", name), lambda: repo.get_by_name(name), on=repo)


def group_ids(repo: Any, user_id: str) -> set[str]:
    return refresh_cached(
        ("user_group_members.list_groups_for_user", user_id),
        lambda: set(repo.list_groups_for_user(user_id)),
        principal=user_id,
        on=repo,
    )


def group_meta(repo: Any, user_id: str) -> Any:
    return refresh_cached(
        ("user_group_members.list_groups_with_meta_for_user", user_id),
        lambda: repo.list_groups_with_meta_for_user(user_id),
        principal=user_id,
        on=repo,
    )


def mcp_source(repo: Any, source_id: Any) -> Any:
    return refresh_cached(("mcp_sources.get", source_id), lambda: repo.get(source_id), on=repo)


def mcp_source_by_name(repo: Any, name: Any) -> Any:
    return refresh_cached(("mcp_sources.get_by_name", name), lambda: repo.get_by_name(name), on=repo)


def tool(repo: Any, tool_id: Any) -> Any:
    return refresh_cached(("tool_registry.get", tool_id), lambda: repo.get(tool_id), on=repo)


def tools_named(repo: Any, source_id: Any, tool_name: Any) -> Any:
    return refresh_cached(
        ("tool_registry.list_named", source_id, tool_name), lambda: repo.list_named(source_id, tool_name), on=repo
    )


def tools_for_source(repo: Any, source_id: Any) -> Any:
    return refresh_cached(
        ("tool_registry.list_for_source", source_id), lambda: repo.list_for_source(source_id), on=repo
    )


def reader_stack_tables(user: Any, conn: Any, compute: Callable[[], list[str]]) -> list[str]:
    if _store.get() is None or _bypass.get() or not isinstance(user, dict):
        return compute()
    user_id = str(user.get("id") or "")
    if not user_id or _principal(user) != user_id:
        return compute()
    from app.auth.elevation import admin_reach, elevation_paused
    from app.auth.super_admin import user_reaches_private_content
    from app.instance_config import get_stack_auto_membership
    from src.rbac import _credential_surface

    key = (
        "rbac.stack_table_ids",
        user_id,
        _credential_surface(user),
        elevation_paused(user_id),
        admin_reach(user_id, conn),
        user_reaches_private_content(user_id, conn),
        get_stack_auto_membership(),
    )
    return refresh_cached(key, compute, principal=user_id, on=_NO_REPOSITORY if conn is None else conn)
