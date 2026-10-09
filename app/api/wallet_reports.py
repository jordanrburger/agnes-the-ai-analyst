from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from app.api.wallet_export import CsvExport, open_export, stream_export
from app.api.wallet_finance import _balance
from app.api.wallet_refs import (
    AgentRef,
    ExposureView,
    MerchantRef,
    PersonRef,
    agent_ref,
    exposure_view,
    merchant_ref,
    person_ref,
)
from app.auth.access import WALLET_READ_IDS, require_any_resource_access
from app.instance_config import get_value
from app.resource_types import ResourceType
from src.repositories import users_repo, wallet_finance_repo, wallet_repo
from src.repositories.wallet_finance_pg import MAX_PAGE, MAX_TOP, InvalidFinanceQuery
from src.wallet.attention import ScanFailure, reconciliation_status
from src.wallet.cursor import InvalidCursor, decode_cursor, encode_cursor, filters_hash
from src.wallet.limits import month_bounds
from src.wallet.units import atomic_to_usd, usd_to_atomic

router = APIRouter(prefix="/api/v1/wallet/finance", tags=["wallet-finance"])

_wallet_reader = require_any_resource_access(ResourceType.WALLET, WALLET_READ_IDS)

ASSET = "USDC"
_EXPLORERS = {"base": "https://basescan.org", "base-sepolia": "https://sepolia.basescan.org"}
_LEDGER_SORT = "occurred_at"
_LEDGER_ORDER = "desc"
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_LEDGER_CSV_COLUMNS = (
    "entry_id",
    "occurred_at",
    "recorded_at",
    "time_basis",
    "kind",
    "amount_usd",
    "purchase_id",
    "tx_hash",
    "explorer_url",
    "network",
    "asset",
    "export_filters",
    "export_as_of",
)

LedgerKind = Literal["topup", "purchase", "outflow_unexplained"]
BoundUnknownReason = Literal["no_journal_entries_before_bound"]
DifferenceUnknownReason = Literal["reconciliation_not_current", "chain_balance_unknown", "ledger_balance_unknown"]


class ReconciliationBridge(BaseModel):
    reserved_in_period_settled_usd: str
    settled_in_period_usd: str
    reserved_before_settled_in_usd: str
    reserved_in_settled_after_usd: str
    reserved_in_still_pending_usd: str


class ReconciliationPeriod(BaseModel):
    since: datetime
    until: datetime
    timezone: Literal["UTC"]
    basis: Literal["chain_date"]
    as_of: datetime
    complete: bool
    reconciled_through: datetime | None
    opening_usd: str | None
    opening_unknown_reason: BoundUnknownReason | None
    deposits_usd: str
    deposit_count: int
    settled_outflows_usd: str
    settled_count: int
    unexplained_outflows_usd: str
    unexplained_count: int
    adjustments_usd: str
    closing_ledger_usd: str | None
    closing_unknown_reason: BoundUnknownReason | None
    recorded_basis_entries: int
    bridge: ReconciliationBridge


class ReconciliationCurrent(BaseModel):
    as_of: datetime
    ledger_balance_usd: str | None
    ledger_unknown_reason: Literal["no_journal_entries"] | None
    pending_usd: str
    pending_count: int
    signed_pending_usd: str
    signed_count: int
    available_usd: str | None
    chain_balance_usd: str | None
    chain_observed_at: datetime | None
    chain_error: str | None
    unreconciled_difference_usd: str | None
    unreconciled_difference_unknown_reason: DifferenceUnknownReason | None
    reconciled_through_block: int | None
    scan_checked_at: datetime | None
    reconciliation_status: Literal["current", "delayed", "halted"]
    halted_reason: str | None
    checked_through: datetime | None
    scan_failure: ScanFailure | None
    scan_failure_detail: str | None
    scan_failed_at: datetime | None


class WalletReconciliation(BaseModel):
    period: ReconciliationPeriod
    current: ReconciliationCurrent
    asset: str
    network: str


class LedgerEntryView(BaseModel):
    id: str
    occurred_at: datetime
    recorded_at: datetime
    time_basis: Literal["chain", "recorded"]
    kind: LedgerKind
    amount_usd: str
    purchase_id: str | None
    tx_hash: str | None
    explorer_url: str | None


class LedgerPage(BaseModel):
    entries: list[LedgerEntryView]
    next_cursor: str | None
    last_page: bool
    total: int
    applied_filters: dict[str, Any]
    timezone: Literal["UTC"]
    as_of: datetime


