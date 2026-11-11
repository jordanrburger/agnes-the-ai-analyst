from __future__ import annotations

import unicodedata
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, Field

from src.wallet.settings import authorization_ceiling_view
from src.wallet.units import atomic_to_usd, usd_to_atomic

PERIODS = frozenset({"none", "monthly"})
MAX_SPENDERS = 50
SPENDER_TYPES = frozenset({"user", "group"})
MAX_USD = Decimal(1_000_000)
MAX_TASK_LENGTH = 2000
TASK_EXAMPLE = "Buy hourly weather data for Prague from weather.example to feed the flood-risk dashboard"
_PLACEHOLDER_TASKS = frozenset(
    {
        "what it is for",
        "what the money is for",
        "describe what the budget is for",
        "what the budget is for",
        "what should the agent buy",
        "what should the agent be allowed to buy",
        "task",
        "buy market-data lookups for the weekly report",
        TASK_EXAMPLE.casefold(),
    }
)


class MandateRefused(Exception):
    def __init__(self, code: str, status: int, message: str | None = None, mandate: dict | None = None):
        super().__init__(message or code)
        self.code = code
        self.status = status
        self.mandate = mandate


class MandateSpec(BaseModel):
    amount_usd: str
    task: str = Field(max_length=MAX_TASK_LENGTH)
    per_purchase_cap_usd: str | None = None


_EDGE_PUNCTUATION = " .:?!,;\u2026\"'`-"


def _placeholder_key(task: str) -> str:
    key = " ".join(task.casefold().split()).strip(_EDGE_PUNCTUATION)
    key = key.removeprefix("e.g.").strip(_EDGE_PUNCTUATION)
    return " ".join(key.split())


