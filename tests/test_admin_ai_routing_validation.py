from __future__ import annotations

from unittest.mock import patch

import pytest
import yaml

RUNTIME = "connectors.llm.runtime.runtime_enabled"


def _save(seeded_app, ai: dict):
    return seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"ai": ai}},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )


def _refused(seeded_app, ai: dict, code: str, field: str, *, runtime: bool = False):
    with patch(RUNTIME, return_value=runtime):
        resp = _save(seeded_app, ai)
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["error"] == code
    assert detail["field"] == field


@pytest.mark.parametrize(
    ("ai", "code", "field", "runtime"),
    [
        ({"tiers": {"medium": "x"}}, "ai_tier_unknown", "ai.tiers.medium", False),
        ({"tiers": {"haiku": "x"}}, "ai_tier_unknown", "ai.tiers.haiku", False),
        ({"routes": {"bilder": "light"}}, "ai_route_unknown_workload", "ai.routes.bilder", False),
        ({"routes": {"builder/a/b": "light"}}, "ai_route_bad_key", "ai.routes.builder/a/b", False),
        ({"routes": {"builder": " "}}, "ai_route_empty_target", "ai.routes.builder", False),
        ({"routes": {"builder": "gemini-2.5-flash"}}, "ai_route_not_claude_runtime_off", "ai.routes.builder", False),
        ({"routes": {"ocr": "gemini-2.5-flash"}}, "ai_route_claude_only_workload", "ai.routes.ocr", True),
        ({"cascades": {"builder": "heavy"}}, "ai_cascade_without_route", "ai.cascades.builder", False),
        ({"fallbacks": {"builder": "heavy"}}, "ai_fallback_without_route", "ai.fallbacks.builder", False),
        (
            {"routes": {"builder": "light"}, "fallbacks": {"builder": "standard, "}},
            "ai_route_empty_target",
            "ai.fallbacks.builder",
            False,
        ),
        (
            {"routes": {"ocr": "light"}, "fallbacks": {"ocr": "heavy, gemini-2.5-flash"}},
            "ai_route_claude_only_workload",
            "ai.fallbacks.ocr",
            True,
        ),
        (
            {"fallbacks": {"store_guardrails/llm_review_second_opinion": "heavy"}},
            "ai_route_bad_key",
            "ai.fallbacks.store_guardrails/llm_review_second_opinion",
            False,
        ),
        (
            {"provider": "openai_compat", "routes": {"builder": "light"}},
            "ai_route_tier_unset_on_gateway",
            "ai.routes.builder",
            False,
        ),
        ({"prices": {"gemini-2.5-flash": "input=0.30"}}, "ai_price_invalid", "ai.prices.gemini-2.5-flash", False),
        (
            {"prices": {"claude-haiku-5-5-20260101": "input=1 output=1"}},
            "ai_price_known_model",
            "ai.prices.claude-haiku-5-5-20260101",
            False,
        ),
    ],
)
def test_invalid_routing_config_is_refused(seeded_app, ai, code, field, runtime):
    _refused(seeded_app, ai, code, field, runtime=runtime)


def _save_routed(seeded_app, ai: dict | None, *, routing: bool = True):
    sections: dict = {"features": {"llm_model_routing_enabled": routing}}
    if ai is not None:
        sections["ai"] = ai
    return seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": sections},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )


@pytest.mark.parametrize("routing", [True, False], ids=["routing-on-refused", "routing-off-saves-until-turned-on"])
def test_a_cascade_onto_an_unpriced_model_is_refused_only_with_routing_on(seeded_app, routing):
    resp = _save_routed(
        seeded_app, {"routes": {"builder": "light"}, "cascades": {"builder": "claude-sonnet-4-5"}}, routing=routing
    )
    if not routing:
        assert resp.status_code == 200, resp.text
        turned_on = _save_routed(seeded_app, None)
        assert turned_on.status_code == 422, turned_on.text
        assert (turned_on.json()["detail"]["error"], turned_on.json()["detail"]["field"]) == (
            "ai_cascade_unpriced",
            "features.llm_model_routing_enabled",
        )
        assert _save_routed(seeded_app, {"prices": {"claude-sonnet-4-5": "input=3 output=15"}}).status_code == 200
        return
    assert resp.status_code == 422, resp.text
    assert (resp.json()["detail"]["error"], resp.json()["detail"]["field"]) == (
        "ai_cascade_unpriced",
        "ai.cascades.builder",
    )


