from __future__ import annotations

import csv
import io
import json
import logging
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from app.api.wallet_export import CsvExport, open_export, stream_export
from app.api.wallet_refs import (
    AgentRef,
    AttentionView,
    ExposureView,
    MerchantRef,
    NoticeItemView,
    PersonRef,
    RelatedRef,
    agent_ref,
    exposure_view,
    live_condition_view,
    merchant_ref,
    notice_item_view,
    notice_related,
    notice_status,
    person_ref,
)
from app.auth.access import (
    WALLET_READ_IDS,
    require_any_resource_access,
    require_resource_access,
    require_wallet_notice_manager,
    wallet_can_control,
    wallet_can_manage_notices,
)
from app.auth.dependencies import require_human_credential
from app.instance_config import get_value
from app.resource_types import ResourceType
from src.repositories import agents_repo, users_repo, wallet_finance_repo, wallet_repo
from src.repositories.wallet_finance_pg import InvalidFinanceQuery, PurchaseFilter
from src.repositories.wallet_pg import NOTICE_STATUS_SQL
from src.wallet.attention import (
    ACTION_NOTICE_KINDS,
    FOLDED_WHILE_STALLED,
    STALLED_KINDS,
    AttentionSettings,
    LiveCondition,
    ScanFailure,
    ScanView,
    attention_queue,
    is_folded_while_stalled,
    live_conditions,
    notice_incident_key,
    notice_severity,
    notice_workflow,
    reconciliation_status,
)
from src.wallet.chain import ChainUnavailable, chain_client
from src.wallet.control_audit import ControlAudit, ControlAuditFailed
from src.wallet.cursor import InvalidCursor, decode_cursor, encode_cursor, filters_hash
from src.wallet.mandates import MandateRefused, effective_status, parse_usd
from src.wallet.networks import BASE
from src.people.text import matches_all, terms
from src.wallet.notices import render_notice
from src.wallet.purchase_semantics import DeliveryOutcome, PaymentState, delivery_outcome
from src.wallet.refusals import WalletRefused
from src.wallet.shortfall import UnknownReason, observe_balance
from src.wallet.units import atomic_to_usd, usd_to_atomic

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/wallet", tags=["wallet-finance"])

_wallet_manager = require_resource_access(ResourceType.WALLET, "default")
_wallet_reader = require_any_resource_access(ResourceType.WALLET, WALLET_READ_IDS)
_NOTICE_SCAN_BATCH = 500

_CSV_COLUMNS = (
    "purchase_id",
    "reserved_at",
    "resolved_at",
    "funding_user_id",
    "funding_user_email",
    "funding_user_name",
    "agent_id",
    "agent_name",
    "mandate_id",
    "merchant_id",
    "merchant_origin",
    "url",
    "purpose",
    "amount_usd",
    "payment_state",
    "delivery_outcome",
    "network",
    "asset",
    "tx_hash",
    "response_status",
    "kind",
    "response_size",
    "response_sha256",
    "spent_by_user_id",
    "spent_by_email",
    "spent_by_name",
    "export_filters",
    "export_as_of",
)
_EXPLORERS = {"base": "https://basescan.org", "base-sepolia": "https://sepolia.basescan.org"}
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


class BalanceCheck(BaseModel):
    status: Literal["ok", "shortfall", "unknown"]
    shortfall_usd: str | None
    block: int | None
    observed_at: datetime
    unknown_reason: UnknownReason | None


class ReconciliationState(BaseModel):
    status: Literal["current", "delayed", "halted"]
    checked_at: datetime | None
    cursor_block: int | None
    halted_reason: str | None
    checked_through: datetime | None
    failure: ScanFailure | None
    failure_detail: str | None
    failed_at: datetime | None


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
    balance_check: BalanceCheck
    reconciliation: ReconciliationState
    settled_today_usd: str
    settled_month_usd: str
    period_basis: Literal["reservation_date"]
    timezone: Literal["UTC"]
    last_deposit: LastDeposit | None
    low_balance_threshold_usd: str | None
    action_items: list[AttentionView]
    action_truncated: bool
    activity_items: list[NoticeItemView]
    activity_truncated: bool
    can_control: bool
    can_manage_notices: bool


class WalletState(BaseModel):
    id: str
    address: str
    network: str
    status: str
    status_changed_by: PersonRef | None
    status_changed_at: datetime | None
    status_reason: str | None
    scan_halted_reason: str | None


class WalletControlResult(BaseModel):
    before: WalletState
    after: WalletState
    exposure_before: ExposureView
    exposure: ExposureView
    after_is_current: bool


class FreezeBody(BaseModel):
    reason: str | None = None


class UnfreezeBody(BaseModel):
    reason: str | None = None


class ResumeScanBody(BaseModel):
    wallet_id: str | None = None
    reason: str | None = None


class FinancePurchaseView(BaseModel):
    id: str
    reserved_at: datetime
    resolved_at: datetime | None
    funding_user: PersonRef
    spent_by: PersonRef
    agent: AgentRef
    mandate_id: str
    merchant: MerchantRef | None
    url: str
    purpose: str | None
    amount_usd: str
    payment_state: PaymentState
    delivery_outcome: DeliveryOutcome
    refusal: str | None
    tx_hash: str | None
    network: str
    kind: Literal["fetch", "access"]
    response_size: int | None
    response_sha256: str | None


class AppliedPurchaseFilters(BaseModel):
    user_id: str | None = None
    agent_id: str | None = None
    merchant_id: str | None = None
    mandate_id: str | None = None
    state: list[PaymentState] | None = None
    since: datetime | None = None
    until: datetime | None = None
    q: str | None = None


class FinancePurchasePage(BaseModel):
    purchases: list[FinancePurchaseView]
    next_cursor: str | None
    last_page: bool
    total: int
    applied_filters: AppliedPurchaseFilters
    sort: Literal["reserved_at", "amount"]
    order: Literal["desc", "asc"]
    timezone: Literal["UTC"]
    as_of: datetime


class PurchaseMandateSummary(BaseModel):
    id: str
    task: str | None
    amount_usd: str
    period: str
    expires_at: datetime | None
    status: str


class TimelineEvent(BaseModel):
    event: Literal["reserved", "signed", "sent", "settled", "released", "refused"]
    at: datetime | None
    detail: str | None


