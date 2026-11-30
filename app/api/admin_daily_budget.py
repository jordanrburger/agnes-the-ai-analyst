from __future__ import annotations

import logging
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.auth.access import require_admin
from app.auth.dependencies import require_own_person_credential
from app.auth.super_admin import guard_protected_account
from src.audit_helpers import log_safe
from src.repositories import daily_budget_topups_repo, users_repo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin"])

MAX_TOPUP_USD = 10_000.0
MAX_REASON_CHARS = 500


class UserDailyBudgetTopup(BaseModel):
    amount_usd: float
    reason: str | None = None
    granted_by_user_id: str | None = None
    granted_by_email: str | None = None
    updated_at: datetime


class UserDailyBudget(BaseModel):
    user_id: str
    day: date = Field(description="The UTC day the budget and the top-up apply to.")
    resets_at: datetime = Field(description="Midnight UTC, when today's spend and top-up end.")
    daily_cap_usd: float = Field(description="The instance's daily AI budget per person; 0 means no budget is set.")
    topup_usd: float = Field(description="What an admin added for today; 0 when nothing was added.")
    effective_cap_usd: float = Field(description="The budget that applies today: the daily budget plus the top-up.")
    spent_today_usd: float | None = Field(description="Spent so far today; null when it could not be read.")
    topup: UserDailyBudgetTopup | None = None


class UserDailyBudgetTopupRequest(BaseModel):
    amount_usd: float = Field(gt=0, le=MAX_TOPUP_USD, description="Extra US dollars for the rest of today (UTC).")
    reason: str | None = Field(default=None, max_length=MAX_REASON_CHARS)
    day: date | None = Field(
        default=None,
        description="The UTC day the caller looked at; a different day than today answers 409 day_changed.",
    )


def _today(expected: date | None = None) -> date:
    today = datetime.now(UTC).date()
    if expected is not None and expected != today:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "day_changed",
                "message": f"The UTC day changed to {today.isoformat()} while this was open. "
                "Reload to see today's budget, then try again.",
            },
        )
    return today


def _target(user_id: str) -> dict[str, Any]:
    target = users_repo().get_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    return target


def _base_cap(request: Request, email: str) -> float:
    from app.chat.config import ChatConfig, daily_spend_cap_for

    config = getattr(request.app.state, "chat_config", None) or ChatConfig()
    return max(0.0, daily_spend_cap_for(config, email))


def _spent_today(request: Request, email: str) -> float | None:
    repo = getattr(request.app.state, "chat_repo", None)
    if repo is None or not email:
        return None
    from app.chat.manager import daily_spend_usd

    try:
        return round(daily_spend_usd(repo, email, strict=True), 4)
    except Exception:
        logger.warning("daily budget: spend read failed for %s", email, exc_info=True)
        return None


def _topup_model(row: dict[str, Any] | None) -> UserDailyBudgetTopup | None:
    if not row:
        return None
    granter_id = row.get("granted_by_user_id")
    granter = users_repo().get_by_id(granter_id) if granter_id else None
    return UserDailyBudgetTopup(
        amount_usd=row["amount_usd"],
        reason=row.get("reason"),
        granted_by_user_id=granter_id,
        granted_by_email=(granter or {}).get("email"),
        updated_at=row["updated_at"],
    )


def _budget(request: Request, target: dict[str, Any], day: date) -> UserDailyBudget:
    email = str(target.get("email") or "")
    cap = _base_cap(request, email)
    row = daily_budget_topups_repo().get(str(target["id"]), day)
    topup = float(row["amount_usd"]) if row and cap > 0 else 0.0
    return UserDailyBudget(
        user_id=str(target["id"]),
        day=day,
        resets_at=datetime.combine(day + timedelta(days=1), time.min, tzinfo=UTC),
        daily_cap_usd=cap,
        topup_usd=topup,
        effective_cap_usd=cap + topup if cap > 0 else 0.0,
        spent_today_usd=_spent_today(request, email),
        topup=_topup_model(row),
    )


@router.get("/users/{user_id}/daily-budget", response_model=UserDailyBudget)
def get_daily_budget(user_id: str, request: Request, user: dict = Depends(require_admin)) -> UserDailyBudget:
    """One person's daily AI budget for today (UTC): the instance's budget per person, the top-up an admin
    added for today, the budget that applies and what they have spent so far. Agent runs they start count
    toward the same budget."""
    return _budget(request, _target(user_id), _today())


@router.put("/users/{user_id}/daily-budget", response_model=UserDailyBudget)
def set_daily_budget_topup(
    user_id: str,
    body: UserDailyBudgetTopupRequest,
    request: Request,
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_own_person_credential),
) -> UserDailyBudget:
    """Give one person extra AI budget for the rest of today (UTC). The amount replaces any top-up already
    given today and ends at midnight UTC; it applies to their next message without a restart.
    `409 daily_budget_off` when the instance sets no daily AI budget, so there is nothing to raise; `409 day_changed`
    when `day` is not today (UTC). Only a person may do it, in the web UI or with their own CLI token: a scheduler,
    service account, connector or sandbox credential is refused."""
    target = _target(user_id)
    guard_protected_account(user_id, user)
    if _base_cap(request, str(target.get("email") or "")) <= 0:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "daily_budget_off",
                "message": "This instance sets no daily AI budget per person, so there is nothing to raise.",
            },
        )
    day = _today(body.day)
    reason = (body.reason or "").strip() or None
    daily_budget_topups_repo().set(
        user_id, day, float(body.amount_usd), reason=reason, granted_by_user_id=user.get("id")
    )
    log_safe(
        user_id=user.get("id"),
        action="user.daily_budget_topup.set",
        resource=f"users/{user_id}",
        params={"day": day.isoformat(), "amount_usd": float(body.amount_usd), "has_reason": reason is not None},
    )
    return _budget(request, target, day)


@router.delete("/users/{user_id}/daily-budget", status_code=204)
def remove_daily_budget_topup(
    user_id: str,
    day: date | None = Query(default=None, description="The UTC day the caller looked at."),
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_own_person_credential),
) -> Response:
    """Remove the top-up given to one person for today (UTC); their daily AI budget is the instance's again.
    Answers 204 whether or not a top-up existed; `409 day_changed` when `day` is not today (UTC). Only a person
    may do it, in the web UI or with their own CLI token: a scheduler, service account, connector or sandbox
    credential is refused."""
    _target(user_id)
    guard_protected_account(user_id, user)
    day = _today(day)
    removed = daily_budget_topups_repo().delete(user_id, day)
    log_safe(
        user_id=user.get("id"),
        action="user.daily_budget_topup.remove",
        resource=f"users/{user_id}",
        params={"day": day.isoformat(), "removed": removed},
    )
    return Response(status_code=204)
