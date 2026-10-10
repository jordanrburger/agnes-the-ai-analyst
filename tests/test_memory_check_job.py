from __future__ import annotations

import time

import pytest

from src.repository_errors import RequiresPostgresBackend

MEMORY_ON = {"enabled": True, "check_runs_per_arm": 2, "check_margin": 0.5, "check_daily_budget_usd": 5.0}


@pytest.fixture
def job(monkeypatch):
    import app.worker.kinds_memory_checks as mod

    monkeypatch.setattr(mod, "get_memory_config", lambda: MEMORY_ON)
    monkeypatch.setattr("src.repositories.memory_checks_repo", lambda: object())
    return mod


@pytest.fixture
def chat_runtime(monkeypatch):
    manager, loop = object(), object()
    monkeypatch.setattr("app.chat.manager.get_current_chat_manager", lambda: manager)
    monkeypatch.setattr("app.chat.manager.get_current_chat_loop", lambda: loop)
    return manager, loop


def test_skipped_when_memory_is_off(job, monkeypatch):
    monkeypatch.setattr(job, "get_memory_config", lambda: None)
    assert job.run_corporate_memory_checks({}) == {"status": "skipped", "reason": "corporate_memory_v2 disabled"}


def test_skipped_on_duckdb(job, monkeypatch):
    def refuse():
        raise RequiresPostgresBackend("memory checks")

    monkeypatch.setattr("src.repositories.memory_checks_repo", refuse)
    assert job.run_corporate_memory_checks({}) == {
        "status": "skipped",
        "reason": "requires the Postgres app-state backend",
    }


def test_skipped_without_a_chat_runtime(job, monkeypatch):
    from app.worker.kinds_memory_checks import run_corporate_memory_checks

    monkeypatch.setattr("app.chat.manager.get_current_chat_manager", lambda: None)
    assert run_corporate_memory_checks({})["reason"] == "no chat runtime in this process"


def test_skipped_without_a_chat_loop(job, monkeypatch):
    monkeypatch.setattr("app.chat.manager.get_current_chat_manager", lambda: object())
    monkeypatch.setattr("app.chat.manager.get_current_chat_loop", lambda: None)
    assert job.run_corporate_memory_checks({}) == {"status": "skipped", "reason": "no chat runtime in this process"}


def test_a_tick_seeds_the_runner_and_runs_the_checks_on_the_chat_runtime(job, chat_runtime, monkeypatch):
    from src.corporate_memory.check_runner import Catalog

    calls = []
    seen = {}
    catalog = Catalog(tables=frozenset({"orders"}), metrics=frozenset())
    monkeypatch.setattr("app.auth.system_users.ensure_memory_check_runner_user", lambda: calls.append("seeded"))
    monkeypatch.setattr(job, "get_session_analysis_config", lambda: {"model": "m1"})
    monkeypatch.setattr("app.worker.kinds_corporate_memory._build_extractor", lambda model: ("extractor", model))
    monkeypatch.setattr(job, "_catalog", lambda: catalog)

    def fake_run_checks(**kwargs):
        calls.append("ran")
        seen.update(kwargs)
        return {"stale": 0, "resumed": 0, "claimed": 1, "finished": 1, "paused": 0}

    monkeypatch.setattr("src.corporate_memory.check_runner.run_checks", fake_run_checks)
    started = time.monotonic()
    result = job.run_corporate_memory_checks({})
    assert result == {"status": "ok", "stale": 0, "resumed": 0, "claimed": 1, "finished": 1, "paused": 0}
    assert calls == ["seeded", "ran"]
    manager, loop = chat_runtime
    assert (seen["executor"]._manager, seen["executor"]._loop) == (manager, loop)
    assert seen["extractor"] == ("extractor", "m1")
    assert seen["catalog"] is catalog
    budget = job.CHECK_TICK_BUDGET_SECONDS
    assert started + budget <= seen["deadline"] <= time.monotonic() + budget
    assert "owner" not in seen
    assert seen["proposal_ids"] is None


def test_a_requested_job_limits_the_run_to_its_proposals(job, chat_runtime, monkeypatch):
    seen = {}
    monkeypatch.setattr("app.auth.system_users.ensure_memory_check_runner_user", lambda: None)
    monkeypatch.setattr(job, "get_session_analysis_config", dict)
    monkeypatch.setattr("app.worker.kinds_corporate_memory._build_extractor", lambda model: object())
    monkeypatch.setattr(job, "_catalog", lambda: object())
    monkeypatch.setattr("src.corporate_memory.check_runner.run_checks", lambda **kwargs: seen.update(kwargs) or {})
    job.run_corporate_memory_checks({"proposal_ids": ["prop_1", "prop_2"]})
    assert seen["proposal_ids"] == ["prop_1", "prop_2"]


def test_the_catalog_lists_registered_tables_and_metrics(monkeypatch):
    from types import SimpleNamespace

    import app.worker.kinds_memory_checks as mod

    tables = SimpleNamespace(list_all=lambda: [{"id": "orders"}, {"id": None}, {"name": "unnamed"}])
    metrics = SimpleNamespace(list=lambda: [{"id": "revenue/mrr"}, {"name": "no id"}])
    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: tables)
    monkeypatch.setattr("src.repositories.metric_repo", lambda: metrics)
    catalog = mod._catalog()
    assert catalog.tables == frozenset({"orders"})
    assert catalog.metrics == frozenset({"revenue/mrr"})


@pytest.fixture
def isolated_job_kinds():
    from app.chat.manager import set_current_chat_manager
    from app.worker.registry import JOB_KINDS

    saved = dict(JOB_KINDS)
    JOB_KINDS.clear()
    set_current_chat_manager(None)
    yield JOB_KINDS
    JOB_KINDS.clear()
    JOB_KINDS.update(saved)
    set_current_chat_manager(None)


def test_the_kind_is_registered_only_where_chat_runs(isolated_job_kinds, monkeypatch):
    from app.chat.manager import set_current_chat_manager
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import LIGHT_LANE

    register_all_kinds()
    assert "corporate-memory-check" not in isolated_job_kinds
    set_current_chat_manager(object())
    register_all_kinds()
    kind = isolated_job_kinds["corporate-memory-check"]
    assert (kind.lane, kind.lease_seconds, kind.retry_in_seconds) == (LIGHT_LANE, 900, 600)
    monkeypatch.setattr("app.worker.kinds_memory_checks.run_corporate_memory_checks", lambda payload: {"got": payload})
    assert kind.handler({"probe": True}) == {"got": {"probe": True}}
