from __future__ import annotations

import base64
import binascii
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.agent_delegation import require_delegating_session
from app.auth.dependencies import get_current_user
from app.auth.session_principal import AgentPrincipal
from src.audit_helpers import log_safe
from src.repositories import chat_session_repo, wallet_repo
from src.wallet.chain import ChainUnavailable
from src.wallet.funding import UnknownSession, funding_user_id_for_session
from src.wallet.refusals import WalletRefused
from src.wallet.service import MerchantUnreachable, PurchaseOutcome, PurchaseRequest, Spender, WalletService
from src.wallet.signer import SignerMismatch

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


class WalletError(BaseModel):
    error: str
    detail: str | None = None


_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    402: {"model": WalletError, "description": "The purchase was refused; `error` names the reason."},
    422: {"model": WalletError, "description": "The request is malformed."},
    502: {"model": WalletError, "description": "The merchant could not be reached."},
    503: {"model": WalletError, "description": "The chain or the signer is unavailable."},
}


def wallet_service() -> WalletService:
    return WalletService()


def require_wallet_spender(request: Request, user=Depends(get_current_user)) -> tuple[Spender, str]:
    try:
        session_id, caller_user_id, _email = require_delegating_session(request, user)
    except HTTPException:
        raise HTTPException(status_code=403, detail={"code": "wallet_requires_agent_session"}) from None
    agent_id: str | None
    if isinstance(user, AgentPrincipal):
        agent_id = user.agent_id
    else:
        session = chat_session_repo().get_session(session_id)
        agent_id = getattr(session, "agent_id", None) if session is not None else None
    if not agent_id:
        raise HTTPException(status_code=403, detail={"code": "wallet_requires_agent_session"})
    wallet_repo()
    try:
        funding_user_id = funding_user_id_for_session(session_id)
    except UnknownSession:
        raise HTTPException(status_code=403, detail={"code": "wallet_requires_agent_session"}) from None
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
    }


def _audit(caller_user_id: str, spender: Spender, params: dict[str, Any]) -> None:
    purchase_id = params.get("purchase_id")
    log_safe(
        user_id=caller_user_id,
        action="wallet.purchase",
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
    response_model=PurchaseOutcomeView,
    responses=_ERROR_RESPONSES,
)
async def create_purchase(
    body: PurchaseBody,
    resolved: tuple[Spender, str] = Depends(require_wallet_spender),
):
    """Make a Wallet Purchase for the calling agent session: fetch the URL and, when the merchant answers
    402 with x402 terms, pay it from the Agent Wallet within the session's Spending Mandate.

    Sandbox-only: reached by the in-sandbox `paid_fetch` tool through the chat relay. A refusal is a 402
    whose `error` names the reason. Request and response bodies travel base64-encoded."""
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
        )
        outcome = await wallet_service().purchase(spender, request)
    except WalletRefused as exc:
        _audit(caller_user_id, spender, {"refusal": exc.code.value})
        return _error(402, exc.code.value, exc.detail)
    except MerchantUnreachable as exc:
        return _error(502, "merchant_unreachable", str(exc))
    except ChainUnavailable:
        return _error(503, "chain_unavailable")
    except SignerMismatch:
        return _error(503, "signing_unavailable")
    except ValueError as exc:
        return _error(422, "invalid_request", str(exc))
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
        },
    )
    return view


@router.get("/status", response_model=WalletStatusView)
async def wallet_status(resolved: tuple[Spender, str] = Depends(require_wallet_spender)):
    """The calling agent session's Spending Mandate: task, remaining and outstanding USD, and recent
    Wallet Purchases. Sandbox-only, read by the in-sandbox `wallet_status` tool."""
    spender, _caller = resolved
    return await wallet_service().status(spender)
