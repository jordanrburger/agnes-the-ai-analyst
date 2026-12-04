from __future__ import annotations

import json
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


_GW = {"provider": "openai_compat", "base_url": "https://gw.example.com/v1", "models": ["mistral-large-2"]}


def _save_flags(seeded_app, ai: dict, **flags):
    return seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"ai": ai}, **flags},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )


def test_a_new_provider_saves_only_once_acknowledged(seeded_app, monkeypatch):
    from src.repositories import audit_repo

    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com,other.example.com")
    asked = _save_flags(seeded_app, {"providers": {"gw": _GW}})
    assert asked.status_code == 409, asked.text
    detail = asked.json()["detail"]
    assert (detail["error"], detail["providers"]) == (
        "ai_provider_needs_acknowledgement",
        [{"name": "gw", "subprocessor": "gw.example.com"}],
    )
    assert _save_flags(seeded_app, {"providers": {"gw": _GW}}, acknowledge_subprocessor=True).status_code == 200
    rows, _ = audit_repo().query(action="instance_config.update", limit=1)
    params = rows[0]["params"]
    assert (json.loads(params) if isinstance(params, str) else params)["subprocessors_acknowledged"] == [
        {"name": "gw", "identity": "openai_compat:gw.example.com"}
    ]
    assert _save_flags(seeded_app, {"providers": {"gw": None, "gw2": _GW}}).status_code == 200
    repointed = _save_flags(seeded_app, {"providers": {"gw2": {"base_url": "https://other.example.com/v1"}}})
    assert repointed.status_code == 409, repointed.text
    assert (
        _save_flags(
            seeded_app, {"providers": {"eu": {"provider": "anthropic", "models": ["claude-opus-5"]}}}
        ).status_code
        == 200
    )


@pytest.mark.parametrize(
    ("ai", "code", "field"),
    [
        ({"providers": {"gw": {**_GW, "api_key": "sk-x"}}}, "ai_provider_key_in_config", "ai.providers.gw.api_key"),
        (
            {"providers": {"gw": {**_GW, "base_url": "https://u:p@gw.example.com/v1"}}},
            "ai_provider_key_in_config",
            "ai.providers.gw.base_url",
        ),
        ({"providers": {"private-llm": _GW}}, "ai_provider_bad_name", "ai.providers.private-llm"),
        (
            {"providers": {"gw": {**_GW, "base_url": "https://[gateway"}}},
            "ai_provider_invalid",
            "ai.providers.gw.base_url",
        ),
        ({"providers": {"gw": _GW, "gw2": _GW}}, "ai_provider_model_duplicate", "ai.providers.gw2.models"),
        (
            {
                "providers": {"eu": {"provider": "anthropic", "models": ["claude-haiku-5-5"]}},
                "routes": {"ocr": "claude-haiku-5-5"},
            },
            "ai_provider_claude_only_workload",
            "ai.routes.ocr",
        ),
        (
            {"providers": {"gw": {**_GW, "base_url": "https://not-listed.example.com/v1"}}},
            "llm_base_url_host_not_allowed",
            "ai.providers.gw.base_url",
        ),
    ],
)
def test_an_invalid_provider_is_refused(seeded_app, monkeypatch, ai, code, field):
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com")
    _refused(seeded_app, ai, code, field)


def test_hiding_a_shared_chat_model_does_not_block_provider_edits(seeded_app, monkeypatch):
    from app.instance_config import get_value

    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com")
    model = _GW["models"][0]

    def save(sections: dict):
        return seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": sections, "acknowledge_subprocessor": True},
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
        )

    offered = {"copilot": {"choice": {"models": [model]}}}
    assert save({"ai": {"providers": {"east": _GW, "west": _GW}}, "chat": offered}).status_code == 200
    assert save({"chat": {"copilot": {"choice": {"models": []}}}}).status_code == 200

    models = [model, "qwen-small"]
    edited = save({"ai": {"providers": {"west": {"models": models}}}})
    assert edited.status_code == 200, edited.text
    assert get_value("ai", "providers", "west", "models") == models

    _refused(seeded_app, {"providers": {"zeta": _GW}}, "ai_provider_model_duplicate", "ai.providers.zeta.models")
    _refused(seeded_app, {"tiers": {"light": model}}, "ai_provider_model_duplicate", "ai.tiers.light")


