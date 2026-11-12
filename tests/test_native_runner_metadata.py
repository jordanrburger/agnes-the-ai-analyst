from types import SimpleNamespace


def test_model_pin_wins_and_an_unpinned_session_reads_current_config(monkeypatch):
    from app import instance_config
    from app.chat import manager
    from src import repositories

    row = {"id": "agent", "model": "approved-pinned-model"}
    config = {"model": "approved-default-model"}
    monkeypatch.setattr(
        repositories, "agents_repo", lambda: SimpleNamespace(get_by_id=lambda _id, include_managed=False: row)
    )
    monkeypatch.setattr(instance_config, "get_value", lambda *args, **kwargs: config)
    assert manager.runner_model("agent") == "approved-pinned-model"
    assert manager.runner_model(None) == "approved-default-model"
    row["model"] = None
    config["model"] = "new-approved-default"
    assert manager.runner_model("agent") == "new-approved-default"


def test_a_missing_or_deleted_agent_row_falls_back_to_the_instance_model(monkeypatch):
    from app import instance_config
    from app.chat import manager
    from src import repositories

    rows = {"deleted": {"id": "deleted", "model": "pinned", "deleted_at": "2026-10-16T00:00:00Z"}}
    monkeypatch.setattr(
        repositories, "agents_repo", lambda: SimpleNamespace(get_by_id=lambda _id, include_managed=False: rows.get(_id))
    )
    monkeypatch.setattr(instance_config, "get_value", lambda *args, **kwargs: {"model": "approved-default-model"})
    assert manager.runner_model("missing") == "approved-default-model"
    assert manager.runner_model("deleted") == "approved-default-model"


def test_copilot_policy_revalidates_scope_and_instructions_without_changing_surface_authority(monkeypatch):
    import pytest

    from app.chat import copilot_policy, manager
    from src import repositories

    agent = {"id": "agent", "model": "claude-haiku-5-5", "instructions": "Current instructions"}
    scope = [{"item_type": "data_package", "item_id": "one"}]
    repo = SimpleNamespace(get_by_id=lambda *args, **kwargs: agent, get_scope=lambda *args: scope)
    monkeypatch.setattr(repositories, "agents_repo", lambda: repo)
    monkeypatch.setattr(manager, "_current_tool_fingerprint", lambda: "tools")
    calls = []

    def current(**arguments):
        calls.append(arguments)
        return SimpleNamespace(as_dict=lambda: {"model": arguments["pinned_model"], "reasoning_effort": "low"})

    monkeypatch.setattr(copilot_policy, "current_model_policy", current)
    first = manager.copilot_runner_policy("agent")
    assert first == manager.copilot_runner_policy("agent")
    scope[0]["item_id"] = "narrowed"
    second = manager.copilot_runner_policy("agent")
    assert second["copilot_context"] != first["copilot_context"]
    agent["instructions"] = "Changed instructions"
    assert manager.copilot_runner_policy("agent")["copilot_context"] != second["copilot_context"]
    assert manager.copilot_runner_policy("agent", surface="api") == {
        "model": "claude-haiku-5-5",
        "reasoning_effort": "low",
    }
    assert calls[-1] == {"purpose": "work", "pinned_model": "claude-haiku-5-5", "config": None}
    repo.get_scope = lambda *args: (_ for _ in ()).throw(RuntimeError("scope unavailable"))
    with pytest.raises(RuntimeError, match="scope unavailable"):
        manager.copilot_runner_policy("agent")
