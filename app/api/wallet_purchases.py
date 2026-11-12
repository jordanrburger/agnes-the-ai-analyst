from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.wallet_caller import CallerNotResolved, WalletCaller, resolve, resolve_wallet_caller
from app.api.wallet_refs import FundingView
from app.auth.dependencies import get_current_user
from app.instance_config import get_value
from src.audit_helpers import log_safe
from src.repositories import RequiresPostgresBackend, wallet_repo
from src.wallet.catalog import catalog_freshness
from src.wallet.chain import ChainUnavailable
from src.wallet.discovery import MAX_QUERY_WORDS, catalog_status, discover
from src.wallet.funding import resolve_funding
from src.wallet.networks import Network, network_for
from src.wallet.refusals import Refusal, WalletRefused
from src.wallet.runnable import can_run_agent
from src.wallet.service import (
    InvalidPurchaseRequest,
    MerchantUnreachable,
    PurchaseOutcome,
    PurchaseQuote,
    PurchaseRequest,
    Spender,
    WalletService,
    funding_view,
    validate_purchase_request,
)
from src.wallet.signer import SignerMismatch
from src.wallet.units import usd_to_atomic

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/wallet", tags=["wallet-purchases"])


class PurchaseBody(BaseModel):
    url: str
    method: str = "GET"
    body_base64: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    max_amount_usd: str = Field(
        default="",
        description="Most this call may pay, in USD. Required and positive to buy; a quote_only call may omit it or send 0.",
    )
    purpose: str = Field(min_length=1, max_length=2000)
    expected_deliverable: str = Field(min_length=1, max_length=2000)
    idempotency_key: str = Field(min_length=1, max_length=200)
    quote_only: bool = False


class PurchaseQuoteView(BaseModel):
    quoted: bool
    amount_usd: str
    merchant: dict[str, Any]
    pay_to: str
    network: str
    asset: str
    resource: str
    funding: FundingView | None = None


class PurchaseOutcomeView(BaseModel):
    paid: bool
    purchase_id: str | None
    amount_usd: str | None
    merchant: dict[str, Any] | None
    status: int | None
    headers: dict[str, str]
    body_base64: str | None
    truncated: bool
    state: str | None
    response_available: bool
    delivered: bool
    refusal: str | None = None
    funding: FundingView | None = None


class WalletPurchaseSummary(BaseModel):
    purchase_id: str
    state: str
    amount_usd: str
    url: str
    merchant_id: str | None
    reserved_at: str
    refusal: str | None


class WalletStatusView(BaseModel):
    network: str | None = Field(None, description="The instance wallet's network key: `base` or `base-sepolia`.")
    network_caip2: str | None = Field(None, description="The same network as a CAIP-2 id, e.g. `eip155:8453`.")
    network_label: str | None = Field(None, description="Human-readable network, e.g. `Base mainnet`.")
    funds: str | None = Field(None, description="`real` when purchases spend real USDC (mainnet), `test` on a testnet.")
    funding: FundingView = Field(description="Whose budget pays the calling agent's purchases.")
    mandate_id: str | None
    task: str | None
    remaining_usd: str | None = Field(None, description="`null` when the budget is shared with you by the agent owner.")
    outstanding_usd: str | None = Field(
        None, description="`null` when the budget is shared with you by the agent owner."
    )
    recent: list[WalletPurchaseSummary]
    authorization_ceiling_seconds: int | None = Field(
        None,
        description=(
            "Payment window for newly signed payments: the longest time, in seconds, a merchant can collect a payment"
            " the wallet signs from now on. The wallet uses the merchant's `maxTimeoutSeconds` (60 if unset), up to"
            " this value. Payments signed earlier keep their own window. `null` when the instance setting is invalid."
        ),
    )
    authorization_ceiling_error: str | None = Field(
        None,
        description="Why the payment window is unavailable: the instance setting is invalid and nothing is signed.",
    )


class WalletFundingView(FundingView):
    mandate_id: str | None = Field(None, description="Your own mandate's id; `null` for shared or none.")