class SettlementView(BaseModel):
    tx_hash: str
    block_number: int | None
    block_time: datetime | None
    explorer_url: str | None


class DeliveryView(BaseModel):
    outcome: DeliveryOutcome
    response_status: int | None
    body_retained: bool
    body_bytes: int | None
    truncated: bool


class PurchaseTechnicalView(BaseModel):
    session_id: str | None
    turn_id: str | None
    method: str
    request_sha256: str
    response_sha256: str | None
    nonce: str | None
    valid_before: datetime | None
    send_attempts: int


class FinancePurchaseDetail(FinancePurchaseView):
    expected_deliverable: str | None
    mandate: PurchaseMandateSummary | None
    timeline: list[TimelineEvent]
    settlement: SettlementView | None
    delivery: DeliveryView
    technical: PurchaseTechnicalView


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
    pending_usd: str
    first_seen_agent_id: str | None
    first_seen_agent: AgentRef | None
    purchase_count: int
    settled_count: int
    status_changed_by: PersonRef | None
    status_changed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class MerchantControlResult(BaseModel):
    before: MerchantView
    after: MerchantView
    exposure_before: ExposureView
    exposure: ExposureView
    after_is_current: bool


class WalletNoticeView(BaseModel):
    id: str
    kind: str
    severity: Literal["urgent", "warning", "info"]
    incident_key: str
    title: str
    message: str
    related: RelatedRef | None
    created_at: datetime
    delivered_at: datetime | None
    workflow: Literal["condition", "investigation", "activity"]
    status: Literal["open", "acknowledged", "resolved"]
    acknowledged_by: PersonRef | None
    acknowledged_at: datetime | None
    resolved_by: PersonRef | None
    resolved_at: datetime | None
    resolved_automatically: bool
    resolution_note: str | None


class WalletNoticeDetail(WalletNoticeView):
    payload: dict[str, Any]


class WalletNotices(BaseModel):
    notices: list[WalletNoticeView]
    can_manage_notices: bool


class NoticeControlResult(BaseModel):
    before: WalletNoticeView
    after: WalletNoticeView
    after_is_current: bool


class NoticeResolutionBody(BaseModel):
    note: Any = None


class MerchantStatusBody(BaseModel):
    status: Literal["observed", "blocked", "promoted"]
    reason: str | None = None
    daily_usd: str | None = None
    monthly_usd: str | None = None


def _usd_or_none(value: int | None) -> str | None:
    return None if value is None else atomic_to_usd(value)


def _purchase_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "reserved_at": row["reserved_at"],
        "resolved_at": row["resolved_at"],
        "funding_user": person_ref(
            row["funding_user_id"],
            name=row["funding_user_name"],
            email=row["funding_user_email"],
            exists=row["funding_user_exists"],
        ),
        "spent_by": person_ref(
            row["spent_by_user_id"],
            name=row["spent_by_name"],
            email=row["spent_by_email"],
            exists=row["spent_by_exists"],
        ),
        "agent": agent_ref(row["agent_id"], name=row["agent_name"], exists=row["agent_exists"]),
        "mandate_id": row["mandate_id"],
        "merchant": merchant_ref(
            row["merchant_id"], origin=row["merchant_origin"], display_name=row["merchant_display_name"]
        ),
        "url": row["url"],
        "purpose": row["purpose"],
        "amount_usd": atomic_to_usd(row["amount_atomic"]),
        "payment_state": row["state"],
        "delivery_outcome": delivery_outcome(int(row["send_attempts"] or 0), row["response_status"]),
        "refusal": row["refusal"],
        "tx_hash": row["tx_hash"],
        "network": row["network"],
        "kind": row["kind"],
        "response_size": row["response_size"],
        "response_sha256": row["response_sha256"],
    }


def _explorer_url(network: str, tx_hash: str) -> str | None:
    base = _EXPLORERS.get(network)
    return f"{base}/tx/{tx_hash}" if base else None