def _usd(value: int | None) -> str | None:
    return None if value is None else atomic_to_usd(value)


def _live_wallet() -> dict[str, Any]:
    wallet = wallet_repo().get_active_wallet()
    if wallet is None:
        raise HTTPException(status_code=404, detail={"code": "wallet_not_provisioned"})
    return wallet


def _invalid_period() -> HTTPException:
    return HTTPException(status_code=422, detail={"code": "invalid_period"})


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _period(since: datetime | None, until: datetime | None, now: datetime) -> tuple[datetime, datetime]:
    month_start, month_end = month_bounds(now)
    start = _aware(since) or month_start
    end = _aware(until) or month_end
    if end <= start:
        raise _invalid_period()
    return start, end


def _explorer_url(network: str, tx_hash: str | None) -> str | None:
    base = _EXPLORERS.get(network)
    if base is None or not tx_hash:
        return None
    return f"{base}/tx/{tx_hash}"


def _chain_reading(wallet: dict[str, Any]) -> tuple[int | None, datetime | None, str | None]:
    try:
        balance_usd, error = _balance(wallet)
    except (ValueError, TypeError, KeyError, RuntimeError, OSError):
        return None, None, "chain_unavailable"
    if balance_usd is None:
        return None, None, error
    atomic = 0 if balance_usd == "0" else usd_to_atomic(balance_usd)
    return atomic, datetime.now(UTC), None


def _bound_reason(value: int | None) -> BoundUnknownReason | None:
    return "no_journal_entries_before_bound" if value is None else None


def _stale_after() -> timedelta:
    default = 30
    try:
        minutes = int(get_value("wallet", "reconciliation_stale_minutes", default=default))
    except (TypeError, ValueError):
        minutes = default
    return timedelta(minutes=minutes if minutes > 0 else default)


def _unreconciled_difference(
    chain: int | None, ledger: int | None, status: str
) -> tuple[int | None, DifferenceUnknownReason | None]:
    if status != "current":
        return None, "reconciliation_not_current"
    if chain is None:
        return None, "chain_balance_unknown"
    if ledger is None:
        return None, "ledger_balance_unknown"
    return chain - ledger, None


