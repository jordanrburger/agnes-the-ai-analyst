from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from app.auth.access import can_access, require_resource_access, require_wallet_spending_enabled
from app.auth.dependencies import require_human_credential
from app.resource_types import ResourceType
from src.audit_helpers import log_safe
from src.repositories import users_repo, wallet_repo
from src.wallet.control_audit import control_state, log_control_change
from src.wallet.mandates import MandateRefused, MandateSpec, create_mandate_for, mandate_view, parse_usd
from src.wallet.units import atomic_to_usd

router = APIRouter(prefix="/api/v1/wallet", tags=["wallet-mandates"])

_wallet_manager = require_resource_access(ResourceType.WALLET, "default")


class AllowanceBody(BaseModel):
    daily_usd: str
    monthly_usd: str
    frozen: bool = False


class AllowanceView(BaseModel):
    user_id: str
    email: str | None
    name: str | None
    daily_usd: str
    monthly_usd: str
    frozen: bool
    set_by: str
    updated_at: datetime


class MandateCreateBody(MandateSpec):
    agent_id: str
    session_id: str | None = None
    period: Literal["none", "monthly"] = "none"
    expires_at: datetime


class MandateView(BaseModel):
    id: str
    funding_user_id: str
    agent_id: str
    session_id: str | None
    task: str
    amount_usd: str
    period: str
    per_purchase_cap_usd: str | None
    expires_at: datetime
    status: str
    revoked_by: str | None
    created_at: datetime


def _refusal(exc: MandateRefused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})


def _allowance_view(row: dict) -> dict:
    return {
        "user_id": row["user_id"],
        "email": row.get("email"),
        "name": row.get("name"),
        "daily_usd": atomic_to_usd(row["daily_atomic"]),
        "monthly_usd": atomic_to_usd(row["monthly_atomic"]),
        "frozen": row["frozen"],
        "set_by": row["set_by"],
        "updated_at": row["updated_at"],
    }


def _resolve_user(ref: str) -> dict:
    users = users_repo()
    found = users.get_by_email_ci(ref) if "@" in ref else users.get_by_id(ref)
    if found is None:
        raise HTTPException(status_code=404, detail={"code": "user_not_found"})
    return found


@router.put("/allowances/{user_id}", response_model=AllowanceView)
def set_allowance(
    user_id: str,
    body: AllowanceBody,
    _human: dict = Depends(require_human_credential),
    actor: dict = Depends(_wallet_manager),
):
    """Set a user's Spending Allowance: daily and monthly USD ceilings and the freeze flag.

    `user_id` is a user id or an email; an unknown one answers `404 user_not_found`.
    """
    repo = wallet_repo()
    try:
        daily = parse_usd(body.daily_usd, "daily_usd", allow_zero=True)
        monthly = parse_usd(body.monthly_usd, "monthly_usd", allow_zero=True)
    except MandateRefused as exc:
        raise _refusal(exc) from None
    target = _resolve_user(user_id)
    before, row = repo.upsert_allowance(target["id"], daily, monthly, body.frozen, actor["id"])
    view = _allowance_view({**row, "email": target.get("email"), "name": target.get("name")})
    log_control_change(
        actor["id"],
        "wallet.allowance.set",
        f"user:{target['id']}",
        control_state("allowance", before),
        control_state("allowance", row),
        None,
    )
    return view


@router.get("/allowances", response_model=list[AllowanceView])
def list_allowances(_actor: dict = Depends(_wallet_manager)):
    """Every user's Spending Allowance, with the person's email and name."""
    return [_allowance_view(r) for r in wallet_repo().list_allowances()]


@router.post(
    "/mandates",
    response_model=MandateView,
    status_code=201,
    dependencies=[Depends(require_wallet_spending_enabled)],
)
def create_mandate(body: MandateCreateBody, user: dict = Depends(require_human_credential)):
    """Create a Spending Mandate: the caller authorizes one agent to spend up to an amount on a task."""
    wallet_repo()
    try:
        row = create_mandate_for(
            user,
            MandateSpec(amount_usd=body.amount_usd, task=body.task, per_purchase_cap_usd=body.per_purchase_cap_usd),
            body.agent_id,
            body.session_id,
            period=body.period,
            expires_at=body.expires_at,
        )
    except MandateRefused as exc:
        raise _refusal(exc) from None
    view = mandate_view(row)
    log_safe(
        user_id=user["id"],
        action="wallet.mandate.create",
        resource=f"mandate:{row['id']}",
        params={
            "mandate_id": row["id"],
            "agent_id": row["agent_id"],
            "session_id": row["session_id"],
            "amount_usd": view["amount_usd"],
            "period": row["period"],
            "expires_at": row["expires_at"].isoformat(),
            "per_purchase_cap_usd": view["per_purchase_cap_usd"],
        },
    )
    return view


@router.get("/mandates", response_model=list[MandateView])
def list_mandates(
    all: bool = Query(False, description="Every user's mandates; needs the Agent Wallet grant"),
    agent_id: str | None = None,
    status: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    user: dict = Depends(require_human_credential),
):
    """The caller's Spending Mandates, newest first."""
    repo = wallet_repo()
    filters: dict[str, str] = {}
    if all:
        if not can_access(user["id"], ResourceType.WALLET.value, "default"):
            raise HTTPException(status_code=403, detail={"code": "wallet_grant_required"})
    else:
        filters["funding_user_id"] = user["id"]
    if agent_id:
        filters["agent_id"] = agent_id
    if status:
        filters["status"] = status
    return [mandate_view(r) for r in repo.list_mandates(**filters)[:limit]]


@router.delete("/mandates/{mandate_id}", status_code=204)
def revoke_mandate(
    mandate_id: str,
    reason: str | None = Query(None, max_length=500, description="Why the mandate is revoked; kept in the audit"),
    user: dict = Depends(require_human_credential),
):
    """Revoke a Spending Mandate. The Funding User or an Agent Wallet manager may."""
    repo = wallet_repo()
    row = repo.get_mandate(mandate_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "mandate_not_found"})
    if row["funding_user_id"] != user["id"] and not can_access(user["id"], ResourceType.WALLET.value, "default"):
        raise HTTPException(status_code=403, detail={"code": "not_mandate_owner"})
    note = (reason or "").strip() or None
    revoked = repo.revoke_mandate(mandate_id, user["id"], note)
    if revoked is None:
        current = repo.get_mandate(mandate_id)
        if current is None or current["status"] != "revoked":
            raise HTTPException(status_code=409, detail={"code": "mandate_not_active"})
    else:
        log_control_change(
            user["id"],
            "wallet.mandate.revoke",
            f"mandate:{mandate_id}",
            control_state("mandate", revoked[0]),
            control_state("mandate", revoked[1]),
            note,
        )
    return Response(status_code=204)
