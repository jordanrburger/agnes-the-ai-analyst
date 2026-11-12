from __future__ import annotations

from dataclasses import dataclass

SWITCH = "issue_duplicates"
MOVE_DUPLICATE = "duplicate"
MAX_DUPLICATE_REASON_CHARS = 700
MOVE_DUPLICATE_RECEIVED = "duplicate_received"

REFUSED_SAME_REPORT = "same_report"
REFUSED_ORIGINAL_IS_DUPLICATE = "original_is_duplicate"
REFUSED_ORIGINAL_RESOLVED = "original_resolved"
REFUSED_HAS_DUPLICATES = "has_duplicates"
SKIPPED_LIMIT = "limit"
SKIPPED_NO_ACCESS = "no_access"


def duplicates_on() -> bool:
    from app.switches import switch_value
    from src.issue_participants import participants_on

    return bool(switch_value(SWITCH)) and participants_on()


def resolution_note(original_number: int) -> str:
    return f"Tracked in #{original_number}."


def duplicate_withdraw_reason(original_number: int, original_key: str | None, reason: str | None) -> str:
    key = "" if original_key is None else f" ({original_key})"
    return f"Duplicate of #{original_number}{key}: {reason or ''}"


@dataclass(frozen=True)
class LeftOut:
    user_id: str
    email: str | None
    reason: str


@dataclass(frozen=True)
class MarkedDuplicate:
    version: int
    withdrawn_key: str | None = None
    added: tuple[str, ...] = ()
    left_out: tuple[LeftOut, ...] = ()


class DuplicateRefused(Exception):
    def __init__(self, code: str, *, original_number: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.original_number = original_number
