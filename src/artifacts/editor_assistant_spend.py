from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

from src.artifacts.errors import AssistDailyLimit, AssistInProgress
from src.llm_pricing import aggregate_cost_usd, costliest_model, crosses_long_prompt, known_model
from src.observability.llm_ledger import expect_attempts, take_attempts

log = logging.getLogger(__name__)

REQUEST_WINDOW_SECONDS = 100.0
DIAGRAM_REQUEST_WINDOW_SECONDS = 160.0
PROVIDER_OVERHEAD_TOKENS = 2000


def _money(value: float | Decimal) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.000001"))


def today() -> date:
    return datetime.now(UTC).date()


def resets_at(now: datetime | None = None) -> datetime:
    current = now or datetime.now(UTC)
    return datetime.combine(current.date() + timedelta(days=1), datetime.min.time(), tzinfo=UTC)


def daily_limit() -> Decimal:
    from app.instance_config import artifacts_config

    return _money(float(artifacts_config()["editor_assistant_daily_limit_usd"]))


def max_attempts(extractor: Any, limit: int | None = None) -> int:
    from connectors.llm import anthropic_provider, openai_compat

    strategies = getattr(extractor, "_get_strategies", None)
    if callable(strategies):
        per_strategy = openai_compat.MAX_RETRIES if limit is None else max(1, min(openai_compat.MAX_RETRIES, limit))
        return max(1, len(strategies())) * per_strategy
    if limit is None:
        return anthropic_provider.MAX_RETRIES
    return max(1, min(anthropic_provider.MAX_RETRIES, limit))


def worst_case_output_tokens(extractor: Any, max_output_tokens: int, limit: int | None = None) -> int:
    from connectors.llm import anthropic_provider

    if callable(getattr(extractor, "_get_strategies", None)) or limit is not None:
        return max_attempts(extractor, limit) * max_output_tokens
    return sum(
        max_output_tokens
        * anthropic_provider.TRUNCATION_BUDGET_MULTIPLIER ** min(n, anthropic_provider.MAX_TRUNCATION_RETRIES)
        for n in range(anthropic_provider.MAX_RETRIES)
    )


def reservation_bound(model: str, input_bytes: int, output_tokens: int, attempts: int) -> Decimal:
    per_attempt = input_bytes + PROVIDER_OVERHEAD_TOKENS
    input_tokens = per_attempt * max(1, attempts)
    priced = model if known_model(model) else costliest_model()
    crossed = crosses_long_prompt(priced, input_tokens=per_attempt)
    long_input = input_tokens if crossed else 0
    long_output = output_tokens if crossed else 0
    as_input = aggregate_cost_usd(
        model=priced,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        long_prompt_input_tokens=long_input,
        long_prompt_output_tokens=long_output,
    )
    as_cache_write = aggregate_cost_usd(
        model=priced,
        cache_creation_tokens=input_tokens,
        output_tokens=output_tokens,
        long_prompt_cache_creation_tokens=long_input,
        long_prompt_output_tokens=long_output,
    )
    return _money(max(as_input, as_cache_write))


def reserve(
    user_id: str,
    working_copy_id: str,
    model: str,
    bound: Decimal,
    action: str | None = None,
    from_comment: bool | None = None,
    followup: bool | None = None,
) -> str:
    from src.repositories import artifact_editor_assist_spend_repo

    repo = artifact_editor_assist_spend_repo()
    cap = daily_limit()
    day = today()
    attempt_id = f"eas_{uuid4().hex}"
    with repo.engine.begin() as conn:
        repo.lock_user(conn, user_id)
        if repo.in_flight(conn, user_id, working_copy_id, REQUEST_WINDOW_SECONDS, DIAGRAM_REQUEST_WINDOW_SECONDS):
            raise AssistInProgress(
                "the assistant is still working on a request for this document",
                hint="wait for the answer, then ask again",
            )
        totals = repo.totals(conn, user_id, day)
        remaining = cap - Decimal(totals["settled"]) - Decimal(totals["outstanding"])
        if bound > remaining:
            exceeds_alone = bound > cap
            raise AssistDailyLimit(
                "the assistant's daily limit is used up"
                if not exceeds_alone
                else "one request can cost more than the assistant's daily limit allows",
                hint="try again after the limit resets"
                if not exceeds_alone
                else "ask an admin to raise artifacts.editor_assistant.daily_limit_usd or choose a cheaper model",
                extra={
                    "remaining_usd": float(max(Decimal(0), remaining)),
                    "limit_usd": float(cap),
                    "resets_at": resets_at().isoformat(),
                },
            )
        expect_attempts(attempt_id)
        repo.insert(
            conn,
            attempt_id=attempt_id,
            user_id=user_id,
            working_copy_id=working_copy_id,
            day=day,
            model=model,
            reserved_usd=bound,
            action=action,
            from_comment=from_comment,
            followup=followup,
        )
    return attempt_id


def finish(attempt_id: str, *, submitted: bool, uncertain: bool) -> str:
    from src.repositories import artifact_editor_assist_spend_repo, llm_calls_repo

    repo = artifact_editor_assist_spend_repo()
    now = datetime.now(UTC)
    made = take_attempts(attempt_id)
    if not submitted:
        repo.release(attempt_id, now)
        return "released"
    if not uncertain:
        try:
            usage = llm_calls_repo().turn_usage(attempt_id)
        except Exception:
            log.warning("editor assistant: could not read the ledger for %s", attempt_id, exc_info=True)
            usage = None
        if usage is not None and usage["complete"] and made > 0 and usage["calls"] == made:
            repo.settle(attempt_id, _money(usage["cost_usd"]), now)
            return "settled"
    repo.mark_unknown(attempt_id, now)
    return "unknown"
