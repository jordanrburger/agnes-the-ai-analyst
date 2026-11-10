import pytest

import app.api.data_apps as data_apps_api
from src.data_apps import autoscaling_run as run


class FakeRunner:
    def __init__(self, stats):
        self._stats = stats

    def stats(self, slug):
        return self._stats[slug]

    def logs(self, slug, tail=0):
        return ""


class FakeApps:
    def __init__(self, rows):
        self.rows = rows
        self.sizes = {}

    def list(self, **kwargs):
        return self.rows

    def set_size(self, slug, value):
        self.sizes[slug] = value

    def get_by_slug(self, slug):
        return next((r for r in self.rows if r["slug"] == slug), None)


class FakeDecisions:
    def __init__(self):
        self.added = []

    def history_for_app(self, app_id):
        return {
            "resizes_today": 0,
            "seconds_since_last_resize": None,
            "consecutive_pressure_runs": 0,
            "consecutive_oversized_runs": 0,
            "last_action": None,
            "last_reason": None,
            "last_signals": {},
        }

    def add(self, **kwargs):
        self.added.append(kwargs)
        return f"id{len(self.added)}"

    def update_outcome(self, decision_id, *, applied, reason):
        index = int(decision_id[2:]) - 1
        self.added[index]["applied"] = applied
        self.added[index]["reason"] = reason


class FakeInbox:
    def __init__(self):
        self.sent = []

    def add(self, **kwargs):
        self.sent.append(kwargs)
        return True


@pytest.fixture
def world(monkeypatch):
    rows = [
        {"id": "a1", "slug": "crit", "name": "Crit", "state": "running", "size": "xsmall", "criticality": 1},
        {"id": "a2", "slug": "calm", "name": "Calm", "state": "running", "size": "small", "criticality": 3},
    ]
    apps, decisions, inbox = FakeApps(rows), FakeDecisions(), FakeInbox()
    import src.repositories as repos

    monkeypatch.setattr(repos, "data_apps_repo", lambda: apps)
    monkeypatch.setattr(repos, "data_app_scaling_decisions_repo", lambda: decisions)
    monkeypatch.setattr(repos, "notifications_inbox_repo", lambda: inbox)
    monkeypatch.setattr(run, "enabled", lambda: True)

    monkeypatch.setattr(repos, "use_pg", lambda: True)
    monkeypatch.setattr(data_apps_api, "try_acquire_op_lease", lambda slug: (True, "holder"))
    monkeypatch.setattr(data_apps_api, "release_op_lease", lambda slug, holder: None)
    monkeypatch.setattr(run, "_views_7d", lambda app_id: 5)
    monkeypatch.setattr(run, "_admin_ids", lambda: ["admin-1", "admin-2"])
    monkeypatch.setattr(run, "policy", lambda: run.autoscaling.Policy())
    stats = {
        "crit": {"running": True, "oom_killed": True, "restart_count": 0, "mem_used_pct": 99.0, "cpu_used_pct": 30.0},
        "calm": {"running": True, "oom_killed": False, "restart_count": 0, "mem_used_pct": 50.0, "cpu_used_pct": 30.0},
    }
    return apps, decisions, inbox, FakeRunner(stats)


def test_dry_run_records_without_resizing_or_notifying(world, monkeypatch):
    apps, decisions, inbox, runner = world
    monkeypatch.setattr(run, "mode", lambda: run.MODE_DRY_RUN)
    result = run.run_once(runner)
    assert result["evaluated"] == 2 and result["actions"] == 1 and result["applied"] == 0
    assert apps.sizes == {}
    assert {d["app_id"]: d["action"] for d in decisions.added} == {"a1": "scale_up", "a2": "none"}
    assert inbox.sent == []


def test_notify_only_tells_every_admin_without_resizing(world, monkeypatch):
    apps, _decisions, inbox, runner = world
    monkeypatch.setattr(run, "mode", lambda: run.MODE_NOTIFY_ONLY)
    result = run.run_once(runner)
    assert result["applied"] == 0 and apps.sizes == {}
    assert len(inbox.sent) == 2
    assert "would scale up" in inbox.sent[0]["body"]