class DiscoveredService(BaseModel):
    resource: str
    description: str
    method: str
    price_usd: str
    pay_to: str
    network: str
    scheme: str


class DiscoveryView(BaseModel):
    network: str
    services: list[DiscoveredService]
    catalog_synced_at: str | None
    catalog_stale: bool
    catalog_refresh_interval_seconds: int


class WalletError(BaseModel):
    error: str
    detail: str | None = None


_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    402: {"model": WalletError, "description": "The purchase was refused; `error` names the reason."},
    422: {"model": WalletError, "description": "The request is malformed."},
    502: {"model": WalletError, "description": "The merchant could not be reached."},
    503: {"model": WalletError, "description": "The chain or the signer is unavailable, or the purchase failed."},
}


def wallet_service() -> WalletService:
    return WalletService()


AGENT_ONLY_MESSAGE = (
    "Only an agent can buy with the Agent Wallet. Use an agent token (create one in the agent's Spending section"
    " on /agents) or ask the agent in chat."
)
_REFUSAL_MESSAGES = {"wallet_requires_agent": AGENT_ONLY_MESSAGE}


def _refuse(code: str) -> HTTPException:
    detail = {"code": code}
    if code in _REFUSAL_MESSAGES:
        detail["message"] = _REFUSAL_MESSAGES[code]
    return HTTPException(status_code=403, detail=detail)


def require_wallet_spender(request: Request, user=Depends(get_current_user)) -> tuple[Spender, str]:
    try:
        caller = resolve(request, user)
    except CallerNotResolved as exc:
        raise _refuse(exc.code) from None
    if not caller.agent_id or not caller.spender_user_id:
        raise _refuse("wallet_requires_agent")
    spender = Spender(agent_id=caller.agent_id, session_id=caller.session_id, spender_user_id=caller.spender_user_id)
    return spender, caller.user_id


def _error(status: int, error: str, detail: str | None = None) -> JSONResponse:
    content: dict[str, Any] = {"error": error}
    if detail is not None:
        content["detail"] = detail
    return JSONResponse(status_code=status, content=content)


def _view(outcome: PurchaseOutcome) -> dict[str, Any]:
    return {
        "paid": outcome.paid,
        "purchase_id": outcome.purchase_id,
        "amount_usd": outcome.amount_usd,
        "merchant": outcome.merchant,
        "status": outcome.status,
        "headers": outcome.headers,
        "body_base64": base64.b64encode(outcome.body).decode() if outcome.body is not None else None,
        "truncated": outcome.truncated,
        "state": outcome.state,
        "response_available": outcome.response_available,
        "delivered": outcome.status is not None and 200 <= outcome.status < 300,
        "refusal": outcome.refusal.value if outcome.refusal is not None else None,
        "funding": outcome.funding,
    }


def _quote_view(quote: PurchaseQuote) -> dict[str, Any]:
    return {
        "quoted": True,
        "amount_usd": quote.amount_usd,
        "merchant": quote.merchant,
        "pay_to": quote.pay_to,
        "network": quote.network,
        "asset": quote.asset,
        "resource": quote.resource,
        "funding": quote.funding,
    }


def _audit(caller_user_id: str, spender: Spender, params: dict[str, Any], action: str = "wallet.purchase") -> None:
    purchase_id = params.get("purchase_id")
    log_safe(
        user_id=caller_user_id,
        action=action,
        resource=f"wallet_purchase:{purchase_id}" if purchase_id else f"agent:{spender.agent_id}",
        params={"agent_id": spender.agent_id, "session_id": spender.session_id, **params},
    )


def _decode_body(raw: str | None) -> bytes | None:
    if raw is None:
        return None
    try:
        return base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("body_base64 is not valid base64") from None


