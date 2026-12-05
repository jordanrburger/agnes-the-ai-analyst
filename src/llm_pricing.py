"""Model-aware LLM pricing — the one place that turns token counts into USD.

Before this module every USD figure in the codebase came from two constants
hardcoded to one model's rates (``app.chat.manager``'s ``_PRICE_IN_PER_MTOK``
/ ``_PRICE_OUT_PER_MTOK``, labelled "Sonnet pricing"), which had two
consequences:

- **Wrong model.** The constants carried Sonnet 4.6's $3/$15; an instance
  pinned to ``claude-sonnet-5`` ($2/$10) had its daily spend cap
  over-estimate spend by 50%, and one on an Opus model under-estimated it
  by 3x.
- **Cache-blind.** Prompt caching is the single largest lever on the cost of
  a long agent session — a cached read is ~0.1x the input rate and a cache
  write ~1.25x — and neither had a price here at all. Any cost figure that
  charges a re-read of a cached prefix at the full input rate overstates the
  cost of exactly the workload the agent surfaces are built for (a big
  stable prefix + many short turns), which is how a semantic-layer session
  that loads its definitions once can be made to look expensive on paper.

``cache_write_multiplier`` is the 5-minute-TTL rate; a 1h-TTL write is
2x input (``CACHE_WRITE_1H_MULTIPLIER``). The workflow designer's chat runs
with the 1-hour TTL, so a caller that knows how many of a call's cache writes
were 1-hour ones (``usage.cache_creation.ephemeral_1h_input_tokens``) adds
``cache_write_1h_extra_usd`` for them on top of the four-kind price.

Rates are per million tokens, Anthropic first-party API (which also covers
Microsoft Foundry). Bedrock and Vertex are partner-operated with their own
price lists, so a Vertex-routed instance's absolute USD figures are an
approximation — the relative shape (cached vs uncached) still holds.
"""

from __future__ import annotations

import difflib
import functools
import logging
import math
import re
from dataclasses import dataclass
from typing import Any

CACHE_WRITE_MULTIPLIER = 1.25
CACHE_WRITE_1H_MULTIPLIER = 2.0
CACHE_READ_MULTIPLIER = 0.1

#: The Anthropic Batches API prices every token term (input, output, cache
#: read, cache write) at 50% of the synchronous rate — one flat multiplier
#: applied to the SAME price table, never a second table: a batch call and
#: a sync call for the same model differ only in this factor.
BATCH_PRICE_MULTIPLIER = 0.5


@dataclass(frozen=True)
class ModelPrice:
    """Per-million-token rates for one model."""

    input_per_mtok: float
    output_per_mtok: float
    cache_write_multiplier: float = CACHE_WRITE_MULTIPLIER
    cache_read_multiplier: float = CACHE_READ_MULTIPLIER
    long_prompt_tokens: int | None = None
    long_prompt_price: ModelPrice | None = None
    prompt_cache: bool = True

    @property
    def cache_write_per_mtok(self) -> float:
        return self.input_per_mtok * self.cache_write_multiplier

    @property
    def cache_read_per_mtok(self) -> float:
        return self.input_per_mtok * self.cache_read_multiplier


#: Canonical model id -> rates. Keys are the exact API model strings; a
#: dated or suffixed variant resolves by longest-prefix match in
#: ``resolve_price``, so ``claude-sonnet-5-20260101`` prices as
#: ``claude-sonnet-5`` instead of silently falling back to the default.
PRICES: dict[str, ModelPrice] = {
    "claude-fable-5": ModelPrice(10.0, 50.0),
    "claude-mythos-5": ModelPrice(10.0, 50.0),
    "claude-opus-5-5": ModelPrice(4.0, 20.0, cache_read_multiplier=0.05),
    "claude-opus-5": ModelPrice(5.0, 25.0),
    "claude-opus-4-8": ModelPrice(5.0, 25.0),
    "claude-opus-4-7": ModelPrice(5.0, 25.0),
    "claude-opus-4-6": ModelPrice(5.0, 25.0),
    "claude-sonnet-5-5": ModelPrice(2.0, 10.0, cache_read_multiplier=0.05),
    "claude-sonnet-5": ModelPrice(2.0, 10.0),
    "claude-sonnet-4-6": ModelPrice(3.0, 15.0),
    "claude-haiku-5-5": ModelPrice(0.10, 0.50, long_prompt_tokens=100_000, long_prompt_price=ModelPrice(0.50, 2.50)),
    "claude-haiku-4-5": ModelPrice(1.0, 5.0),
}