def _without_invisible(task: str) -> str:
    return "".join(ch for ch in task if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cf"))


def validate_task(task: str) -> str:
    trimmed = _without_invisible(task).strip()
    if not trimmed:
        raise MandateRefused("task_required", 422)
    if len(trimmed) > MAX_TASK_LENGTH:
        raise MandateRefused("task_too_long", 422, f"the task is longer than {MAX_TASK_LENGTH} characters")
    if _placeholder_key(trimmed) in _PLACEHOLDER_TASKS:
        raise MandateRefused(
            "task_is_placeholder",
            422,
            "the task is interface text, not a task; say what is bought and from whom or why, "
            f"for example: {TASK_EXAMPLE}",
        )
    return trimmed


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
    from src.wallet import runnable

    if not runnable.agent_runnable(funding_user["id"], agent_id):
        raise MandateRefused("agent_not_runnable", 403)
    if not runnable.chat_allowed(funding_user["id"]):
        raise MandateRefused("chat_access_denied", 403)


def _agent_owner_id(agent_id: str) -> str | None:
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id(agent_id)
    if agent is None or agent.get("deleted_at") is not None:
        return None
    return agent["owner_user_id"]


def _resolve_spender_user(ref: str) -> dict:
    from src.repositories import users_repo

    users = users_repo()
    found = users.get_by_email_ci(ref) if "@" in ref else users.get_by_id(ref)
    if found is None:
        raise MandateRefused("spender_not_found", 422, "no person matches a spender entry")
    return found


def validate_spenders(
    funding_user: dict,
    agent_id: str,
    session_id: str | None,
    refs: list[tuple[str, str]],
    held: frozenset[tuple[str, str]] = frozenset(),
) -> list[tuple[str, str]]:
    from src.repositories import user_groups_repo
    from src.wallet.runnable import can_run_agent

    if not refs:
        return []
    if session_id is not None or _agent_owner_id(agent_id) != funding_user["id"]:
        raise MandateRefused(
            "spenders_owner_only",
            422,
            "only the agent owner can share the agent's standing Spending Mandate",
        )
    if len(refs) > MAX_SPENDERS:
        raise MandateRefused("too_many_spenders", 422, f"at most {MAX_SPENDERS} allowed spenders")
    resolved: set[tuple[str, str]] = set()
    for kind, ident in refs:
        if kind not in SPENDER_TYPES:
            raise MandateRefused("invalid_spender", 422, "a spender is a user or a group")
        if (kind, ident) in held:
            resolved.add((kind, ident))
            continue
        if kind == "group":
            if user_groups_repo().get(ident) is None:
                raise MandateRefused("spender_group_not_found", 422, "no group matches a spender entry")
            resolved.add(("group", ident))
            continue
        person = _resolve_spender_user(ident)
        if ("user", person["id"]) in held:
            resolved.add(("user", person["id"]))
            continue
        if person["id"] == funding_user["id"]:
            raise MandateRefused("spender_is_owner", 422, "the owner already spends from their own budget")
        if person.get("kind", "human") != "human":
            raise MandateRefused("spender_not_a_person", 422, "a spender must be a person")
        if not bool(person.get("active", True)) or not can_run_agent(person["id"], agent_id):
            raise MandateRefused("spender_cannot_run_agent", 422, "a spender must be able to run the agent")
        resolved.add(("user", person["id"]))
    return sorted(resolved)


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
    validate_task(spec.task)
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
    spenders: list[tuple[str, str]] | None = None,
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
    resolved_spenders = validate_spenders(funding_user, agent_id, session_id, spenders or [])
    wallet = _active_wallet()
    try:
        return wallet_repo().create_mandate_exclusive(
            now,
            mandate_id=mandate_id,
            spenders=resolved_spenders,
            wallet_id=wallet["id"],
            funding_user_id=funding_user["id"],
            agent_id=agent_id,
            session_id=session_id,
            task=validate_task(spec.task),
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


def _is_widening(current: dict, values: dict) -> bool:
    if "task" in values or "expires_at" in values and values["expires_at"] > current["expires_at"]:
        return True
    if "amount_atomic" in values and values["amount_atomic"] > current["amount_atomic"]:
        return True
    if "per_purchase_cap_atomic" in values:
        old, new = current["per_purchase_cap_atomic"], values["per_purchase_cap_atomic"]
        return old is not None and (new is None or new > old)
    return False


def _edited_values(current: dict, changes: dict[str, Any], now: datetime) -> dict[str, Any]:
    values: dict[str, Any] = {}
    if "task" in changes:
        values["task"] = validate_task(changes["task"])
    if "amount_usd" in changes:
        values["amount_atomic"] = parse_usd(changes["amount_usd"], "amount_usd")
    if "per_purchase_cap_usd" in changes:
        raw = changes["per_purchase_cap_usd"]
        values["per_purchase_cap_atomic"] = None if raw is None else parse_usd(raw, "per_purchase_cap_usd")
    if "expires_at" in changes:
        expires = _aware(changes["expires_at"])
        if expires <= now:
            raise MandateRefused("expires_in_the_past", 422)
        values["expires_at"] = expires
    amount = values.get("amount_atomic", current["amount_atomic"])
    cap = values["per_purchase_cap_atomic"] if "per_purchase_cap_atomic" in values else current["per_purchase_cap_atomic"]
    if cap is not None and cap > amount:
        raise MandateRefused("invalid_amount", 422, "per_purchase_cap_usd exceeds amount_usd")
    return {k: v for k, v in values.items() if v != current[k]}


def _revision_conflict(row: dict) -> MandateRefused:
    return MandateRefused(
        "mandate_revision_conflict", 409, f"the mandate is now at revision {row['revision']}; reload it", mandate=row
    )


def _raise_if_revision_moved(repo, mandate_id: str, expected_revision: int) -> None:
    fresh = repo.get_mandate(mandate_id)
    if fresh is not None and fresh["revision"] != expected_revision:
        raise _revision_conflict(fresh)


def update_mandate_for(
    funding_user: dict,
    mandate_id: str,
    expected_revision: int,
    changes: dict[str, Any],
    spenders: list[tuple[str, str]] | None = None,
    now: datetime | None = None,
) -> dict:
    from src.repositories import wallet_repo
    from src.repositories.wallet_pg import (
        AllowanceFrozen,
        AllowanceMissing,
        AmountBelowUsage,
        MandateNoChange,
        MandateNotEditable,
        MandatePurchaseInFlight,
        MandateRevisionConflict,
        WalletNotActive,
    )
    from src.wallet.control_audit import ControlAudit

    repo = wallet_repo()
    current = repo.get_mandate(mandate_id)
    if current is None:
        raise MandateRefused("mandate_not_found", 404)
    if current["funding_user_id"] != funding_user["id"]:
        if spenders is not None:
            raise MandateRefused("mandate_not_found", 404)
        raise MandateRefused("not_mandate_owner", 403)
    if current["revision"] != expected_revision:
        raise _revision_conflict(current)
    now = now or datetime.now(UTC)
    status = effective_status(current, now)
    if status != "active":
        raise MandateRefused("mandate_not_active", 409, f"the mandate is {status}")
    held = frozenset((row["principal_type"], row["principal_id"]) for row in repo.spenders_of(mandate_id))
    try:
        resolved_spenders = (
            None
            if spenders is None
            else validate_spenders(funding_user, current["agent_id"], current["session_id"], spenders, held)
        )
        values = _edited_values(current, changes, now)
        if not values and resolved_spenders is None:
            raise MandateRefused("no_changes", 422, "nothing in the request differs from the mandate")
    except MandateRefused as exc:
        if exc.status == 422:
            _raise_if_revision_moved(repo, mandate_id, expected_revision)
        raise
    widening = _is_widening(current, values)
    adds_spender = False
    if resolved_spenders is not None:
        adds_spender = bool(set(resolved_spenders) - held)
    if widening or adds_spender:
        _check_authority(funding_user, current["agent_id"])
    try:
        updated = repo.update_mandate(
            mandate_id,
            funding_user_id=funding_user["id"],
            expected_revision=expected_revision,
            values=values,
            now=now,
            widening=widening,
            spenders=resolved_spenders,
            audit=ControlAudit(funding_user["id"], "wallet.mandate.updated", "mandate_terms", None, f"mandate:{mandate_id}"),
        )
    except MandateNoChange:
        raise MandateRefused("no_changes", 422, "nothing in the request differs from the mandate") from None
    except MandateRevisionConflict as exc:
        fresh = repo.get_mandate(mandate_id)
        if fresh is None:
            raise MandateRefused("mandate_not_found", 404) from None
        raise _revision_conflict(fresh) from None
    except MandateNotEditable as exc:
        raise MandateRefused("mandate_not_active", 409, f"the mandate is {exc.status}") from None
    except MandatePurchaseInFlight:
        raise MandateRefused(
            "purchase_in_flight", 409, "a purchase on this mandate is being reserved; retry in a moment"
        ) from None
    except AmountBelowUsage as exc:
        raise MandateRefused(
            "amount_below_usage",
            409,
            f"amount_usd cannot be below the {atomic_to_usd(exc.floor_atomic)} USD already used or outstanding",
        ) from None
    except AllowanceMissing:
        raise MandateRefused("allowance_missing", 403) from None
    except AllowanceFrozen:
        raise MandateRefused("allowance_frozen", 403) from None
    except WalletNotActive:
        raise MandateRefused("wallet_frozen", 403) from None
    if updated is None:
        raise MandateRefused("mandate_not_found", 404)
    return updated[1]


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


def effective_status(row: dict, now: datetime | None = None) -> str:
    expires_at = row.get("expires_at")
    if row["status"] == "active" and expires_at is not None and expires_at <= (now or datetime.now(UTC)):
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
        "revision": row["revision"],
        **authorization_ceiling_view(),
    }