def _timeline(row: dict[str, Any]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = [{"event": "reserved", "at": row["reserved_at"], "detail": None}]
    if row["signed_at"] is not None or row["nonce"] is not None:
        events.append({"event": "signed", "at": row["signed_at"], "detail": None})
    attempts = int(row["send_attempts"] or 0)
    if attempts > 0:
        events.append({"event": "sent", "at": row["first_sent_at"], "detail": f"{attempts} attempt(s)"})
    if row["state"] == "settled":
        events.append({"event": "settled", "at": _settlement_block(row)[1], "detail": None})
    elif row["state"] in ("released", "refused"):
        events.append({"event": row["state"], "at": row["resolved_at"], "detail": row["refusal"]})
    return events


def _settlement_block(row: dict[str, Any]) -> tuple[int | None, datetime | None]:
    block_number, block_time = row["block_number"], row["block_time"]
    if block_time is None and row["tx_hash"]:
        event = next(
            (
                e
                for e in row.get("chain_events") or []
                if e.get("tx_hash") == row["tx_hash"] and e.get("block_time") is not None
            ),
            None,
        )
        if event is not None:
            block_time = event["block_time"]
            block_number = block_number if block_number is not None else event["block_number"]
    return block_number, block_time


def _purchase_detail(row: dict[str, Any]) -> dict[str, Any]:
    mandate = row["mandate"]
    tx_hash = row["tx_hash"]
    block_number, block_time = _settlement_block(row)
    return {
        **_purchase_view(row),
        "expected_deliverable": row["expected_deliverable"],
        "mandate": None
        if mandate is None
        else {
            "id": mandate["id"],
            "task": mandate["task"],
            "amount_usd": atomic_to_usd(mandate["amount_atomic"]),
            "period": mandate["period"],
            "expires_at": mandate["expires_at"],
            "status": effective_status(mandate),
        },
        "timeline": _timeline(row),
        "settlement": None
        if row["state"] != "settled" or not tx_hash
        else {
            "tx_hash": tx_hash,
            "block_number": block_number,
            "block_time": block_time,
            "explorer_url": _explorer_url(row["network"], tx_hash),
        },
        "delivery": {
            "outcome": delivery_outcome(int(row["send_attempts"] or 0), row["response_status"]),
            "response_status": row["response_status"],
            "body_retained": row["response_bytes"] is not None,
            "body_bytes": row["response_bytes"],
            "truncated": bool(row["response_truncated"]),
        },
        "technical": {
            "session_id": row["session_id"],
            "turn_id": row["turn_id"],
            "method": row["method"],
            "request_sha256": row["request_sha256"],
            "response_sha256": row["response_sha256"],
            "nonce": row["nonce"],
            "valid_before": row["valid_before"],
            "send_attempts": int(row["send_attempts"] or 0),
        },
    }


_NO_SPEND = {"settled_today": 0, "settled_month": 0, "outstanding": 0}


def _agent(agent_id: str | None) -> AgentRef | None:
    if not agent_id:
        return None
    agent = agents_repo().get_by_id(agent_id)
    return agent_ref(
        agent_id,
        name=agent.get("name") if agent else None,
        exists=agent is not None and agent.get("deleted_at") is None,
    )


class _Identities:
    def __init__(self) -> None:
        self._people: dict[str, PersonRef | None] = {}
        self._agents: dict[str, AgentRef | None] = {}

    def person(self, user_id: str | None) -> PersonRef | None:
        if not user_id:
            return None
        if user_id not in self._people:
            self._people[user_id] = _person(user_id)
        return self._people[user_id]

    def agent(self, agent_id: str | None) -> AgentRef | None:
        if not agent_id:
            return None
        if agent_id not in self._agents:
            self._agents[agent_id] = _agent(agent_id)
        return self._agents[agent_id]


def _merchant_view(
    row: dict[str, Any],
    totals: dict[str, dict[str, int]],
    counts: dict[str, dict[str, int]],
    first_seen_agent: AgentRef | None,
    status_changed_by: PersonRef | None,
) -> dict[str, Any]:
    spend = totals.get(row["id"], _NO_SPEND)
    count = counts.get(row["id"], {})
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
        "pending_usd": atomic_to_usd(spend["outstanding"]),
        "first_seen_agent_id": row["first_seen_agent_id"],
        "first_seen_agent": first_seen_agent,
        "purchase_count": int(count.get("total", 0)),
        "settled_count": int(count.get("settled", 0)),
        "status_changed_by": status_changed_by,
        "status_changed_at": row.get("status_changed_at"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _resolved_merchant_view(
    row: dict[str, Any],
    totals: dict[str, dict[str, int]],
    counts: dict[str, dict[str, int]],
    identities: _Identities,
) -> dict[str, Any]:
    return _merchant_view(
        row,
        totals,
        counts,
        identities.agent(row["first_seen_agent_id"]),
        identities.person(row.get("status_changed_by")),
    )


def _directory_merchant_view(
    row: dict[str, Any], totals: dict[str, dict[str, int]], counts: dict[str, dict[str, int]]
) -> dict[str, Any]:
    agent = agent_ref(
        row["first_seen_agent_id"], name=row["first_seen_agent_name"], exists=row["first_seen_agent_exists"]
    )
    person = person_ref(
        row.get("status_changed_by"),
        name=row["status_changed_by_name"],
        email=row["status_changed_by_email"],
        exists=row["status_changed_by_exists"],
    )
    return _merchant_view(row, totals, counts, agent, person)


def _csv_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return f"'{text}" if text.startswith(_FORMULA_PREFIXES) else text


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _csv_line(values: list[Any]) -> str:
    out = io.StringIO()
    csv.writer(out).writerow([_csv_cell(v) for v in values])
    return out.getvalue()


def _csv_record(row: dict[str, Any], export_filters: str, as_of: str) -> list[Any]:
    view = _purchase_view(row)
    return [
        row["id"],
        _iso(row["reserved_at"]),
        _iso(row["resolved_at"]),
        row["funding_user_id"],
        row["funding_user_email"],
        row["funding_user_name"],
        row["agent_id"],
        row["agent_name"],
        row["mandate_id"],
        row["merchant_id"],
        row["merchant_origin"],
        row["url"],
        row["purpose"],
        view["amount_usd"],
        view["payment_state"],
        view["delivery_outcome"],
        row["network"],
        "USDC",
        row["tx_hash"],
        row["response_status"],
        view["kind"],
        view["response_size"],
        view["response_sha256"],
        row["spent_by_user_id"],
        row["spent_by_email"],
        row["spent_by_name"],
        export_filters,
        as_of,
    ]


def _utc(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)


def _applied_filters(
    user_id: str | None,
    agent_id: str | None,
    merchant_id: str | None,
    mandate_id: str | None,
    states: list[str],
    since: datetime | None,
    until: datetime | None,
    q: str | None = None,
) -> dict[str, Any]:
    raw = {
        "user_id": user_id,
        "agent_id": agent_id,
        "merchant_id": merchant_id,
        "mandate_id": mandate_id,
        "state": sorted(set(states)) or None,
        "since": since,
        "until": until,
        "q": " ".join((q or "").split()) or None,
    }
    return {k: v for k, v in raw.items() if v not in (None, "")}


def _export_filename(since: datetime | None, until: datetime | None) -> str:
    start = since.date().isoformat() if since else "all"
    end = until.date().isoformat() if until else "now"
    return f"wallet-purchases_{start}_{end}.csv"


def _invalid_query(exc: InvalidFinanceQuery) -> HTTPException:
    return HTTPException(status_code=422, detail={"code": "invalid_query", "message": str(exc)})


def _open_purchases_export(
    purchase_filter: PurchaseFilter,
    sort: Literal["reserved_at", "amount"],
    order: Literal["desc", "asc"],
    applied: dict[str, Any],
) -> tuple[str, CsvExport]:
    finance = wallet_finance_repo()
    try:
        stack, (as_of, rows) = open_export(
            lambda timeout_ms: finance.export_purchases(purchase_filter, sort=sort, order=order, timeout_ms=timeout_ms)
        )
    except InvalidFinanceQuery as exc:
        raise _invalid_query(exc) from None
    as_of_text = as_of.isoformat()
    export_filters = json.dumps(
        {k: _iso(v) if isinstance(v, datetime) else v for k, v in applied.items()}, sort_keys=True
    )

    def lines() -> Iterator[str]:
        yield _csv_line(list(_CSV_COLUMNS))
        for row in rows:
            yield _csv_line(_csv_record(row, export_filters, as_of_text))

    return as_of_text, CsvExport(stack, lines())


def _stream_purchases(
    purchase_filter: PurchaseFilter,
    sort: Literal["reserved_at", "amount"],
    order: Literal["desc", "asc"],
    applied: dict[str, Any],
) -> StreamingResponse:
    as_of_text, export = _open_purchases_export(purchase_filter, sort, order, applied)
    return StreamingResponse(
        stream_export(export),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{_export_filename(purchase_filter.since, purchase_filter.until)}"',
            "X-Export-As-Of": as_of_text,
        },
        background=BackgroundTask(export.close),
    )


def control_audit_failed() -> HTTPException:
    return HTTPException(status_code=503, detail={"code": "control_audit_failed"})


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


def _setting_int(key: str, default: int) -> int:
    raw = get_value("wallet", key, default=default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    if value > 0:
        return value
    logger.warning("wallet.%s is not a positive whole number (%r); using %s", key, raw, default)
    return default


def _minutes(key: str, default: int) -> timedelta:
    return timedelta(minutes=_setting_int(key, default))


_MAX_REASON = 500
_WALLET_CONTROL_FIELDS = ("status", "status_changed_by", "status_changed_at", "status_reason", "scan_halted_reason")
_MERCHANT_CONTROL_FIELDS = (
    "status",
    "status_reason",
    "daily_atomic",
    "monthly_atomic",
    "status_changed_by",
    "status_changed_at",
)


def _reason(value: str | None) -> str | None:
    text = (value or "").strip()
    if len(text) > _MAX_REASON:
        raise HTTPException(status_code=422, detail={"code": "reason_too_long", "max_length": _MAX_REASON})
    return text or None


def _unchanged(current: dict[str, Any] | None, after: dict[str, Any], fields: tuple[str, ...]) -> bool:
    return current is not None and all(current.get(f) == after.get(f) for f in fields)


def _exposure(scope: Literal["wallet", "user", "mandate", "merchant"], scope_id: str) -> ExposureView:
    figures = wallet_finance_repo().exposure(scope, scope_id)
    return exposure_view(scope, scope_id, figures, as_of=figures["as_of"])


def _wallet_state(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "address": row["address"],
        "network": row["network"],
        "status": row["status"],
        "status_changed_by": _person(row.get("status_changed_by")),
        "status_changed_at": row.get("status_changed_at"),
        "status_reason": row.get("status_reason"),
        "scan_halted_reason": row.get("scan_halted_reason"),
    }


def _transition(
    repo: Any, from_status: str, to_status: str, action: str, actor: dict, reason: str | None
) -> dict[str, Any]:
    live = _live_wallet(repo)
    exposure_before = _exposure("wallet", live["id"])
    try:
        before, wallet, changed = repo.transition_live_wallet(
            from_status,
            to_status,
            by=actor["id"],
            reason=reason,
            audit=ControlAudit(actor["id"], action, "wallet", reason),
        )
    except ControlAuditFailed:
        raise control_audit_failed() from None
    if before is None:
        raise HTTPException(status_code=404, detail={"code": "wallet_not_provisioned"})
    if not changed or wallet is None:
        raise HTTPException(status_code=409, detail={"code": f"wallet_not_{from_status}"})
    if exposure_before.id != before["id"]:
        exposure_before = _exposure("wallet", before["id"])
    exposure = _exposure("wallet", wallet["id"])
    return {
        "before": _wallet_state(before),
        "after": _wallet_state(wallet),
        "exposure_before": exposure_before,
        "exposure": exposure,
        "after_is_current": _unchanged(repo.get_wallet(wallet["id"]), wallet, _WALLET_CONTROL_FIELDS),
    }


_MAX_NOTE = 1000
_NOTICE_CONTROL_FIELDS = ("acknowledged_by", "acknowledged_at", "resolved_by", "resolved_at", "resolution_note")
_ATTENTION_NOTICE_LIMIT = 200
_FOLDED_SCAN_PAGES = 5
_ACTIVITY_NOTICE_LIMIT = 50


def _notice_payload(row: dict[str, Any]) -> dict[str, Any]:
    return row["payload"] if isinstance(row.get("payload"), dict) else {}


class _NoticeContext:
    def __init__(self, repo: Any, rows: list[dict[str, Any]]) -> None:
        purchase_ids = [p for p in (_notice_payload(r).get("purchase_id") for r in rows) if isinstance(p, str) and p]
        user_ids = [u for r in rows for u in (r.get("acknowledged_by"), r.get("resolved_by")) if u]
        self._purchase_wallets, self._people = repo.notice_references(purchase_ids, user_ids)

    def wallet_id(self, payload: dict[str, Any]) -> str | None:
        purchase_id = payload.get("purchase_id")
        if not isinstance(purchase_id, str) or not purchase_id:
            return None
        return self._purchase_wallets.get(purchase_id)

    def person(self, user_id: str | None) -> PersonRef | None:
        if not user_id:
            return None
        user = self._people.get(user_id)
        return person_ref(
            user_id,
            name=user["name"] if user else None,
            email=user["email"] if user else None,
            exists=user is not None,
        )

    def view(self, row: dict[str, Any]) -> dict[str, Any]:
        payload = _notice_payload(row)
        title, message = render_notice(row["kind"], row["payload"])
        return {
            "id": row["id"],
            "kind": row["kind"],
            "severity": notice_severity(row["kind"]),
            "incident_key": notice_incident_key(row["kind"], payload, wallet_id=self.wallet_id(payload))
            or f"notice:{row['id']}",
            "title": title,
            "message": message,
            "related": notice_related(payload),
            "created_at": row["created_at"],
            "delivered_at": row["delivered_at"],
            "workflow": notice_workflow(row["kind"]),
            "status": notice_status(row),
            "acknowledged_by": self.person(row.get("acknowledged_by")),
            "acknowledged_at": row.get("acknowledged_at"),
            "resolved_by": self.person(row.get("resolved_by")),
            "resolved_at": row.get("resolved_at"),
            "resolved_automatically": row.get("resolved_at") is not None and not row.get("resolved_by"),
            "resolution_note": row.get("resolution_note"),
        }

    def attention_item(self, row: dict[str, Any]) -> dict[str, Any]:
        payload = _notice_payload(row)
        title, message = render_notice(row["kind"], row["payload"])
        return notice_item_view(
            notice_id=row["id"],
            kind=row["kind"],
            payload=payload,
            title=title,
            message=message,
            created_at=row["created_at"],
            wallet_id=self.wallet_id(payload),
            status=notice_status(row),
            acknowledged_by=self.person(row.get("acknowledged_by")),
            acknowledged_at=row.get("acknowledged_at"),
            resolved_by=self.person(row.get("resolved_by")),
            resolved_at=row.get("resolved_at"),
        ).model_dump()


def _unlinked_purchase_notices(repo: Any, wanted: int) -> tuple[list[dict[str, Any]], bool]:
    found: list[dict[str, Any]] = []
    cursor: dict[str, Any] | None = None
    for _ in range(_FOLDED_SCAN_PAGES):
        page = repo.list_notices(
            limit=_ATTENTION_NOTICE_LIMIT,
            status="unresolved",
            kinds=FOLDED_WHILE_STALLED,
            before=cursor["created_at"] if cursor else None,
            before_id=cursor["id"] if cursor else None,
        )
        context = _NoticeContext(repo, page)
        found += [item for item in (context.attention_item(r) for r in page) if not is_folded_while_stalled(item)]
        if len(found) >= wanted or len(page) < _ATTENTION_NOTICE_LIMIT:
            return found, True
        cursor = page[-1]
    return found, False


def _action_lane(repo: Any, conditions: list[LiveCondition]) -> tuple[list[Any], bool]:
    limit = _ATTENTION_NOTICE_LIMIT
    stalled = any(c.kind in STALLED_KINDS for c in conditions)
    kinds = ACTION_NOTICE_KINDS - FOLDED_WHILE_STALLED if stalled else ACTION_NOTICE_KINDS
    rows = repo.list_notices(limit=limit + 1, status="unresolved", kinds=kinds)
    context = _NoticeContext(repo, rows)
    candidates = [context.attention_item(r) for r in rows]
    complete = True
    if stalled:
        unlinked, complete = _unlinked_purchase_notices(repo, limit + 1)
        candidates += unlinked
    candidates.sort(key=lambda item: item["created_at"], reverse=True)
    items = [
        live_condition_view(item) if isinstance(item, LiveCondition) else item
        for item in attention_queue(conditions, candidates[:limit])
    ]
    return items, len(candidates) > limit or not complete


def _activity_lane(repo: Any, since: datetime, muted_kinds: Sequence[str] = ()) -> tuple[list[dict[str, Any]], bool]:
    limit = _ACTIVITY_NOTICE_LIMIT
    rows = repo.list_notices(limit=limit + 1, exclude_kinds=ACTION_NOTICE_KINDS | set(muted_kinds), since=since)
    shown = rows[:limit]
    context = _NoticeContext(repo, shown)
    return [context.attention_item(r) for r in shown], len(rows) > limit


def _notice_control(
    repo: Any,
    notice_id: str,
    changed: tuple[dict[str, Any], dict[str, Any]] | None,
) -> dict[str, Any]:
    if changed is None:
        raise HTTPException(status_code=404, detail={"code": "notice_not_found"})
    before, after = changed
    if before["resolved_at"] is not None:
        raise HTTPException(status_code=409, detail={"code": "notice_already_resolved"})
    if all(before.get(f) == after.get(f) for f in _NOTICE_CONTROL_FIELDS):
        raise HTTPException(status_code=409, detail={"code": "notice_already_acknowledged"})
    context = _NoticeContext(repo, [before, after])
    return {
        "before": context.view(before),
        "after": context.view(after),
        "after_is_current": _unchanged(repo.get_notice(notice_id), after, _NOTICE_CONTROL_FIELDS),
    }


def _muted_kinds(repo: Any, actor: Any) -> list[str]:
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(actor, PRINCIPAL_TYPES):
        return []
    return repo.get_muted_kinds(actor["id"])


def _can_manage_notices(request: Request, actor: dict) -> bool:
    if not wallet_can_manage_notices(actor):
        return False
    try:
        require_human_credential(request, actor)
    except HTTPException:
        return False
    return True


def _can_control(request: Request, actor: dict) -> bool:
    if not wallet_can_control(actor):
        return False
    try:
        require_human_credential(request, actor)
    except HTTPException:
        return False
    return True


@router.get("/overview", response_model=WalletOverview)
def wallet_overview(request: Request, actor: dict = Depends(_wallet_reader)):
    """The Agent Wallet's status, current figures from one snapshot, the live chain balance and what needs action.

    `current` is read in one database snapshot (`as_of`); `available_usd` is the ledger balance minus pending and is
    null when the ledger has no entries. `chain` is a separate live read with its own `observed_at`. Settled today and
    this month are dated by reservation date in UTC. `action_items` lists live conditions first, then every unresolved
    notice of a condition or an investigation, newest first, whatever its age, up to a cap; `action_truncated` is true
    when older ones were left out, and `GET /api/v1/wallet/notices?status=unresolved` lists them. `activity_items`
    lists notices that only inform (a new Merchant, a top-up, an allowance threshold, an expiry), resolved or not,
    from the attention window, newest first, up to its own cap with its own `activity_truncated`; a long run of
    activity never hides an item that needs action. Every notice item carries a plain-text `message` that may quote
    untrusted text. A notice that Agnes closed itself once the condition recovered has `resolved_automatically` true
    and no `resolved_by`. `can_manage_notices` is true when the caller may acknowledge and resolve notices.
    `reconciliation.checked_through` is the time of the last block reconciliation has read; `status` is `delayed`
    when the last check or that block is older than the stale threshold. `reconciliation.failure` is a short code
    (`provider_refused_range`, `provider_capacity_insufficient`, `provider_unavailable`, `provider_rate_limited`,
    `not_configured`, `other`) for why the last scan failed, with `failure_detail` the provider's sanitized answer
    (plain text, for example `eth_getLogs: HTTP 429; RPC -32011; request limit reached`) and `failed_at` the first
    failure of the streak; all three are null after a scan succeeds, which alone does not mean reconciliation has
    caught up. `balance_check` compares the chain balance
    at one recent block with what the ledger can account for (the ledger balance minus every signed Wallet Purchase)
    and does not depend on reconciliation having caught up: `shortfall` means the wallet holds less than that, with
    `shortfall_usd` the gap, `block` the block read and `observed_at` the time; `unknown` (with `unknown_reason`)
    means no verdict was possible and is never a clean bill. A shortfall is a lower bound and does not attribute or
    prove a loss.
    """
    repo = wallet_repo()
    wallet = _live_wallet(repo)
    now = datetime.now(UTC)
    finance = wallet_finance_repo()
    observation = observe_balance(
        wallet,
        lambda network: chain_client(network),
        lambda: finance.finance_snapshot(wallet["id"], now),
        now,
    )
    snapshot = observation.snapshot
    if snapshot is None:
        raise HTTPException(status_code=404, detail={"code": "wallet_not_provisioned"})
    chain_balance = observation.chain_balance
    chain_error = observation.chain_error or ("chain_unavailable" if chain_balance is None else None)
    observed_at = datetime.now(UTC) if chain_error is None else None
    threshold = _low_balance_threshold()
    settings = AttentionSettings(
        stale_after=_minutes("reconciliation_stale_minutes", 30),
        urgent_after=_minutes("reconciliation_urgent_minutes", 240),
        alert_after=_minutes("unresolved_alert_minutes", 15),
    )
    attention_since = now - timedelta(days=_setting_int("attention_window_days", 7))
    scan = ScanView(
        halted_reason=snapshot.halted_reason,
        checked_at=snapshot.scan_checked_at,
        checked_through=snapshot.cursor_time,
        failure=snapshot.scan_failure,
        started_at=snapshot.wallet_created_at,
        failure_detail=snapshot.scan_failure_detail,
    )
    stall_point = snapshot.cursor_time or snapshot.wallet_created_at
    conditions = live_conditions(
        wallet_id=wallet["id"],
        balance_atomic=chain_balance if threshold is not None else None,
        low_balance_atomic=threshold or 0,
        scan=scan,
        settings=settings,
        awaiting=finance.overdue_signed(wallet["id"], now),
        overdue=finance.overdue_signed(wallet["id"], now - settings.alert_after),
        overdue_before_stall=finance.overdue_signed(wallet["id"], stall_point - settings.alert_after)["count"],
        unexplained=finance.unexplained_since(wallet["id"], attention_since),
        now=now,
        shortfall=observation,
    )
    deposit = snapshot.last_deposit
    action_items, action_truncated = _action_lane(repo, conditions)
    activity_items, activity_truncated = _activity_lane(repo, attention_since, _muted_kinds(repo, actor))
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
        "balance_check": {
            "status": observation.status,
            "shortfall_usd": atomic_to_usd(observation.shortfall_atomic) if observation.status == "shortfall" else None,
            "block": observation.block_number,
            "observed_at": observation.observed_at,
            "unknown_reason": observation.unknown_reason,
        },
        "reconciliation": {
            "status": reconciliation_status(
                snapshot.halted_reason, snapshot.scan_checked_at, settings.stale_after, now, snapshot.cursor_time
            ),
            "checked_at": snapshot.scan_checked_at,
            "cursor_block": snapshot.cursor_block,
            "halted_reason": snapshot.halted_reason,
            "checked_through": snapshot.cursor_time,
            "failure": snapshot.scan_failure,
            "failure_detail": snapshot.scan_failure_detail,
            "failed_at": snapshot.scan_failed_at,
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
        "action_items": action_items,
        "action_truncated": action_truncated,
        "activity_items": activity_items,
        "activity_truncated": activity_truncated,
        "can_control": _can_control(request, actor),
        "can_manage_notices": _can_manage_notices(request, actor),
    }


@router.get("/finance/purchases", response_model=FinancePurchasePage)
def list_wallet_purchases(
    user_id: str | None = None,
    agent_id: str | None = None,
    merchant_id: str | None = None,
    mandate_id: str | None = None,
    state: list[PaymentState] = Query(default_factory=list),
    since: datetime | None = None,
    until: datetime | None = None,
    q: str | None = Query(default=None, max_length=200),
    sort: Literal["reserved_at", "amount"] = "reserved_at",
    order: Literal["desc", "asc"] = "desc",
    cursor: str | None = Query(default=None, max_length=1024),
    limit: int = Query(50, ge=1, le=200),
    format: Literal["json", "csv"] = "json",
    _actor: dict = Depends(_wallet_reader),
):
    """Wallet Purchases across every user, one page at a time, or every matching purchase as a CSV export.

    Pages are keyset-paged: pass `next_cursor` back as `cursor` with the same filters, sort and order; a cursor
    reused under other filters is refused with `422 invalid_cursor`. `last_page` is true when nothing follows.
    `since` and `until` bound the reservation date (UTC, `until` exclusive). `q` keeps the purchases whose merchant,
    purpose, agent or Funding User holds every word, ignoring case and accents. `format=csv` streams every matching
    purchase from one snapshot, uncapped, with the filters and the snapshot time (`X-Export-As-Of`) on every row.
    `purpose` and `url` are untrusted text written by an agent or a Merchant.
    """
    since, until = _utc(since), _utc(until)
    applied = _applied_filters(user_id, agent_id, merchant_id, mandate_id, list(state), since, until, q)
    purchase_filter = PurchaseFilter(
        user_id=user_id or None,
        agent_id=agent_id or None,
        merchant_id=merchant_id or None,
        mandate_id=mandate_id or None,
        states=tuple(applied.get("state") or ()),
        since=since,
        until=until,
        q=applied.get("q"),
    )
    if format == "csv":
        return _stream_purchases(purchase_filter, sort, order, applied)
    bound = filters_hash(applied)
    after = None
    if cursor:
        try:
            after = decode_cursor(cursor, sort=sort, order=order, filters_hash=bound)
        except InvalidCursor:
            raise HTTPException(status_code=422, detail={"code": "invalid_cursor"}) from None
    try:
        page = wallet_finance_repo().purchase_page(purchase_filter, sort=sort, order=order, after=after, limit=limit)
    except InvalidFinanceQuery as exc:
        raise _invalid_query(exc) from None
    next_cursor = None
    if page.next_after is not None:
        next_cursor = encode_cursor(sort, order, bound, page.next_after[0], page.next_after[1])
    return {
        "purchases": [_purchase_view(r) for r in page.rows],
        "next_cursor": next_cursor,
        "last_page": next_cursor is None,
        "total": page.total,
        "applied_filters": applied,
        "sort": sort,
        "order": order,
        "timezone": "UTC",
        "as_of": page.as_of,
    }


@router.get("/finance/purchases/{purchase_id}", response_model=FinancePurchaseDetail)
def get_wallet_purchase(purchase_id: str, _actor: dict = Depends(_wallet_reader)):
    """One Wallet Purchase with its lifecycle, settlement, delivery outcome and technical details.

    A timeline event whose time was not recorded has `at: null`. `delivery.outcome` says only whether and how the
    Merchant answered; whether the body was kept is `body_retained`. `purpose`, `url`, `expected_deliverable` and
    `refusal` are untrusted text.
    """
    row = wallet_finance_repo().purchase_detail(purchase_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "purchase_not_found"})
    return _purchase_detail(row)


@router.get("/merchants", response_model=list[MerchantView])
def list_merchants(_actor: dict = Depends(_wallet_reader)):
    """Every Merchant an agent has paid or tried to pay, with its status, spend and purchase counts.

    `spent_today_usd` and `spent_month_usd` are settled Wallet Purchases in the current UTC day and month;
    `pending_usd` is reserved or signed and not yet settled. Amounts and counts are read from one snapshot.
    `display_name` and `origin` are untrusted text a Merchant supplied.
    """
    snapshot = wallet_finance_repo().merchant_snapshot(datetime.now(UTC))
    return [_directory_merchant_view(r, snapshot.totals, snapshot.counts) for r in snapshot.rows]


@router.get("/merchants/{merchant_id}", response_model=MerchantView)
def get_merchant(merchant_id: str, _actor: dict = Depends(_wallet_reader)):
    """One Merchant with its status, spend and purchase counts, as in the Merchant list.

    Anything that is not a known Merchant answers `404 merchant_not_found`. `display_name` and `origin` are untrusted
    text a Merchant supplied.
    """
    snapshot = wallet_finance_repo().merchant_snapshot(datetime.now(UTC))
    row = next((r for r in snapshot.rows if r["id"] == merchant_id), None)
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "merchant_not_found"})
    return _directory_merchant_view(row, snapshot.totals, snapshot.counts)


