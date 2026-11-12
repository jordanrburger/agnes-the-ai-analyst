"""Shared chat-cost readout logic — one payload builder, two callers.

``GET /api/admin/telemetry/chat-cost`` (every session, admin-only) and
``GET /api/chat/sessions/{chat_id}/cost`` (one session, its own owner) both
read raw ``(session, model)`` rows from ``ChatRepository.cost_breakdown``
and need the exact same arithmetic on top: price each row at the model it
actually ran on (``src/llm_pricing.py``), label whether the prompt-cache and
completion-timing figures were actually recorded, and sum totals. Pulling
that shaping out here — rather than each route re-implementing it — is what
keeps a caller from re-deriving the pricing/accounting rules slightly
differently (and, in practice, wrongly) the second time around.

Pure functions only: no DB, no HTTP. Both routes stay responsible for
fetching rows (with whatever filter — window, user, session — applies to
them) and for anything route-specific (auth, audit logging).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from src.llm_pricing import aggregate_cost_usd, resolve_price
from src.routed_usage import UNPRICED_MODELS

# window label -> days back; 0 means "no lower bound" (all time).
CHAT_COST_WINDOWS: dict[str, int] = {"1d": 1, "7d": 7, "30d": 30, "all": 0}


def window_since(window: str) -> Optional[datetime]:
    """``since`` timestamp for a ``CHAT_COST_WINDOWS`` label.

    Raises ``ValueError`` for an unknown label — callers turn that into
    their own 400, since the message they want to show differs (the admin
    route names its own query param; the session route does too).
    """
    if window not in CHAT_COST_WINDOWS:
        raise ValueError(f"window must be one of {sorted(CHAT_COST_WINDOWS)}")
    days = CHAT_COST_WINDOWS[window]
    return datetime.now(timezone.utc) - timedelta(days=days) if days else None


def price_session_row(r: dict) -> dict[str, Any]:
    """One ``cost_breakdown`` row, priced and labelled for the wire.

    Computes ``cost_usd`` via ``src/llm_pricing.py`` (never hand-rolled
    per-token arithmetic) and the two honesty markers — ``cache_accounting``
    and ``timing_accounting`` — that say when a zero is a real measurement
    versus a column that simply predates recording it.

    ``cost_usd`` comes back at FULL precision. Rounding is the wire's
    business and :func:`build_payload` does it, last, because rounding is
    not additive: summing six-decimal rows loses every sub-microdollar row
    entirely, so two rows of $0.0000004 would total $0.000000 where the
    unrounded sum rounds to $0.000001. The admin readout this logic was
    extracted from summed the raw value and rounded once, and the
    extraction has to keep that or it changes an existing endpoint's total
    (Devin review on PR #2562).
    """
    from_ledger = r.get("cost_source") == "call_ledger"
    unknown_model = r.get("model") in UNPRICED_MODELS
    row_cost = (
        (r.get("cost_usd") if from_ledger else None)
        if from_ledger or unknown_model
        else aggregate_cost_usd(
            model=r.get("model"),
            input_tokens=int(r.get("tokens_in") or 0),
            output_tokens=int(r.get("tokens_out") or 0),
            cache_read_tokens=int(r.get("cache_read_tokens") or 0),
            cache_creation_tokens=int(r.get("cache_creation_tokens") or 0),
        )
    )
    messages = int(r.get("messages") or 0)
    recorded = int(r.get("cache_recorded_messages") or 0)
    if recorded == 0:
        cache_accounting = "unavailable"
    elif recorded < messages:
        cache_accounting = "partial"
    else:
        cache_accounting = "recorded"
    timing_recorded = int(r.get("timing_recorded_messages") or 0)
    llm_calls = int(r.get("llm_calls") or 0)
    timed_calls = int(r.get("llm_timed_calls") or 0) if from_ledger else llm_calls
    ttfb_calls = int(r.get("llm_ttfb_calls") or 0) if from_ledger else llm_calls
    llm_duration_ms = int(r.get("llm_duration_ms") or 0)
    llm_ttfb_ms = int(r.get("llm_ttfb_ms") or 0)
    if timing_recorded == 0:
        timing_accounting = "unavailable"
    elif timing_recorded < messages:
        timing_accounting = "partial"
    else:
        timing_accounting = "recorded"
    if from_ledger and timed_calls < llm_calls:
        timing_accounting = "partial" if timed_calls else "unavailable"
    price = None if from_ledger or unknown_model else resolve_price(r.get("model"))
    cost_complete = bool(r.get("cost_complete", not unknown_model))
    if from_ledger and not cost_complete:
        if recorded:
            cache_accounting = "partial"
        if timing_recorded:
            timing_accounting = "partial"
    return {
        "session_id": r.get("session_id"),
        "user_email": r.get("user_email"),
        "model": r.get("model"),
        "models": r.get("models") or ([r["model"]] if r.get("model") and not unknown_model else []),
        "cost_source": "call_ledger" if from_ledger else "message_tokens",
        "cost_complete": cost_complete,
        "cost_accounting": "recorded" if cost_complete else ("partial" if row_cost is not None else "unavailable"),
        "priced_as": {
            "input_per_mtok": price.input_per_mtok,
            "output_per_mtok": price.output_per_mtok,
            "cache_read_per_mtok": round(price.cache_read_per_mtok, 6),
            "cache_write_per_mtok": round(price.cache_write_per_mtok, 6),
        }
        if price
        else None,
        "messages": messages,
        "cache_recorded_messages": recorded,
        "cache_accounting": cache_accounting,
        "input_tokens": int(r.get("tokens_in") or 0),
        "output_tokens": int(r.get("tokens_out") or 0),
        "cache_read_tokens": int(r.get("cache_read_tokens") or 0),
        "cache_creation_tokens": int(r.get("cache_creation_tokens") or 0),
        "cost_usd": row_cost,
        "timing_recorded_messages": timing_recorded,
        "timing_accounting": timing_accounting,
        "llm_calls": llm_calls,
        "_llm_timed_calls": timed_calls,
        "_llm_ttfb_calls": ttfb_calls,
        "llm_duration_ms": llm_duration_ms,
        "llm_ttfb_ms": llm_ttfb_ms,
        "avg_completion_ms": round(llm_duration_ms / timed_calls) if timed_calls else None,
        "avg_ttfb_ms": round(llm_ttfb_ms / ttfb_calls) if ttfb_calls else None,
        "last_message_at": r.get("last_message_at"),
    }


def _empty_totals() -> dict[str, Any]:
    return {
        "messages": 0,
        "cache_recorded_messages": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "cost_usd": 0.0,
        "cost_complete": True,
        "cost_accounting": "recorded",
        "timing_recorded_messages": 0,
        "llm_calls": 0,
        "llm_duration_ms": 0,
        "llm_ttfb_ms": 0,
    }


def build_totals(sessions: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate totals over already-priced ``sessions`` rows (from
    :func:`price_session_row`) — one sum, plus the derived shares/averages
    that only make sense on the whole window.

    Call this BEFORE anything rounds the rows: it sums their ``cost_usd``,
    and :func:`price_session_row` leaves that at full precision precisely
    so this sum is of the real numbers (see its docstring)."""
    totals = _empty_totals()
    for row in sessions:
        totals["timing_recorded_messages"] += row["timing_recorded_messages"]
        totals["llm_calls"] += row["llm_calls"]
        totals["llm_duration_ms"] += row["llm_duration_ms"]
        totals["llm_ttfb_ms"] += row["llm_ttfb_ms"]
        totals["messages"] += row["messages"]
        totals["cache_recorded_messages"] += row["cache_recorded_messages"]
        totals["input_tokens"] += row["input_tokens"]
        totals["output_tokens"] += row["output_tokens"]
        totals["cache_read_tokens"] += row["cache_read_tokens"]
        totals["cache_creation_tokens"] += row["cache_creation_tokens"]
        totals["cost_usd"] += row["cost_usd"] or 0.0
        totals["cost_complete"] = totals["cost_complete"] and row["cost_complete"]

    totals["cost_usd"] = (
        round(totals["cost_usd"], 6) if not sessions or any(r["cost_usd"] is not None for r in sessions) else None
    )
    totals["cost_accounting"] = (
        "recorded" if totals["cost_complete"] else ("partial" if totals["cost_usd"] is not None else "unavailable")
    )
    read_input = totals["input_tokens"] + totals["cache_read_tokens"] + totals["cache_creation_tokens"]
    totals["cached_input_share"] = round(totals["cache_read_tokens"] / read_input, 4) if read_input else None
    timed_calls = sum(row.get("_llm_timed_calls", row["llm_calls"]) for row in sessions)
    ttfb_calls = sum(row.get("_llm_ttfb_calls", row["llm_calls"]) for row in sessions)
    totals["avg_completion_ms"] = round(totals["llm_duration_ms"] / timed_calls) if timed_calls else None
    totals["avg_ttfb_ms"] = round(totals["llm_ttfb_ms"] / ttfb_calls) if ttfb_calls else None
    return totals


def build_notes(totals: dict[str, Any], had_rows: bool) -> list[str]:
    """The honesty-marker footnotes that accompany a chat-cost payload."""
    notes: list[str] = []
    if totals["messages"] and totals["cache_recorded_messages"] < totals["messages"]:
        notes.append(
            f"{totals['messages'] - totals['cache_recorded_messages']} of {totals['messages']} assistant "
            "messages carry no prompt-cache figures (written before migration 0092). Their cached tokens "
            "are unknown, NOT zero, so cost_usd for those rows is a floor rather than a measurement."
        )
    if totals["messages"] and totals["timing_recorded_messages"] < totals["messages"]:
        notes.append(
            f"{totals['messages'] - totals['timing_recorded_messages']} of {totals['messages']} assistant "
            "messages carry no completion timing (written before migration 0117, or by a turn whose "
            "completions never transited the broker). Their LLM latency is unknown, NOT zero; the "
            "averages describe only the timed messages."
        )
    if not had_rows:
        notes.append("No assistant messages in this window.")
    return notes


def build_payload(rows: list[dict], *, window: str, since: Optional[datetime]) -> dict[str, Any]:
    """Full chat-cost payload — ``{window, since, totals, sessions, notes}``
    — from raw ``cost_breakdown`` rows. The shape both routes return."""
    sessions = [price_session_row(r) for r in rows]
    totals = build_totals(sessions)
    notes = build_notes(totals, had_rows=bool(rows))
    if not totals["cost_complete"]:
        notes.append(
            "Routed or mixed-model usage is incomplete. cost_usd includes only observed priced calls; missing calls are unknown, NOT zero."
        )
    # Round for the wire only now — after the totals summed the raw values.
    # The other way round, the total is the sum of displayed numbers, which
    # is a different (and smaller) number than the cost.
    for row in sessions:
        row.pop("_llm_timed_calls", None)
        row.pop("_llm_ttfb_calls", None)
        if row["cost_usd"] is not None:
            row["cost_usd"] = round(row["cost_usd"], 6)
    return {
        "window": window,
        "since": since,
        "totals": totals,
        "sessions": sessions,
        "notes": notes,
    }
