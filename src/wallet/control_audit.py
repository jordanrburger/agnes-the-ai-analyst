from __future__ import annotations

from datetime import datetime
from typing import Any

from src.audit_helpers import log_safe
from src.wallet.units import atomic_to_usd

CONTROL_FIELDS: dict[str, tuple[str, ...]] = {
    "wallet": ("status", "status_changed_by", "status_changed_at", "status_reason", "scan_halted_reason"),
    "allowance": ("daily_atomic", "monthly_atomic", "frozen", "set_by", "frozen_by", "frozen_at", "frozen_reason"),
    "mandate": ("status", "revoked_by", "revoked_at", "revoke_reason"),
    "access": ("status", "revoked_by", "revoked_at", "revoked_reason"),
    "merchant": (
        "status",
        "status_reason",
        "daily_atomic",
        "monthly_atomic",
        "status_changed_by",
        "status_changed_at",
    ),
}


def control_state(kind: str, row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {field: row.get(field) for field in CONTROL_FIELDS[kind]}


def _auditable(state: dict[str, Any] | None) -> dict[str, Any] | None:
    if state is None:
        return None
    out: dict[str, Any] = {}
    for key, value in state.items():
        if key.endswith("_atomic"):
            out[key.removesuffix("_atomic") + "_usd"] = atomic_to_usd(value) if value is not None else None
        elif isinstance(value, datetime):
            out[key] = value.isoformat()
        else:
            out[key] = value
    return out


def log_control_change(
    actor_id: str,
    action: str,
    resource: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    reason: str | None,
) -> None:
    log_safe(
        user_id=actor_id,
        action=action,
        resource=resource,
        params={"before": _auditable(before), "after": _auditable(after), "reason": reason},
    )