@router.get("/reconciliation", response_model=WalletReconciliation)
def wallet_reconciliation(
    since: datetime | None = Query(
        None, description="Period start (inclusive, UTC when no offset); default: start of the current UTC month."
    ),
    until: datetime | None = Query(
        None, description="Period end (exclusive, UTC when no offset); default: end of the current UTC month."
    ),
    _reader: dict = Depends(_wallet_reader),
):
    """Reconcile the Agent Wallet for a period by chain date, next to its current position.

    `period` is history: opening + deposits − settled outflows − unexplained outflows + adjustments = closing,
    dated by the block that moved the cash; `recorded_basis_entries` counts entries dated only by when they were
    recorded. A figure without data is null, never zero. `period` never contains current pending:
    `period.as_of` is when it was read. `complete` is true only once the period has ended and reconciliation has
    read the chain through its end (`reconciled_through`, the time of the last block read, is at or after `until`);
    until then the period is "to date", and `bridge.reserved_in_settled_after_usd` and
    `bridge.reserved_in_still_pending_usd` change with time and are as of `period.as_of`. All bounds are returned
    in UTC. `current` is always now: the ledger position from one snapshot, the live chain balance with its own
    observation time, and how far reconciliation has got (`reconciled_through_block` with `scan_checked_at`).
    `unreconciled_difference_usd` (chain minus ledger) is given only while reconciliation is current; otherwise it is
    null and `unreconciled_difference_unknown_reason` says why. While purchases are pending or a deposit has not been
    read yet, a non-zero difference is expected and is not money gone missing. `checked_through` is the time of the
    last block read; `reconciliation_status` is `delayed` when the last check or that block is older than the stale
    threshold. `scan_failure` is a short code for why the last scan failed (`provider_refused_range`,
    `provider_capacity_insufficient`, `provider_unavailable`, `provider_rate_limited`, `not_configured`, `other`),
    `scan_failure_detail` the provider's sanitized answer as plain text, and `scan_failed_at` the first failure of
    the streak; all three are null after a scan succeeds.
    """
    now = datetime.now(UTC)
    start, end = _period(since, until, now)
    wallet = _live_wallet()
    finance = wallet_finance_repo()
    try:
        cash = finance.period_cash(wallet["id"], start, end)
    except InvalidFinanceQuery:
        raise _invalid_period() from None
    snapshot = finance.finance_snapshot(wallet["id"], now)
    if snapshot is None:
        raise HTTPException(status_code=404, detail={"code": "wallet_not_provisioned"})
    chain_atomic, observed_at, chain_error = _chain_reading(wallet)
    status = reconciliation_status(
        snapshot.halted_reason, snapshot.scan_checked_at, _stale_after(), now, snapshot.cursor_time
    )
    difference, difference_reason = _unreconciled_difference(chain_atomic, snapshot.ledger_balance, status)
    reconciled_through = snapshot.cursor_time
    bridge = cash.bridge
    return {
        "period": {
            "since": start,
            "until": end,
            "timezone": "UTC",
            "basis": "chain_date",
            "as_of": cash.as_of,
            "complete": end <= cash.as_of and reconciled_through is not None and reconciled_through >= end,
            "reconciled_through": reconciled_through,
            "opening_usd": _usd(cash.opening),
            "opening_unknown_reason": _bound_reason(cash.opening),
            "deposits_usd": atomic_to_usd(cash.deposits),
            "deposit_count": cash.deposit_count,
            "settled_outflows_usd": atomic_to_usd(cash.settled_outflows),
            "settled_count": cash.settled_count,
            "unexplained_outflows_usd": atomic_to_usd(cash.unexplained_outflows),
            "unexplained_count": cash.unexplained_count,
            "adjustments_usd": atomic_to_usd(cash.adjustments),
            "closing_ledger_usd": _usd(cash.closing),
            "closing_unknown_reason": _bound_reason(cash.closing),
            "recorded_basis_entries": cash.recorded_basis_entries,
            "bridge": {
                "reserved_in_period_settled_usd": atomic_to_usd(bridge["reserved_in_period_settled"]),
                "settled_in_period_usd": atomic_to_usd(bridge["settled_in_period"]),
                "reserved_before_settled_in_usd": atomic_to_usd(bridge["reserved_before_settled_in"]),
                "reserved_in_settled_after_usd": atomic_to_usd(bridge["reserved_in_settled_after"]),
                "reserved_in_still_pending_usd": atomic_to_usd(bridge["reserved_in_still_pending"]),
            },
        },
        "current": {
            "as_of": snapshot.as_of,
            "ledger_balance_usd": _usd(snapshot.ledger_balance),
            "ledger_unknown_reason": snapshot.ledger_unknown_reason,
            "pending_usd": atomic_to_usd(snapshot.pending),
            "pending_count": snapshot.pending_count,
            "signed_pending_usd": atomic_to_usd(snapshot.signed_pending),
            "signed_count": snapshot.signed_count,
            "available_usd": _usd(snapshot.available),
            "chain_balance_usd": _usd(chain_atomic),
            "chain_observed_at": observed_at,
            "chain_error": chain_error,
            "unreconciled_difference_usd": _usd(difference),
            "unreconciled_difference_unknown_reason": difference_reason,
            "reconciled_through_block": snapshot.cursor_block,
            "scan_checked_at": snapshot.scan_checked_at,
            "reconciliation_status": status,
            "halted_reason": snapshot.halted_reason,
            "checked_through": snapshot.cursor_time,
            "scan_failure": snapshot.scan_failure,
            "scan_failure_detail": snapshot.scan_failure_detail,
            "scan_failed_at": snapshot.scan_failed_at,
        },
        "asset": ASSET,
        "network": wallet["network"],
    }


def _ledger_entry(row: dict[str, Any], network: str) -> dict[str, Any]:
    return {
        "id": row["id"],
        "occurred_at": row["occurred_at"],
        "recorded_at": row["recorded_at"],
        "time_basis": row["time_basis"],
        "kind": row["kind"],
        "amount_usd": atomic_to_usd(row["amount_atomic"]),
        "purchase_id": row["purchase_id"],
        "tx_hash": row["tx_hash"],
        "explorer_url": _explorer_url(network, row["tx_hash"]),
    }


def _csv_cell(value: Any) -> str:
    text = "" if value is None else value.isoformat() if isinstance(value, datetime) else str(value)
    return f"'{text}" if text.startswith(_FORMULA_PREFIXES) else text


