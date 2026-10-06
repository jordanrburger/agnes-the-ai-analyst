from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Optional

_closed_subject: ContextVar[Optional[str]] = ContextVar("agnes_admin_gate_closed_subject", default=None)


def close_for_request(subject_user_id: str) -> Token:
    return _closed_subject.set(subject_user_id)


def reset_for_request(token: Token) -> None:
    _closed_subject.reset(token)


def is_admin_closed_subject(subject_user_id: Optional[str]) -> bool:
    closed = _closed_subject.get()
    if closed is None:
        return False
    return subject_user_id is None or str(subject_user_id) == closed