def test_removing_a_provider_a_route_still_uses_is_refused(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com")
    saved = _save_flags(
        seeded_app,
        {"providers": {"gw": _GW}, "routes": {"knowledge": "mistral-large-2"}},
        acknowledge_subprocessor=True,
    )
    assert saved.status_code == 200, saved.text
    _refused(seeded_app, {"providers": {"gw": None}}, "ai_provider_model_still_routed", "ai.providers.gw")
    assert _save_flags(seeded_app, {"providers": {"gw": None}, "routes": {"knowledge": None}}).status_code == 200


def test_a_chat_gateway_needs_an_allowed_host_and_an_acknowledgement(seeded_app, monkeypatch):
    monkeypatch.delenv("LLM_DISPATCHER_URL", raising=False)
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com:4000")
    gateway = {"provider": "gateway", "gateway": {"base_url": "https://gw.example.com:4000"}}

    def save(sections: dict, **flags):
        return seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": sections, **flags},
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
        )

    keyed = save({"chat": {"llm": {**gateway, "gateway": {**gateway["gateway"], "api_key": "sk-x"}}}})
    assert (keyed.status_code, keyed.json()["detail"]["error"]) == (422, "chat_llm_gateway_key_in_config")
    elsewhere = save({"chat": {"llm": {**gateway, "gateway": {"base_url": "https://evil.example.com"}}}})
    assert (elsewhere.status_code, elsewhere.json()["detail"]["error"]) == (422, "llm_base_url_host_not_allowed")
    asked = save({"chat": {"llm": gateway}})
    assert asked.status_code == 409, asked.text
    assert asked.json()["detail"]["providers"] == [{"name": "chat.llm.gateway", "subprocessor": "gw.example.com:4000"}]
    assert save({"chat": {"llm": gateway}}, acknowledge_subprocessor=True).status_code == 200
    same_host = save({"chat": {"llm": {"gateway": {"base_url": "https://gw.example.com:4000/proxy"}}}})
    assert same_host.status_code == 200, same_host.text
    named = {"provider": "openai_compat", "base_url": "https://gw.example.com:4000/v1", "models": ["mistral-large-2"]}
    assert save({"ai": {"providers": {"gw": named}}}).status_code == 200
    on_gateway = {"chat": {"llm": {"provider": "gateway", "gateway": {"provider": "gw"}}}}
    missing = save(on_gateway)
    assert (missing.status_code, missing.json()["detail"]["error"]) == (422, "chat_llm_gateway_provider_invalid")
    both_formats = {**named, "anthropic_base_url": "https://gw.example.com:4000"}
    elsewhere = save({"ai": {"providers": {"gw": {**both_formats, "anthropic_base_url": "https://evil.example.com"}}}})
    assert (elsewhere.status_code, elsewhere.json()["detail"]["error"]) == (422, "llm_base_url_host_not_allowed")
    assert save({"ai": {"providers": {"gw": both_formats}}}).status_code == 200
    assert save(on_gateway).status_code == 200
    removed = save({"ai": {"providers": {"gw": None}}})
    assert (removed.status_code, removed.json()["detail"]["error"]) == (422, "chat_llm_gateway_provider_invalid")
    plain = {
        "provider": "anthropic",
        "models": ["claude-haiku-5-5"],
        "anthropic_base_url": "https://gw.example.com:4000",
    }
    wrong_kind = save({"ai": {"providers": {"other": plain}}})
    assert (wrong_kind.status_code, wrong_kind.json()["detail"]["error"]) == (422, "ai_provider_invalid")


