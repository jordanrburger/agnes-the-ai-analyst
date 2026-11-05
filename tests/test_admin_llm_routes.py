from __future__ import annotations

from unittest.mock import patch

import pytest

from src.observability.llm_context import LlmCallContext
from src.observability.llm_record import build_record
from tests.db_pg.conftest import (  # noqa: F401
    _pg_engine_session,
    _pg_url,
    pg_backend,
    pg_engine,
    seeded_app_both,
    state_backend,
)

PATH = "/api/admin/telemetry/llm-routes"
AI = "app.api.admin_usage._load_ai_config_or_none"
ENABLED = "app.api.admin_usage.routing_enabled"


def _h(app):
    return {"Authorization": f"Bearer {app['admin_token']}"}


def _seed(*calls, route_hop=None):
    from src.repositories import llm_calls_repo

    rows = []
    for workload, purpose, model, tokens, status, error_type, *response in calls:
        usage = {
            "input_tokens": tokens,
            "output_tokens": 10 if tokens else 0,
            "cache_read_tokens": 0,
            "cache_creation_tokens": 0,
        }
        record = build_record(
            kind="generation",
            context=LlmCallContext(workload=workload, purpose=purpose, route_hop=route_hop),
            provider="anthropic",
            upstream="anthropic",
            model_requested=model,
            model_response=response[0] if response else model,
            usage=usage,
            latency_ms=5,
            status=status,
            error_type=error_type,
        )
        rows.append(record.to_row())
    llm_calls_repo().insert_batch(rows)


def _routes(app, ai=None, enabled=True):
    with patch(AI, return_value=ai), patch(ENABLED, return_value=enabled):
        resp = app["client"].get(PATH, params={"window": "all"}, headers=_h(app))
    assert resp.status_code == 200, resp.text
    return resp.json()


def _row(body, workload, purpose):
    return next(r for r in body["routes"] if r["workload"] == workload and r["purpose"] == purpose)


def _pg_only(app):
    if app["backend"] != "pg":
        pytest.skip("llm_calls is Postgres-only")


def test_llm_routes_requires_admin(seeded_app_both):
    resp = seeded_app_both["client"].get(PATH, headers={"Authorization": f"Bearer {seeded_app_both['analyst_token']}"})
    assert resp.status_code == 403


def test_llm_routes_is_hidden_while_routing_is_off(seeded_app_both):
    _pg_only(seeded_app_both)
    with patch(ENABLED, return_value=False):
        resp = seeded_app_both["client"].get(PATH, headers=_h(seeded_app_both))
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "llm_model_routing_disabled"


def test_llm_routes_lists_seen_purposes(seeded_app_both):
    _pg_only(seeded_app_both)
    _seed(
        ("session_analysis", "session_facet", "claude-haiku-4-5", 100, "ok", None),
        ("session_analysis", "session_facet", "claude-haiku-4-5", 100, "ok", None),
        ("builder", "turn", "claude-sonnet-5", 100, "ok", None),
    )
    body = _routes(seeded_app_both)
    assert body["enabled"] is True
    assert body["tiers"].keys() == {"light", "standard", "heavy"}
    facet = _row(body, "session_analysis", "session_facet")
    assert facet["calls"] == 2
    assert facet["cost_usd"] > 0
    assert _row(body, "builder", "turn")["calls"] == 1
    assert len(body["routes"]) == 2


def test_llm_routes_counts_format_failures(seeded_app_both):
    _pg_only(seeded_app_both)
    _seed(
        ("builder", "turn", "claude-sonnet-5", 100, "error", "LLMFormatError"),
        ("builder", "turn", "claude-sonnet-5", 100, "error", "LLMTruncatedError"),
        ("builder", "turn", "claude-sonnet-5", 100, "error", "LLMRefusalError"),
        ("builder", "turn", "claude-sonnet-5", 100, "error", "LLMTimeoutError"),
        ("builder", "turn", "claude-sonnet-5", 100, "ok", None),
    )
    row = _row(_routes(seeded_app_both), "builder", "turn")
    assert row["calls"] == 5
    assert row["format_failures"] == 3