def _ledger_csv(rows: Iterator[dict[str, Any]], network: str, filters: str, as_of: datetime) -> Iterator[str]:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(_LEDGER_CSV_COLUMNS)
    stamp = as_of.isoformat()
    for row in rows:
        entry = _ledger_entry(row, network)
        writer.writerow(
            [
                _csv_cell(entry["id"]),
                _csv_cell(entry["occurred_at"]),
                _csv_cell(entry["recorded_at"]),
                _csv_cell(entry["time_basis"]),
                _csv_cell(entry["kind"]),
                entry["amount_usd"],
                _csv_cell(entry["purchase_id"]),
                _csv_cell(entry["tx_hash"]),
                _csv_cell(entry["explorer_url"]),
                _csv_cell(network),
                ASSET,
                _csv_cell(filters),
                stamp,
            ]
        )
        if out.tell() > 65536:
            yield out.getvalue()
            out.seek(0)
            out.truncate()
    yield out.getvalue()


def _file_stamp(value: datetime | None, fallback: str) -> str:
    return fallback if value is None else value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


@router.get("/ledger", response_model=LedgerPage)
def wallet_ledger(
    since: datetime | None = Query(None, description="Chain-date start (inclusive, UTC when no offset)."),
    until: datetime | None = Query(None, description="Chain-date end (exclusive, UTC when no offset)."),
    kind: LedgerKind | None = Query(None),
    cursor: str | None = Query(None, max_length=1024),
    limit: int = Query(50, ge=1, le=MAX_PAGE),
    format: Literal["json", "csv"] = Query("json"),
    _reader: dict = Depends(_wallet_reader),
):
    """The Agent Wallet's ledger entries by chain date, newest first.

    Each entry carries its chain date (`occurred_at`), when it was recorded and which of the two dates it is based
    on (`time_basis`). Pages are bound to their filters: a cursor reused under other filters is refused with
    `invalid_cursor`. Paging is a live view: an entry reconciliation records later with an earlier chain date can
    land on a page already read and be missed. `format=csv` streams every matching entry from one snapshot, with no
    cap, and is the complete record; `X-Export-As-Of` says when that snapshot was taken.
    """
    start, end = _aware(since), _aware(until)
    if start is not None and end is not None and end <= start:
        raise _invalid_period()
    wallet = _live_wallet()
    network = wallet["network"]
    filters = {"since": start, "until": end, "kind": kind}
    applied = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in filters.items() if v is not None}
    finance = wallet_finance_repo()
    if format == "csv":
        stack, (as_of, rows) = open_export(
            lambda timeout_ms: finance.export_ledger(
                wallet["id"], since=start, until=end, kind=kind, timeout_ms=timeout_ms
            )
        )
        export = CsvExport(stack, _ledger_csv(rows, network, json.dumps(applied, sort_keys=True), as_of))
        filename = f"wallet-ledger_{_file_stamp(start, 'all')}_{_file_stamp(end, 'now')}.csv"
        return StreamingResponse(
            stream_export(export),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Export-As-Of": as_of.isoformat(),
            },
            background=BackgroundTask(export.close),
        )
    digest = filters_hash(filters)
    after = None
    if cursor:
        try:
            after = decode_cursor(cursor, sort=_LEDGER_SORT, order=_LEDGER_ORDER, filters_hash=digest)
        except InvalidCursor:
            raise HTTPException(status_code=422, detail={"code": "invalid_cursor"}) from None
    try:
        page = finance.ledger_page(wallet["id"], since=start, until=end, kind=kind, after=after, limit=limit)
    except InvalidFinanceQuery:
        raise HTTPException(status_code=422, detail={"code": "invalid_cursor"}) from None
    next_cursor = (
        None
        if page.next_after is None
        else encode_cursor(_LEDGER_SORT, _LEDGER_ORDER, digest, page.next_after[0], page.next_after[1])
    )
    return {
        "entries": [_ledger_entry(row, network) for row in page.rows],
        "next_cursor": next_cursor,
        "last_page": next_cursor is None,
        "total": page.total,
        "applied_filters": applied,
        "timezone": "UTC",
        "as_of": page.as_of,
    }


def _scope_exists(scope: str, scope_id: str) -> bool:
    if scope == "user":
        return users_repo().get_by_id(scope_id) is not None
    repo = wallet_repo()
    if scope == "wallet":
        return repo.get_wallet(scope_id) is not None
    if scope == "mandate":
        return repo.get_mandate(scope_id) is not None
    return any(m["id"] == scope_id for m in repo.list_merchants())