@router.get("/finance/people/{user_id}", response_model=PersonRef)
def get_wallet_person(user_id: str, _actor: dict = Depends(_wallet_reader)):
    """One person by id who appears on Agent Wallet records.

    That is a Spending Allowance holder, a mandate's or purchase's Funding User, or a person recorded as acting on
    an allowance, mandate, wallet, Merchant or notice. Anyone else answers `404 user_not_found`.
    """
    user = wallet_repo().wallet_person(user_id)
    if user is None:
        raise HTTPException(status_code=404, detail={"code": "user_not_found"})
    return PersonRef(id=user_id, name=user["name"], email=user["email"], deleted=False)


def _matching_notices(
    repo: Any,
    wanted: list[str],
    *,
    limit: int,
    kind: str | None,
    status: str | None,
    before: datetime | None,
    before_id: str | None,
) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    while True:
        batch = repo.list_notices(
            limit=_NOTICE_SCAN_BATCH, kind=kind, before=before, before_id=before_id, status=status
        )
        for row in batch:
            if matches_all(" ".join(render_notice(row["kind"], row["payload"])), wanted):
                kept.append(row)
                if len(kept) == limit:
                    return kept
        if len(batch) < _NOTICE_SCAN_BATCH:
            return kept
        before, before_id = batch[-1]["created_at"], batch[-1]["id"]