def test_llm_routes_flags_unseen_purpose(seeded_app_both):
    _pg_only(seeded_app_both)
    ai = {"routes": {"session_analysis/session_facet": "light"}}
    row = _row(_routes(seeded_app_both, ai), "session_analysis", "session_facet")
    assert row["calls"] == 0
    assert "unseen_purpose" in row["warnings"]
    assert row["source"] == "route:session_analysis/session_facet"


@pytest.mark.parametrize(
    ("model", "input_tokens", "warning"),
    [("claude-haiku-5.5", 100, "unknown_model"), ("claude-haiku-4-5", 250000, "context_window")],
)
def test_llm_routes_flags_a_bad_model(seeded_app_both, model, input_tokens, warning):
    _pg_only(seeded_app_both)
    _seed(("builder", "turn", model, input_tokens, "ok", None))
    row = _row(_routes(seeded_app_both, {"routes": {"builder/turn": model}}), "builder", "turn")
    assert row["model"] == model
    assert row["max_input_tokens"] == input_tokens
    assert warning in row["warnings"]


def test_llm_routes_flags_cascade_without_route(seeded_app_both):
    _pg_only(seeded_app_both)
    ai = {"cascades": {"builder/turn": "heavy"}}
    row = _row(_routes(seeded_app_both, ai), "builder", "turn")
    assert "cascade_without_route" in row["warnings"]


def test_llm_routes_flags_tier_unset_on_gateway(seeded_app_both):
    _pg_only(seeded_app_both)
    ai = {"provider": "openai_compat", "routes": {"builder/turn": "opus"}, "tiers": {"light": "gpt-mini"}}
    row = _row(_routes(seeded_app_both, ai), "builder", "turn")
    assert "tier_unset_on_gateway" in row["warnings"]


def test_routes_show_the_provider_and_what_it_lacks(seeded_app_both, monkeypatch):
    _pg_only(seeded_app_both)
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com")
    ai = {
        "providers": {
            "gw": {"provider": "openai_compat", "base_url": "https://gw.example.com/v1", "models": ["mistral-large-2"]},
            "eu": {"provider": "anthropic", "models": ["claude-haiku-5-5"]},
        },
        "routes": {"knowledge": "mistral-large-2"},
    }
    _seed(("auto_title", None, "claude-haiku-5-5", 100, "ok", None))
    body = _routes(seeded_app_both, ai)
    row = _row(body, "knowledge", None)
    assert (row["provider"], row["cascade_provider"]) == ("gw", None)
    assert "provider_key_missing" in row["warnings"]
    assert "provider_not_followed" in _row(body, "auto_title", None)["warnings"]
    assert body["providers"]["gw"] == {
        "provider": "openai_compat",
        "models": ["mistral-large-2"],
        "subprocessor": "gw.example.com",
        "key_set": False,
        "host_allowed": True,
    }


def test_llm_routes_lists_observed_models(seeded_app_both):
    _pg_only(seeded_app_both)
    _seed(("builder", "turn", "claude-haiku-4-5", 100, "ok", None))
    ai = {"model": "claude-sonnet-5"}
    row = _row(_routes(seeded_app_both, ai), "builder", "turn")
    assert row["model"] == "claude-sonnet-5"
    assert row["source"] == "ai.model"
    assert row["observed_models"] == ["claude-haiku-4-5"]


