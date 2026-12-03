import pytest

from app.chat.copilot_policy import select_model_policy


@pytest.mark.parametrize("invalid", [False, "0.1", 0, -0.1, float("inf"), float("nan"), 10**1000])
def test_background_budget_reads_live_overlay_and_refuses_invalid_limits(monkeypatch, invalid):
    from app.chat.copilot_background_policy import background_run_budget_usd

    settings = {}
    monkeypatch.setattr("app.instance_config.get_value", lambda *args, **kwargs: settings)
    assert background_run_budget_usd() == 1.0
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
    for pin, model in (
        ("claude-haiku-4-5-20251001", "claude-haiku-5-5"),
        ("claude-sonnet-5", "claude-sonnet-5-5"),
        ("anthropic/claude-opus-4-8", "claude-opus-5-5"),
        ("claude-fable-5-2", "claude-opus-5-5"),
    ):
        assert select_model_policy(settings, purpose="conversation", pinned_model=pin).model == model
    assert select_model_policy(settings, purpose="conversation", pinned_model="gpt-6-sol").model == "claude-haiku-5-5"


@pytest.mark.parametrize(
    "settings,purpose,pinned_model",
    [
        ({"conversation": {"model": "unauthorized-model"}}, "conversation", None),
        ({"work": {"reasoning_effort": "unknown"}}, "work", None),
        ({}, "unregistered-workload", None),
        ({"conversation": []}, "conversation", None),
    ],
)
def test_model_policy_refuses_unsupported_provider_models_and_invalid_policy(settings, purpose, pinned_model):
    with pytest.raises((ValueError, TypeError)):
        select_model_policy(settings, purpose=purpose, pinned_model=pinned_model)


def test_model_policy_uses_bounded_defaults_for_empty_settings():
    assert select_model_policy({}, purpose="conversation").as_dict() == {
        "model": "claude-opus-5-5",
        "reasoning_effort": "high",
    }
    assert select_model_policy({}, purpose="work").as_dict() == {
        "model": "claude-opus-5-5",
        "reasoning_effort": "high",
    }


def test_routing_policy_validates_tiers_and_change_bound():
    from app.chat.copilot_policy import select_routing_policy

    policy = select_routing_policy({})
    assert policy.max_changes == 8
    assert {tier: p.as_dict() for tier, p in policy.tiers.items()} == {
        tier: {"model": "claude-opus-5-5", "reasoning_effort": "high"} for tier in ("light", "standard", "heavy")
    }
    configured = select_routing_policy({"max_changes": 2, "light": {"model": "claude-sonnet-5-5"}})
    assert configured.max_changes == 2
    assert configured.tiers["light"].model == "claude-sonnet-5-5"
    for bad in ({"max_changes": True}, {"max_changes": 0}, {"max_changes": 33}, {"heavy": {"model": "other"}}):
        with pytest.raises((ValueError, TypeError)):
            select_routing_policy(bad)