def test_a_fallback_onto_an_unpriced_model_is_refused_with_routing_on(seeded_app):
    ai = {"routes": {"builder": "light"}, "fallbacks": {"builder": "standard, claude-sonnet-4-5"}}
    resp = _save_routed(seeded_app, ai)
    assert resp.status_code == 422, resp.text
    assert (resp.json()["detail"]["error"], resp.json()["detail"]["field"]) == (
        "ai_fallback_unpriced",
        "ai.fallbacks.builder",
    )
    priced = {**ai, "prices": {"claude-sonnet-4-5": "input=3 output=15"}}
    assert _save_routed(seeded_app, priced).status_code == 200


@pytest.mark.parametrize(
    ("removal", "field"),
    [
        pytest.param({"claude-sonnet-4-5": None}, "ai.prices.claude-sonnet-4-5", id="one-entry"),
        pytest.param(None, "ai.prices", id="whole-map"),
    ],
)
def test_a_cascade_saves_with_its_price_and_keeps_it(seeded_app, removal, field):
    ai = {
        "routes": {"builder": "light"},
        "cascades": {"builder": "claude-sonnet-4-5"},
        "prices": {"claude-sonnet-4-5": "input=3 output=15 cache_read=0.3"},
    }
    assert _save_routed(seeded_app, ai).status_code == 200
    _refused(seeded_app, {"prices": removal}, "ai_cascade_unpriced", field)


def test_non_claude_tier_behind_a_claude_only_route_is_refused(seeded_app):
    with patch(RUNTIME, return_value=True):
        assert _save(seeded_app, {"routes": {"store_guardrails": "light"}}).status_code == 200
    _refused(
        seeded_app,
        {"tiers": {"light": "gemini-2.5-flash"}},
        "ai_route_claude_only_workload",
        "ai.tiers.light",
        runtime=True,
    )


def test_gateway_tier_route_passes_once_the_tier_is_set(seeded_app):
    with patch(RUNTIME, return_value=False):
        resp = _save(
            seeded_app,
            {
                "provider": "openai_compat",
                "tiers": {"light": "gpt-4o-mini"},
                "routes": {"builder": "haiku", "chat": "gpt-4o"},
            },
        )
    assert resp.status_code == 200, resp.text


def test_valid_routing_config_saves(seeded_app):
    ai = {
        "tiers": {"light": "claude-haiku-4-5", "heavy": "claude-opus-4-5"},
        "routes": {"builder": "heavy", "chat/summary": "claude-sonnet-4-5", "ocr": "light"},
        "cascades": {"builder": "opus"},
        "fallbacks": {"builder": "standard, claude-sonnet-4-5"},
    }
    with patch(RUNTIME, return_value=False):
        resp = _save(seeded_app, ai)
    assert resp.status_code == 200, resp.text

    from app.secrets import _state_dir

    stored = yaml.safe_load((_state_dir() / "instance.yaml").read_text())["ai"]
    assert stored["tiers"] == ai["tiers"]
    assert stored["routes"] == ai["routes"]
    assert stored["cascades"] == ai["cascades"]
    assert stored["fallbacks"] == ai["fallbacks"]


@pytest.mark.parametrize(
    "workload", ["builder", "semantic_layer", "home", "knowledge", "wallet", "artifacts", "voice_summary"]
)
def test_every_call_site_workload_can_be_routed(seeded_app, workload):
    with patch(RUNTIME, return_value=False):
        resp = _save(seeded_app, {"routes": {workload: "light"}})
    assert resp.status_code == 200, resp.text


def test_unrelated_save_is_not_checked(seeded_app):
    resp = _save(seeded_app, {"model": "claude-haiku-4-5"})
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("key", ["tiers", "routes", "cascades", "fallbacks"])
def test_non_mapping_is_refused(seeded_app, key):
    code = "ai_tier_unknown" if key == "tiers" else "ai_route_bad_key"
    _refused(seeded_app, {key: ["x"]}, code, f"ai.{key}")
