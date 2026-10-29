from unittest.mock import patch

from connectors.llm.factory import DEFAULT_MODEL, MODEL_TIERS
from connectors.llm.routing import resolve_route, resolve_tier, routing_enabled


def test_switch_off_ignores_routes():
    d = resolve_route("builder", ai_config={"model": "m-ai", "routes": {"builder": "heavy"}}, enabled=False)
    assert (d.model, d.source, d.cascade_model) == ("m-ai", "ai.model", None)


def test_agent_pin_beats_route():
    d = resolve_route(
        "agent_api", ai_config={"routes": {"agent_api": "light"}}, agent_model="claude-opus-5-5", enabled=True
    )
    assert (d.model, d.source) == ("claude-opus-5-5", "agent_pin")


def test_purpose_route_beats_workload_route():
    cfg = {
        "routes": {"session_analysis": "heavy", "session_analysis/session_facets": "light"},
        "tiers": {"light": "claude-haiku-5-5"},
    }
    d = resolve_route("session_analysis", "session_facets", ai_config=cfg, enabled=True)
    assert (d.model, d.source) == ("claude-haiku-5-5", "route:session_analysis/session_facets")


def test_route_beats_legacy_model():
    d = resolve_route(
        "session_analysis",
        ai_config={"routes": {"session_analysis": "claude-sonnet-5-5"}},
        legacy_model="claude-haiku-4-5",
        enabled=True,
    )
    assert d.model == "claude-sonnet-5-5"


def test_legacy_then_default_tier_then_ai_model_then_default():
    assert (
        resolve_route("x", ai_config={"model": "m"}, legacy_model="L", default_tier="light", enabled=True).source
        == "legacy"
    )
    assert (
        resolve_route("x", ai_config={"model": "m"}, default_tier="light", enabled=True).source == "default_tier:light"
    )
    assert resolve_route("x", ai_config={"model": "m"}, enabled=True).source == "ai.model"
    assert resolve_route("x", ai_config=None, enabled=True).model == DEFAULT_MODEL


def test_unset_tiers_fall_back_to_model_tiers():
    assert resolve_tier("light", {}) == MODEL_TIERS["haiku"]
    assert resolve_tier("opus", {"tiers": {"heavy": "claude-opus-5-5"}}) == "claude-opus-5-5"
    assert resolve_tier("claude-x", {}) is None


def test_cascade_resolves_through_tiers():
    cfg = {
        "routes": {"verification": "light"},
        "cascades": {"verification": "standard"},
        "tiers": {"standard": "claude-sonnet-5-5"},
    }
    assert resolve_route("verification", ai_config=cfg, enabled=True).cascade_model == "claude-sonnet-5-5"


def test_switch_off_keeps_legacy_and_ignores_default_tier():
    d = resolve_route("auto_title", ai_config={"model": "m"}, legacy_model="L", default_tier="light", enabled=False)
    assert d.model == "L"


def test_routing_enabled_is_false_when_the_switch_cannot_be_read():
    with patch("app.switches.switch_value", side_effect=RuntimeError("boom")):
        assert routing_enabled() is False
