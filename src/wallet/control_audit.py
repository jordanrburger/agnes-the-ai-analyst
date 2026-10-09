from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.engine import Connection

from src.audit_context import mark_audit_written
from src.repositories.audit_pg import insert_audit_row
from src.wallet.units import atomic_to_usd

CONTROL_FIELDS: dict[str, tuple[str, ...]] = {
    "wallet": ("status", "status_changed_by", "status_changed_at", "status_reason", "scan_halted_reason"),
    "allowance": ("daily_atomic", "monthly_atomic", "frozen", "set_by", "frozen_by", "frozen_at", "frozen_reason"),
    "mandate": ("status", "revoked_by", "revoked_at", "revoke_reason"),
    "mandate_terms": (
        "amount_atomic",
        "per_purchase_cap_atomic",
        "expires_at",
        "revision",
        "task_length",
        "task_changed",
        "spenders",
    ),
    "notice": ("acknowledged_by", "acknowledged_at", "resolved_by", "resolved_at"),
    "access": ("status", "revoked_by", "revoked_at", "revoked_reason"),
    "access_sharing": ("share_everyone", "group_ids", "sharing_locked_by", "sharing_locked_at"),
    "access_provisioning": ("status", "credential_status"),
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


class ControlAuditFailed(Exception):
    def __init__(self, action: str):
        super().__init__(f"audit record for {action} could not be written")
        self.action = action


@dataclass(frozen=True)
class ControlAudit:
    actor_id: str
    action: str
    kind: str
    reason: str | None
    resource: str | None = None

    def write(self, conn: Connection, before: dict[str, Any] | None, after: dict[str, Any] | None) -> None:
        resource = self.resource or f"{self.kind}:{(after or before or {}).get('id')}"
        try:
            insert_audit_row(
                conn,
                user_id=self.actor_id,
                action=self.action,
                resource=resource,
                params={
                    "before": _auditable(control_state(self.kind, before)),
                    "after": _auditable(control_state(self.kind, after)),
                    "reason": self.reason,
                },
            )
        except Exception as exc:
            raise ControlAuditFailed(self.action) from exc
        mark_audit_written()
