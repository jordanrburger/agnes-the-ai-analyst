import pytest

from app.chat.copilot_policy import select_model_policy


@pytest.mark.parametrize("invalid", [False, "0.1", 0, -0.1, float("inf"), float("nan"), 10**1000])
def test_background_budget_reads_live_overlay_and_refuses_invalid_limits(monkeypatch, invalid):
    from app.chat.copilot_background_policy import background_run_budget_usd

    settings = {}
    monkeypatch.setattr("app.instance_config.get_value", lambda *args, **kwargs: settings)
    assert background_run_budget_usd() == 0.25
    settings["background_run_budget_usd"] = 0.17
    assert background_run_budget_usd() == 0.17
    settings["background_run_budget_usd"] = invalid
    with pytest.raises((ValueError, TypeError)):
        background_run_budget_usd()


def test_background_model_and_time_limit_read_live_overlay_and_refuse_invalid_values(monkeypatch):
    from app.chat.copilot_background_policy import background_run_model, background_run_time_limit_seconds

    settings = {}
    monkeypatch.setattr("app.instance_config.get_value", lambda *args, **kwargs: settings)
    assert (background_run_model(), background_run_time_limit_seconds()) == ("claude-opus-5-5", 600)
    settings.update(background_run_model="claude-sonnet-5-5", background_run_time_limit_seconds=120)
    assert (background_run_model(), background_run_time_limit_seconds()) == ("claude-sonnet-5-5", 120)
    for key, invalid in (
        ("background_run_model", "gpt-5"),
        ("background_run_time_limit_seconds", 59),
        ("background_run_time_limit_seconds", 3601),
        ("background_run_time_limit_seconds", True),
    ):
        current = dict(settings)
        settings[key] = invalid
        with pytest.raises((ValueError, TypeError)):
            background_run_model() if key == "background_run_model" else background_run_time_limit_seconds()
        settings.clear()
        settings.update(current)


def test_model_policy_uses_explicit_workload_and_preserves_an_agent_pin():
    settings = {
        "conversation": {"model": "claude-sonnet-5-5", "reasoning_effort": "low"},
        "work": {"model": "claude-opus-5-5", "reasoning_effort": "high"},
    }
    assert select_model_policy(settings, purpose="conversation").as_dict() == {
        "model": "claude-sonnet-5-5",
        "reasoning_effort": "low",
    }
    assert select_model_policy(settings, purpose="work").as_dict() == {
        "model": "claude-opus-5-5",
        "reasoning_effort": "high",
    }
    assert select_model_policy(settings, purpose="conversation", pinned_model="claude-opus-5-5").as_dict() == {
        "model": "claude-opus-5-5",
        "reasoning_effort": "high",
    }
    settings["conversation"]["model"] = "claude-haiku-5-5"
    assert select_model_policy(settings, purpose="conversation").model == "claude-haiku-5-5"


@pytest.mark.parametrize(
    "settings,purpose,pinned_model",
    [
        ({"conversation": {"model": "unauthorized-model"}}, "conversation", None),
        ({"work": {"reasoning_effort": "unknown"}}, "work", None),
        ({}, "unregistered-workload", None),
        ({}, "conversation", "claude-opus-4-6"),
        ({"conversation": []}, "conversation", None),
    ],
)
def test_model_policy_refuses_unsupported_provider_models_and_invalid_policy(settings, purpose, pinned_model):
    with pytest.raises((ValueError, TypeError)):
        select_model_policy(settings, purpose=purpose, pinned_model=pinned_model)


def test_model_policy_uses_bounded_defaults_for_empty_settings():
    assert select_model_policy({}, purpose="conversation").as_dict() == {
        "model": "claude-sonnet-5-5",
        "reasoning_effort": "low",
    }
    assert select_model_policy({}, purpose="work").as_dict() == {
        "model": "claude-opus-5-5",
        "reasoning_effort": "high",
    }