@router.get("/notices", response_model=WalletNotices)
def list_wallet_notices(
    request: Request,
    limit: int = Query(50, ge=1, le=500),
    kind: str | None = None,
    status: str | None = None,
    before: datetime | None = None,
    before_id: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    actor: dict = Depends(_wallet_reader),
):
    """Every Agent Wallet notice, delivered or not, newest first.

    This list is the lasting record of the notices: in-app delivery reaches only people online at that moment, and
    email goes out only where the instance has mail configured. `kind` narrows it to one notice kind and `status` to
    `open`, `acknowledged`, `resolved` or `unresolved` (open and acknowledged together). `before` (with `before_id` to break a tie) is an exclusive keyset cursor:
    pass the `created_at` and `id` of the last notice of the previous page to get the next, older one.
    `q` keeps the notices whose title or message holds every word, ignoring case and accents; the cursor works the
    same way under it.
    `incident_key` groups a notice with the live condition it belongs to; `related` links the record it is about.
    Title, message and resolution note may quote untrusted text. `workflow` is `condition`, `investigation` or
    `activity`; `resolved_automatically` is true for a notice Agnes closed itself, and `can_manage_notices` says
    whether the caller may acknowledge and resolve.
    """
    if status is not None and status not in NOTICE_STATUS_SQL:
        raise HTTPException(status_code=422, detail={"code": "invalid_status", "allowed": list(NOTICE_STATUS_SQL)})
    repo = wallet_repo()
    wanted = terms(q or "")
    if wanted:
        rows = _matching_notices(
            repo, wanted, limit=limit, kind=kind, status=status, before=before, before_id=before_id
        )
    else:
        rows = repo.list_notices(limit=limit, kind=kind, before=before, before_id=before_id, status=status)
    context = _NoticeContext(repo, rows)
    return {"notices": [context.view(row) for row in rows], "can_manage_notices": _can_manage_notices(request, actor)}


