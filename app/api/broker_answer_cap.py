from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

from src.llm_pricing import crosses_long_prompt, long_prompt_rates

MIN_ANSWER_TOKENS = 1024
THINKING_MIN_TOKENS = 1024
IMAGE_TOKENS = 1600
TOOLS_TOKENS = 1024
NODE_TOKENS = 2

MESSAGES_WIRE = "messages"
OPENAI_COMPLETIONS_WIRE = "openai_completions"
OPENAI_RESPONSES_WIRE = "openai_responses"

COUNT_FIELDS = ("model", "messages", "system", "tools", "tool_choice", "thinking")

_LIMIT_FIELDS = {
    MESSAGES_WIRE: ("max_tokens",),
    OPENAI_COMPLETIONS_WIRE: ("max_completion_tokens", "max_tokens"),
    OPENAI_RESPONSES_WIRE: ("max_output_tokens",),
}
_INPUT_FIELDS = {
    MESSAGES_WIRE: ("tools", "system", "messages"),
    OPENAI_COMPLETIONS_WIRE: ("tools", "messages"),
    OPENAI_RESPONSES_WIRE: ("tools", "instructions", "input"),
}


class AnswerUnaffordable(Exception):
    code = "run_budget_exhausted"


@dataclass(frozen=True)
class CappedBody:
    body: bytes
    max_tokens: int | None


class _Tally:
    def __init__(self) -> None:
        self.tokens = 0
        self.cached = False

    def walk(self, node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "base64" and isinstance(node.get("data"), str):
                image = str(node.get("media_type") or "").startswith("image/")
                self.tokens += IMAGE_TOKENS if image else len(node["data"])
                return
            for key, value in node.items():
                if key == "cache_control":
                    self.cached = self.cached or bool(value)
                    continue
                self.tokens += len(key.encode("utf-8"))
                self.walk(value)
            self.tokens += NODE_TOKENS
        elif isinstance(node, list):
            for item in node:
                self.walk(item)
        elif isinstance(node, str):
            self.tokens += len(node.encode("utf-8"))
        elif node is not None:
            self.tokens += len(str(node))


@dataclass(frozen=True)
class InputBound:
    tokens: int
    cached: bool


def bound_input(payload: dict[str, Any], wire: str = MESSAGES_WIRE) -> InputBound:
    tally = _Tally()
    for field in _INPUT_FIELDS[wire]:
        tally.walk(payload.get(field))
    tokens = tally.tokens + (TOOLS_TOKENS if payload.get("tools") else 0)
    cached = wire == MESSAGES_WIRE and (tally.cached or bool(payload.get("cache_control")))
    return InputBound(tokens, cached)


def count_payload(payload: dict[str, Any], model: str | None) -> dict[str, Any]:
    out = {name: payload[name] for name in COUNT_FIELDS if name in payload}
    if model and not out.get("model"):
        out["model"] = model
    return out


def input_cost_usd(
    payload: dict[str, Any],
    model: str | None,
    wire: str = MESSAGES_WIRE,
    *,
    external_rates: bool = False,
    input_tokens: int | None = None,
    warm_tokens: int = 0,
) -> tuple[float, float] | None:
    bound = bound_input(payload, wire)
    tokens = bound.tokens if input_tokens is None else max(input_tokens, 0)
    long_prompt = crosses_long_prompt(model, input_tokens=tokens, external_rates=external_rates)
    rates = long_prompt_rates(model, long_prompt=long_prompt, external_rates=external_rates)
    if rates.output_per_mtok <= 0:
        return None
    cached = bound.cached and rates.prompt_cache
    warm = min(max(warm_tokens, 0), tokens) if cached else 0
    cold_rate = max(rates.input_per_mtok, rates.cache_write_per_mtok) if cached else rates.input_per_mtok
    usd = (warm * rates.cache_read_per_mtok + (tokens - warm) * cold_rate) / 1_000_000
    return usd, rates.output_per_mtok


def answer_tokens_left(
    payload: dict[str, Any],
    state: tuple[float, float],
    model: str | None,
    wire: str = MESSAGES_WIRE,
    *,
    external_rates: bool = False,
    input_tokens: int | None = None,
    warm_tokens: int = 0,
) -> int | None:
    budget, spent = state
    priced = input_cost_usd(
        payload, model, wire, external_rates=external_rates, input_tokens=input_tokens, warm_tokens=warm_tokens
    )
    if priced is None:
        return None
    input_usd, output_rate = priced
    left = budget - spent - input_usd
    return max(0, math.floor(left * 1_000_000 / output_rate))


def _thinking_budget(payload: dict[str, Any]) -> int | None:
    thinking = payload.get("thinking")
    if not isinstance(thinking, dict) or thinking.get("type") != "enabled":
        return None
    budget = thinking.get("budget_tokens")
    return budget if isinstance(budget, int) and not isinstance(budget, bool) else None


def cap_body(
    body: bytes,
    state: tuple[float, float] | None,
    model: str | None,
    wire: str = MESSAGES_WIRE,
    *,
    external_rates: bool = False,
    input_tokens: int | None = None,
    warm_tokens: int = 0,
) -> CappedBody:
    if state is None:
        return CappedBody(body, None)
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        return CappedBody(body, None)
    if not isinstance(payload, dict):
        return CappedBody(body, None)
    left = answer_tokens_left(
        payload, state, model, wire, external_rates=external_rates, input_tokens=input_tokens, warm_tokens=warm_tokens
    )
    if left is None:
        return CappedBody(body, None)
    thinking = _thinking_budget(payload) if wire == MESSAGES_WIRE else None
    floor = MIN_ANSWER_TOKENS + (THINKING_MIN_TOKENS if thinking is not None else 0)
    if left < floor:
        raise AnswerUnaffordable()
    fields = _LIMIT_FIELDS[wire]
    field = next((name for name in fields if name in payload), fields[0])
    requested = payload.get(field)
    if isinstance(requested, int) and not isinstance(requested, bool) and 0 < requested <= left:
        return CappedBody(body, None)
    payload[field] = left
    if thinking is not None and thinking >= left:
        payload["thinking"] = {**payload["thinking"], "budget_tokens": left - MIN_ANSWER_TOKENS}
    return CappedBody(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(), left)
