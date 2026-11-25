from __future__ import annotations

import contextvars
from contextvars import ContextVar, Token
from typing import Any, Callable, Optional, TypeVar

T = TypeVar("T")

_closed_subject: ContextVar[Optional[str]] = ContextVar("agnes_admin_gate_closed_subject", default=None)
_capped_subjects: ContextVar[Optional[set[str]]] = ContextVar("agnes_admin_gate_capped_subjects", default=None)


def close_for_request(subject_user_id: str) -> Token:
    return _closed_subject.set(subject_user_id)


def reset_for_request(token: Token) -> None:
    _closed_subject.reset(token)


def is_admin_closed_subject(subject_user_id: Optional[str]) -> bool:
    closed = _closed_subject.get()
    if closed is None:
        return False
    return subject_user_id is None or str(subject_user_id) == closed


def open_capped_for_request() -> Token:
    return _capped_subjects.set(set())


def reset_capped_for_request(token: Token) -> None:
    _capped_subjects.reset(token)


def cap_subject(subject_user_id: str) -> None:
    capped = _capped_subjects.get()
    if capped is None:
        raise RuntimeError("cap_subject needs a request opened with open_capped_for_request")
    capped.add(str(subject_user_id))


def is_admin_capped_subject(subject_user_id: Optional[str]) -> bool:
    capped = _capped_subjects.get()
    return capped is not None and subject_user_id is not None and str(subject_user_id) in capped


def run_with_gate_state(closed_subject_user_id: Optional[str], fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    context = contextvars.copy_context()

    def isolated() -> T:
        _closed_subject.set(closed_subject_user_id)
        return fn(*args, **kwargs)

    return context.run(isolated)