@router.get("/notices/{notice_id}", response_model=WalletNoticeDetail)
def get_wallet_notice(notice_id: str, _actor: dict = Depends(_wallet_reader)):
    """One Agent Wallet notice with its workflow state: who acknowledged or resolved it, when, and the note.

    `incident_key` names the incident the notice belongs to; acknowledging or resolving a notice never ends the live
    condition with the same key. Title, message, resolution note and payload are untrusted text.
    """
    repo = wallet_repo()
    row = repo.get_notice(notice_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "notice_not_found"})
    return {**_NoticeContext(repo, [row]).view(row), "payload": _notice_payload(row)}


@router.put("/notices/{notice_id}/acknowledgement", response_model=NoticeControlResult)
def acknowledge_wallet_notice(
    notice_id: str,
    _human: dict = Depends(require_human_credential),
    actor: dict = Depends(require_wallet_notice_manager),
):
    """Acknowledge a notice: record who saw it and when. The condition it reports stays on the queue while it lasts.

    Needs the Agent Wallet or the Agent Wallet investigator grant and a human credential.

    Returns the notice before and after; 409 `notice_already_acknowledged` or `notice_already_resolved` when there is
    nothing to acknowledge.
    """
    repo = wallet_repo()
    audit = ControlAudit(actor["id"], "wallet.notice.acknowledge", "notice", None, f"notice:{notice_id}")
    try:
        changed = repo.acknowledge_notice(notice_id, actor["id"], audit=audit)
    except ControlAuditFailed:
        raise control_audit_failed() from None
    return _notice_control(repo, notice_id, changed)


