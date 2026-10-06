from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol

from src.wallet.units import atomic_to_usd

LiveKind = Literal[
    "low_balance",
    "reconciliation_halted",
    "reconciliation_stale",
    "unexplained_outflow",
    "overdue_settlement",
]
LiveSeverity = Literal["urgent", "warning"]
NoticeSeverity = Literal["urgent", "warning", "info"]
ReconciliationStatus = Literal["current", "delayed", "halted"]
ScanFailure = Literal[
    "provider_refused_range", "provider_capacity_insufficient", "provider_unavailable", "not_configured", "other"
]

NoticeWorkflow = Literal["condition", "investigation", "activity"]


@dataclass(frozen=True, slots=True)
class NoticeClass:
    severity: NoticeSeverity
    workflow: NoticeWorkflow


NOTICE_CLASSES: dict[str, NoticeClass] = {
    "purchase.unresolved": NoticeClass("urgent", "condition"),
    "wallet.low_balance": NoticeClass("urgent", "condition"),
    "wallet.scan_halted": NoticeClass("urgent", "condition"),
    "wallet.rpc_mismatch": NoticeClass("urgent", "condition"),
    "access.delivery_unrecoverable": NoticeClass("urgent", "condition"),
    "access.low_balance": NoticeClass("warning", "condition"),
    "wallet.outflow_unexplained": NoticeClass("urgent", "investigation"),
    "access.provisioning_failed": NoticeClass("urgent", "investigation"),
    "purchase.canceled": NoticeClass("warning", "investigation"),
    "merchant.new": NoticeClass("warning", "activity"),
    "allowance.80": NoticeClass("warning", "activity"),
    "allowance.100": NoticeClass("warning", "activity"),
    "wallet.topup": NoticeClass("info", "activity"),
    "access.delivery_recovered": NoticeClass("info", "activity"),
    "access.expiring": NoticeClass("info", "activity"),
    "access.expired": NoticeClass("info", "activity"),
}
_UNKNOWN_NOTICE = NoticeClass("info", "activity")
URGENT_NOTICE_KINDS = frozenset(kind for kind, c in NOTICE_CLASSES.items() if c.severity == "urgent")
ACTION_NOTICE_KINDS = frozenset(kind for kind, c in NOTICE_CLASSES.items() if c.workflow != "activity")
MUTABLE_NOTICE_KINDS = tuple(
    kind for kind, c in NOTICE_CLASSES.items() if c.workflow == "activity" and c.severity != "urgent"
)
_NOTICE_TO_LIVE: dict[str, LiveKind] = {
    "wallet.low_balance": "low_balance",
    "wallet.scan_halted": "reconciliation_halted",
    "wallet.outflow_unexplained": "unexplained_outflow",
    "purchase.unresolved": "overdue_settlement",
}
_NOTICE_ENTITY_KEYS = (
    ("purchase_id", "purchase"),
    ("merchant_id", "merchant"),
    ("mandate_id", "mandate"),
    ("tx_hash", "tx"),
    ("user_id", "user"),
    ("wallet_id", "wallet"),
)
_NOTICE_COMPOUND_KEYS = {
    "allowance.80": ("user", "user_id", "window"),
    "allowance.100": ("user", "user_id", "window"),
    "wallet.rpc_mismatch": ("network", "network", "chain_id"),
}
_KIND_ORDER: tuple[LiveKind, ...] = (
    "reconciliation_halted",
    "unexplained_outflow",
    "overdue_settlement",
    "low_balance",
    "reconciliation_stale",
)


@dataclass(frozen=True, slots=True)
class LiveCondition:
    key: str
    incident_key: str
    kind: LiveKind
    severity: LiveSeverity
    entity_type: str
    entity_id: str
    title: str
    detail: str
    action_label: str
    action_href: str
    since: datetime | None
    source: Literal["live"] = "live"


class _HasIncident(Protocol):
    incident_key: str


@dataclass(slots=True)
class AttentionGroup:
    incident_key: str
    live: LiveCondition | None
    notices: list[Any] = field(default_factory=list)


def _condition(
    kind: LiveKind,
    severity: LiveSeverity,
    wallet_id: str,
    *,
    title: str,
    detail: str,
    action_label: str,
    action_href: str,
    since: datetime | None,
) -> LiveCondition:
    key = f"{kind}:wallet:{wallet_id}"
    return LiveCondition(
        key=key,
        incident_key=key,
        kind=kind,
        severity=severity,
        entity_type="wallet",
        entity_id=wallet_id,
        title=title,
        detail=detail,
        action_label=action_label,
        action_href=action_href,
        since=since,
    )


def reconciliation_status(
    halted_reason: str | None, scan_checked_at: datetime | None, stale_after: timedelta, now: datetime
) -> ReconciliationStatus:
    if halted_reason:
        return "halted"
    if scan_checked_at is None or now - scan_checked_at > stale_after:
        return "delayed"
    return "current"


