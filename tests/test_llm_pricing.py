"""`src/llm_pricing.py` — the one place token counts become USD.

These tests pin the two properties that make a cost comparison trustworthy:
pricing follows the MODEL, and cached tokens are priced as cached rather
than as full input. Both were wrong before this module existed (two
constants hardcoded to one model's rates, no cache rate at all), which is
how a workload built around a large stable prefix can be made to look
expensive on paper.
"""

import pytest

from src.llm_pricing import (
    CACHE_READ_MULTIPLIER,
    CACHE_WRITE_MULTIPLIER,
    DEFAULT_PRICE,
    PRICES,
    aggregate_cost_usd,
    budget_tokens,
    call_cost_usd,
    resolve_price,
)


class TestResolvePrice:
    def test_exact_model_id(self):
        assert resolve_price("claude-sonnet-5").input_per_mtok == 2.0
        assert resolve_price("claude-opus-5").input_per_mtok == 5.0

    def test_case_and_whitespace_insensitive(self):
        assert resolve_price("  Claude-Sonnet-5 ") is PRICES["claude-sonnet-5"]

    def test_dated_snapshot_resolves_to_its_family(self):
        """A dated or platform-prefixed id must not silently fall back to the
        default — that would price a cheap model at the expensive tier."""
        assert resolve_price("claude-sonnet-5-20260101") is PRICES["claude-sonnet-5"]
        assert resolve_price("anthropic.claude-opus-5") is PRICES["claude-opus-5"]

    def test_unknown_and_missing_model_fall_back_conservatively(self):
        """A cap that has to guess must guess in the direction that stops
        sooner, never the one that lets an unrecognized model run free."""
        assert resolve_price("mystery-model") is DEFAULT_PRICE
        assert resolve_price(None) is DEFAULT_PRICE
        assert resolve_price("") is DEFAULT_PRICE
        # At least as expensive as every general-purpose tier an instance is
        # realistically pinned to (the speciality Fable/Mythos tier prices
        # above it, and is only ever reached by naming it explicitly).
        mainstream = {k: v for k, v in PRICES.items() if "fable" not in k and "mythos" not in k}
        assert DEFAULT_PRICE.input_per_mtok == max(p.input_per_mtok for p in mainstream.values())
        assert DEFAULT_PRICE.output_per_mtok == max(p.output_per_mtok for p in mainstream.values())

    @pytest.mark.parametrize(
        ("external_rates", "model", "priced_as", "input_rate"),
        [
            pytest.param(True, "gemini-2.5-flash", "gemini-2.5-flash", 0.3, id="runtime-record-prices-gemini"),
            pytest.param(True, "mystery-model", None, DEFAULT_PRICE.input_per_mtok, id="unknown-stays-default"),
            pytest.param(False, "gemini-2.5-flash", None, DEFAULT_PRICE.input_per_mtok, id="repricing-keeps-default"),
        ],
    )
    def test_a_model_that_is_not_claude_is_priced_from_genai_prices_only_when_asked(
        self, external_rates, model, priced_as, input_rate
    ):
        from src.llm_pricing import resolve_price_key

        price = resolve_price(model, external_rates=external_rates)
        assert (resolve_price_key(model, external_rates=external_rates), price.input_per_mtok) == (
            priced_as,
            input_rate,
        )


