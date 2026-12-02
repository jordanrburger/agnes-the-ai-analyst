from __future__ import annotations

from sqlalchemy.exc import IntegrityError

CONFLICT_SQLSTATES = frozenset({"23505", "23P01"})


class AccountChangeRefused(Exception):
    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def is_conflict(error: IntegrityError) -> bool:
    return getattr(error.orig, "sqlstate", None) in CONFLICT_SQLSTATES
