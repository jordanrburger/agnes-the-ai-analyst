from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

from app.instance_config import get_value
from src.voice.enrolment import normalize_e164

EXTENSION_DIGITS = 4
GATHER_TIMEOUT_S = 7
ROUTING_MAX_SECONDS = 120
MAX_WRONG_CODES_PER_CALL = 3
MAX_WRONG_CODES_PER_CALLER_HOUR = 10
MAX_WRONG_CODES_PER_INSTANCE_HOUR = 200
MAX_WRONG_PINS_PER_CALL = 3
MAX_WRONG_PINS_PER_DAY = 10
PIN_PATTERN = r"^[0-9]{4,6}$"
DIAL_PAUSE = ",,"
KIND_EXTENSION = "extension"
KIND_PIN = "pin"
_EXTENSION = re.compile(r"[0-9]{4}")
_PIN = re.compile(PIN_PATTERN)
_HASHER = PasswordHasher()


class PinInvalid(ValueError):
    pass


@dataclass(frozen=True)
class PinStatus:
    is_set: bool
    locked: bool
    updated_at: datetime | None


def switchboard_number() -> str | None:
    raw = get_value("voice", "switchboard_number", default="")
    try:
        return normalize_e164(str(raw or ""))
    except ValueError:
        return None


def dial_string(switchboard: str | None, extension: int | None) -> str | None:
    if not switchboard or extension is None:
        return None
    return f"{switchboard}{DIAL_PAUSE}{extension}"


def parse_extension(digits: str) -> int | None:
    return int(digits) if _EXTENSION.fullmatch(digits or "") else None


def hash_pin(pin: str) -> str:
    if not _PIN.fullmatch(pin or ""):
        raise PinInvalid("invalid_phone_pin")
    return _HASHER.hash(pin)


def verify_pin(pin_hash: str, pin: str) -> bool:
    if not _PIN.fullmatch(pin or ""):
        return False
    try:
        return _HASHER.verify(pin_hash, pin)
    except (Argon2Error, InvalidHashError):
        return False


def pin_status(row: dict[str, Any] | None) -> PinStatus:
    if row is None:
        return PinStatus(is_set=False, locked=False, updated_at=None)
    return PinStatus(is_set=True, locked=row.get("locked_at") is not None, updated_at=row.get("updated_at"))


def _repos() -> tuple[Any, Any]:
    from src.repositories import user_phone_pins_repo, voice_dtmf_failures_repo

    return user_phone_pins_repo(), voice_dtmf_failures_repo()


def extension_limit_reached(call_sid: str, caller: str | None, now: datetime) -> bool:
    _, failures = _repos()
    hour_ago = now - timedelta(hours=1)
    if failures.count_for_call(call_sid, KIND_EXTENSION) >= MAX_WRONG_CODES_PER_CALL:
        return True
    if caller and failures.count_for_caller_since(caller, KIND_EXTENSION, hour_ago) >= MAX_WRONG_CODES_PER_CALLER_HOUR:
        return True
    return failures.count_since(KIND_EXTENSION, hour_ago) >= MAX_WRONG_CODES_PER_INSTANCE_HOUR


def record_wrong_extension(*, call_sid: str, seq: int, caller: str | None, user_id: str | None) -> None:
    _, failures = _repos()
    failures.record(
        call_sid=call_sid, kind=KIND_EXTENSION, seq=seq, caller_number=caller, user_id=user_id, agent_id=None
    )


def record_wrong_pin(
    *, call_sid: str, seq: int, caller: str | None, user_id: str, agent_id: str, pin_row: dict[str, Any]
) -> str | None:
    pins, failures = _repos()
    failures.record(call_sid=call_sid, kind=KIND_PIN, seq=seq, caller_number=caller, user_id=user_id, agent_id=agent_id)
    now = datetime.now(UTC)
    since = now - timedelta(days=1)
    updated_at = pin_row.get("updated_at")
    if isinstance(updated_at, datetime) and updated_at > since:
        since = updated_at
    if failures.count_for_user_since(user_id, KIND_PIN, since) >= MAX_WRONG_PINS_PER_DAY:
        pins.lock(user_id, now)
        return "pin_locked"
    if failures.count_for_call(call_sid, KIND_PIN) >= MAX_WRONG_PINS_PER_CALL:
        return "pin_failed"
    return None