def test_routes_counts_escalations_and_cost_per_call(seeded_app_both):
    _pg_only(seeded_app_both)
    ai = {
        "routes": {"session_analysis/session_facets": "claude-haiku-5-5"},
        "cascades": {"session_analysis/session_facets": "claude-sonnet-5-5"},
    }
    rows = [("session_analysis", "session_facets", "claude-haiku-5-5", 10_000, "ok", None)] * 10
    rows += [("session_analysis", "session_facets", "claude-haiku-5-5", 10_000, "error", "LLMFormatError")] * 2
    rows += [("session_analysis", "session_facets", "claude-sonnet-5-5", 10_000, "ok", None)] * 2
    _seed(*rows)
    row = _row(_routes(seeded_app_both, ai=ai), "session_analysis", "session_facets")
    assert (row["ok_calls"], row["escalations"]) == (12, 2)
    assert row["escalation_rate"] == pytest.approx(2 / 12, abs=1e-6)
    assert row["cost_per_call_usd"] == pytest.approx(row["cost_usd"] / 12, abs=1e-6)
    assert row["cascade_only_cost_per_call_usd"] is not None
    assert "cascade_costs_more" not in row["warnings"]


def test_routes_count_fallbacks_apart_from_escalations(seeded_app_both):
    _pg_only(seeded_app_both)
    key = "session_analysis/session_facets"
    ai = {
        "routes": {key: "claude-haiku-5-5"},
        "cascades": {key: "claude-sonnet-5-5"},
        "fallbacks": {key: "claude-sonnet-5-5", "builder/turn": "heavy"},
    }
    rows = [("session_analysis", "session_facets", "claude-haiku-5-5", 1_000, "ok", None)] * 6
    rows += [("session_analysis", "session_facets", "claude-haiku-5-5", 0, "error", "LLMUpstreamError")]
    rows += [("session_analysis", "session_facets", "claude-haiku-5-5", 0, "error", "LLMFormatError")]
    _seed(*rows)
    _seed(("session_analysis", "session_facets", "claude-sonnet-5-5", 1_000, "ok", None), route_hop="cascade")
    _seed(("session_analysis", "session_facets", "claude-sonnet-5-5", 1_000, "ok", None), route_hop="fallback")
    body = _routes(seeded_app_both, ai=ai)
    row = _row(body, "session_analysis", "session_facets")
    assert row["fallback_models"] == ["claude-sonnet-5-5"]
    assert (row["ok_calls"], row["escalations"], row["fallbacks"]) == (8, 1, 1)
    assert row["fallback_rate"] == pytest.approx(1 / 8, abs=1e-6)
    assert "fallback_without_route" in _row(body, "builder", "turn")["warnings"]


def test_routes_without_successful_calls_has_no_ratios(seeded_app_both):
    _pg_only(seeded_app_both)
    ai = {
        "routes": {"session_analysis/session_facets": "light"},
        "cascades": {"session_analysis/session_facets": "standard"},
    }
    _seed(("session_analysis", "session_facets", "claude-haiku-5-5", 100, "error", "LLMFormatError"))
    row = _row(_routes(seeded_app_both, ai=ai), "session_analysis", "session_facets")
    assert row["ok_calls"] == 0
    assert row["escalation_rate"] is None and row["cost_per_call_usd"] is None
    assert row["cascade_only_cost_per_call_usd"] is None


def test_routes_warns_when_the_cascade_costs_more_than_its_model_alone(seeded_app_both):
    _pg_only(seeded_app_both)
    ai = {
        "routes": {"session_analysis/session_facets": "claude-sonnet-5-5"},
        "cascades": {"session_analysis/session_facets": "claude-haiku-5-5"},
    }
    rows = [("session_analysis", "session_facets", "claude-sonnet-5-5", 10_000, "error", "LLMFormatError")] * 8
    rows += [("session_analysis", "session_facets", "claude-sonnet-5-5", 10_000, "ok", None)] * 2
    rows += [("session_analysis", "session_facets", "claude-haiku-5-5", 10_000, "ok", None)] * 8
    _seed(*rows)
    row = _row(_routes(seeded_app_both, ai=ai), "session_analysis", "session_facets")
    assert row["cost_per_call_usd"] > row["cascade_only_cost_per_call_usd"]
    assert "cascade_costs_more" in row["warnings"]