@router.put("/notices/{notice_id}/resolution", response_model=NoticeControlResult)
def resolve_wallet_notice(
    notice_id: str,
    body: NoticeResolutionBody | None = None,
    _human: dict = Depends(require_human_credential),
    actor: dict = Depends(require_wallet_notice_manager),
):
    """Resolve a notice with a required note (1-1000 characters) saying what was done.

    Resolving removes this notice from the attention queue only; other notices of the same or another incident stay
    as they are, and a live condition stays until it ends. Returns the notice before and after.
    """
    raw_note = body.note if body is not None else None
    note = raw_note.strip() if isinstance(raw_note, str) else ""
    if not note:
        raise HTTPException(status_code=422, detail={"code": "note_required"})
    if len(note) > _MAX_NOTE:
        raise HTTPException(status_code=422, detail={"code": "note_too_long", "max_length": _MAX_NOTE})
    repo = wallet_repo()
    audit = ControlAudit(actor["id"], "wallet.notice.resolve", "notice", note, f"notice:{notice_id}")
    try:
        changed = repo.resolve_notice(notice_id, actor["id"], note, audit=audit)
    except ControlAuditFailed:
        raise control_audit_failed() from None
    return _notice_control(repo, notice_id, changed)


@router.patch("/merchants/{merchant_id}", response_model=MerchantControlResult)
def set_merchant_status(
    merchant_id: str,
    body: MerchantStatusBody,
    _human: dict = Depends(require_human_credential),
    actor: dict = Depends(_wallet_manager),
):
    """Block (with a reason), set limits for (daily and monthly USD ceilings) or reset a Merchant.

    Returns the Merchant before and after the change and its Remaining Exposure (reserved and signed, not yet
    settled) before and after, each read on its own with its `as_of`. `after_is_current` is false when the
    Merchant changed again before the response was assembled.
    """
    repo = wallet_repo()
    audit_reason = _reason(body.reason)
    reason: str | None = None
    daily: int | None = None
    monthly: int | None = None
    if body.status == "blocked":
        reason = audit_reason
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
    exposure_before = _exposure("merchant", merchant_id)
    try:
        changed = repo.update_merchant(
            merchant_id,
            body.status,
            reason,
            daily,
            monthly,
            by=actor["id"],
            audit=ControlAudit(actor["id"], "wallet.merchant.update", "merchant", audit_reason),
        )
    except ControlAuditFailed:
        raise control_audit_failed() from None
    if changed is None:
        raise HTTPException(status_code=404, detail={"code": "merchant_not_found"})
    before, row = changed
    exposure = _exposure("merchant", merchant_id)
    current = next((m for m in repo.list_merchants() if m["id"] == merchant_id), None)
    totals = repo.merchant_totals(datetime.now(UTC))
    counts = wallet_finance_repo().merchant_counts()
    identities = _Identities()
    return {
        "before": _resolved_merchant_view(before, totals, counts, identities),
        "after": _resolved_merchant_view(row, totals, counts, identities),
        "exposure_before": exposure_before,
        "exposure": exposure,
        "after_is_current": _unchanged(current, row, _MERCHANT_CONTROL_FIELDS),
    }