#: Used when the model is unknown or unrecorded (a message row written
#: before the model column existed, a Vertex alias we do not carry). The
#: most expensive GENERAL-PURPOSE tier, deliberately: a spend cap that
#: guesses must guess in the direction that stops sooner, never in the
#: direction that lets an unrecognized model spend unbounded. (The
#: speciality Fable/Mythos tier prices above it and is only ever reached by
#: naming it, so it is not the safe default for an unknown string.)
DEFAULT_PRICE = PRICES["claude-opus-5"]

_MTOK = 1_000_000

logger = logging.getLogger(__name__)


@functools.lru_cache(maxsize=256)
def _external_price(model: str) -> ModelPrice | None:
    if not model or model.startswith(("claude", "anthropic")):
        return None
    try:
        from genai_prices import Usage, calc_price

        base = calc_price(Usage(input_tokens=_MTOK, output_tokens=_MTOK), model_ref=model)
        read = calc_price(Usage(input_tokens=_MTOK, cache_read_tokens=_MTOK), model_ref=model)
        write = calc_price(Usage(input_tokens=_MTOK, cache_write_tokens=_MTOK), model_ref=model)
    except Exception:
        logger.debug("no external price for model %s", model, exc_info=True)
        return None
    input_rate = float(base.input_price)
    if input_rate <= 0:
        return None
    read_multiplier = float(read.input_price) / input_rate
    return ModelPrice(
        input_rate,
        float(base.output_price),
        cache_write_multiplier=float(write.input_price) / input_rate,
        cache_read_multiplier=read_multiplier,
        prompt_cache=read_multiplier < 1,
    )


ADMIN_PRICE_PREFIX = "admin:"
ADMIN_PRICE_FORMAT = "input=<USD> output=<USD>, optionally cache_read=<USD> and cache_write=<USD>, per million tokens"
_ADMIN_PRICE_NAMES = ("input", "output", "cache_read", "cache_write")


@functools.lru_cache(maxsize=256)
def parse_admin_price(text: str) -> ModelPrice:
    rates: dict[str, float] = {}
    for part in text.split():
        name, sep, raw = part.partition("=")
        if not sep or name not in _ADMIN_PRICE_NAMES:
            raise ValueError(f"{part!r} is not a price; write {ADMIN_PRICE_FORMAT}")
        if name in rates:
            raise ValueError(f"{name} is given twice")
        if "," in raw or "=" in raw:
            raise ValueError(f"{part!r}: separate the prices with spaces")
        try:
            value = float(raw)
        except ValueError:
            raise ValueError(f"{name}={raw} is not a number") from None
        if not math.isfinite(value):
            raise ValueError(f"{name}={raw} is not a number")
        if value < 0:
            raise ValueError(f"{name}={raw} must be 0 or more")
        rates[name] = value
    missing = [name for name in ("input", "output") if name not in rates]
    if missing:
        raise ValueError(f"{' and '.join(missing)} missing; write {ADMIN_PRICE_FORMAT}")
    input_rate = rates["input"]
    if input_rate <= 0:
        raise ValueError("input must be more than 0")
    if "cache_read" not in rates:
        if "cache_write" in rates:
            raise ValueError("cache_write needs cache_read; without cache_read the model does not cache prompts")
        return ModelPrice(
            input_rate, rates["output"], cache_write_multiplier=1.0, cache_read_multiplier=1.0, prompt_cache=False
        )
    return ModelPrice(
        input_rate,
        rates["output"],
        cache_write_multiplier=rates.get("cache_write", input_rate) / input_rate,
        cache_read_multiplier=rates["cache_read"] / input_rate,
    )


def price_table_key(model: str) -> str | None:
    key = model.strip().lower()
    if key in PRICES:
        return key
    key = key.removeprefix("anthropic.")
    return next((known for known in sorted(PRICES, key=len, reverse=True) if key.startswith(known)), None)


@functools.lru_cache(maxsize=256)
def _admin_price(model: str, text: str | None) -> ModelPrice | None:
    if price_table_key(model) is not None:
        logger.warning("ignoring ai.prices.%s: the model is already in the price table", model)
        return None
    if text is None:
        logger.warning("ignoring ai.prices.%s: a price is text such as input=0.30 output=2.50", model)
        return None
    try:
        return parse_admin_price(text)
    except ValueError as exc:
        logger.warning("ignoring ai.prices.%s: %s", model, exc)
        return None


def admin_prices() -> dict[str, ModelPrice]:
    try:
        from app.instance_config import get_value
        from app.switches import switch_value

        if not switch_value("llm_model_routing"):
            return {}
        configured = get_value("ai", "prices", default=None)
    except Exception:
        logger.warning("could not read ai.prices; pricing without admin-set prices", exc_info=True)
        return {}
    if not isinstance(configured, dict):
        return {}
    prices: dict[str, ModelPrice] = {}
    for model, text in configured.items():
        key = str(model).strip().lower()
        price = _admin_price(key, text if isinstance(text, str) else None) if key else None
        if price is not None:
            prices[key] = price
    return prices


