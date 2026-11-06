from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from src.repositories import RequiresPostgresBackend, llm_calls_repo
from src.session_telemetry.events import as_count

TOKEN_KINDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")
MAX_ROUTED_CALLS = 4096
UNPRICED_MODELS = frozenset({"mixed", "routed"})


def summarize_routed_usage(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not rows:
        return None
    bounded = rows[:MAX_ROUTED_CALLS]
    expected = list(dict.fromkeys(str(row["call_id"]) for row in bounded if row.get("call_id")))
    calls = {str(row["id"]): row for row in bounded if row.get("id")}
    models = list(
        dict.fromkeys(
            str(row.get("model_response") or row["model_requested"])
            for row in calls.values()
            if row.get("model_response") or row.get("model_requested")
        )
    )
    usage = {kind: sum(int(row.get(kind) or 0) for row in calls.values()) for kind in TOKEN_KINDS}
    usage["llm_calls"] = len(calls)
    usage["llm_timed_calls"] = sum(row.get("latency_ms") is not None for row in calls.values())
    usage["llm_duration_ms"] = sum(int(row.get("latency_ms") or 0) for row in calls.values())
    measured = [row for row in calls.values() if sum(int(row.get(kind) or 0) for kind in TOKEN_KINDS) > 0]
    priced = [row for row in measured if row.get("cost_usd") is not None]
    complete = (
        len(rows) <= MAX_ROUTED_CALLS
        and bool(expected)
        and set(expected).issubset(calls)
        and not set(calls).difference(expected)
        and len(priced) == len(calls)
        and all(
            row.get("status") == "ok"
            and row.get("stream_complete") is not False
            and not row.get("response_truncated")
            and bool(row.get("model_response") or row.get("model_requested"))
            for row in calls.values()
        )
    )
    cost_usd = float(sum((Decimal(str(row["cost_usd"])) for row in priced), Decimal(0))) if priced else None
    return {
        "model": (models[0] if len(models) == 1 else "mixed") if complete else "routed",
        "models": models,
        "cost_usd": cost_usd,
        "cost_complete": complete,
        "cost_accounting": "recorded" if complete else ("partial" if cost_usd is not None else "unavailable"),
        "expected_call_ids": expected,
        "observed_call_ids": list(calls),
        "usage": usage,
    }


def routed_turn_usage(session_id: str, turn_id: str) -> dict[str, Any] | None:
    if not session_id or not turn_id:
        return None
    try:
        repo = llm_calls_repo()
    except RequiresPostgresBackend:
        return None
    return summarize_routed_usage(repo.routed_turn_calls(session_id, turn_id))


def routed_run_usage(runs: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    from src.agent_runs import ACTIVE_STATUSES

    ids = [str(run["id"]) for run in runs if run.get("session_id") and run.get("turn_id")]
    if not ids:
        return {}
    try:
        repo = llm_calls_repo()
    except RequiresPostgresBackend:
        return {}
    calls = repo.routed_run_calls(ids)
    result = {}
    for run in runs:
        summary = summarize_routed_usage(calls.get(str(run["id"]), []))
        if summary is None:
            continue
        uncovered_usage = False
        for kind, field in (
            ("input_tokens", "tokens_input"),
            ("output_tokens", "tokens_output"),
            ("cache_read_tokens", "tokens_cache_read"),
            ("cache_creation_tokens", "tokens_cache_creation"),
        ):
            native = as_count(run.get(field))
            if native > summary["usage"][kind]:
                summary["usage"][kind] = native
                uncovered_usage = True
        if uncovered_usage:
            summary["model"] = "routed"
        if uncovered_usage or run.get("status") in ACTIVE_STATUSES:
            summary["cost_complete"] = False
            summary["cost_accounting"] = "partial" if summary["cost_usd"] is not None else "unavailable"
        result[str(run["id"])] = summary
    return result
