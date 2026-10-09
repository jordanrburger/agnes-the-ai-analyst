from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol

from src.wallet.units import atomic_to_usd

if TYPE_CHECKING:
    from src.wallet.shortfall import BalanceObservation

LiveKind = Literal[
    "low_balance",
    "reconciliation_halted",
    "reconciliation_stale",
    "unexplained_outflow",
    "overdue_settlement",
    "balance_shortfall",
]
LiveSeverity = Literal["urgent", "warning"]
NoticeSeverity = Literal["urgent", "warning", "info"]
ReconciliationStatus = Literal["current", "delayed", "halted"]
ScanFailure = Literal[
    "provider_refused_range",
    "provider_capacity_insufficient",
    "provider_unavailable",
    "provider_rate_limited",
    "not_configured",
    "other",
]

NoticeWorkflow = Literal["condition", "investigation", "activity"]


@dataclass(frozen=True, slots=True)
class NoticeClass:
    severity: NoticeSeverity
    workflow: NoticeWorkflow


NOTICE_CLASSES: dict[str, NoticeClass] = {
    "purchase.unresolved": NoticeClass("urgent", "condition"),
    "wallet.low_balance": NoticeClass("urgent", "condition"),
    "wallet.balance_shortfall": NoticeClass("urgent", "condition"),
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
    "reconciliation_stale",
    "balance_shortfall",
    "unexplained_outflow",
    "overdue_settlement",
    "low_balance",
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


def balance_shortfall_incident_key(network: Any, address: Any) -> str | None:
    parts = (_key_part(network), _key_part(address))
    if None in parts:
        return None
    return f"balance_shortfall:balance:{parts[0]}:{str(parts[1]).lower()}"


def _shortfall_condition(shortfall: "BalanceObservation") -> LiveCondition:
    key = str(balance_shortfall_incident_key(shortfall.network, shortfall.address))
    return LiveCondition(
        key=key,
        incident_key=key,
        kind="balance_shortfall",
        severity="urgent",
        entity_type="wallet",
        entity_id=shortfall.wallet_id,
        title=f"{atomic_to_usd(shortfall.shortfall_atomic)} USD below the amount Agnes can account for",
        detail=(
            f"Ledger {atomic_to_usd(shortfall.ledger_balance or 0)} USD, signed Wallet Purchases"
            f" {atomic_to_usd(shortfall.signed_pending or 0)} USD, observed chain balance"
            f" {atomic_to_usd(shortfall.chain_balance or 0)} USD at block {shortfall.block_number}."
            " This is a lower bound, not a proven loss."
        ),
        action_label="Open reconciliation",
        action_href="/wallet/reconciliation",
        since=None,
    )


def reconciliation_status(
    halted_reason: str | None,
    scan_checked_at: datetime | None,
    stale_after: timedelta,
    now: datetime,
    checked_through: datetime | None = None,
) -> ReconciliationStatus:
    if halted_reason:
        return "halted"
    if scan_checked_at is None or now - scan_checked_at > stale_after:
        return "delayed"
    if checked_through is not None and now - checked_through > stale_after:
        return "delayed"
    return "current"


@dataclass(frozen=True, slots=True)
class ScanView:
    halted_reason: str | None
    checked_at: datetime | None
    checked_through: datetime | None
    failure: str | None
    started_at: datetime
    failure_detail: str | None = None


@dataclass(frozen=True, slots=True)
class AttentionSettings:
    stale_after: timedelta
    urgent_after: timedelta
    alert_after: timedelta


_CATCHING_UP = "Agnes is still catching up with the chain and checks the remaining blocks by itself."
_NO_ACTION = "Nothing needs to be done."

_FAILURE_CAUSES = {
    "provider_refused_range": "The blockchain data provider refuses Agnes's queries as too large.",
    "provider_capacity_insufficient": (
        "The blockchain data provider accepts queries too small for Agnes to catch up with the chain."
    ),
    "provider_unavailable": "The blockchain data provider is not answering Agnes's requests.",
    "provider_rate_limited": (
        "The blockchain data provider is limiting Agnes's requests. Agnes will retry automatically."
    ),
    "not_configured": "No blockchain data provider is configured for this network.",
    "other": "The reconciliation job failed with an internal error.",
}
STALLED_KINDS = frozenset({"reconciliation_stale", "reconciliation_halted"})
FOLDED_WHILE_STALLED = frozenset({"purchase.unresolved"})
_OVERDUE_INCIDENT_PREFIX = "overdue_settlement:"
_SIGNED_HREF = "/wallet/purchases?state=signed&sort=reserved_at&order=asc"


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def humanize_age(age: timedelta) -> str:
    minutes = max(0, int(age.total_seconds() // 60))
    if minutes < 90:
        return _plural(max(minutes, 1), "minute")
    hours = minutes // 60
    if hours < 48:
        return _plural(hours, "hour")
    return _plural(hours // 24, "day")


def _cause(scan: ScanView, settings: AttentionSettings, now: datetime) -> str:
    if scan.failure:
        return _FAILURE_CAUSES.get(scan.failure, _FAILURE_CAUSES["other"])
    if scan.checked_at is not None and now - scan.checked_at <= settings.stale_after:
        return _CATCHING_UP
    return "The reconciliation job has not run recently."


def _unconfirmed(awaiting: dict[str, Any], now: datetime) -> str:
    count = int(awaiting.get("count") or 0)
    if count <= 0:
        return "Agnes cannot currently confirm new payments from this wallet."
    oldest = awaiting.get("oldest_at")
    age = f", the oldest signed {humanize_age(now - oldest)} ago" if oldest else ""
    return (
        f"Agnes cannot currently confirm {_plural(count, 'purchase')}"
        f" ({atomic_to_usd(int(awaiting.get('amount') or 0))} USD{age})."
        " This does not establish whether they succeeded or failed."
    )


def _stalled(
    wallet_id: str,
    scan: ScanView,
    settings: AttentionSettings,
    awaiting: dict[str, Any],
    overdue_before_stall: int,
    now: datetime,
) -> LiveCondition:
    behind_since = scan.checked_through or scan.started_at
    urgent = now - behind_since > settings.urgent_after or overdue_before_stall > 0
    has_signed = int(awaiting.get("count") or 0) > 0
    cause = _cause(scan, settings, now)
    if cause == _CATCHING_UP:
        restore: tuple[str, ...] = (_NO_ACTION,)
    elif scan.failure == "provider_rate_limited":
        restore = ()
    else:
        restore = ("An Agnes administrator must restore checking.",)
    answer = (f"Provider answer: {scan.failure_detail}",) if scan.failure and scan.failure_detail else ()
    return _condition(
        "reconciliation_stale",
        "urgent" if urgent else "warning",
        wallet_id,
        title=f"Agnes has not checked the wallet's payments for {humanize_age(now - behind_since)}",
        detail=" ".join(
            (
                _unconfirmed(awaiting, now),
                f"Cause: {cause}",
                *answer,
                *restore,
            )
        ),
        action_label="Review signed purchases" if has_signed else "Open reconciliation",
        action_href=_SIGNED_HREF if has_signed else "/wallet/reconciliation",
        since=behind_since,
    )


def live_conditions(
    *,
    wallet_id: str,
    balance_atomic: int | None,
    low_balance_atomic: int,
    scan: ScanView,
    settings: AttentionSettings,
    awaiting: dict[str, Any],
    overdue: dict[str, Any],
    overdue_before_stall: int,
    unexplained: dict[str, Any],
    now: datetime,
    shortfall: "BalanceObservation | None" = None,
) -> list[LiveCondition]:
    found: list[LiveCondition] = []
    status = reconciliation_status(scan.halted_reason, scan.checked_at, settings.stale_after, now, scan.checked_through)
    if status == "halted":
        detail = str(scan.halted_reason)
        if int(awaiting.get("count") or 0) > 0:
            detail = f"{detail} {_unconfirmed(awaiting, now)}"
        found.append(
            _condition(
                "reconciliation_halted",
                "urgent",
                wallet_id,
                title="Reconciliation halted",
                detail=detail,
                action_label="Resume reconciliation",
                action_href="/wallet/settings#reconciliation",
                since=None,
            )
        )
    elif status == "delayed":
        found.append(_stalled(wallet_id, scan, settings, awaiting, overdue_before_stall, now))
    if shortfall is not None and shortfall.status == "shortfall":
        found.append(_shortfall_condition(shortfall))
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
    overdue_count = int(overdue.get("count") or 0)
    if status == "current" and overdue_count > 0:
        minutes = int(settings.alert_after.total_seconds() // 60)
        found.append(
            _condition(
                "overdue_settlement",
                "urgent",
                wallet_id,
                title=(
                    f"{_plural(overdue_count, 'purchase')} ({atomic_to_usd(int(overdue.get('amount') or 0))} USD)"
                    " not confirmed on chain"
                ),
                detail=(
                    f"Agents signed these purchases more than {_plural(minutes, 'minute')} ago,"
                    " but the payment has not appeared on chain yet."
                ),
                action_label="Review signed purchases",
                action_href=_SIGNED_HREF,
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
    if kind == "wallet.balance_shortfall":
        return balance_shortfall_incident_key(payload.get("network"), payload.get("address"))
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


def is_folded_while_stalled(notice: dict[str, Any]) -> bool:
    return str(notice.get("incident_key") or "").startswith(_OVERDUE_INCIDENT_PREFIX)


def attention_queue(
    live: Sequence[LiveCondition], notices: Sequence[dict[str, Any]], *, since: datetime | None = None
) -> list[AttentionItem]:
    groups: dict[str, list[AttentionItem]] = {}
    stalled = any(c.kind in STALLED_KINDS for c in live)
    for condition in live:
        groups.setdefault(condition.incident_key, [condition])
    for notice in notices:
        if notice.get("status") == "resolved":
            continue
        if stalled and is_folded_while_stalled(notice):
            continue
        if since is not None and notice["created_at"] < since:
            continue
        groups.setdefault(notice["incident_key"], []).append(notice)
    with_live = [g for g in groups.values() if isinstance(g[0], LiveCondition)]
    without_live = [g for g in groups.values() if not isinstance(g[0], LiveCondition)]
    return [item for group in with_live + without_live for item in group]
