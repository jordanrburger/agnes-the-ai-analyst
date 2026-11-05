from unittest.mock import patch

import pytest

from connectors.llm.cascade import CascadeExtractor
from connectors.llm.exceptions import LLMFormatError, LLMUpstreamError
from connectors.llm.factory import (
    DEFAULT_MODEL,
    MODEL_TIERS,
    create_extractor_from_env_or_config,
    create_routed_extractor,
)
from connectors.llm.routing import LabelledExtractor, RouteDecision, resolve_route, resolve_tier, routing_enabled
from src.observability.llm_context import LlmCallContext, current_llm_context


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


def test_switch_off_default_tier_uses_model_tiers_only():
    d = resolve_route(
        "auto_title",
        ai_config={"model": "m", "tiers": {"light": "x"}},
        default_tier="light",
        enabled=False,
    )
    assert (d.model, d.source) == (MODEL_TIERS["haiku"], "default_tier:light")


def test_routing_enabled_is_false_when_the_switch_cannot_be_read():
    with patch("app.switches.switch_value", side_effect=RuntimeError("boom")):
        assert routing_enabled() is False


class _Recorder:
    def __init__(self, raises=None):
        self.seen = []
        self.raises = raises
        self.last_usage = {"input_tokens": 3}

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, **kwargs):
        self.seen.append(current_llm_context())
        if self.raises:
            raise self.raises
        return {"ok": True}


def test_routed_extractor_labels_the_call():
    inner = _Recorder()
    labelled = LabelledExtractor(inner, RouteDecision("m", None, "route:x"), "verification", "memory_check_grade")
    assert labelled.extract_json("p", 10, {}, "s") == {"ok": True}
    ctx = inner.seen[0]
    assert (ctx.workload, ctx.purpose, ctx.route_source) == ("verification", "memory_check_grade", "route:x")
    assert labelled.last_usage == {"input_tokens": 3}
    assert current_llm_context().route_source is None


def test_routed_extractor_switch_off_matches_overlay():
    ai = {"provider": "anthropic", "api_key": "sk-ant-x"}
    with patch("connectors.llm.routing.routing_enabled", return_value=False):
        routed = create_routed_extractor("session_analysis", legacy_model="claude-haiku-4-5-20251001", ai_config=ai)
    expected = create_extractor_from_env_or_config({**ai, "model": "claude-haiku-4-5-20251001"})
    assert routed._model == expected._model == "claude-haiku-4-5-20251001"
    assert routed.decision.source == "legacy"


def test_routed_extractor_switch_on_builds_the_cascade():
    ai = {
        "provider": "anthropic",
        "api_key": "sk-ant-x",
        "routes": {"session_analysis": "light"},
        "cascades": {"session_analysis": "heavy"},
    }
    with patch("connectors.llm.routing.routing_enabled", return_value=True):
        routed = create_routed_extractor("session_analysis", legacy_model="claude-sonnet-5", ai_config=ai)
    assert isinstance(routed, LabelledExtractor)
    cascade = routed._inner
    assert isinstance(cascade, CascadeExtractor)
    assert (cascade._primary._model, cascade._secondary._model) == (MODEL_TIERS["haiku"], MODEL_TIERS["opus"])
    assert routed.decision.source == "route:session_analysis"


@pytest.mark.parametrize("enabled", [False, True])
def test_routing_only_ai_block_keeps_the_environment_key(monkeypatch, enabled):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env")
    ai = {"routes": {"session_analysis": "light"}, "tiers": {"light": "claude-haiku-4-5-20251001"}}
    with (
        patch("connectors.llm.routing.routing_enabled", return_value=enabled),
        patch("connectors.llm.factory.page_ai_key", return_value=None),
        patch("connectors.llm.factory.runtime_enabled", return_value=False),
    ):
        routed = create_routed_extractor("session_analysis", ai_config=ai)
    assert routed._model == ("claude-haiku-4-5-20251001" if enabled else DEFAULT_MODEL)


def test_routed_extractor_trusts_an_explicit_none(monkeypatch):
    calls = []
    monkeypatch.setattr("connectors.llm.factory._load_ai_config_or_none", lambda: calls.append(1) or {"model": "x"})
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-0000000000000000000000")
    create_routed_extractor("builder", ai_config=None)
    assert calls == []


