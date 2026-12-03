from __future__ import annotations

import contextlib
import contextvars
import functools
from collections.abc import Callable, Iterator
from typing import Any, TypeVar

LEDGER_PREFIXES = ("artdata:", "artvr-ledger:", "artvr-r:", "artcert:", "artfetch:")
UNATTRIBUTED = "unattributed"

_ATTRIBUTED: contextvars.ContextVar[str | None] = contextvars.ContextVar("artifact_ledger_consumer", default=None)

F = TypeVar("F", bound=Callable[..., Any])


class CountedCache:
    def __init__(self, inner: Any, consumer: str = UNATTRIBUTED) -> None:
        self._inner = inner
        self.consumer = consumer

    def kv_get(self, key: str) -> Any:
        self._count(key, "read")
        return self._inner.kv_get(key)

    def kv_get_many(self, keys: list[str]) -> list[Any]:
        for key in keys:
            self._count(key, "read")
        return self._inner.kv_get_many(keys)

    def kv_set(self, key: str, value: str, **kwargs: Any) -> Any:
        self._count(key, "write")
        return self._inner.kv_set(key, value, **kwargs)

    def kv_delete(self, key: str) -> Any:
        self._count(key, "write")
        return self._inner.kv_delete(key)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def _count(self, key: str, op: str) -> None:
        if str(key).startswith(LEDGER_PREFIXES):
            from app.observability.metrics import record_artifact_viewer_ledger_access

            record_artifact_viewer_ledger_access(_ATTRIBUTED.get() or self.consumer, op)


def counted(cache: Any, consumer: str = UNATTRIBUTED) -> CountedCache:
    return CountedCache(cache, consumer)


@contextlib.contextmanager
def attributed(consumer: str) -> Iterator[None]:
    token = _ATTRIBUTED.set(consumer)
    try:
        yield
    finally:
        _ATTRIBUTED.reset(token)


def attributed_to(consumer: str) -> Callable[[F], F]:
    def decorate(fn: F) -> F:
        @functools.wraps(fn)
        def run(*args: Any, **kwargs: Any) -> Any:
            with attributed(consumer):
                return fn(*args, **kwargs)

        return run  # type: ignore[return-value]

    return decorate


def attribute(live: Any, consumer: str) -> Any:
    cache = getattr(live, "cache", None)
    if isinstance(cache, CountedCache):
        cache.consumer = consumer
    return live