def _resolve(model: str | None) -> tuple[str | None, ModelPrice]:
    """``(the PRICES key that matched, its rates)`` — ``(None, DEFAULT_PRICE)``
    when nothing matched. The one resolver both public functions share, so a
    price and the name of the row it came from can never disagree."""
    if not model:
        return None, DEFAULT_PRICE
    table_key = price_table_key(model)
    if table_key is not None:
        return table_key, PRICES[table_key]
    key = model.strip().lower()
    admin = admin_prices().get(key)
    if admin is not None:
        return ADMIN_PRICE_PREFIX + key, admin
    return None, DEFAULT_PRICE


def _priced(model: str | None, external_rates: bool) -> tuple[str | None, ModelPrice]:
    key, price = _resolve(model)
    if external_rates and key is None and model:
        external_key = model.strip().lower()
        external = _external_price(external_key)
        if external is not None:
            return external_key, external
    return key, price


def known_model(model: str | None) -> bool:
    return _resolve(model)[0] is not None


def costliest_model() -> str:
    return max(PRICES, key=lambda key: (PRICES[key].output_per_mtok, PRICES[key].input_per_mtok))


_SNAPSHOT_SUFFIX = re.compile(r"(-\d{8}|@[\w.-]+|-v\d+(:\d+)?)")


def _known_model_id(model_id: str) -> bool:
    return any(
        model_id == known
        or (model_id.startswith(known) and _SNAPSHOT_SUFFIX.fullmatch(model_id[len(known) :]) is not None)
        for known in PRICES
    )


def unknown_claude_model_warning(model: Any) -> str | None:
    if not isinstance(model, str):
        return None
    candidate = model.strip()
    bare = candidate.lower().removeprefix("anthropic.")
    if not bare.startswith("claude") or _known_model_id(bare):
        return None
    dashed = re.sub(r"[._]", "-", bare)
    suggestion = dashed if _known_model_id(dashed) else next(iter(difflib.get_close_matches(bare, PRICES, n=1)), None)
    hint = f"; did you mean {suggestion}?" if suggestion else "."
    return f"{candidate} isn't a known model id{hint} If the provider does not serve it, every call that uses it fails."


def resolve_price(model: str | None, *, external_rates: bool = False) -> ModelPrice:
    """Rates for ``model`` — exact match, else longest known prefix, else
    :data:`DEFAULT_PRICE`.

    Prefix matching is what keeps a dated snapshot id
    (``claude-opus-4-5@20251101``, ``claude-sonnet-5-20260101``) priced as
    its family rather than as the default, and it is longest-first so
    ``claude-opus-4-8`` cannot be captured by a shorter ``claude-opus-4``
    style key if one is ever added.
    """
    return _priced(model, external_rates)[1]


def resolve_price_key(model: str | None, *, external_rates: bool = False) -> str | None:
    """The ``PRICES`` key ``model`` resolved to, or ``None`` when it priced at
    :data:`DEFAULT_PRICE` — so a stored ``priced_as`` can say "this figure is
    a guess at the most expensive general-purpose tier", not pass as a
    measurement."""
    return _priced(model, external_rates)[0]


def lowest_long_prompt_tokens() -> int | None:
    return min((p.long_prompt_tokens for p in PRICES.values() if p.long_prompt_tokens is not None), default=None)


def crosses_long_prompt(
    model: str | None,
    *,
    input_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_creation_tokens: int = 0,
    external_rates: bool = False,
) -> bool:
    threshold = resolve_price(model, external_rates=external_rates).long_prompt_tokens
    return threshold is not None and input_tokens + cache_read_tokens + cache_creation_tokens > threshold


def long_prompt_rates(model: str | None, *, long_prompt: bool, external_rates: bool = False) -> ModelPrice:
    price = resolve_price(model, external_rates=external_rates)
    return (price.long_prompt_price or price) if long_prompt else price


ANSWER_TOKENS_MAX = 128_000

_MODEL_FAMILY = re.compile(r"^claude-(opus|sonnet|haiku|fable|mythos)-(\d+)(?:-(\d+))?$")


def model_label(model: str | None) -> str | None:
    name = (model or "").strip()
    if not name:
        return None
    found = _MODEL_FAMILY.match(_SNAPSHOT_SUFFIX.sub("", name.removeprefix("anthropic/")))
    if not found:
        return name
    family, major, minor = found.groups()
    return f"Claude {family.title()} {major}.{minor}" if minor else f"Claude {family.title()} {major}"


