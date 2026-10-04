from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from app.api.wallet_refs import AttentionView, PersonRef, live_condition_view, person_ref
from app.auth.access import WALLET_READ_IDS, require_any_resource_access, require_resource_access, wallet_can_control
from app.auth.dependencies import require_human_credential
from app.instance_config import get_value
from app.resource_types import ResourceType
from src.repositories import users_repo, wallet_finance_repo, wallet_repo
from src.wallet.attention import live_conditions, reconciliation_status
from src.wallet.chain import ChainUnavailable, chain_client
from src.wallet.control_audit import control_state, log_control_change
from src.wallet.mandates import MandateRefused, parse_usd
from src.wallet.networks import BASE
from src.wallet.notices import render_notice
from src.wallet.refusals import WalletRefused
from src.wallet.units import atomic_to_usd, usd_to_atomic

router = APIRouter(prefix="/api/v1/wallet", tags=["wallet-finance"])

_wallet_manager = require_resource_access(ResourceType.WALLET, "default")
_wallet_reader = require_any_resource_access(ResourceType.WALLET, WALLET_READ_IDS)

_CSV_COLUMNS = (
    "reserved_at",
    "funding_user",
    "agent",
    "session",
    "turn",
    "merchant",
    "url",
    "purpose",
    "amount_usd",
    "state",
    "tx_hash",
    "response_status",
)
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


class CurrentFigures(BaseModel):
    as_of: datetime
    ledger_balance_usd: str | None
    ledger_unknown_reason: Literal["no_journal_entries"] | None
    available_usd: str | None
    pending_usd: str
    pending_count: int
    signed_pending_usd: str
    signed_count: int


class ChainObservation(BaseModel):
    balance_usd: str | None
    error: Literal["chain_mismatch", "not_configured", "chain_unavailable"] | None
    observed_at: datetime | None


class ReconciliationState(BaseModel):
    status: Literal["current", "delayed", "halted"]
    checked_at: datetime | None
    cursor_block: int | None
    halted_reason: str | None


class LastDeposit(BaseModel):
    amount_usd: str
    at: datetime
    tx_hash: str | None


class WalletOverview(BaseModel):
    address: str
    network: str
    funds: Literal["real", "test"]
    asset: Literal["USDC"]
    chain_id: int
    status: str
    status_changed_by: PersonRef | None
    status_changed_at: datetime | None
    status_reason: str | None
    current: CurrentFigures
    chain: ChainObservation
    reconciliation: ReconciliationState
    settled_today_usd: str
    settled_month_usd: str
    period_basis: Literal["reservation_date"]
    timezone: Literal["UTC"]
    last_deposit: LastDeposit | None
    low_balance_threshold_usd: str | None
    attention: list[AttentionView]
    can_control: bool


class WalletState(BaseModel):
    id: str
    address: str
    network: str
    status: str


class ResumeScanBody(BaseModel):
    wallet_id: str | None = None


class FinancePurchaseView(BaseModel):
    id: str
    reserved_at: datetime
    funding_user_id: str
    agent_id: str
    session_id: str | None
    turn_id: str | None
    mandate_id: str
    merchant_id: str | None
    merchant_origin: str | None
    url: str
    purpose: str | None
    amount_usd: str
    state: str
    refusal: str | None
    tx_hash: str | None
    response_status: int | None
    network: str


class MerchantView(BaseModel):
    id: str
    origin: str
    pay_to: str
    network: str
    display_name: str | None
    status: str
    status_reason: str | None
    daily_usd: str | None
    monthly_usd: str | None
    published_max_usd: str | None
    spent_today_usd: str
    spent_month_usd: str
    outstanding_usd: str
    first_seen_agent_id: str | None
    created_at: datetime
    updated_at: datetime


class WalletNoticeView(BaseModel):
    id: str
    kind: str
    title: str
    message: str
    created_at: datetime
    delivered_at: datetime | None


class WalletNotices(BaseModel):
    notices: list[WalletNoticeView]


class MerchantStatusBody(BaseModel):
    status: Literal["observed", "blocked", "promoted"]
    reason: str | None = Field(default=None, max_length=500)
    daily_usd: str | None = None
    monthly_usd: str | None = None


def _usd_or_none(value: int | None) -> str | None:
    return None if value is None else atomic_to_usd(value)


