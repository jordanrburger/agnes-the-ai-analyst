from types import SimpleNamespace


def test_model_pin_wins_and_an_unpinned_session_reads_current_config(monkeypatch):
    from app import instance_config
    from app.chat import manager
    from src import repositories

    row = {"id": "agent", "model": "approved-pinned-model"}
    config = {"model": "approved-default-model"}
    monkeypatch.setattr(repositories, "agents_repo", lambda: SimpleNamespace(get_by_id=lambda _id, include_managed=False: row))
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
    monkeypatch.setattr(repositories, "agents_repo", lambda: SimpleNamespace(get_by_id=lambda _id, include_managed=False: rows.get(_id)))
    monkeypatch.setattr(instance_config, "get_value", lambda *args, **kwargs: {"model": "approved-default-model"})
    assert manager.runner_model("missing") == "approved-default-model"
    assert manager.runner_model("deleted") == "approved-default-model"
