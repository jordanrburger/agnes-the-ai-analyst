from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

from src.llm_pricing import cost_usd
from src.personal_agent.settings import setting

log = logging.getLogger(__name__)

EXHAUSTED_KIND = "personal_agent_budget"
EXHAUSTED_TITLE = "Your artifact agent: budget used up"
EXHAUSTED_BODY = (
    "Your artifact agent has no budget left for another wake this month. "
    "Changes wait and are handled when the budget is raised or on the 1st."
)
EXHAUSTED_URL = "/me/personal-agent"


def _money(value: float | Decimal) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.000001"))


def current_period(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m")


def upper_bound_usd(model: str, max_input: int, max_output: int) -> Decimal:
    as_input = cost_usd(model=model, input_tokens=max_input, output_tokens=max_output)
    as_cache_write = cost_usd(model=model, cache_creation_tokens=max_input, output_tokens=max_output)
    return _money(max(as_input, as_cache_write))


def _fits(totals: dict[str, Any], bound: Decimal, cap: Decimal) -> bool:
    return Decimal(totals["settled"]) + Decimal(totals["outstanding"]) + bound <= cap


def reserve(user_id: str, batch_id: str | None, model: str, max_input: int, max_output: int) -> str | None:
    from src.repositories import personal_agent_spend_repo

    repo = personal_agent_spend_repo()
    cap = _money(float(setting("autonomous_budget_usd")))
    bound = upper_bound_usd(model, max_input, max_output)
    period = current_period()
    attempt_id = f"pas_{uuid4().hex}"
    with repo.engine.begin() as conn:
        repo.lock_user(conn, user_id)
        totals = repo.totals(conn, user_id, period)
        if not _fits(totals, bound, cap):
            return None
        repo.insert(
            conn,
            attempt_id=attempt_id,
            user_id=user_id,
            batch_id=batch_id,
            period=period,
            model=model,
            reserved_usd=bound,
        )
    return attempt_id


def actual_usd(model: str, usage: dict[str, Any]) -> Decimal:
    return _money(
        cost_usd(
            model=model,
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cache_read_tokens=int(usage.get("cache_read_input_tokens") or usage.get("cache_read_tokens") or 0),
            cache_creation_tokens=int(
                usage.get("cache_creation_input_tokens") or usage.get("cache_creation_tokens") or 0
            ),
        )
    )


def settle(attempt_id: str, usage: dict[str, Any]) -> None:
    from src.repositories import personal_agent_spend_repo

    repo = personal_agent_spend_repo()
    row = repo.get(attempt_id)
    if row is None or row["state"] == "settled":
        return
    repo.settle(attempt_id, actual_usd(str(row["model"]), usage), datetime.now(UTC))


def mark_unknown(attempt_id: str) -> None:
    from src.repositories import personal_agent_spend_repo

    personal_agent_spend_repo().mark_unknown(attempt_id)


def pinned_model(user_id: str) -> str:
    from src.repositories import agents_repo, personal_agents_repo

    binding = personal_agents_repo().get(user_id)
    agent = agents_repo().get_by_id(str(binding["agent_id"])) if binding is not None else None
    return str((agent or {}).get("model") or setting("model"))


def admission_bound(user_id: str, model: str | None = None) -> Decimal:
    return upper_bound_usd(
        model or pinned_model(user_id), int(setting("max_input_tokens")), int(setting("max_output_tokens"))
    )


def month_state(user_id: str, model: str | None = None) -> dict[str, Any]:
    from src.repositories import personal_agent_spend_repo

    repo = personal_agent_spend_repo()
    period = current_period()
    cap = _money(float(setting("autonomous_budget_usd")))
    with repo.engine.connect() as conn:
        totals = repo.totals(conn, user_id, period)
    settled = Decimal(totals["settled"])
    outstanding = Decimal(totals["outstanding"])
    remaining = max(Decimal(0), cap - settled - outstanding)
    return {
        "period": period,
        "cap_usd": float(cap),
        "settled_usd": float(settled),
        "outstanding_usd": float(outstanding),
        "unknown_count": int(totals["unknown_count"]),
        "remaining_usd": float(remaining),
        "exhausted": not _fits(totals, admission_bound(user_id, model), cap),
    }


def admits(user_id: str) -> bool:
    return not month_state(user_id)["exhausted"]


def notify_exhausted(user_id: str, now: datetime | None = None) -> None:
    from app.notifications import publish_notification
    from src.repositories import personal_agents_repo

    period = current_period(now)
    try:
        if not personal_agents_repo().claim_budget_notice(user_id, period):
            return
        publish_notification(
            user_id,
            {
                "kind": EXHAUSTED_KIND,
                "title": EXHAUSTED_TITLE,
                "body": EXHAUSTED_BODY,
                "event_key": f"{EXHAUSTED_KIND}:{period}",
                "url": EXHAUSTED_URL,
            },
        )
    except Exception:
        log.warning("personal agent: budget notice failed", exc_info=True)


def sweep_stale_reservations(now: datetime | None = None) -> int:
    from src.repositories import personal_agent_spend_repo

    cutoff = (now or datetime.now(UTC)) - timedelta(seconds=int(setting("wake_deadline_seconds")) * 5)
    return personal_agent_spend_repo().mark_stale_reserved_unknown(cutoff)