def test_routed_extractor_keeps_a_missing_model_unset():
    ai = {"provider": "google", "api_key": "x"}
    with (
        patch("connectors.llm.routing.routing_enabled", return_value=False),
        patch("connectors.llm.factory.runtime_enabled", return_value=True),
    ):
        with pytest.raises(ValueError) as expected:
            create_extractor_from_env_or_config(ai)
        with pytest.raises(ValueError) as routed:
            create_routed_extractor("session_analysis", ai_config=ai)
    assert str(routed.value) == str(expected.value)
    assert "ai.model is required" in str(routed.value)


def test_cascade_call_keeps_purpose():
    first = _Recorder(raises=LLMFormatError("bad"))
    second = _Recorder()
    labelled = LabelledExtractor(
        CascadeExtractor(first, second), RouteDecision("a", "b", "route:x"), "verification", "memory_check_grade"
    )
    labelled.extract_json("p", 10, {}, "s")
    assert [c.purpose for c in first.seen + second.seen] == ["memory_check_grade", "memory_check_grade"]


def test_route_source_reaches_the_span():
    assert LlmCallContext(route_source="route:x").span_attributes()["agnes.route_source"] == "route:x"


def test_fallbacks_resolve_in_order_without_the_route_model():
    cfg = {
        "routes": {"builder": "light"},
        "fallbacks": {"builder": "standard, light, gemini-2.5-flash, standard"},
        "tiers": {"light": "claude-haiku-5-5", "standard": "claude-sonnet-5-5"},
    }
    d = resolve_route("builder", "agent_builder_turn", ai_config=cfg, enabled=True)
    assert d.fallback_models == ("claude-sonnet-5-5", "gemini-2.5-flash")
    assert resolve_route("builder", ai_config=cfg, enabled=False).fallback_models == ()
    assert resolve_route("builder", ai_config=cfg, agent_model="claude-opus-5-5", enabled=True).fallback_models == ()
    assert resolve_route("builder", ai_config={**cfg, "routes": {}}, enabled=True).fallback_models == ()


def test_a_failed_cascade_call_falls_back(monkeypatch):
    answers = {"m-light": LLMFormatError("bad"), "m-heavy": LLMUpstreamError("500"), "m-spare": {"ok": True}}
    seen = []

    class Hop:
        def __init__(self, model):
            self._model = model

        def extract_json(self, *args, **kwargs):
            seen.append((self._model, current_llm_context().route_hop))
            answer = answers[self._model]
            if isinstance(answer, Exception):
                raise answer
            return answer

    monkeypatch.setattr(
        "connectors.llm.factory.create_extractor_from_env_or_config", lambda settings, model=None: Hop(model)
    )
    ai = {
        "provider": "anthropic",
        "routes": {"builder": "m-light"},
        "cascades": {"builder": "m-heavy"},
        "fallbacks": {"builder": "m-spare"},
    }
    with patch("connectors.llm.routing.routing_enabled", return_value=True):
        routed = create_routed_extractor("builder", purpose="agent_builder_turn", ai_config=ai)
    assert routed.extract_json("p", 10, {}, "s") == {"ok": True}
    assert seen == [("m-light", None), ("m-heavy", "cascade"), ("m-spare", "fallback")]
    assert routed.model == "m-spare"


_GW_AI = {
    "provider": "anthropic",
    "model": "claude-haiku-5-5",
    "providers": {
        "gw": {"provider": "openai_compat", "base_url": "https://gw.example.com/v1", "models": ["mistral-large-2"]}
    },
    "routes": {"knowledge": "mistral-large-2"},
}


def _innermost(extractor):
    while getattr(extractor, "_inner", None) is not None:
        extractor = extractor._inner
    return extractor


def _key_and_url(extractor):
    spec = getattr(extractor, "_spec", None)
    if spec is not None:
        return spec.api_key, spec.base_url
    return extractor._client.api_key, str(extractor._client.base_url).rstrip("/")