def test_routes_without_a_cascade_have_no_cascade_cost(seeded_app_both):
    _pg_only(seeded_app_both)
    _seed(("builder", "turn", "claude-sonnet-5", 100, "ok", None))
    row = _row(_routes(seeded_app_both), "builder", "turn")
    assert (row["ok_calls"], row["escalations"]) == (1, 0)
    assert row["escalation_rate"] == 0
    assert row["cascade_only_cost_per_call_usd"] is None


def test_routes_without_primary_model_calls_have_no_cascade_cost(seeded_app_both):
    _pg_only(seeded_app_both)
    ai = {
        "routes": {"session_analysis/session_facets": "claude-haiku-5-5"},
        "cascades": {"session_analysis/session_facets": "claude-sonnet-5-5"},
    }
    _seed(*[("session_analysis", "session_facets", "claude-opus-5-5", 10_000, "ok", None)] * 3)
    row = _row(_routes(seeded_app_both, ai=ai), "session_analysis", "session_facets")
    assert row["ok_calls"] == 3
    assert row["cost_per_call_usd"] > 0
    assert row["cascade_only_cost_per_call_usd"] is None
    assert "cascade_costs_more" not in row["warnings"]


def test_routes_do_not_warn_when_failed_primary_calls_reported_no_usage(seeded_app_both):
    _pg_only(seeded_app_both)
    ai = {
        "routes": {"session_analysis/session_facets": "claude-haiku-5-5"},
        "cascades": {"session_analysis/session_facets": "claude-sonnet-5-5"},
    }
    rows = [("session_analysis", "session_facets", "claude-haiku-5-5", 0, "error", "LLMFormatError")] * 4
    rows += [("session_analysis", "session_facets", "claude-sonnet-5-5", 10_000, "ok", None)] * 4
    _seed(*rows)
    row = _row(_routes(seeded_app_both, ai=ai), "session_analysis", "session_facets")
    assert row["cascade_only_cost_per_call_usd"] == pytest.approx(row["cost_per_call_usd"], abs=1e-4)
    assert "cascade_costs_more" not in row["warnings"]


def test_routes_leave_an_unpriceable_cascade_without_a_cascade_cost(seeded_app_both):
    _pg_only(seeded_app_both)
    ai = {
        "routes": {"session_analysis/session_facets": "claude-haiku-5-5"},
        "cascades": {"session_analysis/session_facets": "acme-unpriced-model-x"},
    }
    rows = [("session_analysis", "session_facets", "claude-haiku-5-5", 10_000, "ok", None)] * 3
    rows += [("session_analysis", "session_facets", "acme-unpriced-model-x", 10_000, "ok", None)]
    _seed(*rows)
    row = _row(_routes(seeded_app_both, ai=ai), "session_analysis", "session_facets")
    assert row["escalations"] == 1
    assert row["cascade_only_cost_per_call_usd"] is None
    assert "cascade_costs_more" not in row["warnings"]


def test_routes_view_shows_the_legacy_model(seeded_app_both):
    _pg_only(seeded_app_both)
    _seed(("ocr", "scan_ocr", "claude-sonnet-5", 100, "ok", None))
    with patch("src.ingest.scan_ocr.legacy_default_model", return_value="claude-sonnet-5"):
        row = _row(_routes(seeded_app_both, ai={"model": "claude-haiku-5-5"}), "ocr", "scan_ocr")
    assert (row["model"], row["source"]) == ("claude-sonnet-5", "legacy")


def test_routes_view_shows_the_auto_title_default_tier(seeded_app_both):
    from connectors.llm.factory import MODEL_TIERS

    _pg_only(seeded_app_both)
    _seed(("auto_title", None, "claude-haiku-5-5", 100, "ok", None))
    row = _row(_routes(seeded_app_both, ai={"model": "claude-sonnet-5"}), "auto_title", None)
    assert (row["model"], row["source"]) == (MODEL_TIERS["haiku"], "default_tier:light")