def live_conditions(
    *,
    wallet_id: str,
    balance_atomic: int | None,
    low_balance_atomic: int,
    halted_reason: str | None,
    scan_checked_at: datetime | None,
    stale_after: timedelta,
    overdue: dict[str, Any],
    unexplained: dict[str, Any],
    now: datetime,
) -> list[LiveCondition]:
    found: list[LiveCondition] = []
    status = reconciliation_status(halted_reason, scan_checked_at, stale_after, now)
    if status == "halted":
        found.append(
            _condition(
                "reconciliation_halted",
                "urgent",
                wallet_id,
                title="Reconciliation halted",
                detail=str(halted_reason),
                action_label="Resume reconciliation",
                action_href="/wallet/settings#reconciliation",
                since=None,
            )
        )
    elif status == "delayed":
        found.append(
            _condition(
                "reconciliation_stale",
                "warning",
                wallet_id,
                title="Reconciliation is delayed",
                detail="The chain has not been checked recently."
                if scan_checked_at
                else "The chain has not been checked yet.",
                action_label="Open reconciliation",
                action_href="/wallet/reconciliation",
                since=scan_checked_at,
            )
        )
    if int(unexplained.get("count") or 0) > 0:
        found.append(
            _condition(
                "unexplained_outflow",
                "urgent",
                wallet_id,
                title=f"{atomic_to_usd(int(unexplained.get('amount') or 0))} USD left without a Wallet Purchase",
                detail=f"{int(unexplained['count'])} unexplained outflow(s) on chain.",
                action_label="Open reconciliation",
                action_href="/wallet/reconciliation",
                since=unexplained.get("latest_at"),
            )
        )
    if int(overdue.get("count") or 0) > 0:
        found.append(
            _condition(
                "overdue_settlement",
                "urgent",
                wallet_id,
                title=f"{atomic_to_usd(int(overdue.get('amount') or 0))} USD signed but not settled",
                detail=f"{int(overdue['count'])} signed Wallet Purchase(s) past the settlement threshold.",
                action_label="Review signed purchases",
                action_href="/wallet/purchases?state=signed&sort=reserved_at&order=asc",
                since=overdue.get("oldest_at"),
            )
        )
    if balance_atomic is not None and balance_atomic < low_balance_atomic:
        found.append(
            _condition(
                "low_balance",
                "urgent",
                wallet_id,
                title="Agent Wallet balance is low",
                detail=f"{atomic_to_usd(balance_atomic)} USD, below {atomic_to_usd(low_balance_atomic)} USD.",
                action_label="Fund the wallet",
                action_href="/wallet/settings#funding",
                since=None,
            )
        )
    return sorted(found, key=lambda c: (c.severity != "urgent", _KIND_ORDER.index(c.kind)))


def notice_severity(kind: str) -> NoticeSeverity:
    return NOTICE_CLASSES.get(kind, _UNKNOWN_NOTICE).severity


def notice_workflow(kind: str) -> NoticeWorkflow:
    return NOTICE_CLASSES.get(kind, _UNKNOWN_NOTICE).workflow


def notice_incident_key(kind: str, payload: dict[str, Any], *, wallet_id: str | None = None) -> str | None:
    payload = payload if isinstance(payload, dict) else {}
    live = _NOTICE_TO_LIVE.get(kind)
    if live is not None:
        target = payload.get("wallet_id") or wallet_id
        return f"{live}:wallet:{target}" if isinstance(target, str) and target else None
    compound = _NOTICE_COMPOUND_KEYS.get(kind)
    if compound is not None:
        entity_type, *fields = compound
        parts = [_key_part(payload.get(name)) for name in fields]
        if any(part is None for part in parts):
            return None
        return f"notice:{kind}:{entity_type}:" + ":".join(str(part) for part in parts)
    for name, entity_type in _NOTICE_ENTITY_KEYS:
        value = _key_part(payload.get(name))
        if value is not None:
            return f"notice:{kind}:{entity_type}:{value}"
    return None


def _key_part(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value:
        return value
    return None


def group_attention(live: Sequence[LiveCondition], notices: Sequence[_HasIncident]) -> list[AttentionGroup]:
    groups: dict[str, AttentionGroup] = {}
    for condition in live:
        groups.setdefault(condition.incident_key, AttentionGroup(condition.incident_key, condition))
    for notice in notices:
        groups.setdefault(notice.incident_key, AttentionGroup(notice.incident_key, None)).notices.append(notice)
    with_live = [g for g in groups.values() if g.live is not None]
    without_live = [g for g in groups.values() if g.live is None]
    return with_live + without_live


AttentionItem = LiveCondition | dict[str, Any]


def attention_queue(
    live: Sequence[LiveCondition], notices: Sequence[dict[str, Any]], *, since: datetime | None = None
) -> list[AttentionItem]:
    groups: dict[str, list[AttentionItem]] = {}
    for condition in live:
        groups.setdefault(condition.incident_key, [condition])
    for notice in notices:
        if notice.get("status") == "resolved":
            continue
        if since is not None and notice["created_at"] < since:
            continue
        groups.setdefault(notice["incident_key"], []).append(notice)
    with_live = [g for g in groups.values() if isinstance(g[0], LiveCondition)]
    without_live = [g for g in groups.values() if not isinstance(g[0], LiveCondition)]
    return [item for group in with_live + without_live for item in group]