@router.post(
    "/purchases",
    response_model=PurchaseOutcomeView | PurchaseQuoteView,
    responses=_ERROR_RESPONSES,
)
async def create_purchase(
    body: PurchaseBody,
    resolved: tuple[Spender, str] = Depends(require_wallet_spender),
):
    """Make a Wallet Purchase for the calling agent: fetch the URL and, when the merchant answers
    402 with x402 terms, pay it from the Agent Wallet within the agent's Spending Mandate.

    Reached by the in-sandbox `paid_fetch` tool through the chat relay, by the `wallet_paid_fetch` MCP tool
    on the kai engine, or with an agent PAT (`agnes wallet buy`), which spends the standing mandate the
    agent's owner gave it. A refusal is a 402 whose `error` names the reason. Request and response bodies
    travel base64-encoded.

    With `quote_only` the merchant is asked once and its x402 terms come back (`quoted: true`, price, payee,
    network, asset) with nothing reserved, signed or paid; a resource that is not behind a paywall comes back
    unpaid as usual. A quote needs no `max_amount_usd` (omit it or send 0), and it is refused with the same
    per-purchase code the purchase would get: `over_purchase_cap` above the mandate's per-purchase cap or the
    merchant's published maximum, `over_instance_ceiling` above the instance ceiling."""
    spender, caller_user_id = resolved
    try:
        request = PurchaseRequest(
            url=body.url,
            method=body.method,
            body=_decode_body(body.body_base64),
            headers=body.headers,
            max_amount_usd=body.max_amount_usd,
            purpose=body.purpose,
            expected_deliverable=body.expected_deliverable,
            idempotency_key=body.idempotency_key,
            quote_only=body.quote_only,
        )
        validate_purchase_request(request)
    except ValueError as exc:
        return _error(422, "invalid_request", str(exc))
    action = "wallet.quote" if body.quote_only else "wallet.purchase"
    try:
        outcome = await wallet_service().purchase(spender, request)
    except WalletRefused as exc:
        _audit(caller_user_id, spender, {"refusal": exc.code.value}, action)
        return _error(402, exc.code.value, exc.detail)
    except MerchantUnreachable as exc:
        _audit(caller_user_id, spender, {"refusal": "merchant_unreachable"}, action)
        return _error(502, "merchant_unreachable", str(exc))
    except ChainUnavailable:
        _audit(caller_user_id, spender, {"refusal": "chain_unavailable"}, action)
        return _error(503, "chain_unavailable")
    except SignerMismatch:
        return _error(503, "signing_unavailable")
    except InvalidPurchaseRequest as exc:
        return _error(422, "invalid_request", str(exc))
    except RequiresPostgresBackend:
        raise
    except Exception:
        logger.exception("wallet purchase failed")
        return _error(503, "purchase_failed")
    if isinstance(outcome, PurchaseQuote):
        _audit(
            caller_user_id,
            spender,
            {"merchant": outcome.merchant.get("origin"), "amount_usd": outcome.amount_usd},
            "wallet.quote",
        )
        return _quote_view(outcome)
    view = _view(outcome)
    _audit(
        caller_user_id,
        spender,
        {
            "purchase_id": outcome.purchase_id,
            "merchant": (outcome.merchant or {}).get("origin"),
            "amount_usd": outcome.amount_usd,
            "state": outcome.state,
            "status": outcome.status,
            "delivered": view["delivered"],
            "refusal": view["refusal"],
        },
        action,
    )
    return view


@router.get("/status", response_model=WalletStatusView)
async def wallet_status(resolved: tuple[Spender, str] = Depends(require_wallet_spender)):
    """The calling agent's Spending Mandate: task, remaining and outstanding USD, recent Wallet
    Purchases, and the wallet's network with whether it spends real or test funds. Read by the `wallet_status` tool (in-sandbox or MCP) or with an agent PAT (`agnes wallet status`)."""
    spender, _caller = resolved
    return await wallet_service().status(spender)


