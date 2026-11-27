"""Pure-logic helpers backing the secret broker's per-agent LLM policy
(Task 8 of the agent-profiles / agent-as-API V1a plan,
``docs/superpowers/specs/2026-07-21-agent-profiles-and-agent-api-design.md``
§3).

Kept free of FastAPI/HTTP concerns on purpose — ``app/api/broker.py``'s
``anthropic_proxy`` is the ONE chokepoint that wires these in (before the
upstream credential fork, so the check applies to every upstream mode:
static key, workload identity, and the LLM dispatcher), but the functions
here are unit-testable without any of that machinery.

Three responsibilities:

- ``check_model`` — reject a brokered chat-completion request whose
  ``model`` field is outside the agent's allowed set, BEFORE any token is
  spent (403 ``model_not_allowed``).
- ``parse_usage`` / ``UsageAccumulator`` — extract per-call token usage
  from the (buffered) upstream response and batch it into the
  ``llm_usage`` ledger. The hot broker path must never perform one
  synchronous DB write per LLM call — rows are buffered in memory and
  flushed in bulk on a size/age threshold.
- ``check_budget`` / ``cached_month_total`` — enforce
  ``agents.token_budget_monthly`` (429 ``budget_exhausted``, no
  Retry-After — SDKs must not auto-retry a budget exhaustion), with the
  month-to-date total cached in the coordination backend so the hot path
  doesn't hit the ledger table on every call.

Adaptation note: the wiring sketch in the task brief assumed a
``cfg.model_default`` config knob already existed on ``ChatConfig``. It
doesn't — there is no instance-wide "default model" setting anywhere in
this codebase; the Claude Code CLI inside the sandbox picks its own
default unless a session profile overrides it. Design decision
(controller-approved): an agent whose ``model`` column is ``NULL`` has NO
model policy at all — ``check_model`` returns ``None`` (allow) without
even inspecting the request body. Enforcement only kicks in once the
owner has pinned a model on the agent, in which case the allowed set is
``{agent.model} ∪ utility_models``.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination
from src.repositories import RequiresPostgresBackend, llm_usage_repo, use_pg

logger = logging.getLogger(__name__)

# Anthropic Messages API usage field names, mapped onto the llm_usage
# ledger's column names.
_USAGE_FIELD_MAP = (
    ("input_tokens", "input_tokens"),
    ("output_tokens", "output_tokens"),
    ("cache_read_input_tokens", "cache_read_tokens"),
    ("cache_creation_input_tokens", "cache_creation_tokens"),
)

DEFAULT_FLUSH_SIZE = 20
#: How many `llm_calls` rows a process will hold while the ledger is
#: refusing writes. The ledger's promise is one row per call, so a transient
#: database failure returns its rows to the buffer for the next flush rather
#: than dropping them — but a database that stays down must not grow the
#: buffer without limit, so past this many the OLDEST rows are shed and the
#: newest history is kept.
MAX_BUFFERED_CALL_ROWS = 5000
DEFAULT_FLUSH_INTERVAL_S = 30.0


# ---------------------------------------------------------------------------
# Model policy
# ---------------------------------------------------------------------------


def canonical_model_id(model: str) -> str:
    """Canonical form for model-id comparison across platform spellings.

    Vertex AI spells dated snapshots with an ``@`` separator
    (``claude-sonnet-4-5@20250929``) where the first-party API uses a dash
    (``claude-sonnet-4-5-20250929``). Operators may write either form in
    ``agents.model`` / ``chat.agent_api_utility_models``; both compare
    equal here. Undated ids pass through unchanged.
    """
    m = (model or "").strip()
    return m.replace("@", "-") if "@" in m else m


def check_model_value(
    model: str | None,
    agent_row: dict[str, Any],
    utility_models: list[str] | None,
) -> str | None:
    """``"model_not_allowed"`` if ``model`` is outside the agent's allowed
    set, else ``None``.

    An agent with ``model IS NULL`` has NO model policy — the owner never
    pinned one, so every model is allowed. Once a model is pinned, allowed
    set = ``{agent_row["model"]} ∪ utility_models``, compared in canonical
    space (:func:`canonical_model_id`) so first-party and Vertex spellings
    of the same snapshot interchange freely.

    A falsy ``model`` is NOT a policy failure — the upstream API rejects
    the malformed request on its own terms.
    """
    pinned_model = agent_row.get("model")
    if not pinned_model:
        return None
    if not model:
        return None
    allowed = {canonical_model_id(pinned_model)}
    allowed.update(canonical_model_id(u) for u in utility_models or [])
    if canonical_model_id(model) not in allowed:
        return "model_not_allowed"
    return None


def check_model(
    body_bytes: bytes,
    agent_row: dict[str, Any],
    utility_models: list[str] | None,
) -> str | None:
    """Body-reading wrapper over :func:`check_model_value`.

    A non-JSON body, a non-object JSON body, or a body with no ``model``
    key is NOT a policy failure — it returns ``None`` and lets the
    upstream API reject the malformed request on its own terms. (Vertex
    native paths carry the model in the URL instead; the broker calls
    :func:`check_model_value` directly there.)
    """
    if not agent_row.get("model"):
        return None
    try:
        body = json.loads(body_bytes) if body_bytes else None
    except (json.JSONDecodeError, ValueError, TypeError):
        return None
    if not isinstance(body, dict):
        return None
    model = body.get("model")
    if not model:
        return None
    if not isinstance(model, str):
        # A truthy non-string model was never in the allowed set before the
        # canonicalization refactor either — keep denying it.
        return "model_not_allowed"
    return check_model_value(model, agent_row, utility_models)


# ---------------------------------------------------------------------------
# Usage parsing
# ---------------------------------------------------------------------------


def _to_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _budget_tokens(row: Dict[str, Any]) -> int:
    return (
        _to_int(row.get("input_tokens")) + _to_int(row.get("output_tokens")) + _to_int(row.get("cache_creation_tokens"))
    )


def _hour_writes(usage: Dict[str, Any]) -> int:
    creation = usage.get("cache_creation")
    return _to_int(creation.get("ephemeral_1h_input_tokens", 0)) if isinstance(creation, dict) else 0


def _normalize_usage(usage: Dict[str, Any], model: Optional[str]) -> Dict[str, Any]:
    row: Dict[str, Any] = {"model": model}
    for src_key, dst_key in _USAGE_FIELD_MAP:
        row[dst_key] = _to_int(usage.get(src_key, 0))
    row["cache_creation_1h_tokens"] = _hour_writes(usage)
    return row


def _parse_json_usage(resp_body: bytes) -> Optional[Dict[str, Any]]:
    body = json.loads(resp_body)
    if not isinstance(body, dict):
        return None
    usage = body.get("usage")
    if not isinstance(usage, dict):
        return None
    return _normalize_usage(usage, body.get("model"))


def _iter_sse_events(text: str, event_types: tuple[str, ...]) -> Iterator[tuple[str, Dict[str, Any]]]:
    """Yield ``(event_type, data)`` for each SSE event in ``event_types``
    found in ``text``. The one line-scanner both ``_parse_sse_usage`` (a full
    buffered body) and ``parse_usage_from_edges`` (a bounded head/tail slice
    of the same body) drive, so the two parse identically.
    """
    event_type: Optional[str] = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            event_type = None
            continue
        if line.startswith("event:"):
            event_type = line[len("event:") :].strip()
            continue
        if not line.startswith("data:") or event_type not in event_types:
            continue
        payload = line[len("data:") :].strip()
        try:
            data = json.loads(payload)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(data, dict):
            yield event_type, data


def _parse_sse_usage(resp_body: bytes) -> Optional[Dict[str, Any]]:
    """Scan a buffered ``text/event-stream`` body for ``message_start`` /
    ``message_delta`` events and recover the response's usage.

    Every ``usage`` block on the stream is CUMULATIVE for the message:
    ``message_start`` carries the request's ``input_tokens`` and cache-token
    totals (plus an initial ``output_tokens`` of ~1), and each
    ``message_delta`` repeats those same input/cache totals alongside the
    running ``output_tokens``. So the per-field MAXIMUM across the events is
    the message's final usage. This used to SUM the events instead, which
    counted input, cache reads and cache writes exactly twice (and output
    once too many) on every streamed completion — a real engine turn's
    cache writes read as 160k when the provider had billed 80k, and every
    consumer downstream inherited the doubling: the per-conversation token
    budget (``max_session_tokens``, TCRD-291), the daily spend cap, the
    agent monthly budget, ``usage_turns`` and the admin cost readout. A
    stream where the delta omits a field (older shapes carried only
    ``output_tokens``) still resolves to the ``message_start`` value.
    """
    text = resp_body.decode("utf-8", errors="replace")
    model: Optional[str] = None
    totals = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    hour_writes = 0
    seen = False
    for event_type, data in _iter_sse_events(text, ("message_start", "message_delta")):
        if event_type == "message_start":
            message = data.get("message")
            usage = message.get("usage") if isinstance(message, dict) else None
            if isinstance(message, dict) and model is None:
                model = message.get("model")
        else:
            usage = data.get("usage")
        if isinstance(usage, dict):
            seen = True
            for key in totals:
                # Cumulative per event — keep the largest value seen, never add.
                totals[key] = max(totals[key], _to_int(usage.get(key, 0)))
            hour_writes = max(hour_writes, _hour_writes(usage))
    if not seen:
        return None
    return {
        "model": model,
        "input_tokens": totals["input_tokens"],
        "output_tokens": totals["output_tokens"],
        "cache_read_tokens": totals["cache_read_input_tokens"],
        "cache_creation_tokens": totals["cache_creation_input_tokens"],
        "cache_creation_1h_tokens": hour_writes,
    }


def parse_usage(resp_body: bytes, content_type: str) -> Optional[Dict[str, Any]]:
    """Extract ``{model, input_tokens, output_tokens, cache_read_tokens,
    cache_creation_tokens}`` from a buffered upstream response body, or
    ``None`` if it can't be parsed / carries no usage. Never raises —
    a broken response body must not break the response path.
    """
    try:
        if "text/event-stream" in (content_type or "").lower():
            return _parse_sse_usage(resp_body)
        return _parse_json_usage(resp_body)
    except Exception:
        logger.debug("parse_usage: failed to parse upstream response body", exc_info=True)
        return None


def parse_usage_from_edges(head: bytes, tail: bytes, content_type: str) -> Optional[Dict[str, Any]]:
    """Recover a streamed completion's usage, stop reason and model from a
    bounded head + rolling tail buffer, for the rare completion whose full
    body overran the broker's full-body mirror (``_SSE_USAGE_COLLECT_MAX_BYTES``
    in ``app/api/broker.py``).

    Anthropic puts usage in ``message_start`` (the first bytes of the
    stream) and ``message_delta`` (the last), so scanning only those two
    windows with the same event scanner :func:`parse_usage` uses recovers
    the same numbers a full mirror would have, without ever holding the
    whole body in memory. A ``message_start`` missing from the head — the
    head buffer itself filled before the event closed, the pathological
    case — still yields the tail's output tokens, stop reason, and (when the
    closing event happens to carry one) model, rather than an empty result.
    Adds ``stop_reason`` to ``parse_usage``'s shape, since that is the other
    field a truncated call must not lose. Never raises: a body that fails to
    decode or parse yields ``None``, exactly like :func:`parse_usage`.
    """
    if "text/event-stream" not in (content_type or "").lower():
        return None
    try:
        model: Optional[str] = None
        stop_reason: Optional[str] = None
        totals = {
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        }
        hour_writes = 0
        seen = False
        head_text = head.decode("utf-8", errors="replace")
        for _event_type, data in _iter_sse_events(head_text, ("message_start",)):
            message = data.get("message")
            if not isinstance(message, dict):
                continue
            model = model or message.get("model")
            usage = message.get("usage")
            if isinstance(usage, dict):
                seen = True
                for key in totals:
                    totals[key] = max(totals[key], _to_int(usage.get(key, 0)))
                hour_writes = max(hour_writes, _hour_writes(usage))
        tail_text = tail.decode("utf-8", errors="replace")
        for _event_type, data in _iter_sse_events(tail_text, ("message_delta",)):
            delta = data.get("delta")
            if isinstance(delta, dict) and delta.get("stop_reason"):
                stop_reason = delta.get("stop_reason")
            model = model or data.get("model")  # pathological: no message_start seen at all
            usage = data.get("usage")
            if isinstance(usage, dict):
                seen = True
                for key in totals:
                    totals[key] = max(totals[key], _to_int(usage.get(key, 0)))
                hour_writes = max(hour_writes, _hour_writes(usage))
        if not seen:
            return None
        return {
            "model": model,
            "input_tokens": totals["input_tokens"],
            "output_tokens": totals["output_tokens"],
            "cache_read_tokens": totals["cache_read_input_tokens"],
            "cache_creation_tokens": totals["cache_creation_input_tokens"],
            "cache_creation_1h_tokens": hour_writes,
            "stop_reason": stop_reason,
        }
    except Exception:
        logger.debug("parse_usage_from_edges: failed to parse stream edges", exc_info=True)
        return None


# ---------------------------------------------------------------------------
# Budget
# ---------------------------------------------------------------------------


def check_budget(agent_row: Dict[str, Any], month_total: int) -> Optional[str]:
    """``"budget_exhausted"`` when the agent has a monthly token budget and
    ``month_total >= token_budget_monthly``, else ``None`` (including when
    no budget is configured at all)."""
    budget = agent_row.get("token_budget_monthly")
    if budget is None:
        return None
    if month_total >= budget:
        return "budget_exhausted"
    return None


def run_budget_state(agent_id: str, session_id: Optional[str], session: Any = None) -> Optional[tuple[float, float]]:
    """``(run_budget_usd, spent_usd)`` for a session whose agent's execution
    profile sets a per-run budget, else ``None``.

    Agent execution profiles, §E of
    ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``:
    a "run" is one chat session, and its spend is what the ``llm_calls``
    ledger already priced for that session plus whatever this process still
    buffers. Provider-agnostic because both the native runner and the kai
    engine reach the model only through this broker.

    Cheap by construction: agents without a profile cost ONE primary-key read;
    only a profile with a budget pays the (indexed) ledger aggregate. ``None``
    — silently — on the frozen DuckDB app-state backend, where neither table
    exists. Any other read failure propagates: a spend cap fails closed.
    """
    if not session_id:
        return None
    from app.agent_execution_policy import load_effective_profile
    from src.workflows.agent_claims import step_budget_usd

    step_budget = step_budget_usd(session_id, session)
    if step_budget is not None:
        budget = step_budget
    else:
        profile = load_effective_profile(agent_id, strict=True)
        budget = (profile or {}).get("run_budget_usd")
    if budget is None:
        return None
    try:
        from src.repositories import llm_calls_repo

        spent = llm_calls_repo().session_cost_usd(session_id)
    except RequiresPostgresBackend:
        return None
    spent += usage_accumulator.buffered_session_cost(session_id)
    # ``ledger + local buffer`` cannot see another replica's unflushed rows;
    # the shared counter can. It in turn can be evicted, TTL'd or lost with a
    # coordination restart — the ledger still covers whatever was flushed —
    # so neither alone is a floor on real spend, and the larger one is.
    shared = shared_session_spend_usd(session_id)
    if shared is not None:
        spent = max(spent, shared)
    return float(budget), spent


#: The shared per-session spend counter outlives any realistic run: a session
#: still spending after this is covered by the ledger alone (flushed within
#: seconds), never uncapped.
RUN_SPEND_TTL_S = 7 * 24 * 3600
_MICRO_USD = 1_000_000


def run_spend_key(session_id: str) -> str:
    return f"agent-run-spend:{session_id}"


def shared_session_spend_usd(session_id: str) -> Optional[float]:
    """USD priced for ``session_id`` by EVERY replica since the counter was
    created (``add_call`` increments it at pricing time, before the ledger
    flush), or ``None`` when the coordination backend is unreachable.

    Outage posture: the budget check then falls back to ``ledger + this
    process's buffer`` — the pre-counter behaviour, which can overshoot by
    other replicas' unflushed spend — with a warning, rather than refusing
    every completion while coordination is down.
    """
    try:
        raw = coordination().kv_get(run_spend_key(session_id))
    except CoordinationUnavailable:
        logger.warning(
            "run spend counter: coordination backend unavailable; session %s budget uses this replica's view only",
            session_id,
        )
        return None
    if raw is None:
        return 0.0
    try:
        return int(raw) / _MICRO_USD
    except (TypeError, ValueError):
        return None


RUN_BUDGET_REFUSAL_TTL_S = 300
BUDGET_REFUSAL_CODES = frozenset({"budget_exhausted", "run_budget_exhausted"})


def budget_refusal_key(session_id: str) -> str:
    return f"agent-run-budget-refused:{session_id}"


def mark_budget_refused(session_id: str | None, code: str) -> None:
    if not session_id:
        return
    try:
        coordination().kv_set(budget_refusal_key(session_id), code, ttl_s=RUN_BUDGET_REFUSAL_TTL_S)
    except Exception:
        logger.warning("budget refusal marker for session %s not recorded", session_id, exc_info=True)
    if code == "run_budget_exhausted":
        record_budget_stop(session_id, BUDGET_STOP_REFUSED)


BUDGET_STOP_REFUSED = "refused"
BUDGET_STOP_CAPPED = "max_tokens"
BUDGET_STOPS = frozenset({BUDGET_STOP_REFUSED, BUDGET_STOP_CAPPED})


def budget_stop_key(session_id: str) -> str:
    return f"agent-run-budget-stop:{session_id}"


def record_budget_stop(session_id: str | None, reason: str) -> None:
    if not session_id:
        return
    try:
        coordination().kv_set(budget_stop_key(session_id), reason, ttl_s=RUN_SPEND_TTL_S)
    except Exception:
        logger.warning("budget stop marker for session %s not recorded", session_id, exc_info=True)


CACHE_PREFIX_TTL_S = 300


def cache_prefix_key(session_id: str) -> str:
    return f"agent-run-cache-prefix:{session_id}"


def record_cache_prefix(session_id: str | None, model: str | None, usage: Optional[Dict[str, Any]]) -> None:
    if not session_id or not model or not usage:
        return
    tokens = _to_int(usage.get("cache_read_tokens")) + _to_int(usage.get("cache_creation_tokens"))
    try:
        if tokens > 0:
            coordination().kv_set(cache_prefix_key(session_id), f"{tokens}|{model}", ttl_s=CACHE_PREFIX_TTL_S)
        else:
            coordination().kv_delete(cache_prefix_key(session_id))
    except Exception:
        logger.warning("cached prefix of session %s not recorded", session_id, exc_info=True)


def cached_prefix_tokens(session_id: str | None, model: str | None) -> int:
    if not session_id or not model:
        return 0
    try:
        raw = coordination().kv_get(cache_prefix_key(session_id))
    except Exception:
        logger.warning("cached prefix of session %s not readable", session_id, exc_info=True)
        return 0
    tokens, _, cached_model = str(raw or "").partition("|")
    return _to_int(tokens) if cached_model == model else 0


def budget_stop(session_id: str | None) -> Optional[str]:
    if not session_id:
        return None
    try:
        reason = coordination().kv_get(budget_stop_key(session_id))
    except Exception:
        logger.warning("budget stop marker for session %s not readable", session_id, exc_info=True)
        return None
    return reason if reason in BUDGET_STOPS else None


def consume_budget_refusal(session_id: str) -> Optional[str]:
    try:
        code = coordination().kv_delete(budget_refusal_key(session_id))
    except Exception:
        logger.warning("budget refusal marker for session %s not readable", session_id, exc_info=True)
        return None
    if code is None:
        return None
    return code if code in BUDGET_REFUSAL_CODES else "run_budget_exhausted"


def session_budget_refusal(session_id: str, ttl_s: int) -> Optional[str]:
    from src.repositories import agents_repo, chat_session_repo

    session = chat_session_repo().get_session(session_id)
    agent_id = getattr(session, "agent_id", None) if session is not None else None
    if not agent_id:
        return None
    agent_row = agents_repo().get_by_id(agent_id, include_managed=True)
    if agent_row is None:
        return None
    if agent_row.get("token_budget_monthly") is not None:
        monthly = check_budget(agent_row, cached_month_total(agent_id, ttl_s))
        if monthly:
            return monthly
    return check_run_budget(run_budget_state(agent_id, session_id, session))


def check_run_budget(state: Optional[tuple[float, float]]) -> Optional[str]:
    """``"run_budget_exhausted"`` once spend has REACHED the budget (``>=``),
    never before; ``None`` without a budget."""
    if state is None:
        return None
    budget, spent = state
    return "run_budget_exhausted" if spent >= budget else None


def budget_cache_key(agent_id: str, year_month: str) -> str:
    return f"agent-budget:{agent_id}:{year_month}"


def _current_year_month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def cached_month_total(agent_id: str, ttl_s: int = 60) -> int:
    """Monthly token total for ``agent_id``, cached in the coordination
    backend for ``ttl_s`` seconds.

    Cache miss (or coordination outage) falls back to a direct
    ``llm_usage_repo().month_total_tokens`` read — never raises. A
    coordination outage just means every call reads the ledger directly
    until the backend recovers (fail-open on the cache only; the DB read
    itself is the source of truth).
    """
    year_month = _current_year_month()
    key = budget_cache_key(agent_id, year_month)
    cached: Optional[str] = None
    try:
        cached = coordination().kv_get(key)
    except CoordinationUnavailable:
        logger.warning("budget cache: coordination backend unavailable; reading ledger directly for agent %s", agent_id)
    if cached is not None:
        try:
            return int(cached)
        except ValueError:
            pass
    ledger_total = llm_usage_repo().month_total_tokens(agent_id, year_month)
    return usage_accumulator.seed_budget_cache(agent_id, key, ledger_total, ttl_s)


# ---------------------------------------------------------------------------
# Usage accumulator — batched ledger writes
# ---------------------------------------------------------------------------


class UsageAccumulator:
    """Batches ``llm_usage`` rows in memory and flushes them to
    ``llm_usage_repo().insert_batch`` in bulk — and, on the same cadence,
    the ``llm_calls`` ledger rows the broker builds beside them.

    The broker's hot path (every brokered LLM call) must never perform a
    synchronous single-row DB write — flush happens when the buffer
    reaches ``flush_size`` rows OR ``flush_interval_s`` seconds have
    elapsed since the last flush, whichever comes first. Thread-safe: the
    ``anthropic_proxy`` async endpoint itself runs single-threaded on the
    event loop, but the lock guards this singleton against any future or
    multi-worker caller that adds/flushes concurrently (e.g. a
    multi-process deployment, or a background flush task sharing the same
    instance) — a call from the request path alone would never race.
    """

    def __init__(
        self,
        flush_size: int = DEFAULT_FLUSH_SIZE,
        flush_interval_s: float = DEFAULT_FLUSH_INTERVAL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._flush_size = flush_size
        self._flush_interval_s = flush_interval_s
        self._clock = clock
        self._lock = threading.Lock()
        self._rows: List[Dict[str, Any]] = []
        self._call_rows: List[Dict[str, Any]] = []
        self._last_flush = clock()
        self._pending_timer: Optional[threading.Timer] = None

    def add(self, row: Dict[str, Any]) -> None:
        """Buffer one usage row and best-effort bump the agent's cached
        monthly counter, then flush if a threshold is due."""
        with self._lock:
            self._rows.append(row)
            self._incr_budget_counter(row)
        self.maybe_flush()

    def add_call(self, row: Dict[str, Any]) -> None:
        """Buffer one ``llm_calls`` ledger row — the per-call record the
        broker builds beside the ``llm_usage`` budget row. Same flush
        cadence, same shutdown flush. Skipped outright on the frozen DuckDB
        app-state backend: the table is Postgres-only."""
        if not use_pg():
            return
        with self._lock:
            self._call_rows.append(row)
        self._incr_run_spend_counter(row)
        self.maybe_flush()

    @staticmethod
    def _incr_run_spend_counter(row: Dict[str, Any]) -> None:
        """Best-effort bump of the shared per-session spend counter
        (:func:`shared_session_spend_usd`) — what lets a per-run budget see
        the spend another replica has priced but not yet flushed."""
        session_id = row.get("session_id")
        if not session_id:
            return
        try:
            micro = int(round(float(row.get("cost_usd") or 0) * _MICRO_USD))
        except (TypeError, ValueError):
            return
        if micro <= 0:
            return
        try:
            coordination().incr(run_spend_key(str(session_id)), amount=micro, ttl_s=RUN_SPEND_TTL_S)
        except CoordinationUnavailable:
            logger.warning(
                "run spend counter: coordination backend unavailable; not incremented for session %s",
                session_id,
            )

    def buffered_session_cost(self, session_id: str) -> float:
        """USD of ``llm_calls`` rows for ``session_id`` still waiting in this
        process's buffer — the part of a session's spend the ledger cannot
        see yet. The per-run budget check adds it to the ledger sum so a
        burst of completions inside one flush interval cannot overshoot."""
        with self._lock:
            rows = [r for r in self._call_rows if r.get("session_id") == session_id]
        total = 0.0
        for r in rows:
            try:
                total += float(r.get("cost_usd") or 0)
            except (TypeError, ValueError):
                continue
        return total

    def seed_budget_cache(self, agent_id: str, key: str, ledger_total: int, ttl_s: int) -> int:
        with self._lock:
            total = ledger_total + sum(_budget_tokens(r) for r in self._rows if r.get("agent_id") == agent_id)
            try:
                coordination().kv_set(key, str(total), ttl_s=ttl_s)
            except CoordinationUnavailable:
                logger.warning(
                    "budget cache: coordination backend unavailable; skipping cache write for agent %s", agent_id
                )
        return total

    @staticmethod
    def _incr_budget_counter(row: Dict[str, Any]) -> None:
        agent_id = row.get("agent_id")
        if not agent_id:
            return
        delta = _budget_tokens(row)
        if delta <= 0:
            return
        key = budget_cache_key(agent_id, _current_year_month())
        try:
            coordination().incr_existing(key, amount=delta)
        except CoordinationUnavailable:
            logger.warning(
                "llm usage budget counter: coordination backend unavailable; not incremented for agent %s",
                agent_id,
            )

    def maybe_flush(self) -> None:
        with self._lock:
            buffered = len(self._rows) + len(self._call_rows)
            due_by_size = buffered >= self._flush_size
            due_by_age = bool(buffered) and (self._clock() - self._last_flush) >= self._flush_interval_s
        if due_by_size or due_by_age:
            self.flush()
        else:
            self._arm_timer_if_needed()

    def _arm_timer_if_needed(self) -> None:
        """Arm a background flush if rows are buffered and no timer is
        already pending, so a lone buffered row on an otherwise-quiet
        instance still surfaces within ``flush_interval_s`` instead of
        waiting for the next append (or shutdown) to notice the age
        threshold."""
        timer: Optional[threading.Timer] = None
        with self._lock:
            if self._pending_timer is None and (self._rows or self._call_rows):
                timer = threading.Timer(self._flush_interval_s, self._timer_flush)
                timer.daemon = True
                self._pending_timer = timer
        if timer is not None:
            timer.start()

    def _timer_flush(self) -> None:
        """``threading.Timer`` callback — must never raise, since nothing
        downstream of a background thread would observe the exception."""
        with self._lock:
            self._pending_timer = None
        try:
            self.flush()
        except Exception:
            logger.exception("UsageAccumulator: background flush timer failed")

    def flush(self) -> None:
        """Force a flush of whatever is currently buffered. Safe to call
        with an empty buffer (no-op). Callable from other modules — e.g.
        Task 9 flushes before reading usage totals for a just-completed
        one-shot, and app shutdown flushes so a short-lived process
        doesn't drop its tail of buffered rows."""
        with self._lock:
            rows, self._rows = self._rows, []
            call_rows, self._call_rows = self._call_rows, []
            self._last_flush = self._clock()
            timer, self._pending_timer = self._pending_timer, None
        if timer is not None:
            timer.cancel()
        if rows:
            try:
                llm_usage_repo().insert_batch(rows)
            except Exception:
                # Usage metering is a best-effort budget guardrail, not a
                # billing ledger of record (same posture as the daily chat
                # token counters) — a write failure must not break the
                # broker's response path, which has already completed by the
                # time this runs.
                logger.exception("llm_usage batch flush failed; %d usage rows dropped", len(rows))
        if call_rows:
            try:
                import src.repositories as repos

                repos.llm_calls_repo().insert_batch(call_rows)
            except (ImportError, AttributeError, RequiresPostgresBackend):
                # The ledger is Postgres-only and lands with its own change;
                # its absence is expected, not an incident.
                logger.debug("llm_calls ledger unavailable; %d call rows dropped", len(call_rows))
            except Exception:
                # NOT the same posture as `llm_usage` above: that one is a
                # best-effort budget counter, this is the ledger every cost
                # read and every "what did the model do" answer is built
                # from, and its contract is a row per call. A transient
                # write failure therefore returns the rows to the buffer
                # for the next flush (size, timer or shutdown) instead of
                # erasing them; `insert_batch` is idempotent on the row id,
                # so a partially-applied batch does not duplicate on retry.
                with self._lock:
                    self._call_rows = (call_rows + self._call_rows)[-MAX_BUFFERED_CALL_ROWS:]
                    kept = len(self._call_rows)
                logger.exception(
                    "llm_calls batch flush failed; %d call row(s) held for the next flush (%d buffered)",
                    len(call_rows),
                    kept,
                )
                self._arm_timer_if_needed()


usage_accumulator = UsageAccumulator()