def test_search_keeps_the_provider_it_uses_and_refuses_an_unsuitable_one(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gpu.example.com,gw.example.com")
    client, auth = seeded_app["client"], {"Authorization": f"Bearer {seeded_app['admin_token']}"}

    def save(sections: dict, **flags):
        return client.post("/api/admin/server-config", json={"sections": sections, **flags}, headers=auth)

    def refused(sections: dict, part: str) -> None:
        resp = save(sections, acknowledge_subprocessor=True)
        assert resp.status_code == 422, resp.text
        detail = resp.json()["detail"]
        assert (detail["error"], detail["field"]) == ("search_provider_invalid", f"search.{part}.provider")

    typed = {"url": "https://gpu.example.com/v1/embeddings", "model": "m"}
    assert save({"search": {"embeddings": typed}}).status_code == 200
    gpu = {"provider": "openai_compat", "base_url": "https://gpu.example.com/v1", "models": []}
    assert save({"ai": {"providers": {"gpu": gpu}}}, acknowledge_subprocessor=True).status_code == 200

    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com")
    refused({"search": {"reranker": {"provider": "gpu"}}}, "reranker")
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gpu.example.com,gw.example.com")
    refused({"search": {"reranker": {"provider": "nope"}}}, "reranker")
    claude = {"provider": "anthropic", "models": ["claude-opus-5"]}
    assert save({"ai": {"providers": {"eu": claude}}}, acknowledge_subprocessor=True).status_code == 200
    refused({"search": {"reranker": {"provider": "eu"}}}, "reranker")

    assert save({"search": {"embeddings": {"url": "", "provider": "gpu"}}}).status_code == 200
    refused({"ai": {"providers": {"gpu": None}}}, "embeddings")
    retyped = {"provider": "anthropic", "models": ["claude-haiku-5-5"], "base_url": None}
    refused({"ai": {"providers": {"gpu": retyped}}}, "embeddings")

    overview = client.get("/api/admin/server-config/overview", headers=auth).json()
    row = next(row for row in overview["ai_providers"] if row["id"] == "named:gpu")
    assert [use["setting"] for use in row["uses"]] == ["search.embeddings.provider"]
    assert not [row["id"] for row in overview["ai_providers"] if row["id"] == "named:eu"]
    assert not [item for item in overview["attention"] if item["id"].startswith("ai_provider_")]

    assert save({"search": {"embeddings": typed}}).status_code == 200
    assert save({"ai": {"providers": {"gpu": None}}}).status_code == 200
    refused({"search": {"embeddings": {"url": ""}}}, "embeddings")


def test_chat_follows_the_main_provider_only_behind_its_switch_and_on_claude(seeded_app, monkeypatch):
    monkeypatch.delenv("LLM_DISPATCHER_URL", raising=False)
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.example.com")
    main = {"llm": {"provider": "main"}}
    switch_on = {"features": {"ai_settings_redesign": True}}

    def refused(sections: dict) -> tuple[int, str, str]:
        resp = seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": sections},
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
        )
        detail = resp.json().get("detail") if resp.status_code != 200 else {}
        return resp.status_code, detail.get("error", ""), detail.get("field", "")

    assert refused({"chat": main, "features": {"ai_settings_redesign": False}}) == (
        422,
        "chat_main_provider_switch_off",
        "chat.llm.provider",
    )
    assert refused(
        {"chat": main, "ai": {"provider": "openai_compat", "base_url": "https://gw.example.com/v1"}, **switch_on}
    )[:2] == (
        422,
        "chat_main_provider_not_claude",
    )
    assert refused({"chat": {"llm": {"provider": "main", "auth": "workload_identity"}}, **switch_on}) == (
        422,
        "chat_main_provider_workload_identity",
        "chat.llm.auth",
    )
    monkeypatch.setenv("LLM_DISPATCHER_URL", "http://dispatcher:8600")
    assert refused({"chat": main, **switch_on})[:2] == (422, "chat_main_provider_dispatcher")
    monkeypatch.delenv("LLM_DISPATCHER_URL")
    assert refused({"chat": main, **switch_on}) == (200, "", "")
    assert refused({"features": {"ai_settings_redesign": False}}) == (
        422,
        "chat_main_provider_switch_off",
        "features.ai_settings_redesign",
    )
    assert refused({"chat": {"llm": {"auth": "api_key"}}}) == (200, "", "")
    assert refused({"ai": {"provider": "openai_compat", "base_url": "https://gw.example.com/v1"}}) == (
        422,
        "chat_main_provider_not_claude",
        "ai.provider",
    )
    off = {"features": {"ai_settings_redesign": False}}
    assert refused({"chat": {"llm": {"provider": "anthropic"}}}) == (200, "", "")
    assert refused(off) == (200, "", "")