class TestCostUsd:
    def test_uncached_input_and_output(self):
        assert call_cost_usd(model="claude-sonnet-5", input_tokens=1_000_000) == 2.0
        assert call_cost_usd(model="claude-sonnet-5", output_tokens=1_000_000) == 10.0

    def test_cached_read_is_a_tenth_of_input_not_full_input(self):
        """The single most consequential line in this module: the term a
        hand-built cost model is most likely to overcharge by ~10x."""
        full = call_cost_usd(model="claude-sonnet-5", input_tokens=1_000_000)
        cached = call_cost_usd(model="claude-sonnet-5", cache_read_tokens=1_000_000)
        assert cached == full * CACHE_READ_MULTIPLIER

    def test_cache_write_is_a_premium_over_input(self):
        full = call_cost_usd(model="claude-opus-5", input_tokens=1_000_000)
        written = call_cost_usd(model="claude-opus-5", cache_creation_tokens=1_000_000)
        assert written == full * CACHE_WRITE_MULTIPLIER

    def test_terms_are_additive_and_not_double_counted(self):
        """`input_tokens` is UNCACHED input (the Anthropic field semantics),
        so the four terms sum — a cached token must never be billed twice."""
        parts = sum(
            call_cost_usd(model="claude-sonnet-5", **{k: 1000})
            for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")
        )
        combined = call_cost_usd(
            model="claude-sonnet-5",
            input_tokens=1000,
            output_tokens=1000,
            cache_read_tokens=1000,
            cache_creation_tokens=1000,
        )
        assert combined == parts

    def test_zero_tokens_costs_nothing(self):
        assert call_cost_usd(model="claude-opus-5") == 0.0

    def test_a_cheaper_model_costs_less_for_identical_usage(self):
        usage = {"input_tokens": 500_000, "output_tokens": 100_000, "cache_read_tokens": 9_000_000}
        assert call_cost_usd(model="claude-haiku-4-5", **usage) < call_cost_usd(model="claude-sonnet-5", **usage)
        assert call_cost_usd(model="claude-sonnet-5", **usage) < call_cost_usd(model="claude-opus-5", **usage)

    def test_batch_is_half_the_synchronous_price(self):
        """The Anthropic Batches API prices every token term at 50% —
        `batch=True` must not fork the price table, only halve its result."""
        usage = {
            "input_tokens": 1_000_000,
            "output_tokens": 1_000_000,
            "cache_read_tokens": 1_000_000,
            "cache_creation_tokens": 1_000_000,
        }
        sync = call_cost_usd(model="claude-sonnet-5", **usage)
        batch = call_cost_usd(model="claude-sonnet-5", batch=True, **usage)
        assert batch == sync * 0.5

    def test_batch_defaults_to_false(self):
        assert call_cost_usd(model="claude-sonnet-5", input_tokens=1_000_000) == call_cost_usd(
            model="claude-sonnet-5", input_tokens=1_000_000, batch=False
        )

    def test_haiku_5_5_prompts_over_100k_tokens_bill_at_the_long_prompt_rate(self):
        assert call_cost_usd(model="claude-haiku-5-5", input_tokens=100_000) == pytest.approx(0.01)
        assert call_cost_usd(model="claude-haiku-5-5", input_tokens=150_000) == pytest.approx(0.075)
        assert call_cost_usd(
            model="claude-haiku-5-5", input_tokens=10_000, cache_read_tokens=100_000, output_tokens=1_000_000
        ) == pytest.approx((10_000 * 0.50 + 100_000 * 0.05 + 1_000_000 * 2.50) / 1_000_000)

    def test_a_sum_of_calls_never_takes_the_long_prompt_tier(self):
        assert aggregate_cost_usd(model="claude-haiku-5-5", input_tokens=120_000) == pytest.approx(0.012)
        assert aggregate_cost_usd(
            model="claude-haiku-5-5", input_tokens=150_000, long_prompt_input_tokens=150_000
        ) == pytest.approx(0.075)
        assert (
            aggregate_cost_usd(model="claude-sonnet-5", input_tokens=1_000_000, long_prompt_input_tokens=1_000_000)
            == 2.0
        )


class TestBudgetTokens:
    def test_excludes_cache_reads_and_includes_cache_writes(self):
        """Must match `llm_usage.usage_breakdown_for_month`'s definition, or
        the two budget surfaces disagree about what a token is."""
        assert budget_tokens(input_tokens=10, output_tokens=20, cache_creation_tokens=5) == 35
        assert budget_tokens(input_tokens=10) == 10

    def test_has_no_cache_read_parameter_at_all(self):
        """Structural, not stylistic: a caller cannot accidentally charge a
        budget for cached reads because there is nowhere to pass them."""
        import inspect

        assert "cache_read_tokens" not in inspect.signature(budget_tokens).parameters


