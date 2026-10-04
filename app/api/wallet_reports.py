from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from app.api.wallet_export import CsvExport, open_export, stream_export
from app.api.wallet_finance import _balance
from app.api.wallet_refs import ExposureView, exposure_view
from app.auth.access import WALLET_READ_IDS, require_any_resource_access
from app.instance_config import get_value
from app.resource_types import ResourceType
from src.repositories import users_repo, wallet_finance_repo, wallet_repo
from src.repositories.wallet_finance_pg import MAX_PAGE, InvalidFinanceQuery
from src.wallet.attention import reconciliation_status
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
    read yet, a non-zero difference is expected and is not money gone missing.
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
    status = reconciliation_status(snapshot.halted_reason, snapshot.scan_checked_at, _stale_after(), now)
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