def test_a_live_change_of_chats_provider_is_refused_when_chat_could_not_run_on_it(seeded_app, monkeypatch):
    monkeypatch.delenv("LLM_DISPATCHER_URL", raising=False)

    def saved(llm: dict) -> tuple[int, str, str]:
        resp = seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": {"chat": {"enabled": True, "llm": llm}}},
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
        )
        detail = resp.json().get("detail") if resp.status_code != 200 else {}
        return resp.status_code, detail.get("error", ""), detail.get("field", "")

    assert saved({"provider": "bedrock"}) == (422, "chat_llm_provider_invalid", "chat.llm.provider")
    assert saved({"provider": "vertex", "vertex": {"region": "global"}}) == (
        422,
        "chat_llm_vertex_unconfigured",
        "chat.llm.vertex.project_id",
    )
    vertex = {"provider": "vertex", "vertex": {"project_id": "proj-1", "region": "global"}}
    assert saved({**vertex, "auth": "workload_identity"})[:2] == (422, "chat_llm_vertex_conflict")
    assert saved(vertex) == (200, "", "")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert saved({"provider": "anthropic"}) == (422, "chat_llm_no_credential", "chat.llm.provider")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-chat-KEY")
    assert saved({"provider": "anthropic"}) == (200, "", "")
    main_vertex = {"provider": "vertex", "vertex": {"project_id": "proj-1", "region": "evil.example.com/x"}}
    resp = seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"ai": main_vertex, "chat": {"enabled": True, "llm": {"provider": "main"}}}},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert (resp.status_code, resp.json()["detail"]["error"]) == (422, "chat_llm_vertex_unconfigured")
    assert saved({"provider": "main"}) == (422, "chat_main_provider_no_key", "ai.api_key")


_ROUTER = {"provider": "openai_compat", "base_url": "https://llm.example.com/v1", "models": ["open-large"]}
_NAMED_CHAT = {
    "ai": {"providers": {"router": _ROUTER}},
    "chat": {
        "enabled": True,
        "provider": "docker",
        "harness": "copilot",
        "copilot": {"conversation": {"model": "open-large"}, "work": {"model": "open-large"}},
    },
    "features": {
        "ai_settings_redesign": True,
        "llm_model_routing_enabled": True,
        "inprocess_llm_runtime_enabled": True,
    },
}


def _with(config: dict, path: str, value) -> dict:
    out = json.loads(json.dumps(config))
    *parents, leaf = path.split(".")
    node = out
    for part in parents:
        node = node.setdefault(part, {})
    node[leaf] = value
    return out


@pytest.mark.parametrize(
    ("before", "field", "value", "key", "refused"),
    [
        pytest.param(
            _NAMED_CHAT, "chat.copilot.work.model", "claude-opus-5-5", "", "chat.copilot.work.model", id="claude"
        ),
        pytest.param(_NAMED_CHAT, "chat.harness", "claude-code", "", "chat.harness", id="engine"),
        pytest.param(
            _NAMED_CHAT,
            "chat.copilot.choice.models",
            ["open-large", "claude-sonnet-5-5"],
            "",
            "chat.copilot.choice.models",
            id="choice-lists-claude",
        ),
        pytest.param(_NAMED_CHAT, "chat.copilot.choice.models", ["open-large"], "", None, id="choice-lists-named"),
        pytest.param(_NAMED_CHAT, "chat.copilot.work.model", "claude-opus-5-5", "sk-ant", None, id="has-a-claude-key"),
        pytest.param(_NAMED_CHAT, "chat.enabled", False, "", None, id="chat-off"),
        pytest.param(
            _with(_NAMED_CHAT, "chat.copilot.work.model", "claude-opus-5-5"),
            "chat.copilot.conversation.model",
            "claude-sonnet-5-5",
            "",
            None,
            id="already-needed-claude",
        ),
    ],
)
def test_a_save_that_makes_chat_need_claude_without_one_is_refused(monkeypatch, before, field, value, key, refused):
    from fastapi import HTTPException

    from app.api.admin import _validate_chat_claude

    for var in ("AGNES_CHAT_ENABLED", "AGNES_CHAT_PROVIDER", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    if key:
        monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    try:
        _validate_chat_claude(before, _with(before, field, value))
    except HTTPException as exc:
        assert (exc.detail["error"], exc.detail["field"]) == ("chat_no_claude_provider", refused)
    else:
        assert refused is None