class TestResolvePriceKey:
    def test_resolve_price_key_names_the_table_row_or_none(self):
        """A stored ``priced_as`` has to be able to say "this figure is a
        guess at the default tier" rather than pass as a measurement."""
        from src.llm_pricing import resolve_price_key

        assert resolve_price_key("claude-sonnet-5-20260101") == "claude-sonnet-5"
        assert resolve_price_key("anthropic.claude-opus-5") == "claude-opus-5"
        assert resolve_price_key("claude-opus-5-5") == "claude-opus-5-5"
        assert resolve_price_key("claude-sonnet-5-5-20261001") == "claude-sonnet-5-5"
        assert call_cost_usd(
            model="claude-sonnet-5-5", input_tokens=1_000_000, output_tokens=1_000_000, cache_read_tokens=1_000_000
        ) == pytest.approx(12.1)
        assert call_cost_usd(
            model="claude-opus-5-5", input_tokens=1_000_000, output_tokens=1_000_000, cache_read_tokens=1_000_000
        ) == pytest.approx(24.2)
        assert resolve_price_key("totally-unknown") is None
        assert resolve_price_key(None) is None
        assert resolve_price("totally-unknown") is DEFAULT_PRICE


@pytest.mark.parametrize(
    ("text", "cache_read", "cache_write", "prompt_cache"),
    [
        pytest.param("input=0.30 output=2.50", 0.30, 0.30, False, id="no-cache-prices-cache-as-input"),
        pytest.param("input=1.00 output=4.00 cache_read=0.10", 0.10, 1.00, True, id="cache-write-defaults-to-input"),
        pytest.param("input=1 output=4 cache_read=0.1 cache_write=1.25", 0.10, 1.25, True, id="both-cache-rates"),
    ],
)
def test_an_admin_price_parses(text, cache_read, cache_write, prompt_cache):
    from src.llm_pricing import parse_admin_price

    price = parse_admin_price(text)
    assert price.prompt_cache is prompt_cache
    assert price.cache_read_per_mtok == pytest.approx(cache_read)
    assert price.cache_write_per_mtok == pytest.approx(cache_write)


@pytest.mark.parametrize(
    "text",
    [
        "output=1",
        "input=0 output=1",
        "input=1 output=-1",
        "input=1 output=1 cache_write=2",
        "input=1 input=2 output=1",
        "input=x output=1",
        "input=nan output=1",
        "input=1,output=1",
        "input=1 output=1 cache=0.1",
    ],
)
def test_a_malformed_admin_price_is_refused(text):
    from src.llm_pricing import parse_admin_price

    with pytest.raises(ValueError):
        parse_admin_price(text)


def _admin_prices(monkeypatch, prices, *, enabled):
    monkeypatch.setattr(
        "app.instance_config.get_value", lambda *keys, default=None: prices if keys == ("ai", "prices") else default
    )
    monkeypatch.setattr("app.switches.switch_value", lambda name: enabled and name == "llm_model_routing")


@pytest.mark.parametrize("enabled", [True, False], ids=["routing-on", "routing-off"])
def test_an_admin_price_fills_a_gap_in_the_price_table_only(monkeypatch, enabled):
    from src.llm_pricing import known_model, resolve_price_key

    _admin_prices(
        monkeypatch,
        {" Gemini-2.5-Flash ": "input=0.30 output=2.50", "claude-haiku-5-5": "input=9 output=9", "broken": "input=?"},
        enabled=enabled,
    )
    assert resolve_price_key("gemini-2.5-flash") == ("admin:gemini-2.5-flash" if enabled else None)
    assert call_cost_usd(model="gemini-2.5-flash", input_tokens=1_000_000, cache_read_tokens=1_000_000) == (
        pytest.approx(0.60) if enabled else pytest.approx(5.5)
    )
    assert resolve_price("claude-haiku-5-5") is PRICES["claude-haiku-5-5"]
    assert known_model("broken") is False


def test_the_editor_assistant_reserves_an_unknown_model_at_the_costliest_known_tier():
    from src.artifacts.editor_assistant_spend import reservation_bound
    from src.llm_pricing import costliest_model

    unknown = reservation_bound("mystery-model", 4000, 6000, 3)
    assert unknown == reservation_bound(costliest_model(), 4000, 6000, 3)
    assert unknown > reservation_bound("claude-opus-5", 4000, 6000, 3)
    assert reservation_bound("", 4000, 6000, 3) == unknown
    assert reservation_bound("claude-opus-5", 4000, 6000, 3) < unknown
