from __future__ import annotations

import importlib

import pytest

from src.corporate_memory import checks


@pytest.fixture
def ready(monkeypatch):
    monkeypatch.setattr(checks, "get_memory_config", lambda: {"enabled": True, "check_daily_budget_usd": 5.0})
    monkeypatch.setattr(checks, "_require_postgres", lambda: None)


def test_eligible_proposals_are_queued_in_one_prioritised_job(ready, monkeypatch):
    rows = [{"id": "prop_1"}, {"id": "prop_2"}]
    monkeypatch.setattr(checks, "_eligible", lambda ids, config: (rows, ["prop_9"]))
    queued = []
    monkeypatch.setattr(
        checks, "_enqueue", lambda proposals: queued.append([p["id"] for p in proposals]) or {"id": "job_1"}
    )
    out = checks.request_memory_checks(["prop_2", "prop_1", "prop_9"])
    assert out == {"status": "queued", "proposal_ids": ["prop_1", "prop_2"], "skipped": ["prop_9"], "job_id": "job_1"}
    assert queued == [["prop_1", "prop_2"]]


def test_nothing_eligible_queues_nothing(ready, monkeypatch):
    monkeypatch.setattr(checks, "_eligible", lambda ids, config: ([], list(ids)))
    monkeypatch.setattr(checks, "_enqueue", lambda proposals: pytest.fail("must not enqueue"))
    assert checks.request_memory_checks(["prop_9"])["status"] == "none"


@pytest.mark.parametrize(
    ("config", "reason"),
    [(None, "corporate_memory_v2 disabled"), ({"enabled": True, "check_daily_budget_usd": 0.0}, "check budget is 0")],
)
def test_disabled_says_why(monkeypatch, config, reason):
    monkeypatch.setattr(checks, "get_memory_config", lambda: config)
    monkeypatch.setattr(checks, "_require_postgres", lambda: None)
    out = checks.request_memory_checks(["prop_1"])
    assert (out["status"], out["reason"]) == ("disabled", reason)


def test_duckdb_is_disabled_not_an_error(monkeypatch):
    from src.repository_errors import RequiresPostgresBackend

    monkeypatch.setattr(checks, "get_memory_config", lambda: {"enabled": True, "check_daily_budget_usd": 5.0})

    def no_pg():
        raise RequiresPostgresBackend("memory checks")

    monkeypatch.setattr(checks, "_require_postgres", no_pg)
    assert checks.request_memory_checks(["prop_1"])["status"] == "disabled"


def test_a_failed_enqueue_never_raises(ready, monkeypatch):
    monkeypatch.setattr(checks, "_eligible", lambda ids, config: ([{"id": i} for i in ids], []))

    def boom(proposals):
        raise RuntimeError("queue down")

    monkeypatch.setattr(checks, "_enqueue", boom)
    assert checks.request_memory_checks(["prop_1"]) == {
        "status": "error",
        "reason": "enqueue_failed",
        "proposal_ids": ["prop_1"],
    }


@pytest.mark.parametrize("stage", ["get_memory_config", "_require_postgres", "_eligible", "budget_left"])
def test_a_failure_anywhere_inside_returns_error_and_never_raises(monkeypatch, stage):
    monkeypatch.setattr(checks, "get_memory_config", lambda: {"enabled": True, "check_daily_budget_usd": 5.0})
    monkeypatch.setattr(checks, "_require_postgres", lambda: None)

    def boom(*_args, **_kwargs):
        raise RuntimeError(f"{stage} broke")

    if stage == "budget_left":
        importlib.import_module("src.corporate_memory.check_runner")
        monkeypatch.setattr("src.corporate_memory.check_budget.budget_left", boom)
        monkeypatch.setattr(
            checks,
            "_eligible",
            lambda ids, config: checks._rerun_allowed("prop_1", {"reason": "budget_exhausted"}, config, None),
        )
    else:
        monkeypatch.setattr(checks, stage, boom)
    out = checks.request_memory_checks(["prop_1"])
    assert out["status"] == "error"
    assert out["proposal_ids"] == ["prop_1"]


@pytest.mark.parametrize(
    "argument", [None, 42, [object.__new__(type("Unprintable", (), {"__str__": lambda self: 1 / 0}))]]
)
def test_an_unreadable_argument_still_returns_a_result(monkeypatch, argument):
    monkeypatch.setattr(checks, "get_memory_config", lambda: None)
    assert checks.request_memory_checks(argument) == {
        "status": "disabled",
        "reason": "corporate_memory_v2 disabled",
        "proposal_ids": [],
    }


def test_the_job_is_prioritised_and_keyed_by_request_generation(monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app.worker import kinds_memory_checks as mod

    seen = []

    class Jobs:
        def enqueue(self, kind, payload, **kw):
            seen.append((kind, payload, kw["priority"], kw["idempotency_key"]))
            return {"id": f"job_{len(seen)}", "deduped": False}

    monkeypatch.setattr(mod, "jobs_repo", lambda: Jobs())
    t0 = datetime(2026, 10, 9, 12, tzinfo=UTC)
    mod.enqueue_memory_checks([{"id": "prop_2", "updated_at": t0}, {"id": "prop_1", "updated_at": t0}])
    mod.enqueue_memory_checks([{"id": "prop_1", "updated_at": t0}, {"id": "prop_2", "updated_at": t0}])
    mod.enqueue_memory_checks(
        [{"id": "prop_1", "updated_at": t0 + timedelta(minutes=3)}, {"id": "prop_2", "updated_at": t0}]
    )
    assert seen[0][0] == "corporate-memory-check"
    assert seen[0][1] == {"proposal_ids": ["prop_1", "prop_2"]}
    assert seen[0][2] == mod.CHECK_REQUEST_PRIORITY > 0
    assert seen[0][3] == seen[1][3]
    assert seen[2][3] != seen[0][3]
