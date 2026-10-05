from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth import _common
from app.auth.dependencies import require_human_credential
from app.instance_config import get_instance_brand_short
from src.audit_helpers import log_safe
from src.repositories import wallet_repo
from src.repositories.wallet_pg import NOTICE_EMAIL_MODES
from src.wallet.notices import notice_eligibility

router = APIRouter(prefix="/api/v1/wallet", tags=["wallet-finance"])

_ELIGIBILITY = {
    "wallet_notices": (
        "You receive every Agent Wallet notice because you manage the Agent Wallet, and the notices addressed to you."
    ),
    "addressed_only": (
        "You receive only the Agent Wallet notices addressed to you, such as your own Spending Allowance use."
        " Wallet-wide notices go to the people who manage the Agent Wallet."
    ),
}
_MODES = {
    "all": "Every notice you receive is also emailed.",
    "urgent": "Only urgent notices are emailed; the rest arrive in {brand}.",
    "none": "No notice is emailed; they arrive in {brand}.",
}


class NoticeSettings(BaseModel):
    email_mode: Literal["all", "urgent", "none"]
    eligible_for: Literal["wallet_notices", "addressed_only"]
    email_available: bool
    explanation: str


class NoticeSettingsBody(BaseModel):
    email_mode: Any = None


def _settings(user: dict, mode: str) -> dict:
    eligible_for = notice_eligibility(user["id"])
    email_available = _common.smtp_configured()
    brand = get_instance_brand_short()
    parts = [_ELIGIBILITY[eligible_for], _MODES[mode].format(brand=brand)]
    if not email_available:
        parts.append(f"Email is not set up on this instance, so notices arrive in {brand} only.")
    elif not user.get("email"):
        parts.append(f"Your account has no email address, so notices arrive in {brand} only.")
    return {
        "email_mode": mode,
        "eligible_for": eligible_for,
        "email_available": email_available,
        "explanation": " ".join(parts),
    }


@router.get("/notice-settings", response_model=NoticeSettings)
def get_notice_settings(user: dict = Depends(require_human_credential)):
    """Your own Agent Wallet email preference, which notices you are eligible for, and whether email works here.

    The preference only filters notices you already receive: `wallet_notices` for people who manage the Agent Wallet,
    `addressed_only` for everyone else, such as a Funding User. Any signed-in person may read and set their own
    preference; it never widens which notices they receive. In-app delivery is never turned off.
    """
    return _settings(user, wallet_repo().get_notice_settings(user["id"]))


@router.put("/notice-settings", response_model=NoticeSettings)
def set_notice_settings(
    body: NoticeSettingsBody,
    user: dict = Depends(require_human_credential),
):
    """Set your own Agent Wallet email preference: `all`, `urgent` or `none`.

    Delivery reads the preference at every attempt, so a change applies to notices still waiting to be sent.
    """
    if not isinstance(body.email_mode, str) or body.email_mode not in NOTICE_EMAIL_MODES:
        raise HTTPException(status_code=422, detail={"code": "invalid_email_mode", "allowed": list(NOTICE_EMAIL_MODES)})
    before, after = wallet_repo().set_notice_settings(user["id"], body.email_mode)
    log_safe(
        user_id=user["id"],
        action="wallet.notice_settings.update",
        resource=f"user:{user['id']}",
        params={"before": before, "after": after},
    )
    return _settings(user, after)