@router.post("/freeze", response_model=WalletControlResult)
def freeze_wallet(
    body: FreezeBody | None = None,
    _human: dict = Depends(require_human_credential),
    actor: dict = Depends(_wallet_manager),
):
    """Freeze the Agent Wallet with a required reason: every new Wallet Purchase is refused until it is unfrozen.

    Purchases already reserved or signed are not undone; the Remaining Exposure before and after says how much is
    still outstanding.
    """
    repo = wallet_repo()
    reason = _reason(body.reason if body is not None else None)
    if not reason:
        raise HTTPException(status_code=422, detail={"code": "reason_required"})
    return _transition(repo, "active", "frozen", "wallet.freeze", actor, reason)


@router.post("/unfreeze", response_model=WalletControlResult)
def unfreeze_wallet(
    body: UnfreezeBody | None = None,
    _human: dict = Depends(require_human_credential),
    actor: dict = Depends(_wallet_manager),
):
    """Unfreeze the Agent Wallet so Wallet Purchases are accepted again; the reason is optional."""
    reason = _reason(body.reason if body is not None else None)
    return _transition(wallet_repo(), "frozen", "active", "wallet.unfreeze", actor, reason)


@router.post("/resume-scan", response_model=WalletControlResult)
def resume_wallet_scan(
    body: ResumeScanBody | None = None,
    _human: dict = Depends(require_human_credential),
    actor: dict = Depends(_wallet_manager),
):
    """Resume halted reconciliation of a wallet (default: the live one) after someone checked the chain.

    The next reconciliation run re-validates the scan cursor against the chain and halts again if it still disagrees.
    New Wallet Purchases are refused (`wallet_halted`) while a wallet is halted. A reason (what was checked) is
    required: `422 reason_required` without one.
    """
    repo = wallet_repo()
    reason = _reason(body.reason if body is not None else None)
    if not reason:
        raise HTTPException(status_code=422, detail={"code": "reason_required"})
    wallet_id = body.wallet_id if body is not None else None
    if wallet_id is None:
        wallet_id = _live_wallet(repo)["id"]
    elif repo.get_wallet(wallet_id) is None:
        raise HTTPException(status_code=404, detail={"code": "wallet_not_found"})
    exposure_before = _exposure("wallet", wallet_id)
    try:
        resumed = repo.resume_scan(wallet_id, audit=ControlAudit(actor["id"], "wallet.scan.resume", "wallet", reason))
    except ControlAuditFailed:
        raise control_audit_failed() from None
    if resumed is None:
        raise HTTPException(status_code=409, detail={"code": "scan_not_halted"})
    before, wallet = resumed
    exposure = _exposure("wallet", wallet_id)
    return {
        "before": _wallet_state(before),
        "after": _wallet_state(wallet),
        "exposure_before": exposure_before,
        "exposure": exposure,
        "after_is_current": _unchanged(repo.get_wallet(wallet_id), wallet, _WALLET_CONTROL_FIELDS),
    }
