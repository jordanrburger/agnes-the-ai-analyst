"""One read model for "how many tokens did this cost".

Four surfaces answer that question — the analyst's own ``/api/me/stats/*``,
the admin adoption drill-down, the admin telemetry KPI cards, and an analyst
SELECT over the internal ``agnes_sessions`` table — and until this module they
each computed their own aggregate over ``usage_session_summary``. That is how
``/me/activity`` was able to render zeros for a user the admin dashboard listed
as the busiest on the instance: two queries, two identity columns, no test that
compared them. ``tests/test_usage_surfaces_agree.py`` is now that test, and this
module is the single implementation it pins.

**Identity.** Every self-scoped read keys on ``users.id``. ``username`` holds
the display email and is a grouping/display field, never a filter here.

**Cost is computed, never stored.** ``src.llm_pricing`` turns token counts into
USD at read time, so a price change re-prices history instead of leaving a
column nobody can reproduce. An unknown model prices at a conservative
built-in tier rather than at zero — "free" is not a safe reading of "unknown".
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from src import llm_pricing
from src.llm_pricing import aggregate_cost_at, aggregate_cost_usd, known_model
from src.repositories import usage_days_repo, usage_repo, use_pg

logger = logging.getLogger(__name__)

TOKEN_KEYS = ("input", "output", "cache_read", "cache_creation")

#: USD are rounded for transport so a float artifact does not reach a template
#: as ``0.30000000000000004``. Six places keeps sub-cent figures meaningful for
#: the small token counts a single turn produces.
_COST_PLACES = 6


def _tokens(row: dict[str, Any]) -> dict[str, int]:
    return {key: int(row.get(key) or 0) for key in TOKEN_KEYS}


def _zero() -> dict[str, int]:
    return {key: 0 for key in TOKEN_KEYS}


def _add(into: dict[str, int], more: dict[str, int]) -> None:
    for key in TOKEN_KEYS:
        into[key] += more[key]


def _price_at(price: Any, tokens: dict[str, int], long_prompt: dict[str, int] | None = None) -> float:
    long_prompt = long_prompt or _zero()
    return aggregate_cost_at(
        price,
        input_tokens=tokens["input"],
        output_tokens=tokens["output"],
        cache_read_tokens=tokens["cache_read"],
        cache_creation_tokens=tokens["cache_creation"],
        long_prompt_input_tokens=long_prompt["input"],
        long_prompt_output_tokens=long_prompt["output"],
        long_prompt_cache_read_tokens=long_prompt["cache_read"],
        long_prompt_cache_creation_tokens=long_prompt["cache_creation"],
    )


def _unrounded_price(model: str | None, tokens: dict[str, int], long_prompt: dict[str, int] | None = None) -> float:
    long_prompt = long_prompt or _zero()
    return aggregate_cost_usd(
        model=model,
        input_tokens=tokens["input"],
        output_tokens=tokens["output"],
        cache_read_tokens=tokens["cache_read"],
        cache_creation_tokens=tokens["cache_creation"],
        long_prompt_input_tokens=long_prompt["input"],
        long_prompt_output_tokens=long_prompt["output"],
        long_prompt_cache_read_tokens=long_prompt["cache_read"],
        long_prompt_cache_creation_tokens=long_prompt["cache_creation"],
    )


def price(model: str | None, tokens: dict[str, int]) -> float:
    """USD for one model's token counts. The only pricing call in this module,
    so every surface prices the same tokens the same way."""
    return round(_unrounded_price(model, tokens), _COST_PLACES)


UNPRICED_LABEL = "unknown (no price table)"
UNKNOWN_MODEL = "(unknown)"


def has_price_table(model: str | None) -> bool:
    if not model or model == UNKNOWN_MODEL or known_model(model):
        return True
    return model.strip().lower().removeprefix("anthropic.").startswith("claude")


def price_or_none(model: str | None, tokens: dict[str, int]) -> float | None:
    return price(model, tokens) if has_price_table(model) else None


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


def sessions_for_user(user_id: str) -> list[dict[str, Any]]:
    """The caller's own session summaries, newest first.

    Rows written before the ``user_id`` column existed carry no id and so do
    not appear in a self-view; they stay reachable through the admin session
    browser, which also matches on ``username``. No backfill.
    """
    return usage_repo().list_sessions_for_user_self(user_id)


# ---------------------------------------------------------------------------
# Tokens + cost
# ---------------------------------------------------------------------------


def period_start(period_days: int) -> datetime:
    """The UTC instant a ``period_days`` window opens: 00:00 on the first of
    the ``period_days`` calendar days that end today. THE window boundary for
    every ``since_days`` read in this module and for every panel on
    ``/me/activity`` — the strip, its chart, the audit reads, the leaderboard,
    the detail views' ``?days=`` and the token totals/series/top sessions —
    so one ``days`` value describes one span everywhere (Devin Review on
    #2756: a rolling ``now - days`` cutoff here beside a midnight boundary
    there let a first-day session be charted but not priced)."""
    today = datetime.now(UTC).date()
    first_day = today - timedelta(days=max(period_days, 1) - 1)
    return datetime.combine(first_day, time.min, tzinfo=UTC)


def _fold(rows: list[dict[str, Any]]) -> dict[str, Any]:
    totals = _zero()
    sessions: set = set()
    models: dict[Any, dict[str, Any]] = {}
    bases: set = set()
    prompts = 0
    prices: dict[Any, Any] = {}
    for row in rows:
        prompts += int(row.get("prompts") or 0)
        if row["basis"] == "prompt":
            continue
        sessions.add((row["user_id"], row["session"]))
        if row["basis"] == "span":
            continue
        tokens = _tokens(row)
        _add(totals, tokens)
        if any(tokens.values()):
            bases.add(row["basis"])
        model = row["model"] or UNKNOWN_MODEL
        bucket = models.setdefault(
            model,
            {"model": model, **_zero(), "sessions": set(), "turns": 0, "grain": "turn", "cost": 0.0},
        )
        _add(bucket, tokens)
        bucket["sessions"].add((row["user_id"], row["session"]))
        if model not in prices:
            prices[model] = llm_pricing.resolve_price(model)
        bucket["cost"] += _price_at(prices[model], tokens, row.get("long_prompt"))
        if row["basis"] == "turn":
            bucket["turns"] += int(row["turns"] or 0)
        else:
            bucket["grain"] = "session"

    by_model: list[dict[str, Any]] = []
    for bucket in sorted(models.values(), key=lambda r: (-sum(r[k] for k in TOKEN_KEYS), str(r["model"]))):
        counts = {key: bucket[key] for key in TOKEN_KEYS}
        cost = (
            round(bucket["cost"], _COST_PLACES)
            if has_price_table(bucket["model"]) or not any(counts.values())
            else None
        )
        by_model.append(
            {
                "model": bucket["model"],
                **counts,
                "total": sum(counts.values()),
                "sessions": None if bucket["grain"] == "turn" else len(bucket["sessions"]),
                "turns": bucket["turns"] if bucket["grain"] == "turn" else None,
                "grain": bucket["grain"],
                "cost_usd": cost,
                "cost_label": None if cost is not None else UNPRICED_LABEL,
            }
        )
    return {
        **totals,
        "total": sum(totals.values()),
        "sessions": len(sessions),
        "prompts": prompts,
        "cost_usd": round(sum(r["cost_usd"] or 0.0 for r in by_model), _COST_PLACES),
        "cost_complete": all(r["cost_usd"] is not None for r in by_model),
        "by_model": by_model,
        "tokens_source": "summaries" if "turn" not in bases else ("turns" if bases == {"turn"} else "mixed"),
    }


def _daily(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    days: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row["basis"] == "prompt":
            continue
        day = days.setdefault(row["day"], {"day": row["day"], **_zero(), "sessions": set()})
        _add(day, _tokens(row))
        day["sessions"].add((row["user_id"], row["session"]))
    return [
        {**day, "sessions": len(day["sessions"]), "total": sum(day[key] for key in TOKEN_KEYS)}
        for _, day in sorted(days.items())
    ]


def token_totals(user_id: str | None, since_days: int) -> dict[str, Any]:
    rows = usage_repo().activity_token_groups(period_start(since_days), None if user_id is None else [user_id])
    return _fold(rows)


def tokens_view(user_id: str, days: int) -> dict[str, Any]:
    rows = usage_repo().activity_token_groups(period_start(days), [user_id])
    return {**_fold(rows), "daily": _daily(rows)}


def session_upload_dirs(user_id: str, email_local: str) -> list[Path]:
    """Both ingestion layouts (#640): the legacy collector writes under the
    email LOCAL-PART, the upload API under ``users.id``. ``SESSION_DATA_DIR``
    / ``AGNES_SESSION_DATA_DIR`` override the base, whose default matches the
    upload API's write location."""
    base = Path(os.environ.get("SESSION_DATA_DIR") or os.environ.get("AGNES_SESSION_DATA_DIR") or "/data/user_sessions")
    return [base / name for name in dict.fromkeys([email_local, user_id]) if name]


def pending_session_files(user_id: str, email_local: str, processed_basenames: set) -> list[dict[str, Any]]:
    """Uploaded ``.jsonl`` sessions the usage processor has not indexed yet,
    newest first, deduplicated by basename against ``processed_basenames``
    (the ``session_file`` basenames already in ``usage_session_summary``).

    ``started_at`` is the file's mtime as an AWARE UTC datetime — a naive
    local-time value, read back as UTC by a period filter, shifted the
    instant by the server's offset and let a pending session land in the
    wrong period (review of #2756). This is the one scanner both the
    self-service Sessions view and the Activity center's strip use, so they
    cannot disagree on what is pending.
    """
    seen: set = set()
    out: list[dict[str, Any]] = []
    for user_dir in session_upload_dirs(user_id, email_local):
        if not user_dir.is_dir():
            continue
        for p in sorted(user_dir.glob("*.jsonl"), key=lambda x: x.stat().st_mtime, reverse=True):
            if p.name in processed_basenames or p.name in seen:
                continue
            seen.add(p.name)
            out.append(
                {
                    "session_file": p.name,
                    "session_id": p.stem,
                    "started_at": datetime.fromtimestamp(p.stat().st_mtime, UTC),
                }
            )
    return out


def top_token_sessions(user_id: str, limit: int = 10, since_days: int | None = None) -> list[dict[str, Any]]:
    since = None if since_days is None else period_start(since_days)
    rows = usage_repo().tokens_top_sessions(user_id, limit, since=since)
    out: list[dict[str, Any]] = []
    for row in rows:
        out.append({**row, "cost_usd": price_or_none(row.get("primary_model"), _tokens(row))})
    return out


def usage_by_user(user_ids: list[str] | None, since: datetime, until: date | None = None) -> dict[str, dict[str, Any]]:
    if user_ids is not None and not user_ids:
        return {}
    by_user: dict[str, list[dict[str, Any]]] = {uid: [] for uid in user_ids or ()}
    for row in usage_repo().activity_token_groups(since, user_ids, until):
        by_user.setdefault(row["user_id"], []).append(row)
    return {uid: _fold(rows) for uid, rows in by_user.items()}


def usage_by_user_day(since: datetime, until: date) -> dict[tuple[str, str], dict[str, Any]]:
    by_day: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in usage_repo().activity_token_groups(since, None, until):
        by_day.setdefault((row["user_id"], row["day"]), []).append(row)
    return {key: _fold(rows) for key, rows in by_day.items()}


TOTAL_KEYS = (*TOKEN_KEYS, "total", "prompts", "cost_usd", "cost_complete")
_SUMMED = 8


def _totals(folded: dict[str, Any]) -> dict[str, Any]:
    return {key: folded[key] for key in TOTAL_KEYS}


def _activity_days_ready() -> bool:
    return use_pg() and usage_days_repo().ready("activity")


def price_token_sums(rows: Iterable[Sequence[Any]], by_day: bool) -> dict[Any, dict[str, Any]]:
    width = 2 if by_day else 1
    groups: dict[Any, dict[str, list[int]]] = {}
    prompts: dict[Any, int] = {}
    for row in rows:
        key = (row[0], row[1].isoformat()) if by_day else row[0]
        model = row[width] or UNKNOWN_MODEL
        counts = groups.setdefault(key, {}).setdefault(model, [0] * _SUMMED)
        for index, value in enumerate(row[width + 1 : width + 1 + _SUMMED]):
            counts[index] += int(value or 0)
        prompts[key] = prompts.get(key, 0) + int(row[width + 1 + _SUMMED] or 0)
    prices: dict[str, Any] = {}
    out: dict[Any, dict[str, Any]] = {}
    for key, models in groups.items():
        totals = _zero()
        cost = 0.0
        complete = True
        for model, counts in models.items():
            tokens = dict(zip(TOKEN_KEYS, counts[:4], strict=True))
            _add(totals, tokens)
            if has_price_table(model) or not any(counts[:4]):
                if model not in prices:
                    prices[model] = llm_pricing.resolve_price(model)
                long_prompt = dict(zip(TOKEN_KEYS, counts[4:], strict=True))
                cost += round(_price_at(prices[model], tokens, long_prompt), _COST_PLACES)
            else:
                complete = False
        out[key] = {
            **totals,
            "total": sum(totals.values()),
            "prompts": prompts[key],
            "cost_usd": round(cost, _COST_PLACES),
            "cost_complete": complete,
        }
    return out


def usage_totals_by_user(
    user_ids: list[str] | None, since: datetime, until: date | None = None
) -> dict[str, dict[str, Any]]:
    if user_ids is not None and not user_ids:
        return {}
    if not _activity_days_ready():
        return {uid: _totals(folded) for uid, folded in usage_by_user(user_ids, since, until).items()}
    out = price_token_sums(usage_days_repo().token_sums(since, until, user_ids, False), by_day=False)
    for uid in user_ids or ():
        out.setdefault(uid, _totals(_fold([])))
    return out


def usage_totals_by_user_day(since: datetime, until: date) -> dict[tuple[str, str], dict[str, Any]]:
    if not _activity_days_ready():
        return {key: _totals(folded) for key, folded in usage_by_user_day(since, until).items()}
    return price_token_sums(usage_days_repo().token_sums(since, until, None, True), by_day=True)


def summed_cost(totals: Iterable[dict[str, Any]]) -> float | None:
    totals = list(totals)
    if not all(t["cost_complete"] for t in totals):
        return None
    return round(sum(t["cost_usd"] for t in totals), _COST_PLACES)


def cost_usd_for_user(user_id: str | None, since_days: int) -> float | None:
    """Just the cost — for the KPI cards that render a currency figure next to
    numbers they compute themselves. Never raises: a dashboard must not 500
    because pricing or telemetry is unavailable."""
    try:
        return summed_cost([token_totals(user_id, since_days)])
    except Exception:  # pragma: no cover - defensive
        logger.exception("cost computation failed for user_id=%s", user_id)
        return None
