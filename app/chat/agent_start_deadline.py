from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.instance_config import get_value

START_DEADLINE_ERROR_CODE = "start_deadline_passed"
START_DEADLINE_ERROR_PREFIX = f"{START_DEADLINE_ERROR_CODE}: "
DEFAULT_RUN_START_DEADLINE_SECONDS = 900


def run_start_deadline_seconds() -> int:
    raw = get_value("agents", "run_start_deadline_seconds", default=DEFAULT_RUN_START_DEADLINE_SECONDS)
    if raw is None or isinstance(raw, bool):
        return DEFAULT_RUN_START_DEADLINE_SECONDS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_RUN_START_DEADLINE_SECONDS
    return value if value >= 0 else DEFAULT_RUN_START_DEADLINE_SECONDS


def _as_utc(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _duration(seconds: float) -> str:
    whole = int(seconds)
    if whole < 120:
        return f"{whole} s"
    return f"{whole // 60} min"


def _not_started(session_id: str | None) -> str:
    if session_id is None:
        return "no session was created and no prompt was sent"
    return f"its session {session_id} was opened but no prompt was sent"


def start_deadline_refusal(
    accepted_at: Any, *, now: datetime | None = None, session_id: str | None = None
) -> dict | None:
    deadline = run_start_deadline_seconds()
    if deadline == 0:
        return None
    accepted = _as_utc(accepted_at)
    if accepted is None:
        return None
    waited = ((now or datetime.now(UTC)) - accepted).total_seconds()
    if waited <= deadline:
        return None
    return {
        "code": START_DEADLINE_ERROR_CODE,
        "message": (
            f"the run waited {_duration(waited)} to start, longer than the {_duration(deadline)} start deadline "
            f"(agents.run_start_deadline_seconds), and was not started: {_not_started(session_id)}"
        ),
        "waited_seconds": int(waited),
        "deadline_seconds": deadline,
        "session_id": session_id,
    }


def start_deadline_error(refusal: dict) -> str:
    return f"{START_DEADLINE_ERROR_PREFIX}{json.dumps(refusal)}"


class StartDeadlinePassed(RuntimeError):
    def __init__(self, refusal: dict) -> None:
        super().__init__(start_deadline_error(refusal))
        self.refusal = refusal


def start_deadline_guard(accepted_at: Any) -> Callable[[str | None], None]:
    def check(session_id: str | None) -> None:
        refusal = start_deadline_refusal(accepted_at, session_id=session_id)
        if refusal is not None:
            raise StartDeadlinePassed(refusal)

    return check


def parse_start_deadline_error(error: str | None) -> dict | None:
    if not error:
        return None
    idx = error.find(START_DEADLINE_ERROR_PREFIX)
    if idx == -1:
        return None
    try:
        body = json.loads(error[idx + len(START_DEADLINE_ERROR_PREFIX) :])
    except (TypeError, ValueError):
        return None
    return body if isinstance(body, dict) else None