PREVIEW = "/api/admin/telemetry/llm-routes/preview"


def _seed_mix(workload, purpose, model, batch=False, **usage):
    from src.repositories import llm_calls_repo

    tokens = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_creation_tokens": 0, **usage}
    record = build_record(
        kind="generation",
        context=LlmCallContext(workload=workload, purpose=purpose),
        provider="anthropic",
        upstream="anthropic",
        model_requested=model,
        model_response=model,
        usage=tokens,
        latency_ms=5,
        status="ok",
        error_type=None,
        batch=batch,
    )
    llm_calls_repo().insert_batch([record.to_row()])


def _configure(app, **sections):
    resp = app["client"].post("/api/admin/server-config", json={"sections": sections}, headers=_h(app))
    assert resp.status_code == 200, resp.text


def _preview(app, key, target):
    resp = app["client"].get(PREVIEW, params={"key": key, "target": target}, headers=_h(app))
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_preview_prices_the_real_mix_at_the_target_tier(seeded_app_both):
    _pg_only(seeded_app_both)
    _configure(
        seeded_app_both, features={"llm_model_routing_enabled": True}, ai={"tiers": {"light": "claude-haiku-4-5"}}
    )
    _seed(*[("session_analysis", "session_facets", "claude-sonnet-5", 50_000, "ok", None)] * 20)
    _seed(*[("session_analysis", "session_taxonomy", "claude-sonnet-5", 50_000, "ok", None)] * 5)
    _seed_mix("session_analysis", "session_facets", "claude-sonnet-5", batch=True, input_tokens=1_000_000)
    body = _preview(seeded_app_both, "session_analysis/session_facets", "light")
    assert (body["calls"], body["ok_calls"], body["target_model"]) == (21, 21, "claude-haiku-4-5")
    assert body["recorded_cost_usd"] == pytest.approx(20 * (50_000 * 2.0 + 10 * 10.0) / 1e6 + 1.0)
    assert body["estimated_cost_usd"] == pytest.approx((1_000_000 * 1.0 + 200 * 5.0) / 1e6 + 0.5)
    assert (body["no_prompt_cache"], body["unpriced"]) == (False, False)


def test_preview_prices_cached_tokens_as_input_on_a_model_without_prompt_cache(seeded_app_both):
    _pg_only(seeded_app_both)
    _configure(
        seeded_app_both,
        features={"llm_model_routing_enabled": True},
        ai={"prices": {"x-model": "input=1.00 output=1.00"}},
    )
    _seed_mix("knowledge", None, "claude-sonnet-5", input_tokens=100_000, cache_read_tokens=900_000)
    body = _preview(seeded_app_both, "knowledge", "x-model")
    assert (body["no_prompt_cache"], body["unpriced"]) == (True, False)
    assert body["cached_input_share"] == pytest.approx(0.9)
    assert body["estimated_cost_usd"] == pytest.approx(1.00, abs=1e-6)
    assert body["notes"][0].startswith("An estimate")

    from src.llm_pricing import resolve_price_key

    assert resolve_price_key("x-model") == "admin:x-model"
    _configure(seeded_app_both, features={"llm_model_routing_enabled": False})
    assert resolve_price_key("x-model") is None


def test_a_hand_edited_price_never_reprices_a_known_model(seeded_app_both):
    import yaml

    from app.secrets import _state_dir

    _pg_only(seeded_app_both)
    overlay = _state_dir() / "instance.yaml"
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text(
        yaml.safe_dump(
            {
                "features": {"llm_model_routing_enabled": True},
                "ai": {"prices": {"claude-haiku-5-5": "input=9 output=9", "broken-model": "input=?"}},
            }
        )
    )
    _seed_mix("knowledge", None, "claude-sonnet-5", input_tokens=150_000, output_tokens=1_000)
    haiku = _preview(seeded_app_both, "knowledge", "claude-haiku-5-5")
    assert haiku["estimated_cost_usd"] == pytest.approx((150_000 * 0.50 + 1_000 * 2.50) / 1e6)
    assert _preview(seeded_app_both, "knowledge", "broken-model")["unpriced"] is True


