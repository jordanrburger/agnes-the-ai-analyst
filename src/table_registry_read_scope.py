from __future__ import annotations

import contextvars
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any

_MEMOIZED_READS = frozenset(
    {
        "list_all",
        "list_by_source",
        "list_local",
        "find_by_bq_path",
        "count_non_internal",
    }
)

_scope: contextvars.ContextVar[dict[Any, Any] | None] = contextvars.ContextVar(
    "table_registry_read_scope", default=None
)


@contextmanager
def _scoped(memo: dict[Any, Any] | None) -> Iterator[None]:
    token = _scope.set(memo)
    try:
        yield
    finally:
        _scope.reset(token)


def table_registry_read_scope() -> AbstractContextManager[None]:
    return _scoped({})


def table_registry_fresh_reads() -> AbstractContextManager[None]:
    return _scoped(None)


def ensure_table_registry_read_scope() -> AbstractContextManager[None]:
    memo = _scope.get()
    return _scoped({} if memo is None else memo)


def within_read_scope(repo: Any) -> Any:
    memo = _scope.get()
    return repo if memo is None else _MemoizedRegistry(repo, memo)


def unscoped(repo: Any) -> Any:
    return repo._repo if isinstance(repo, _MemoizedRegistry) else repo


def _copied(value: Any) -> Any:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, list):
        return [dict(item) if isinstance(item, dict) else item for item in value]
    return value


class _MemoizedRegistry:
    def __init__(self, repo: Any, memo: dict[Any, Any]) -> None:
        self._repo = repo
        self._memo = memo

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._repo, name)
        if not callable(attr):
            return attr
        if name in _MEMOIZED_READS:
            return self._memoized(name, attr)

        def invalidating(*args: Any, **kwargs: Any) -> Any:
            self._memo.clear()
            return attr(*args, **kwargs)

        return invalidating

    def _rows(self) -> list[dict[str, Any]]:
        key = ("list_all", (), ())
        if key not in self._memo:
            self._memo[key] = self._repo.list_all()
        return self._memo[key]

    def get(self, table_id: Any) -> dict[str, Any] | None:
        return next((dict(row) for row in self._rows() if row.get("id") == table_id), None)

    def get_by_name(self, name: Any) -> dict[str, Any] | None:
        return next((dict(row) for row in self._rows() if row.get("name") == name), None)

    def list_name_index(self) -> list[tuple[Any, Any]]:
        return [(row.get("id"), row.get("name")) for row in self._rows()]

    def _memoized(self, name: str, method: Any) -> Any:
        def read(*args: Any, **kwargs: Any) -> Any:
            key = (name, args, tuple(sorted(kwargs.items())))
            try:
                cached = key in self._memo
            except TypeError:
                return method(*args, **kwargs)
            if not cached:
                self._memo[key] = method(*args, **kwargs)
            return _copied(self._memo[key])

        return read
