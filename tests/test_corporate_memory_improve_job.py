import pytest

from src.repository_errors import RequiresPostgresBackend


def test_skips_when_memory_is_off(monkeypatch):
    import app.worker.kinds_corporate_memory as mod

    monkeypatch.setattr(mod, "get_memory_config", lambda: None)
    assert mod.run_corporate_memory_improve({})["status"] == "skipped"


def test_skips_when_session_analysis_is_off(monkeypatch):
    import app.worker.kinds_corporate_memory as mod

    monkeypatch.setattr(mod, "get_memory_config", lambda: {"enabled": True})
    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: None)
    assert mod.run_corporate_memory_improve({}) == {"status": "skipped", "reason": "session_analysis disabled"}


def test_runs_the_agent_with_the_profile_policy(monkeypatch):
    import app.worker.kinds_corporate_memory as mod

    monkeypatch.setattr(mod, "get_memory_config", lambda: {"enabled": True})
    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: {"model": "m1"})
    monkeypatch.setattr(mod, "_require_postgres", lambda: None)
    monkeypatch.setattr(mod, "_build_extractor", lambda model: ("extractor", model))
    monkeypatch.setattr(mod, "get_memory_improvement_policy_text", lambda: "policy")
    monkeypatch.setattr(mod, "default_embedder", lambda: None)
    seen = {}

    def fake_run(extractor, *, deadline, policy, embed):
        seen.update(extractor=extractor, policy=policy, embed=embed)
        return {"created": 1, "stopped_early": False}

    monkeypatch.setattr(mod, "run_improvement", fake_run)
    assert mod.run_corporate_memory_improve({}) == {"status": "ok", "created": 1, "stopped_early": False}
    assert seen == {"extractor": ("extractor", "m1"), "policy": "policy", "embed": None}


def test_an_unusable_llm_configuration_raises(monkeypatch):
    import app.worker.kinds_corporate_memory as mod

    monkeypatch.setattr(mod, "get_memory_config", lambda: {"enabled": True})
    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: {"model": None})
    monkeypatch.setattr(mod, "_require_postgres", lambda: None)

    def boom(model):
        raise ValueError("no LLM credentials")

    monkeypatch.setattr(mod, "_build_extractor", boom)
    with pytest.raises(ValueError):
        mod.run_corporate_memory_improve({})


def test_skips_on_the_duckdb_backend(monkeypatch):
    import app.worker.kinds_corporate_memory as mod

    def refuse():
        raise RequiresPostgresBackend("corporate memory improvement")

    monkeypatch.setattr(mod, "get_memory_config", lambda: {"enabled": True})
    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: {"model": "m1"})
    monkeypatch.setattr(mod, "_require_postgres", refuse)
    assert mod.run_corporate_memory_improve({}) == {
        "status": "skipped",
        "reason": "requires the Postgres app-state backend",
    }
