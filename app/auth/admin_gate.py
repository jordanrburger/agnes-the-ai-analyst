from __future__ import annotations

import contextvars
from collections.abc import Callable
from contextvars import ContextVar, Token
from typing import Any, TypeVar

T = TypeVar("T")

_closed_subject: ContextVar[str | None] = ContextVar("agnes_admin_gate_closed_subject", default=None)


def close_for_request(subject_user_id: str) -> Token:
    return _closed_subject.set(subject_user_id)


def reset_for_request(token: Token) -> None:
    _closed_subject.reset(token)


def is_admin_closed_subject(subject_user_id: str | None) -> bool:
    closed = _closed_subject.get()
    if closed is None:
        return False
    return subject_user_id is None or str(subject_user_id) == closed


def run_with_gate_state(closed_subject_user_id: str | None, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    context = contextvars.copy_context()

    def isolated() -> T:
        _closed_subject.set(closed_subject_user_id)
        return fn(*args, **kwargs)

    return context.run(isolated)