def _purchase_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "reserved_at": row["reserved_at"],
        "funding_user_id": row["funding_user_id"],
        "agent_id": row["agent_id"],
        "session_id": row["session_id"],
        "turn_id": row["turn_id"],
        "mandate_id": row["mandate_id"],
        "merchant_id": row["merchant_id"],
        "merchant_origin": row["merchant_origin"],
        "url": row["url"],
        "purpose": row["purpose"],
        "amount_usd": atomic_to_usd(row["amount_atomic"]),
        "state": row["state"],
        "refusal": row["refusal"],
        "tx_hash": row["tx_hash"],
        "response_status": row["response_status"],
        "network": row["network"],
    }


_NO_SPEND = {"settled_today": 0, "settled_month": 0, "outstanding": 0}


def _merchant_view(row: dict[str, Any], totals: dict[str, dict[str, int]]) -> dict[str, Any]:
    spend = totals.get(row["id"], _NO_SPEND)
    return {
        "id": row["id"],
        "origin": row["origin"],
        "pay_to": row["pay_to"],
        "network": row["network"],
        "display_name": row["display_name"],
        "status": row["status"],
        "status_reason": row["status_reason"],
        "daily_usd": _usd_or_none(row["daily_atomic"]),
        "monthly_usd": _usd_or_none(row["monthly_atomic"]),
        "published_max_usd": _usd_or_none(row["published_max_atomic"]),
        "spent_today_usd": atomic_to_usd(spend["settled_today"]),
        "spent_month_usd": atomic_to_usd(spend["settled_month"]),
        "outstanding_usd": atomic_to_usd(spend["outstanding"]),
        "first_seen_agent_id": row["first_seen_agent_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return f"'{text}" if text.startswith(_FORMULA_PREFIXES) else text


def _purchases_csv(rows: list[dict[str, Any]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(_CSV_COLUMNS)
    for row in rows:
        view = _purchase_view(row)
        writer.writerow(
            [
                _csv_cell(view["reserved_at"].isoformat()),
                _csv_cell(view["funding_user_id"]),
                _csv_cell(view["agent_id"]),
                _csv_cell(view["session_id"]),
                _csv_cell(view["turn_id"]),
                _csv_cell(view["merchant_origin"]),
                _csv_cell(view["url"]),
                _csv_cell(view["purpose"]),
                _csv_cell(view["amount_usd"]),
                _csv_cell(view["state"]),
                _csv_cell(view["tx_hash"]),
                _csv_cell(view["response_status"]),
            ]
        )
    return out.getvalue()


def _live_wallet(repo) -> dict[str, Any]:
    wallet = repo.get_active_wallet()
    if wallet is None:
        raise HTTPException(status_code=404, detail={"code": "wallet_not_provisioned"})
    return wallet


def _chain_balance(wallet: dict[str, Any]) -> tuple[int | None, str | None]:
    try:
        chain = chain_client(wallet["network"])
        if chain.chain_id() != wallet["chain_id"]:
            return None, "chain_mismatch"
        return chain.balance_of(wallet["asset"], wallet["address"]), None
    except WalletRefused:
        return None, "not_configured"
    except ChainUnavailable:
        return None, "chain_unavailable"


def _balance(wallet: dict[str, Any]) -> tuple[str | None, str | None]:
    balance, error = _chain_balance(wallet)
    return _usd_or_none(balance), error


def _person(user_id: str | None) -> PersonRef | None:
    if not user_id:
        return None
    user = users_repo().get_by_id(user_id)
    return person_ref(
        user_id,
        name=user.get("name") if user else None,
        email=user.get("email") if user else None,
        exists=user is not None,
    )


def _low_balance_threshold() -> int | None:
    try:
        return usd_to_atomic(str(get_value("wallet", "low_balance_usd", default="10")))
    except ValueError:
        return None


def _minutes(key: str, default: int) -> timedelta:
    return timedelta(minutes=int(get_value("wallet", key, default=default)))


def _transition(from_status: str, to_status: str, action: str, actor: dict) -> dict[str, Any]:
    repo = wallet_repo()
    before, wallet, changed = repo.transition_live_wallet(from_status, to_status, by=actor["id"], reason=None)
    if before is None:
        raise HTTPException(status_code=404, detail={"code": "wallet_not_provisioned"})
    if not changed or wallet is None:
        raise HTTPException(status_code=409, detail={"code": f"wallet_not_{from_status}"})
    log_control_change(
        actor["id"],
        action,
        f"wallet:{wallet['id']}",
        control_state("wallet", before),
        control_state("wallet", wallet),
        None,
    )
    return wallet


@router.get("/overview", response_model=WalletOverview)
def wallet_overview(actor: dict = Depends(_wallet_reader)):
    """The Agent Wallet's status, current figures from one snapshot, the live chain balance and what needs attention.

    `current` is read in one database snapshot (`as_of`); `available_usd` is the ledger balance minus pending and is
    null when the ledger has no entries. `chain` is a separate live read with its own `observed_at`. Settled today and
    this month are dated by reservation date in UTC.
    """
    repo = wallet_repo()
    wallet = _live_wallet(repo)
    now = datetime.now(UTC)
    finance = wallet_finance_repo()
    snapshot = finance.finance_snapshot(wallet["id"], now)
    if snapshot is None:
        raise HTTPException(status_code=404, detail={"code": "wallet_not_provisioned"})
    chain_balance, chain_error = _chain_balance(wallet)
    observed_at = datetime.now(UTC) if chain_error is None else None
    threshold = _low_balance_threshold()
    stale_after = _minutes("reconciliation_stale_minutes", 30)
    conditions = live_conditions(
        wallet_id=wallet["id"],
        balance_atomic=chain_balance if threshold is not None else None,
        low_balance_atomic=threshold or 0,
        halted_reason=snapshot.halted_reason,
        scan_checked_at=snapshot.scan_checked_at,
        stale_after=stale_after,
        overdue=finance.overdue_signed(wallet["id"], now - _minutes("unresolved_alert_minutes", 15)),
        unexplained=finance.unexplained_since(
            wallet["id"], now - timedelta(days=int(get_value("wallet", "attention_window_days", default=7)))
        ),
        now=now,
    )
    deposit = snapshot.last_deposit
    return {
        "address": wallet["address"],
        "network": wallet["network"],
        "funds": "real" if wallet["network"] == BASE.key else "test",
        "asset": "USDC",
        "chain_id": wallet["chain_id"],
        "status": wallet["status"],
        "status_changed_by": _person(wallet.get("status_changed_by")),
        "status_changed_at": wallet.get("status_changed_at"),
        "status_reason": wallet.get("status_reason"),
        "current": {
            "as_of": snapshot.as_of,
            "ledger_balance_usd": _usd_or_none(snapshot.ledger_balance),
            "ledger_unknown_reason": snapshot.ledger_unknown_reason,
            "available_usd": _usd_or_none(snapshot.available),
            "pending_usd": atomic_to_usd(snapshot.pending),
            "pending_count": snapshot.pending_count,
            "signed_pending_usd": atomic_to_usd(snapshot.signed_pending),
            "signed_count": snapshot.signed_count,
        },
        "chain": {"balance_usd": _usd_or_none(chain_balance), "error": chain_error, "observed_at": observed_at},
        "reconciliation": {
            "status": reconciliation_status(snapshot.halted_reason, snapshot.scan_checked_at, stale_after, now),
            "checked_at": snapshot.scan_checked_at,
            "cursor_block": snapshot.cursor_block,
            "halted_reason": snapshot.halted_reason,
        },
        "settled_today_usd": atomic_to_usd(snapshot.settled_today),
        "settled_month_usd": atomic_to_usd(snapshot.settled_month),
        "period_basis": "reservation_date",
        "timezone": "UTC",
        "last_deposit": None
        if deposit is None
        else {
            "amount_usd": atomic_to_usd(deposit["amount_atomic"]),
            "at": deposit["occurred_at"],
            "tx_hash": deposit["tx_hash"],
        },
        "low_balance_threshold_usd": _usd_or_none(threshold),
        "attention": [live_condition_view(c) for c in conditions],
        "can_control": wallet_can_control(actor),
    }


@router.get("/finance/purchases", response_model=list[FinancePurchaseView])
def list_wallet_purchases(
    user_id: str | None = None,
    agent_id: str | None = None,
    merchant_id: str | None = None,
    mandate_id: str | None = None,
    state: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = Query(100, ge=1, le=1000),
    format: Literal["json", "csv"] = "json",
    _actor: dict = Depends(_wallet_manager),
):
    """Wallet Purchases across every user, newest first, as JSON or CSV."""
    rows = wallet_repo().list_purchases(
        user_id=user_id,
        agent_id=agent_id,
        merchant_id=merchant_id,
        mandate_id=mandate_id,
        state=state,
        since=since,
        until=until,
        limit=limit,
    )
    if format == "csv":
        return Response(
            content=_purchases_csv(rows),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="wallet-purchases.csv"'},
        )
    return [_purchase_view(r) for r in rows]


@router.get("/merchants", response_model=list[MerchantView])
def list_merchants(_actor: dict = Depends(_wallet_manager)):
    """Every Merchant an agent has paid or tried to pay, with its status and spend.

    `spent_today_usd` and `spent_month_usd` are settled Wallet Purchases in the current UTC day and month;
    `outstanding_usd` is reserved or signed and not yet settled.
    """
    repo = wallet_repo()
    totals = repo.merchant_totals(datetime.now(UTC))
    return [_merchant_view(r, totals) for r in repo.list_merchants()]


@router.get("/notices", response_model=WalletNotices)
def list_wallet_notices(
    limit: int = Query(50, ge=1, le=500),
    kind: str | None = None,
    before: datetime | None = None,
    before_id: str | None = None,
    _actor: dict = Depends(_wallet_manager),
):
    """Every Agent Wallet notice, delivered or not, newest first.

    This list is the lasting record of the notices: in-app delivery reaches only people online at that moment, and
    email goes out only where the instance has mail configured. `kind` narrows it to one notice kind. `before` (with
    `before_id` to break a tie) is an exclusive keyset cursor: pass the `created_at` and `id` of the last notice of
    the previous page to get the next, older one.
    """
    rows = wallet_repo().list_notices(limit=limit, kind=kind, before=before, before_id=before_id)
    notices = []
    for row in rows:
        title, message = render_notice(row["kind"], row["payload"])
        notices.append(
            {
                "id": row["id"],
                "kind": row["kind"],
                "title": title,
                "message": message,
                "created_at": row["created_at"],
                "delivered_at": row["delivered_at"],
            }
        )
    return {"notices": notices}


@router.patch("/merchants/{merchant_id}", response_model=MerchantView)
def set_merchant_status(
    merchant_id: str,
    body: MerchantStatusBody,
    _human: dict = Depends(require_human_credential),
    actor: dict = Depends(_wallet_manager),
):
    """Block, promote (with its own daily and monthly USD ceilings) or reset a Merchant."""
    repo = wallet_repo()
    reason: str | None = None
    daily: int | None = None
    monthly: int | None = None
    if body.status == "blocked":
        reason = (body.reason or "").strip()
        if not reason:
            raise HTTPException(status_code=422, detail={"code": "reason_required"})
    elif body.status == "promoted":
        if body.daily_usd is None or body.monthly_usd is None:
            raise HTTPException(status_code=422, detail={"code": "amounts_required"})
        try:
            daily = parse_usd(body.daily_usd, "daily_usd")
            monthly = parse_usd(body.monthly_usd, "monthly_usd")
        except MandateRefused as exc:
            raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)}) from None
    changed = repo.update_merchant(merchant_id, body.status, reason, daily, monthly, by=actor["id"])
    if changed is None:
        raise HTTPException(status_code=404, detail={"code": "merchant_not_found"})
    before, row = changed
    view = _merchant_view(row, repo.merchant_totals(datetime.now(UTC)))
    log_control_change(
        actor["id"],
        "wallet.merchant.update",
        f"merchant:{merchant_id}",
        control_state("merchant", before),
        control_state("merchant", row),
        reason,
    )
    return view


@router.post("/freeze", response_model=WalletState)
def freeze_wallet(_human: dict = Depends(require_human_credential), actor: dict = Depends(_wallet_manager)):
    """Freeze the Agent Wallet: every new Wallet Purchase is refused until it is unfrozen."""
    return _transition("active", "frozen", "wallet.freeze", actor)


@router.post("/unfreeze", response_model=WalletState)
def unfreeze_wallet(_human: dict = Depends(require_human_credential), actor: dict = Depends(_wallet_manager)):
    """Unfreeze the Agent Wallet so Wallet Purchases are accepted again."""
    return _transition("frozen", "active", "wallet.unfreeze", actor)


@router.post("/resume-scan", response_model=WalletState)
def resume_wallet_scan(
    body: ResumeScanBody | None = None,
    _human: dict = Depends(require_human_credential),
    actor: dict = Depends(_wallet_manager),
):
    """Resume halted reconciliation of a wallet (default: the live one) after someone checked the chain.

    The next reconciliation run re-validates the scan cursor against the chain and halts again if it still disagrees.
    New Wallet Purchases are refused (`wallet_halted`) while a wallet is halted.
    """
    repo = wallet_repo()
    wallet_id = body.wallet_id if body is not None else None
    if wallet_id is None:
        wallet_id = _live_wallet(repo)["id"]
    elif repo.get_wallet(wallet_id) is None:
        raise HTTPException(status_code=404, detail={"code": "wallet_not_found"})
    resumed = repo.resume_scan(wallet_id)
    if resumed is None:
        raise HTTPException(status_code=409, detail={"code": "scan_not_halted"})
    before, wallet = resumed
    log_control_change(
        actor["id"],
        "wallet.scan.resume",
        f"wallet:{wallet_id}",
        control_state("wallet", before),
        control_state("wallet", wallet),
        None,
    )
    return wallet