@router.get(
    "/funding",
    response_model=WalletFundingView,
    responses={404: {"model": WalletError, "description": "`agent_not_found`: no agent you can run has this id."}},
)
def wallet_funding(
    agent_id: str = Query(..., min_length=1, max_length=200, description="The agent's id"),
    caller: WalletCaller = Depends(resolve_wallet_caller),
):
    """Whose Spending Mandate pays for your runs of an agent: `own` (your mandate, with its id), `shared` (the
    agent owner's budget, with the owner's name) or `none`. A shared answer carries no balance and no
    mandate id. `switched_from` names your own mandate when it lapsed and the shared budget took over. An
    unknown agent and an agent you cannot run both answer `404 agent_not_found`. Read-only. Reached with a
    person's own token (stack-surface CLI login included) or an agent run, which can only ask about its own agent."""
    person_id = caller.spender_user_id
    if not person_id or (caller.agent_id and caller.agent_id != agent_id) or not can_run_agent(person_id, agent_id):
        return _error(404, "agent_not_found")
    decision = resolve_funding(wallet_repo(), agent_id, caller.session_id, person_id, datetime.now(UTC))
    view = funding_view(decision, wallet_repo())
    view["mandate_id"] = decision.mandate["id"] if decision.source == "own" and decision.mandate else None
    return view


def _discovery_network() -> Network:
    wallet = wallet_repo().get_active_wallet()
    if wallet is not None:
        return network_for(wallet["network"])
    return network_for(get_value("wallet", "network", default="base-sepolia"))


@router.get(
    "/services",
    response_model=DiscoveryView,
    responses={
        404: {
            "model": WalletError,
            "description": "`wallet_disabled`: the `wallet` switch is off and the catalog was never synced.",
        },
        422: {"model": WalletError, "description": "A parameter is malformed."},
        503: {"model": WalletError, "description": "The discovery catalog has not been synced yet."},
    },
)
async def discover_services(
    query: str = Query("", max_length=200, description="Words that must all appear in the description or URL"),
    max_price_usd: str | None = Query(None, description="Highest price per call in USD, e.g. 0.05"),
    limit: int = Query(20, ge=1, le=100, description="Maximum services returned"),
    user=Depends(get_current_user),
):
    """Find x402 services the Agent Wallet can pay: a search of this instance's copy of the public x402 Bazaar
    discovery catalog (synced hourly while the `wallet` switch is on), filtered to the wallet's network, USDC
    and the `exact` scheme, cheapest first. `catalog_synced_at` is when the copy was last fully refreshed;
    `catalog_stale` is true when that is more than twice `catalog_refresh_interval_seconds` ago, so results may be
    outdated (an admin checks it at `GET /api/admin/wallet/catalog`).

    The catalog lists services others have paid; a listing is not an endorsement. Quote a service before
    buying it. Read-only: nothing is reserved, signed or paid. Reached by people, by agent sessions through
    the in-run `wallet_discover` tool (in-sandbox or MCP), and with an agent PAT (`agnes wallet discover`)."""
    if len(query.split()) > MAX_QUERY_WORDS:
        return _error(422, "invalid_request", f"query: at most {MAX_QUERY_WORDS} search words")
    max_price_atomic: int | None = None
    if max_price_usd is not None and max_price_usd.strip():
        try:
            max_price_atomic = usd_to_atomic(max_price_usd)
        except ValueError as exc:
            return _error(422, "invalid_request", f"max_price_usd: {exc}")
    try:
        network = await asyncio.to_thread(_discovery_network)
    except ValueError as exc:
        return _error(503, Refusal.discovery_unavailable.value, str(exc))
    try:
        services = await asyncio.to_thread(discover, query, network, max_price_atomic, limit)
    except WalletRefused as exc:
        from app.switches import switch_value

        if exc.code is Refusal.discovery_unavailable and not switch_value("wallet"):
            return _error(404, Refusal.wallet_disabled.value, "the wallet is switched off on this instance")
        return _error(503, exc.code.value, exc.detail or None)
    status = await asyncio.to_thread(catalog_status)
    synced_at = status["last_success_at"] if status else None
    stale, interval_seconds = catalog_freshness(status, datetime.now(UTC))
    return {
        "network": network.caip2,
        "services": [service.__dict__ for service in services],
        "catalog_synced_at": synced_at.astimezone(UTC).isoformat() if synced_at else None,
        "catalog_stale": stale,
        "catalog_refresh_interval_seconds": interval_seconds,
    }
