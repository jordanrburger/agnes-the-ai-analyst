from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.auth.pat_resolver import TELEMETRY_SCOPE
from app.instance_config import get_value
from src.repositories import client_sessions_repo

DEFAULT_QUIET_AFTER_HOURS = 24
MAX_QUIET_AFTER_HOURS = 720
ACTIVITY_TOKEN_SCOPES = ("cli-login", "general", "bootstrap-analyst")


@dataclass(frozen=True)
class Reception:
    quiet_after_hours: int
    rows: list[dict]


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("quiet_telemetry"))


def quiet_after_hours() -> int:
    raw = get_value("session_telemetry", "quiet_after_hours", default=DEFAULT_QUIET_AFTER_HOURS)
    if isinstance(raw, bool):
        return DEFAULT_QUIET_AFTER_HOURS
    try:
        hours = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_QUIET_AFTER_HOURS
    return min(max(hours, 1), MAX_QUIET_AFTER_HOURS)


def is_quiet(row: dict, cutoff: datetime) -> bool:
    minted = row.get("token_minted_at")
    if minted is None or minted > cutoff:
        return False
    received = row.get("last_received_at")
    if received is not None and received >= cutoff:
        return False
    return any(at is not None and at >= cutoff for at in (row.get("last_cli_use_at"), row.get("last_upload_at")))


def reception(user_ids: Sequence[str] | None = None, *, now: datetime | None = None) -> Reception:
    hours = quiet_after_hours()
    at = (now or datetime.now(UTC)).astimezone(UTC)
    cutoff = at - timedelta(hours=hours)
    rows = client_sessions_repo().telemetry_reception(
        since=cutoff,
        now=at,
        telemetry_scope=TELEMETRY_SCOPE,
        person_scopes=ACTIVITY_TOKEN_SCOPES,
        user_ids=user_ids,
    )
    for row in rows:
        row["quiet"] = is_quiet(row, cutoff)
    return Reception(hours, rows)
