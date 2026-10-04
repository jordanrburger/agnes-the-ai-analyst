from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from datetime import UTC
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.agent_delegation import require_delegating_session
from app.auth.dependencies import get_current_user
from app.auth.pat_resolver import agent_id_from_request
from app.auth.session_principal import AgentPrincipal
from app.instance_config import get_value
from src.audit_helpers import log_safe
from src.repositories import RequiresPostgresBackend, chat_session_repo, wallet_repo
from src.wallet.chain import ChainUnavailable
from src.wallet.discovery import MAX_QUERY_WORDS, catalog_synced_at, discover
from src.wallet.funding import UnknownSession, funding_user_id_for_session
from src.wallet.networks import Network, network_for
from src.wallet.refusals import Refusal, WalletRefused
from src.wallet.service import (
    InvalidPurchaseRequest,
    MerchantUnreachable,
    PurchaseOutcome,
    PurchaseQuote,
    PurchaseRequest,
    Spender,
    WalletService,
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
    max_amount_usd: str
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


class WalletPurchaseSummary(BaseModel):
    purchase_id: str
    state: str
    amount_usd: str
    url: str
    merchant_id: str | None
    reserved_at: str
    refusal: str | None


class WalletStatusView(BaseModel):
    mandate_id: str | None
    task: str | None
    remaining_usd: str
    outstanding_usd: str
    recent: list[WalletPurchaseSummary]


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


def _agent_pat_spender(request: Request, agent_id: str) -> Spender:
    from app.agents_model import is_admin_manageable_system_agent
    from app.auth.pat_resolver import pat_is_expired
    from src.repositories import access_token_repo, agents_repo, users_repo
    from src.service_accounts import is_system_identity

    wallet_repo()
    payload = getattr(request.state, "token_payload", None) or {}
    record = access_token_repo().get_by_id(payload.get("jti") or "")
    if (
        not record
        or record.get("revoked_at") is not None
        or pat_is_expired(record)
        or record.get("agent_id") != agent_id
    ):
        raise _refuse("wallet_requires_agent")
    agent = agents_repo().get_by_id(agent_id)
    if not agent or agent.get("deleted_at") is not None:
        raise _refuse("wallet_requires_agent")
    owner = users_repo().get_by_id(agent.get("owner_user_id") or "")
    if is_admin_manageable_system_agent(agent) or is_system_identity(owner):
        raise _refuse("wallet_system_agent")
    if not owner or not bool(owner.get("active", True)):
        raise _refuse("wallet_requires_agent")
    return Spender(agent_id=agent_id, session_id=None, funding_user_id=owner["id"])


def _mcp_bridge_session_id(request: Request) -> str | None:
    payload = getattr(request.state, "token_payload", None) or {}
    if payload.get("typ") != "session" or payload.get("scope") != "mcp-oauth":
        return None
    session_id = payload.get("chat_session_id")
    return session_id if isinstance(session_id, str) and session_id else None


def _mcp_bridge_spender(session_id: str, user: dict) -> Spender:
    from app.api.mcp_policy import AgentIdentityUnavailable, credential_agent_id

    session = chat_session_repo().get_session(session_id)
    if session is None or str(session.user_email).lower() != str(user.get("email") or "").lower():
        raise _refuse("wallet_requires_agent")
    try:
        agent_id = credential_agent_id(user, chat_session_id=session_id)
    except AgentIdentityUnavailable:
        raise _refuse("wallet_requires_agent") from None
    if not agent_id:
        raise _refuse("wallet_requires_agent")
    wallet_repo()
    try:
        funding_user_id = funding_user_id_for_session(session_id)
    except UnknownSession:
        raise _refuse("wallet_requires_agent") from None
    return Spender(agent_id=agent_id, session_id=session_id, funding_user_id=funding_user_id)


def require_wallet_spender(request: Request, user=Depends(get_current_user)) -> tuple[Spender, str]:
    pat_agent_id = agent_id_from_request(request)
    if pat_agent_id:
        return _agent_pat_spender(request, pat_agent_id), user["id"]
    bridge_session_id = _mcp_bridge_session_id(request)
    if bridge_session_id is not None and isinstance(user, dict):
        return _mcp_bridge_spender(bridge_session_id, user), user["id"]
    try:
        session_id, caller_user_id, _email = require_delegating_session(request, user)
    except HTTPException:
        raise _refuse("wallet_requires_agent") from None
    agent_id: str | None
    if isinstance(user, AgentPrincipal):
        agent_id = user.agent_id
    else:
        session = chat_session_repo().get_session(session_id)
        agent_id = getattr(session, "agent_id", None) if session is not None else None
    if not agent_id:
        raise _refuse("wallet_requires_agent")
    wallet_repo()
    try:
        funding_user_id = funding_user_id_for_session(session_id)
    except UnknownSession:
        raise _refuse("wallet_requires_agent") from None
    return Spender(agent_id=agent_id, session_id=session_id, funding_user_id=funding_user_id), caller_user_id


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
    unpaid as usual."""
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
    """The calling agent's Spending Mandate: task, remaining and outstanding USD, and recent Wallet
    Purchases. Read by the `wallet_status` tool (in-sandbox or MCP) or with an agent PAT (`agnes wallet status`)."""
    spender, _caller = resolved
    return await wallet_service().status(spender)


def _discovery_network() -> Network:
    wallet = wallet_repo().get_active_wallet()
    if wallet is not None:
        return network_for(wallet["network"])
    return network_for(get_value("wallet", "network", default="base-sepolia"))


@router.get(
    "/services",
    response_model=DiscoveryView,
    responses={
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
    and the `exact` scheme, cheapest first. `catalog_synced_at` is when the copy was last fully refreshed.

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
        return _error(503, exc.code.value, exc.detail or None)
    synced_at = await asyncio.to_thread(catalog_synced_at)
    return {
        "network": network.caip2,
        "services": [service.__dict__ for service in services],
        "catalog_synced_at": synced_at.astimezone(UTC).isoformat() if synced_at else None,
    }