def test_a_pass_already_running_is_skipped(world, monkeypatch):
    _apps, decisions, _inbox, runner = world
    import app.api.data_apps as data_apps_api

    monkeypatch.setattr(data_apps_api, "try_acquire_op_lease", lambda slug: (False, "other"))
    assert run.run_once(runner) == {"ran": False, "reason": "already_running"}
    assert decisions.added == []


def test_one_failing_app_does_not_stop_the_pass(world, monkeypatch):
    _apps, decisions, _inbox, runner = world
    monkeypatch.setattr(run, "mode", lambda: run.MODE_DRY_RUN)
    original = runner.stats

    def flaky(slug):
        if slug == "crit":
            raise ValueError("boom")
        return original(slug)

    monkeypatch.setattr(runner, "stats", flaky)
    result = run.run_once(runner)
    assert result["evaluated"] == 1
    assert [d["app_id"] for d in decisions.added] == ["a2"]


def test_auto_applies_one_step_and_redeploys(world, monkeypatch):
    apps, decisions, _inbox, runner = world
    monkeypatch.setattr(run, "mode", lambda: run.MODE_AUTO)
    monkeypatch.setattr(run, "_apply", lambda row, target, size, crit: (apps.set_size(row["slug"], target) or True, "applied"))
    result = run.run_once(runner)
    assert result["applied"] == 1
    assert apps.sizes == {"crit": "small"}
    assert next(d for d in decisions.added if d["app_id"] == "a1")["applied"] is True


def test_disabled_does_nothing(world, monkeypatch):
    _apps, decisions, _inbox, runner = world
    monkeypatch.setattr(run, "enabled", lambda: False)
    assert run.run_once(runner) == {"ran": False, "reason": "disabled"}
    assert decisions.added == []


def test_a_failed_apply_flips_the_reserved_decision_back(world, monkeypatch):
    _apps, decisions, _inbox, runner = world
    monkeypatch.setattr(run, "mode", lambda: run.MODE_AUTO)
    monkeypatch.setattr(run, "_apply", lambda row, target, size, crit: (False, "redeploy_failed"))
    run.run_once(runner)
    crit = next(d for d in decisions.added if d["app_id"] == "a1")
    assert crit["applied"] is False
    assert crit["reason"] == "redeploy_failed"


def test_a_pending_size_change_is_not_overwritten(world):
    apps, decisions, _inbox, runner = world
    runner._stats["crit"]["mem_limit_bytes"] = 4 * 1024**3
    run.run_once(runner)
    crit = next(d for d in decisions.added if d["app_id"] == "a1")
    assert crit["action"] == "none"
    assert crit["reason"] == "size_change_pending"


def test_an_unchanged_log_tail_is_not_new_evidence():
    tail = "Traceback (most recent call last)\n" * 4
    runner = FakeRunner({"x": {"running": True, "started_at": "t"}})
    runner.logs = lambda slug, tail_=0, **kw: tail
    history = {
        "resizes_today": 0,
        "seconds_since_last_resize": None,
        "consecutive_pressure_runs": 0,
        "last_signals": {"started_at": "t", "log_fingerprint": __import__("hashlib").sha1(tail.encode()).hexdigest()},
    }
    row = {"id": "x", "slug": "x", "state": "running", "size": "small"}
    assert run._collect(row, runner, history).error_log_hits == 0


def test_an_apply_that_raises_does_not_keep_the_reservation(world, monkeypatch):
    _apps, decisions, _inbox, runner = world

    def boom(*args):
        raise RuntimeError("docker down")

    monkeypatch.setattr(run, "mode", lambda: run.MODE_AUTO)
    monkeypatch.setattr(run, "_apply", boom)
    run.run_once(runner)
    crit = next(d for d in decisions.added if d["app_id"] == "a1")
    assert crit["applied"] is False
    assert crit["reason"] == "apply_error"


def test_an_apply_that_raises_after_the_resize_keeps_the_reservation(world, monkeypatch):
    apps, decisions, _inbox, runner = world

    def late_boom(row, target, size, crit):
        apps.rows[0]["size"] = target
        raise RuntimeError("state write failed")

    monkeypatch.setattr(run, "mode", lambda: run.MODE_AUTO)
    monkeypatch.setattr(run, "_apply", late_boom)
    run.run_once(runner)
    crit = next(d for d in decisions.added if d["app_id"] == "a1")
    assert crit["applied"] is True