@router.get("/exposure", response_model=ExposureView)
def wallet_exposure(
    scope: Literal["wallet", "user", "mandate", "merchant"] = Query(...),
    id: str | None = Query(None, min_length=1, max_length=200),
    _reader: dict = Depends(_wallet_reader),
):
    """Remaining Exposure of a scope right now: money reserved or signed that has not settled or been released.

    `id` names the person, mandate or merchant; it defaults to the live wallet for `scope=wallet` and is required
    otherwise (`id_required`). An id that names nothing and has nothing pending is `exposure_scope_not_found`, never
    a zero.
    """
    if id is None:
        if scope != "wallet":
            raise HTTPException(status_code=422, detail={"code": "id_required"})
        id = _live_wallet()["id"]
    figures = wallet_finance_repo().exposure(scope, id)
    if not figures["count"] and not _scope_exists(scope, id):
        raise HTTPException(status_code=404, detail={"code": "exposure_scope_not_found"})
    return exposure_view(scope, id, figures, as_of=figures["as_of"])


_DEFAULT_DAYS = 30
_MAX_DAYS = 366
_TOP_ORDER = ["settled_desc", "pending_desc", "id_asc"]


class SpendDay(BaseModel):
    day: date
    settled_usd: str
    pending_usd: str | None


class SpendTrend(BaseModel):
    basis: Literal["reservation", "chain"]
    timezone: Literal["UTC"]
    as_of: datetime
    since: date
    until: date
    previous_since: date
    previous_until: date
    days: list[SpendDay]
    total_usd: str
    pending_total_usd: str | None
    previous_total_usd: str
    change_pct: str | None
    current_period_complete: bool
    recorded_basis_entries: int | None
    previous_recorded_basis_entries: int | None
    reconciled_through_block: int | None
    scan_checked_at: datetime | None


class TopSpendRow(BaseModel):
    merchant: MerchantRef | None = None
    person: PersonRef | None = None
    agent: AgentRef | None = None
    settled_usd: str
    pending_usd: str
    purchase_count: int


class TopSpend(BaseModel):
    dimension: Literal["merchant", "person", "agent"]
    basis: Literal["reservation"]
    timezone: Literal["UTC"]
    as_of: datetime
    since: date
    until: date
    order_by: list[str]
    rows: list[TopSpendRow]


def _day_period(since: date | None, until: date | None) -> tuple[date, date]:
    end = until or (datetime.now(UTC).date() + timedelta(days=1))
    start = since or (end - timedelta(days=_DEFAULT_DAYS))
    if end <= start:
        raise _invalid_period()
    if (end - start).days > _MAX_DAYS:
        raise HTTPException(status_code=422, detail={"code": "period_too_long", "max_days": _MAX_DAYS})
    return start, end


def _change_pct(current: int, previous: int) -> str | None:
    if previous == 0:
        return None
    change = Decimal(current - previous) * 100 / Decimal(previous)
    return str(change.quantize(Decimal("0.1"), rounding=ROUND_HALF_EVEN))


