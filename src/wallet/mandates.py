from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, Field

from src.wallet.units import atomic_to_usd, usd_to_atomic

PERIODS = frozenset({"none", "monthly"})
MAX_USD = Decimal(1_000_000)
MAX_TASK_LENGTH = 2000


class MandateRefused(Exception):
    def __init__(self, code: str, status: int, message: str | None = None):
        super().__init__(message or code)
        self.code = code
        self.status = status


class MandateSpec(BaseModel):
    amount_usd: str
    task: str = Field(max_length=MAX_TASK_LENGTH)
    per_purchase_cap_usd: str | None = None


def parse_usd(value: Any, field: str, *, allow_zero: bool = False) -> int:
    try:
        if allow_zero and isinstance(value, str) and Decimal(value.strip()) == 0:
            return 0
    except InvalidOperation:
        raise MandateRefused("invalid_amount", 422, f"{field} is not a decimal number") from None
    try:
        atomic = usd_to_atomic(value)
    except ValueError as exc:
        raise MandateRefused("invalid_amount", 422, f"{field}: {exc}") from None
    if Decimal(atomic) > MAX_USD * 10**6:
        raise MandateRefused("invalid_amount", 422, f"{field} exceeds {MAX_USD} USD")
    return atomic


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _check_agent_runnable(funding_user: dict, agent_id: str) -> None:
    from app.auth.access import can_access
    from app.resource_types import ResourceType
    from src.repositories import agents_repo

    agent = agents_repo().get_runnable_by_slug(funding_user["id"], agent_id)
    if agent is None or agent.get("deleted_at") is not None or agent["id"] != agent_id:
        raise MandateRefused("agent_not_runnable", 403)
    if not can_access(funding_user["id"], ResourceType.CHAT.value, "chat"):
        raise MandateRefused("chat_access_denied", 403)


def _check_session(funding_user: dict, agent_id: str, session_id: str) -> None:
    from src.repositories import chat_session_repo

    session = chat_session_repo().get_session(session_id)
    owner = (funding_user.get("email") or "").lower()
    if session is None or session.user_email.lower() != owner or session.agent_id != agent_id:
        raise MandateRefused("session_not_owned", 403)


def _validated_amounts(spec: MandateSpec, period: str) -> tuple[int, int | None]:
    amount = parse_usd(spec.amount_usd, "amount_usd")
    cap = parse_usd(spec.per_purchase_cap_usd, "per_purchase_cap_usd") if spec.per_purchase_cap_usd else None
    if cap is not None and cap > amount:
        raise MandateRefused("invalid_amount", 422, "per_purchase_cap_usd exceeds amount_usd")
    if period not in PERIODS:
        raise MandateRefused("invalid_period", 422)
    if not spec.task.strip():
        raise MandateRefused("task_required", 422)
    return amount, cap


def _check_authority(funding_user: dict, agent_id: str) -> None:
    from src.repositories import wallet_repo

    allowance = wallet_repo().get_allowance(funding_user["id"])
    if allowance is None:
        raise MandateRefused("allowance_missing", 403)
    if allowance["frozen"]:
        raise MandateRefused("allowance_frozen", 403)
    _check_agent_runnable(funding_user, agent_id)


def _active_wallet() -> dict:
    from src.repositories import wallet_repo

    wallet = wallet_repo().get_active_wallet()
    if wallet is None:
        raise MandateRefused("wallet_not_provisioned", 409)
    return wallet


def check_mandate_request(funding_user: dict, spec: MandateSpec, agent_id: str) -> None:
    _validated_amounts(spec, "none")
    _check_authority(funding_user, agent_id)
    _active_wallet()


def create_mandate_for(
    funding_user: dict,
    spec: MandateSpec,
    agent_id: str,
    session_id: str | None,
    *,
    period: str = "none",
    expires_at: datetime,
    mandate_id: str | None = None,
) -> dict:
    from src.repositories import wallet_repo
    from src.repositories.wallet_pg import (
        AllowanceFrozen,
        AllowanceMissing,
        StandingMandateExists,
        WalletNotActive,
    )

    amount, cap = _validated_amounts(spec, period)
    now = datetime.now(UTC)
    expires = _aware(expires_at)
    if expires <= now:
        raise MandateRefused("expires_in_the_past", 422)

    _check_authority(funding_user, agent_id)
    if session_id is not None:
        _check_session(funding_user, agent_id, session_id)
    wallet = _active_wallet()
    try:
        return wallet_repo().create_mandate_exclusive(
            now,
            mandate_id=mandate_id,
            wallet_id=wallet["id"],
            funding_user_id=funding_user["id"],
            agent_id=agent_id,
            session_id=session_id,
            task=spec.task,
            amount_atomic=amount,
            period=period,
            per_purchase_cap_atomic=cap,
            expires_at=expires,
        )
    except AllowanceMissing:
        raise MandateRefused("allowance_missing", 403) from None
    except AllowanceFrozen:
        raise MandateRefused("allowance_frozen", 403) from None
    except WalletNotActive:
        raise MandateRefused("wallet_frozen", 403) from None
    except StandingMandateExists:
        raise MandateRefused("standing_mandate_exists", 409) from None


def bind_mandate_to_session(
    spec: MandateSpec,
    agent_id: str,
    session_id: str,
    *,
    expires_at: datetime,
    mandate_id: str | None = None,
) -> dict | None:
    from src.audit_helpers import log_safe
    from src.repositories import wallet_repo
    from src.wallet.funding import UnknownSession, funding_user_for_session

    if mandate_id is not None and wallet_repo().get_mandate(mandate_id) is not None:
        return None
    try:
        funding_user = funding_user_for_session(session_id)
    except UnknownSession as exc:
        raise MandateRefused("session_not_owned", 403, str(exc)) from None
    row = create_mandate_for(
        funding_user,
        spec,
        agent_id,
        session_id,
        period="none",
        expires_at=expires_at,
        mandate_id=mandate_id,
    )
    view = mandate_view(row)
    log_safe(
        user_id=funding_user["id"],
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
    return row


def effective_status(row: dict) -> str:
    expires_at = row.get("expires_at")
    if row["status"] == "active" and expires_at is not None and expires_at <= datetime.now(UTC):
        return "expired"
    return row["status"]


def mandate_view(row: dict) -> dict:
    cap = row["per_purchase_cap_atomic"]
    return {
        "id": row["id"],
        "funding_user_id": row["funding_user_id"],
        "agent_id": row["agent_id"],
        "session_id": row["session_id"],
        "task": row["task"],
        "amount_usd": atomic_to_usd(row["amount_atomic"]),
        "period": row["period"],
        "per_purchase_cap_usd": atomic_to_usd(cap) if cap is not None else None,
        "expires_at": row["expires_at"],
        "status": row["status"],
        "revoked_by": row["revoked_by"],
        "created_at": row["created_at"],
    }