def test_preview_prices_only_the_calls_the_route_would_move(seeded_app_both):
    _pg_only(seeded_app_both)
    _configure(seeded_app_both, features={"llm_model_routing_enabled": True}, ai={"routes": {"builder/draft": "heavy"}})
    _seed_mix("builder", None, "claude-sonnet-5", input_tokens=1_000)
    _seed_mix("builder", "agent_avatar_role", "claude-sonnet-5", input_tokens=1_000_000)
    _seed_mix("builder", "draft", "claude-sonnet-5", input_tokens=1_000_000)
    _seed_mix("ocr", "scan_ocr", "claude-sonnet-5", input_tokens=1_000)
    _seed_mix("ocr", "scan_ocr_retry", "claude-sonnet-5", input_tokens=1_000)
    builder = _preview(seeded_app_both, "builder", "light")
    assert (builder["calls"], builder["tokens"]["input_tokens"]) == (1, 1_000)
    assert "Leaves out the calls of builder/agent_avatar_role, builder/draft" in " ".join(builder["notes"])
    ocr = _preview(seeded_app_both, "ocr/scan_ocr", "light")
    assert (ocr["calls"], ocr["tokens"]["input_tokens"]) == (2, 2_000)


@pytest.mark.parametrize(
    ("features", "key", "status", "code"),
    [
        pytest.param(None, "knowledge", 404, "llm_model_routing_disabled", id="routing-off"),
        pytest.param({"llm_model_routing_enabled": True}, "bilder", 422, "unknown_workload", id="unknown-workload"),
        pytest.param({"llm_model_routing_enabled": True}, "readiness", 422, "route_not_followed", id="unrouted"),
        pytest.param(
            {"llm_model_routing_enabled": True}, "chat/completion", 422, "route_not_followed", id="chat-turns"
        ),
        pytest.param(
            {"llm_model_routing_enabled": True},
            "chat/standing_instruction_capture",
            422,
            "owner_only_purpose",
            id="folded-capture",
        ),
    ],
)
def test_preview_refuses(seeded_app_both, features, key, status, code):
    _pg_only(seeded_app_both)
    if features:
        _configure(seeded_app_both, features=features)
    resp = seeded_app_both["client"].get(PREVIEW, params={"key": key, "target": "light"}, headers=_h(seeded_app_both))
    assert resp.status_code == status, resp.text
    assert resp.json()["detail"]["code"] == code


def test_routes_count_escalations_when_the_provider_reports_a_dated_model(seeded_app_both):
    _pg_only(seeded_app_both)
    ai = {
        "routes": {"session_analysis/session_facets": "claude-haiku-5-5"},
        "cascades": {"session_analysis/session_facets": "claude-sonnet-5-5"},
    }
    primary = (
        "session_analysis",
        "session_facets",
        "claude-haiku-5-5",
        10_000,
        "ok",
        None,
        "claude-haiku-5-5-20260101",
    )
    cascade = (
        "session_analysis",
        "session_facets",
        "claude-sonnet-5-5",
        10_000,
        "ok",
        None,
        "claude-sonnet-5-5-20260101",
    )
    _seed(*[primary] * 10, *[cascade] * 2)
    row = _row(_routes(seeded_app_both, ai=ai), "session_analysis", "session_facets")
    assert (row["ok_calls"], row["escalations"]) == (12, 2)
    assert row["escalation_rate"] == pytest.approx(2 / 12, abs=1e-6)
    assert row["cascade_only_cost_per_call_usd"] is not None
    assert sorted(row["observed_models"]) == ["claude-haiku-5-5-20260101", "claude-sonnet-5-5-20260101"]
