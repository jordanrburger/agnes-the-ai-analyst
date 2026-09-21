"""Per-session token usage + agent-config fingerprint helpers shared by the
agent-as-API surface (Task 9: `app/api/agent_runtime.py`) and its
background job worker (`app/worker/kinds.py::_run_agent_response`).

Factored out of both call sites so neither the API router nor the worker
module needs to import the other — the worker layer stays independent of
FastAPI routing, and the API layer stays independent of the job registry.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict

from app.chat.agent_profile import compute_effective_scope

_USAGE_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")

# Public-facing usage dict keys (short form) -> the `llm_usage` row column
# each sums from. Kept distinct from the DB column names so the API
# response shape doesn't leak internal schema naming.
_USAGE_KEY_MAP = {
    "input": "input_tokens",
    "output": "output_tokens",
    "cache_read": "cache_read_tokens",
    "cache_creation": "cache_creation_tokens",
}

# Cap on how many `llm_usage` rows to fetch for a single session when
# summing its usage — generous for a one-shot turn (which writes at most a
# handful of rows), while still bounded rather than unbounded. The SQL
# filter is exact (`WHERE session_id = ?`, see `list_for_session`), so this
# limit is purely a defensive ceiling, not the actual scoping mechanism.
_USAGE_SCAN_LIMIT = 1000


def usage_for_session(agent_id: str, session_id: str) -> Dict[str, int]:
    """Sum this session's `llm_usage` rows into the API's short-form usage
    shape: ``{"input", "output", "cache_read", "cache_creation", "total"}``.

    Callers should flush ``app.api.broker_agent_policy.usage_accumulator``
    first (best-effort — the accumulator batches writes, so a just-finished
    turn's rows may still be sitting in memory otherwise). Not done here so
    this module has no import-time dependency on the broker.

    Filters by ``session_id`` directly in SQL (review carry-over, Task 9) —
    previously this scanned only the agent's most recent
    ``_USAGE_SCAN_LIMIT`` rows via ``list_for_agent`` and filtered by
    ``session_id`` in Python, silently undercounting once an agent has more
    than that many rows total. ``session_id`` is globally unique (minted by
    ``ChatManager.create_session``), so the exact ``agent_id`` check below is
    defense-in-depth (guards a theoretical cross-agent collision), not the
    primary filter.
    """
    from src.repositories import llm_usage_repo

    rows = llm_usage_repo().list_for_session(session_id, limit=_USAGE_SCAN_LIMIT)
    totals = {k: 0 for k in _USAGE_KEY_MAP}
    for row in rows:
        if row.get("agent_id") != agent_id:
            continue
        for short_key, column in _USAGE_KEY_MAP.items():
            totals[short_key] += int(row.get(column) or 0)
    totals["total"] = sum(totals.values())
    return totals


def agent_config_hash(agent: Dict[str, Any]) -> str:
    """First 16 hex chars of the sha256 of a canonical JSON encoding of
    the agent's effective scope + the config fields that shape its
    behavior (system prompt, model, slug). The system prompt is the
    EFFECTIVE one — the bound repo file when the agent is git-bound,
    otherwise the stored column.

    Deterministic per agent config: two calls against an unchanged agent
    row produce the same hash; any scope-mode or field change produces a
    different one — cheap signal for callers to detect "did this agent's
    effective configuration change since I last called it".
    """
    from src.repositories import agents_repo

    scope_items = agents_repo().get_scope(agent["id"])
    effective_scope = compute_effective_scope(agent, scope_items)
    # The EFFECTIVE prompt, not the stored column: while an agent is
    # git-bound its persona comes from the repo file, so hashing the stored
    # fallback would report "configuration unchanged" across a commit that
    # changed how the agent behaves — the opposite of what this hash is for.
    from src.initial_workspace import resolve_agent_prompt

    effective_prompt = resolve_agent_prompt(agent) or agent.get("system_prompt") or ""
    material = {
        "scope": effective_scope,
        "system_prompt": effective_prompt,
        "model": agent.get("model") or "",
        "slug": agent.get("slug") or "",
    }
    canonical = json.dumps(material, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def cost_usd_for_session(agent_id: str, session_id: str) -> float:
    """Measured USD cost of one session, priced per row at ITS OWN model.

    Deliberately not "sum the tokens, then price them at the agent's current
    model": the agent row is mutable, so an owner who switches models while a
    run is in flight would have the whole run repriced at the new rate — the
    run's recorded cost would then be a number that never happened. Every
    ``llm_usage`` row carries the model the call actually used, so summing
    per-row cost is a measurement rather than a reconstruction.

    Rows are priced through ``src.llm_pricing.cost_usd``, the one
    model-aware, cache-aware table in the codebase.
    """
    from src.llm_pricing import cost_usd
    from src.repositories import llm_usage_repo

    total = 0.0
    for row in llm_usage_repo().list_for_session(session_id, limit=_USAGE_SCAN_LIMIT):
        if row.get("agent_id") != agent_id:
            continue
        total += cost_usd(
            model=row.get("model"),
            input_tokens=int(row.get("input_tokens") or 0),
            output_tokens=int(row.get("output_tokens") or 0),
            cache_read_tokens=int(row.get("cache_read_tokens") or 0),
            cache_creation_tokens=int(row.get("cache_creation_tokens") or 0),
        )
    return total
