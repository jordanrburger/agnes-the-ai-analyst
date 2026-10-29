from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from src.request_memo import request_memo, without_request_memo
from src.table_registry_read_scope import table_registry_fresh_reads, table_registry_read_scope


def read_once_per_request(fn: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(fn)
    def scoped(*args: Any, **kwargs: Any) -> Any:
        with request_memo(), table_registry_read_scope():
            return fn(*args, **kwargs)

    return scoped


def read_fresh(fn: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(fn)
    def fresh(*args: Any, **kwargs: Any) -> Any:
        with without_request_memo(), table_registry_fresh_reads():
            return fn(*args, **kwargs)

    return fresh