@router.get("/trend", response_model=SpendTrend)
def wallet_spend_trend(
    since: date | None = Query(None, description="First UTC day (inclusive); defaults to 30 days before `until`."),
    until: date | None = Query(None, description="UTC day the period ends before (exclusive); defaults to tomorrow."),
    basis: Literal["reservation", "chain"] = Query("reservation"),
    _reader: dict = Depends(_wallet_reader),
):
    """Daily spend of the Agent Wallet over a period of at most 366 UTC days, next to the period of the same length just before it.

    `basis=reservation` dates a purchase by its reservation date and reports settled and pending spend per day, the
    basis of allowance and mandate usage; the chain-only fields below are null on it. `basis=chain` dates settled
    spend by the block time of its settlement and reports no pending figure; `recorded_basis_entries` and
    `previous_recorded_basis_entries` count, per period, settlements dated by their recording time because no block
    time was stored, and `reconciled_through_block` with `scan_checked_at` say how far reconciliation has got: days
    after `scan_checked_at` may still be incomplete. A day without purchases is a real zero. `change_pct` compares
    settled totals and is null when the previous period has none. `current_period_complete` is false while the
    period still includes today, so the change compares a partial day with full ones and reads as "so far".
    """
    start, end = _day_period(since, until)
    previous_start = start - (end - start)
    wallet = _live_wallet()
    try:
        series = wallet_finance_repo().daily_spend(wallet["id"], previous_start, end, basis)
    except InvalidFinanceQuery:
        raise _invalid_period() from None
    previous = [d for d in series.days if d[0] < start]
    current = [d for d in series.days if d[0] >= start]
    total = sum(d[1] for d in current)
    previous_total = sum(d[1] for d in previous)
    reservation = basis == "reservation"
    scanned = not reservation and wallet.get("scan_cursor_hash") is not None
    return {
        "basis": basis,
        "timezone": "UTC",
        "as_of": series.as_of,
        "since": start,
        "until": end,
        "previous_since": previous_start,
        "previous_until": start,
        "days": [
            {"day": day, "settled_usd": atomic_to_usd(settled), "pending_usd": _usd(pending) if reservation else None}
            for day, settled, pending, _recorded in current
        ],
        "total_usd": atomic_to_usd(total),
        "pending_total_usd": atomic_to_usd(sum(d[2] for d in current)) if reservation else None,
        "previous_total_usd": atomic_to_usd(previous_total),
        "change_pct": _change_pct(total, previous_total),
        "current_period_complete": end <= series.as_of.astimezone(UTC).date(),
        "recorded_basis_entries": None if reservation else sum(d[3] for d in current),
        "previous_recorded_basis_entries": None if reservation else sum(d[3] for d in previous),
        "reconciled_through_block": int(wallet["scan_cursor_block"]) if scanned else None,
        "scan_checked_at": None if reservation else wallet.get("scan_checked_at"),
    }


def _top_ref(dimension: str, row: dict[str, Any]) -> dict[str, Any]:
    if dimension == "merchant":
        return {
            "merchant": merchant_ref(
                row["key"], origin=row["merchant_origin"], display_name=row["merchant_display_name"]
            )
        }
    if dimension == "person":
        return {
            "person": person_ref(
                row["key"], name=row["person_name"], email=row["person_email"], exists=row["person_exists"]
            )
        }
    return {"agent": agent_ref(row["key"], name=row["agent_name"], exists=row["agent_exists"])}


@router.get("/top", response_model=TopSpend)
def wallet_top_spend(
    dimension: Literal["merchant", "person", "agent"] = Query(...),
    since: date | None = Query(None, description="First UTC day (inclusive); defaults to 30 days before `until`."),
    until: date | None = Query(None, description="UTC day the period ends before (exclusive); defaults to tomorrow."),
    limit: int = Query(5, ge=1, le=MAX_TOP),
    _reader: dict = Depends(_wallet_reader),
):
    """The Merchants, Funding Users or agents with the most spend in a period, by reservation date (UTC).

    Rows are ordered by settled spend, then pending spend, both descending, then by id; `order_by` states it.
    A deleted person or agent keeps the id with `deleted: true`. Merchant `display_name` and `origin` are untrusted
    text. `purchase_count` counts settled and pending purchases; released and refused ones are not spend.
    """
    start, end = _day_period(since, until)
    wallet = _live_wallet()
    try:
        top = wallet_finance_repo().top_spend(wallet["id"], dimension, start, end, limit)
    except InvalidFinanceQuery:
        raise _invalid_period() from None
    return {
        "dimension": dimension,
        "basis": "reservation",
        "timezone": "UTC",
        "as_of": top.as_of,
        "since": start,
        "until": end,
        "order_by": _TOP_ORDER,
        "rows": [
            {
                **_top_ref(dimension, row),
                "settled_usd": atomic_to_usd(int(row["settled"])),
                "pending_usd": atomic_to_usd(int(row["pending"])),
                "purchase_count": int(row["purchase_count"]),
            }
            for row in top.rows
        ],
    }


@router.get("/agents", response_model=list[AgentRef])
def search_wallet_agents(
    q: str = Query("", max_length=200),
    limit: int = Query(50, ge=1, le=MAX_PAGE),
    _reader: dict = Depends(_wallet_reader),
):
    """Agents that made a purchase or hold a Spending Mandate, to filter records by.

    Matches id or name; an empty query lists them all up to `limit`. A deleted agent keeps the id and shows
    `deleted: true`. Agent names are untrusted text.
    """
    return [
        AgentRef(id=r["id"], name=r.get("name"), deleted=not r.get("exists"))
        for r in wallet_finance_repo().search_agents(q.strip(), limit)
    ]
