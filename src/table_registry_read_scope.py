from __future__ import annotations

import contextvars
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

_MEMOIZED_READS = frozenset(
    {
        "get",
        "get_by_name",
        "list_all",
        "list_name_index",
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
def table_registry_read_scope() -> Iterator[None]:
    token = _scope.set({})
    try:
        yield
    finally:
        _scope.reset(token)


def within_read_scope(repo: Any) -> Any:
    memo = _scope.get()
    return repo if memo is None else _MemoizedRegistry(repo, memo)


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
