from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from app.auth.access import require_resource_access
from app.auth.dependencies import require_human_credential
from app.resource_types import ResourceType
from src.audit_helpers import log_safe
from src.repositories import wallet_repo
from src.wallet.chain import ChainUnavailable, chain_client
from src.wallet.mandates import MandateRefused, parse_usd
from src.wallet.notices import render_notice
from src.wallet.refusals import WalletRefused
from src.wallet.units import atomic_to_usd

router = APIRouter(prefix="/api/v1/wallet", tags=["wallet-finance"])

_wallet_manager = require_resource_access(ResourceType.WALLET, "default")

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
    "kind",
    "response_size",
    "response_sha256",
)
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


class WalletOverview(BaseModel):
    address: str
    network: str
    status: str
    balance_usd: str | None
    balance_error: str | None
    outstanding_usd: str
    settled_today_usd: str
    settled_month_usd: str
    signed_count: int
    scan_cursor_block: int
    scan_halted_reason: str | None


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
    kind: Literal["fetch", "access"]
    response_size: int | None
    response_sha256: str | None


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
        "kind": row["kind"],
        "response_size": row["response_size"],
        "response_sha256": row["response_sha256"],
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
                _csv_cell(view["kind"]),
                _csv_cell(view["response_size"]),
                _csv_cell(view["response_sha256"]),
            ]
        )
    return out.getvalue()


def _live_wallet(repo) -> dict[str, Any]:
    wallet = repo.get_active_wallet()
    if wallet is None:
        raise HTTPException(status_code=404, detail={"code": "wallet_not_provisioned"})
    return wallet


def _balance(wallet: dict[str, Any]) -> tuple[str | None, str | None]:
    try:
        chain = chain_client(wallet["network"])
        if chain.chain_id() != wallet["chain_id"]:
            return None, "chain_mismatch"
        return atomic_to_usd(chain.balance_of(wallet["asset"], wallet["address"])), None
    except WalletRefused:
        return None, "not_configured"
    except ChainUnavailable:
        return None, "chain_unavailable"


def _transition(from_status: str, to_status: str, action: str, actor: dict) -> dict[str, Any]:
    repo = wallet_repo()
    wallet, changed = repo.transition_live_wallet(from_status, to_status)
    if wallet is None:
        raise HTTPException(status_code=404, detail={"code": "wallet_not_provisioned"})
    if not changed:
        raise HTTPException(status_code=409, detail={"code": f"wallet_not_{from_status}"})
    log_safe(
        user_id=actor["id"],
        action=action,
        resource=f"wallet:{wallet['id']}",
        params={"wallet_id": wallet["id"]},
    )
    return wallet


@router.get("/overview", response_model=WalletOverview)
def wallet_overview(_actor: dict = Depends(_wallet_manager)):
    """The Agent Wallet's address, status, on-chain balance, outstanding and settled spend."""
    repo = wallet_repo()
    wallet = _live_wallet(repo)
    totals = repo.wallet_totals(wallet["id"], datetime.now(UTC))
    balance_usd, balance_error = _balance(wallet)
    return {
        "address": wallet["address"],
        "network": wallet["network"],
        "status": wallet["status"],
        "balance_usd": balance_usd,
        "balance_error": balance_error,
        "outstanding_usd": atomic_to_usd(totals["outstanding"]),
        "settled_today_usd": atomic_to_usd(totals["settled_today"]),
        "settled_month_usd": atomic_to_usd(totals["settled_month"]),
        "signed_count": totals["signed_count"],
        "scan_cursor_block": wallet["scan_cursor_block"],
        "scan_halted_reason": wallet["scan_halted_reason"],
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
    row = repo.update_merchant(merchant_id, body.status, reason, daily, monthly)
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "merchant_not_found"})
    view = _merchant_view(row, repo.merchant_totals(datetime.now(UTC)))
    log_safe(
        user_id=actor["id"],
        action="wallet.merchant.update",
        resource=f"merchant:{merchant_id}",
        params={
            "merchant_id": merchant_id,
            "status": view["status"],
            "daily_usd": view["daily_usd"],
            "monthly_usd": view["monthly_usd"],
        },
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
    wallet = repo.resume_scan(wallet_id)
    if wallet is None:
        raise HTTPException(status_code=409, detail={"code": "scan_not_halted"})
    log_safe(
        user_id=actor["id"],
        action="wallet.scan.resume",
        resource=f"wallet:{wallet_id}",
        params={"wallet_id": wallet_id},
    )
    return wallet
