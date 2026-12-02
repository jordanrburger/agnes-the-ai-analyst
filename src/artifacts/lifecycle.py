from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from src.artifacts.errors import StatusDisabled

LIFECYCLE_FIELDS: tuple[str, ...] = (
    "expires_at",
    "expiry_reminder_days",
    "expiry_remind_editors",
    "expiry_reminder_agent_id",
    "expiry_revision",
    "effective_expiry_reminder_days",
    "expiry_reminder_enforced",
)

STATUS_EVENTS: frozenset[str] = frozenset({"final", "expiry"})

DISABLED_MESSAGE = "Draft/Final status and valid-until dates are turned off on this instance"
DISABLED_HINT = "an admin can turn them on under Instance settings, Integrations, Artifacts; omit status and valid-until fields"


def status_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_status"))


def content_frozen(row: Mapping[str, Any], *, enabled: bool | None = None) -> bool:
    from app.switches import switch_value

    if row.get("status") != "final":
        return False
    if not (status_enabled() if enabled is None else enabled):
        return False
    return not switch_value("artifact_settings_redesign")


def visible_status(status: Any, *, enabled: bool | None = None) -> Any:
    if status == "trashed":
        return status
    return status if (status_enabled() if enabled is None else enabled) else None


def project(row: dict[str, Any], *, enabled: bool | None = None) -> dict[str, Any]:
    if status_enabled() if enabled is None else enabled:
        return row
    out = dict(row)
    if "status" in out and out["status"] != "trashed":
        out["status"] = None
    for field in LIFECYCLE_FIELDS:
        if field in out:
            out[field] = None
    return out


def refuse_if_disabled(fields: Iterable[str] | None = None, *, enabled: bool | None = None) -> None:
    if fields is not None and not list(fields):
        return
    if status_enabled() if enabled is None else enabled:
        return
    raise StatusDisabled(DISABLED_MESSAGE, hint=DISABLED_HINT)


def refuse_status_filter(status: Any, *, enabled: bool | None = None) -> None:
    if status in (None, "", "trashed"):
        return
    if isinstance(status, (list, tuple, set, frozenset)):
        values = [v for v in status if v not in (None, "", "trashed")]
        if not values:
            return
    refuse_if_disabled(enabled=enabled)


def refuse_status_events(events: Iterable[str] | None, *, enabled: bool | None = None) -> None:
    if events and STATUS_EVENTS.intersection(events):
        refuse_if_disabled(enabled=enabled)


def stops_agent_job(payload: Mapping[str, Any]) -> bool:
    metadata = payload.get("metadata") or {}
    if not isinstance(metadata, Mapping):
        return False
    expiry = metadata.get("trigger") == "artifact_expiry" or metadata.get("event") == "expiry"
    return expiry and not status_enabled()


def hidden_inbox_kinds() -> tuple[str, ...]:
    return () if status_enabled() else ("artifact_expiry",)
