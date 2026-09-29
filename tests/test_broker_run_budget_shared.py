"""Per-run budget across replicas.

Each API replica buffers its own ``llm_calls`` rows before they reach the
ledger, so ``ledger + this process's buffer`` misses every OTHER replica's
unflushed spend — a session whose completions round-robin across replicas
could overshoot its ``run_budget_usd`` by up to (replicas - 1) flush windows.
A shared per-session counter in the coordination backend (integer micro-USD,
atomic ``incr``) covers that; ``run_budget_state`` takes the larger of the two.
"""

from __future__ import annotations

import logging

import pytest

import app.api.broker_agent_policy as bap
from app.coordination.base import CoordinationUnavailable
from app.coordination.memory import MemoryCoordinationBackend


@pytest.fixture
def shared(monkeypatch):
    backend = MemoryCoordinationBackend()
    monkeypatch.setattr(bap, "coordination", lambda: backend)
    monkeypatch.setattr(bap, "use_pg", lambda: True)
    monkeypatch.setattr(
        "app.agent_execution_policy.load_effective_profile", lambda a, strict=True: {"run_budget_usd": 1.0}
    )

    class _Ledger:
        flushed = 0.0

        def session_cost_usd(self, session_id):
            return self.flushed

    ledger = _Ledger()
    monkeypatch.setattr("src.repositories.llm_calls_repo", lambda: ledger)
    return backend, ledger


def _replica(monkeypatch=None):
    # flush_size high + no timer so nothing reaches the (stubbed) ledger.
    acc = bap.UsageAccumulator(flush_size=10_000, flush_interval_s=3600)
    acc._arm_timer_if_needed = lambda: None  # type: ignore[method-assign]
    return acc


def test_another_replicas_unflushed_spend_counts(shared, monkeypatch):
    replica_a, replica_b = _replica(), _replica()
    replica_a.add_call({"session_id": "s1", "cost_usd": 1.25})
    # This process is replica B: nothing buffered locally, nothing flushed.
    monkeypatch.setattr(bap, "usage_accumulator", replica_b)
    budget, spent = bap.run_budget_state("ag", "s1")
    assert budget == 1.0
    assert spent == pytest.approx(1.25)
    assert bap.check_run_budget((budget, spent)) == "run_budget_exhausted"


def test_both_replicas_add_up_and_the_ledger_is_not_double_counted(shared, monkeypatch):
    backend, ledger = shared
    replica_a, replica_b = _replica(), _replica()
    replica_a.add_call({"session_id": "s1", "cost_usd": 0.3})
    replica_b.add_call({"session_id": "s1", "cost_usd": 0.2})
    replica_b.add_call({"session_id": "other", "cost_usd": 9.0})
    monkeypatch.setattr(bap, "usage_accumulator", replica_b)
    assert bap.run_budget_state("ag", "s1")[1] == pytest.approx(0.5)
    # After both flush, the ledger holds the same 0.5 — max(), not a sum.
    ledger.flushed = 0.5
    replica_b._call_rows.clear()
    assert bap.run_budget_state("ag", "s1")[1] == pytest.approx(0.5)


def test_the_ledger_wins_when_the_counter_is_gone(shared, monkeypatch):
    """Counter evicted / TTL'd / coordination restarted: the ledger still
    covers everything already flushed."""
    backend, ledger = shared
    ledger.flushed = 0.9
    monkeypatch.setattr(bap, "usage_accumulator", _replica())
    assert bap.run_budget_state("ag", "s1")[1] == pytest.approx(0.9)


def test_counter_carries_a_ttl_and_micro_usd(shared):
    backend, _ = shared
    _replica().add_call({"session_id": "s1", "cost_usd": 0.0000015})
    assert backend.kv_get(bap.run_spend_key("s1")) == "2"  # rounded to micro-USD
    assert backend._kv[bap.run_spend_key("s1")][1] - backend._now() == pytest.approx(bap.RUN_SPEND_TTL_S, abs=5)


def test_coordination_outage_falls_back_to_local_with_a_warning(shared, monkeypatch, caplog):
    class _Down(MemoryCoordinationBackend):
        def incr(self, *a, **k):
            raise CoordinationUnavailable("down")

        def kv_get(self, *a, **k):
            raise CoordinationUnavailable("down")

    monkeypatch.setattr(bap, "coordination", lambda: _Down())
    replica = _replica()
    with caplog.at_level(logging.WARNING, logger=bap.logger.name):
        replica.add_call({"session_id": "s1", "cost_usd": 0.4})
        monkeypatch.setattr(bap, "usage_accumulator", replica)
        assert bap.run_budget_state("ag", "s1")[1] == pytest.approx(0.4)
    assert any("run spend" in r.getMessage() for r in caplog.records)
