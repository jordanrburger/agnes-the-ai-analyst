import pytest

from app.worker import kinds_computers_sweep as sweep
from app.worker.kinds import register_all_kinds
from app.worker.registry import JOB_KINDS


@pytest.fixture
def fake(monkeypatch):
    state = {"enabled": True, "touched": [], "sweeps": 0, "result": {}}

    def sweep_idle():
        state["sweeps"] += 1
        return state["result"]

    monkeypatch.setattr(sweep.config, "enabled", lambda: state["enabled"])
    monkeypatch.setattr(sweep.service, "sweep_idle", sweep_idle)
    monkeypatch.setattr(sweep.service, "touch", lambda computer: state["touched"].append(computer["id"]))
    return state


def test_sweep_hibernates_idle_without_sessions(fake):
    fake["result"] = {"hibernated": ["c1"], "terminated": [], "busy": [], "errors": []}
    assert sweep.run_computers_idle_sweep({}) == fake["result"]
    assert fake["sweeps"] == 1 and fake["touched"] == []


def test_sweep_skips_computer_with_live_sessions(fake):
    fake["result"] = {"hibernated": [], "terminated": [], "busy": ["c2"], "errors": []}
    sweep.run_computers_idle_sweep({})
    assert fake["touched"] == ["c2"]


def test_sweep_terminates_after_days_when_set(fake):
    fake["result"] = {"hibernated": [], "terminated": ["c3"], "busy": [], "errors": []}
    assert sweep.run_computers_idle_sweep({})["terminated"] == ["c3"]


def test_sweep_is_a_no_op_while_the_switch_is_off(fake):
    fake["enabled"] = False
    assert sweep.run_computers_idle_sweep({}) == {"skipped": "computers_disabled"}
    assert fake["sweeps"] == 0


def test_kind_is_registered_light_without_retry():
    JOB_KINDS.clear()
    try:
        register_all_kinds()
        kind = JOB_KINDS["computers-idle-sweep"]
        assert kind.lane == "light" and kind.retry_in_seconds is None
    finally:
        JOB_KINDS.clear()


def test_a_failing_touch_does_not_stop_the_busy_loop(fake, monkeypatch):
    fake["result"] = {"hibernated": [], "terminated": [], "busy": ["c1", "c2"], "errors": []}
    seen = []

    def touch(computer):
        seen.append(computer["id"])
        if computer["id"] == "c1":
            raise RuntimeError("db down")

    monkeypatch.setattr(sweep.service, "touch", touch)
    sweep.run_computers_idle_sweep({})
    assert seen == ["c1", "c2"]