def test_routing_policy_validates_tiers_and_change_bound():
    from app.chat.copilot_policy import select_routing_policy

    policy = select_routing_policy({})
    assert policy.max_changes == 8
    assert policy.tiers["light"].as_dict() == {"model": "claude-haiku-5-5", "reasoning_effort": "low"}
    assert policy.tiers["standard"].reasoning_effort == "medium"
    assert policy.tiers["heavy"].model == "claude-opus-5-5"
    configured = select_routing_policy({"max_changes": 2, "light": {"model": "claude-sonnet-5-5"}})
    assert configured.max_changes == 2
    assert configured.tiers["light"].model == "claude-sonnet-5-5"
    for bad in ({"max_changes": True}, {"max_changes": 0}, {"max_changes": 33}, {"heavy": {"model": "other"}}):
        with pytest.raises((ValueError, TypeError)):
            select_routing_policy(bad)


def test_fast_conversation_preserves_native_history_and_refuses_untested_directives():
    import copy
    import json

    from fastapi import HTTPException

    from app.chat.copilot_routing import select_fast_body

    original = {
        "model": "claude-haiku-5-5",
        "thinking": {
            "type": "adaptive",
            "display": "summarized",
            "block_binding": {"prefix_mismatch_behavior": "drop_block"},
        },
        "output_config": {"effort": "low"},
        "temperature": 1,
        "max_tokens": 128000,
        "system": [{"type": "text", "text": "system"}],
        "tools": [{"name": "lookup", "input_schema": {"type": "object"}}],
        "messages": [
            {"role": "assistant", "content": [{"type": "tool_use", "id": "real-id", "name": "lookup", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "real-id", "content": "37"}]},
        ],
    }
    selected = json.loads(select_fast_body(json.dumps(original).encode()))
    assert selected == {**original, "thinking": {"type": "disabled"}}
    for discriminator in ([], {}, "thinking", "redacted_thinking", "record"):
        body = copy.deepcopy(original)
        body["messages"][0]["content"][0]["input"] = {
            "payload": {"type": discriminator, "content": [{"type": "thinking", "data": "opaque tool argument"}]}
        }
        body["messages"][1]["content"][0]["content"] = [{"type": "text", "text": "37"}]
        selected = json.loads(select_fast_body(json.dumps(body).encode()))
        assert selected == {**body, "thinking": {"type": "disabled"}}
    changes = [
        {"thinking": {"type": "adaptive", "display": "omitted"}},
        {"thinking": {"type": "adaptive", "budget_tokens": 100}},
        {"thinking": {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "error"}}},
        {"model": "claude-opus-5-5"},
        {"output_config": {"effort": "high"}},
        {"messages": [{"role": "user", "content": "hi", "output_config": {"effort": "high"}}]},
        {"messages": [{"role": "assistant", "content": [{"type": "thinking", "signature": "signed"}]}]},
        {"messages": [{"role": "assistant", "content": [{"type": "redacted_thinking", "data": "opaque"}]}]},
        {"messages": [{"role": "assistant", "content": [{"type": []}]}]},
        {"messages": [{"role": "assistant", "content": [{"type": {}}]}]},
        {"messages": [{"role": "assistant", "content": [{}]}]},
        {"messages": [{"role": "assistant", "content": ["malformed block"]}]},
        {"messages": [{"role": "assistant", "content": {"type": "text", "text": "malformed content"}}]},
        {
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "real-id", "content": [{"type": "thinking"}]}],
                }
            ]
        },
        {
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "real-id", "content": [{"type": []}]}],
                }
            ]
        },
    ]
    for change in changes:
        body = {**copy.deepcopy(original), **change}
        with pytest.raises(HTTPException) as refused:
            select_fast_body(json.dumps(body).encode())
        assert refused.value.status_code == 400
        assert refused.value.detail == {"code": "copilot_fast_body_invalid"}