def answer_model(pinned: str | None) -> str | None:
    if isinstance(pinned, str) and pinned.strip():
        return pinned.strip()
    from app.instance_config import get_value
    from connectors.llm.factory import MODEL_TIERS

    llm = get_value("chat", "llm", default={})
    configured = llm.get("model") if isinstance(llm, dict) else None
    if not isinstance(configured, str) or not configured.strip():
        return None
    return MODEL_TIERS.get(configured.strip(), configured.strip())


def output_usd_per_token(model: str | None, *, long_prompt: bool = False, external_rates: bool = False) -> float:
    return long_prompt_rates(model, long_prompt=long_prompt, external_rates=external_rates).output_per_mtok / _MTOK


def largest_answer_usd(model: str | None, *, external_rates: bool = False) -> float:
    price = resolve_price(model, external_rates=external_rates)
    rate = max(price.output_per_mtok, (price.long_prompt_price or price).output_per_mtok)
    return round(ANSWER_TOKENS_MAX * rate / _MTOK, 2)


def _cost_at(
    p: ModelPrice, input_tokens: int, output_tokens: int, cache_read_tokens: int, cache_creation_tokens: int
) -> float:
    return (
        input_tokens * p.input_per_mtok
        + output_tokens * p.output_per_mtok
        + cache_read_tokens * p.cache_read_per_mtok
        + cache_creation_tokens * p.cache_write_per_mtok
    ) / _MTOK


def cache_write_1h_extra_usd(
    model: str | None,
    tokens: int,
    *,
    long_prompt: bool = False,
    batch: bool = False,
    external_rates: bool = False,
) -> float:
    price = long_prompt_rates(model, long_prompt=long_prompt, external_rates=external_rates)
    if tokens <= 0 or not price.prompt_cache:
        return 0.0
    extra = tokens * price.input_per_mtok * max(CACHE_WRITE_1H_MULTIPLIER - price.cache_write_multiplier, 0.0) / _MTOK
    return extra * BATCH_PRICE_MULTIPLIER if batch else extra


def call_cost_usd(
    *,
    model: str | None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_creation_tokens: int = 0,
    batch: bool = False,
    external_rates: bool = False,
) -> float:
    crossed = crosses_long_prompt(
        model,
        input_tokens=input_tokens,
        cache_read_tokens=cache_read_tokens,
        cache_creation_tokens=cache_creation_tokens,
        external_rates=external_rates,
    )
    tokens = (input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens)
    cost = _cost_at(long_prompt_rates(model, long_prompt=crossed, external_rates=external_rates), *tokens)
    return cost * BATCH_PRICE_MULTIPLIER if batch else cost


def aggregate_cost_at(
    price: ModelPrice,
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_creation_tokens: int = 0,
    long_prompt_input_tokens: int = 0,
    long_prompt_output_tokens: int = 0,
    long_prompt_cache_read_tokens: int = 0,
    long_prompt_cache_creation_tokens: int = 0,
) -> float:
    long_part = (
        long_prompt_input_tokens,
        long_prompt_output_tokens,
        long_prompt_cache_read_tokens,
        long_prompt_cache_creation_tokens,
    )
    total = (input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens)
    cost = _cost_at(price, *(t - lp for t, lp in zip(total, long_part, strict=True)))
    return cost + _cost_at(price.long_prompt_price or price, *long_part)


def aggregate_cost_usd(
    *,
    model: str | None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_creation_tokens: int = 0,
    long_prompt_input_tokens: int = 0,
    long_prompt_output_tokens: int = 0,
    long_prompt_cache_read_tokens: int = 0,
    long_prompt_cache_creation_tokens: int = 0,
    batch: bool = False,
    external_rates: bool = False,
) -> float:
    price = resolve_price(model, external_rates=external_rates)
    cost = aggregate_cost_at(
        price,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read_tokens,
        cache_creation_tokens=cache_creation_tokens,
        long_prompt_input_tokens=long_prompt_input_tokens,
        long_prompt_output_tokens=long_prompt_output_tokens,
        long_prompt_cache_read_tokens=long_prompt_cache_read_tokens,
        long_prompt_cache_creation_tokens=long_prompt_cache_creation_tokens,
    )
    return cost * BATCH_PRICE_MULTIPLIER if batch else cost


def budget_tokens(
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_creation_tokens: int = 0,
) -> int:
    """The token total budget/quota accounting charges for.

    ``input + output + cache_creation``, EXCLUDING ``cache_read_tokens`` —
    deliberately the same definition
    ``src.repositories.llm_usage.LlmUsageRepository.usage_breakdown_for_month``
    already uses for agent ``token_budget_monthly``, so the two budget
    surfaces cannot disagree about what a token is. Cached reads are
    heavily discounted and stay informational on both.
    """
    return int(input_tokens) + int(output_tokens) + int(cache_creation_tokens)