@pytest.mark.parametrize("runtime", [False, True])
def test_a_route_to_a_listed_model_builds_on_its_provider(monkeypatch, runtime):
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com")
    with (
        patch("connectors.llm.routing.routing_enabled", return_value=True),
        patch("connectors.llm.factory.runtime_enabled", return_value=runtime),
        patch("connectors.llm.factory.page_ai_key", return_value="sk-ant-instance-0000"),
        patch("connectors.llm.factory.provider_key", side_effect={"gw": "sk-gw-0000"}.get),
    ):
        routed = create_routed_extractor("knowledge", ai_config=_GW_AI)
        unrouted = create_routed_extractor("builder", ai_config=_GW_AI)
    assert (routed.decision.provider, unrouted.decision.provider) == ("gw", None)
    assert _key_and_url(_innermost(routed)) == ("sk-gw-0000", "https://gw.example.com/v1")
    assert _innermost(unrouted)._model == "claude-haiku-5-5"


def test_a_named_provider_never_takes_the_instance_key(monkeypatch):
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com")
    with (
        patch("connectors.llm.routing.routing_enabled", return_value=True),
        patch("connectors.llm.factory.page_ai_key", return_value="sk-ant-instance-0000"),
        patch("connectors.llm.factory.provider_key", return_value=""),
        pytest.raises(ValueError, match=r"ai\.providers\.gw has no key"),
    ):
        create_routed_extractor("knowledge", ai_config=_GW_AI)


def test_a_named_vertex_provider_keeps_its_own_region():
    ai = {
        "provider": "anthropic",
        "providers": {
            "eu": {
                "provider": "vertex",
                "vertex": {"project_id": "p-eu", "region": "europe-west1"},
                "models": ["claude-sonnet-5-5"],
            }
        },
        "routes": {"knowledge": "claude-sonnet-5-5"},
    }
    with (
        patch("connectors.llm.routing.routing_enabled", return_value=True),
        patch("connectors.llm.factory.runtime_enabled", return_value=False),
        patch(
            "connectors.llm.vertex_provider._configured_model_regions",
            return_value={"claude-sonnet-5-5": "us-east5"},
        ),
    ):
        routed = create_routed_extractor("knowledge", ai_config=ai)
    client = _innermost(routed)._client
    assert (client.project_id, client.region) == ("p-eu", "europe-west1")


def test_named_providers_are_inert_with_routing_off(monkeypatch):
    with (
        patch("connectors.llm.routing.routing_enabled", return_value=False),
        patch("connectors.llm.factory.page_ai_key", return_value="sk-ant-instance-0000"),
    ):
        routed = create_routed_extractor("knowledge", ai_config=_GW_AI)
    assert routed.decision.provider is None
    assert _innermost(routed)._model == "claude-haiku-5-5"


def test_a_model_listed_twice_fails_instead_of_picking_a_provider(monkeypatch):
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com")
    twice = {**_GW_AI, "providers": {**_GW_AI["providers"], "gw2": _GW_AI["providers"]["gw"]}}
    with (
        patch("connectors.llm.routing.routing_enabled", return_value=True),
        patch("connectors.llm.factory.provider_key", return_value="sk-gw-0000"),
    ):
        assert resolve_route("knowledge", ai_config=twice, enabled=True).provider is None
        with pytest.raises(ValueError, match="gw, gw2"):
            create_routed_extractor("knowledge", ai_config=twice)


def test_a_cascade_whose_provider_cannot_be_built_leaves_the_route_answering(monkeypatch):
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com")
    ai = {**_GW_AI, "routes": {"knowledge": "claude-haiku-5-5"}, "cascades": {"knowledge": "mistral-large-2"}}
    with (
        patch("connectors.llm.routing.routing_enabled", return_value=True),
        patch("connectors.llm.factory.runtime_enabled", return_value=False),
        patch("connectors.llm.factory.page_ai_key", return_value="sk-ant-instance-0000"),
        patch("connectors.llm.factory.provider_key", return_value=""),
    ):
        routed = create_routed_extractor("knowledge", ai_config=ai)
    assert routed.decision.cascade_provider == "gw"
    assert not isinstance(routed._inner, CascadeExtractor)
    assert routed._inner._model == "claude-haiku-5-5"
