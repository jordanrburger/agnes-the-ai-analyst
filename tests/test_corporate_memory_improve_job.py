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
    monkeypatch.setattr(mod, "_build_extractor", lambda: "extractor")
    monkeypatch.setattr(mod, "get_memory_improvement_policy_text", lambda: "policy")
    monkeypatch.setattr(mod, "default_embedder", lambda: None)
    monkeypatch.setattr(mod, "_refresh_vectors", lambda: {"status": "ok", "embedded": 0})
    seen = {}

    def fake_run(extractor, *, deadline, policy, embed, direct_only=False, backlog_only=False):
        seen.update(extractor=extractor, policy=policy, embed=embed)
        return {"created": 1, "stopped_early": False}

    monkeypatch.setattr(mod, "run_improvement", fake_run)
    assert mod.run_corporate_memory_improve({}) == {
        "status": "ok",
        "created": 1,
        "stopped_early": False,
        "vectors": {"status": "ok", "embedded": 0},
        "checks": {"status": "disabled", "reason": "requires the Postgres app-state backend", "proposal_ids": []},
    }
    assert seen == {"extractor": "extractor", "policy": "policy", "embed": None}


def test_an_unusable_llm_configuration_raises(monkeypatch):
    import app.worker.kinds_corporate_memory as mod

    monkeypatch.setattr(mod, "get_memory_config", lambda: {"enabled": True})
    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: {"model": None})
    monkeypatch.setattr(mod, "_require_postgres", lambda: None)

    def boom():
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


def _ready(monkeypatch, mod, seen):
    monkeypatch.setattr(mod, "get_memory_config", lambda: {"enabled": True})
    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: {"model": "m1"})
    monkeypatch.setattr(mod, "_require_postgres", lambda: None)
    monkeypatch.setattr(mod, "_build_extractor", lambda: "extractor")
    monkeypatch.setattr(mod, "get_memory_improvement_policy_text", lambda: "policy")
    monkeypatch.setattr(mod, "default_embedder", lambda: None)

    def fake_run(extractor, *, deadline, policy, embed, direct_only=False, backlog_only=False):
        seen.update(direct_only=direct_only, deadline=deadline)
        return {"created": 1, "proposal_ids": ["prop_1"]}

    monkeypatch.setattr(mod, "run_improvement", fake_run)


@pytest.mark.parametrize(
    ("payload", "direct_only", "budget"),
    [
        pytest.param({"only": "direct"}, True, "DIRECT_TICK_BUDGET_SECONDS", id="direct"),
        pytest.param({}, False, "IMPROVE_TICK_BUDGET_SECONDS", id="scheduled"),
    ],
)
def test_the_job_runs_its_signals_on_its_own_budget(monkeypatch, payload, direct_only, budget):
    from types import SimpleNamespace

    import app.worker.kinds_corporate_memory as mod

    seen = {}
    _ready(monkeypatch, mod, seen)
    monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=lambda: 1000.0))
    out = mod.run_corporate_memory_improve(payload)
    assert seen == {"direct_only": direct_only, "deadline": 1000.0 + getattr(mod, budget)}
    assert out["status"] == "ok"


def test_the_job_hands_its_proposals_to_the_memory_check_hook(monkeypatch):
    import app.worker.kinds_corporate_memory as mod

    seen = {}
    _ready(monkeypatch, mod, seen)
    out = mod.run_corporate_memory_improve({"only": "direct"})
    assert out["checks"] == {
        "status": "disabled",
        "reason": "requires the Postgres app-state backend",
        "proposal_ids": ["prop_1"],
    }


def test_enqueue_direct_improvement_queues_one_job(monkeypatch):
    import app.worker.kinds_corporate_memory as mod

    calls = []

    class Jobs:
        def enqueue(self, kind, payload, **kw):
            calls.append((kind, payload, kw))
            return {"id": "j1"}

    monkeypatch.setattr(mod, "jobs_repo", lambda: Jobs())
    assert mod.enqueue_direct_improvement() is True
    kind, payload, kw = calls[0]
    assert (kind, payload) == ("corporate-memory-improve", {"only": "direct"})
    assert "status = 'queued'" in kw["require_sql"]
    assert kw["lock_key"] == "corporate-memory-improve:direct"


def test_enqueue_direct_improvement_never_raises(monkeypatch):
    import app.worker.kinds_corporate_memory as mod

    def boom():
        raise RuntimeError("jobs table unreachable")

    monkeypatch.setattr(mod, "jobs_repo", boom)
    assert mod.enqueue_direct_improvement() is False


def test_a_failing_check_request_never_fails_the_improve_job(monkeypatch):
    import app.worker.kinds_corporate_memory as mod

    seen = {}
    _ready(monkeypatch, mod, seen)

    def boom(proposal_ids):
        raise RuntimeError("checks unavailable")

    monkeypatch.setattr(mod, "request_memory_checks", boom)
    out = mod.run_corporate_memory_improve({"only": "direct"})
    assert out["status"] == "ok"
    assert out["checks"] == {"status": "error", "reason": "internal_error"}


def test_a_queued_fast_path_job_stops_when_the_switch_is_off_and_the_hourly_run_does_not(monkeypatch):
    import app.worker.kinds_corporate_memory as mod

    monkeypatch.setattr(mod, "get_memory_config", lambda: {"enabled": True})
    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: {"model": "m1"})
    monkeypatch.setattr(mod, "_require_postgres", lambda: None)
    monkeypatch.setattr(mod, "_build_extractor", lambda: "extractor")
    monkeypatch.setattr(mod, "get_memory_improvement_policy_text", lambda: "policy")
    monkeypatch.setattr(mod, "default_embedder", lambda: None)
    monkeypatch.setattr(mod, "switch_value", lambda name: False)
    monkeypatch.setattr(mod, "run_improvement", lambda extractor, **kwargs: {"created": 0})
    monkeypatch.setattr(
        mod, "improve_conversation", lambda *a, **k: pytest.fail("a fast-path job ran with the switch off")
    )
    fast = {"only": "conversation", "source": "analyst", "thread_id": "t1", "fast_path_turn": 2}
    assert mod.run_corporate_memory_improve(fast) == {"status": "skipped", "reason": "brain_fast_path off"}
    assert mod.run_corporate_memory_improve({})["status"] == "ok"
