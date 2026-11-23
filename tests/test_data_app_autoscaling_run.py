import pytest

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
        return next(r for r in self.rows if r["slug"] == slug)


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
    import app.api.data_apps as data_apps_api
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


class FakeStatusRunner:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.calls = []

    def status(self, slug, serving=False):
        self.calls.append(serving)
        return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]


def _serving_world(monkeypatch, statuses):
    import app.api.data_apps as data_apps_api

    runner = FakeStatusRunner(statuses)
    monkeypatch.setattr(data_apps_api, "_runner", lambda: runner)
    monkeypatch.setattr(run, "_SERVING_SETTLE_S", 0.0)
    monkeypatch.setattr(run, "_SERVING_POLL_S", 0.0)
    return runner


def test_an_app_that_never_serves_after_the_resize_is_reported_down(monkeypatch):
    runner = _serving_world(monkeypatch, [{"container": "running", "ready": True, "serving": False}])
    assert run._serving_after_resize("x") is False
    assert runner.calls == [True]


def test_an_app_that_starts_serving_within_the_settle_window_passes(monkeypatch):
    _serving_world(
        monkeypatch,
        [
            {"container": "running", "ready": True, "serving": False},
            {"container": "running", "ready": True, "serving": True},
        ],
    )
    monkeypatch.setattr(run, "_SERVING_SETTLE_S", 60.0)
    assert run._serving_after_resize("x") is True


def test_a_container_that_stopped_after_ready_is_reported_down(monkeypatch):
    _serving_world(monkeypatch, [{"container": "stopped", "ready": False}])
    assert run._serving_after_resize("x") is False


def test_a_probe_that_cannot_reach_the_runner_is_reported_unverified(monkeypatch):
    import app.api.data_apps as data_apps_api

    def broken():
        raise run.RunnerUnavailable("down")

    monkeypatch.setattr(data_apps_api, "_runner", broken)
    monkeypatch.setattr(run, "_SERVING_SETTLE_S", 0.0)
    assert run._serving_after_resize("x") is None


def test_a_runner_that_fails_after_reporting_down_still_means_down(monkeypatch):
    import app.api.data_apps as data_apps_api

    answers = [{"container": "running", "serving": False}, run.RunnerUnavailable("down")]

    class Runner:
        def status(self, slug, serving=False):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

    monkeypatch.setattr(data_apps_api, "_runner", lambda: Runner())
    monkeypatch.setattr(run, "_SERVING_SETTLE_S", 0.001)
    monkeypatch.setattr(run, "_SERVING_POLL_S", 0.01)
    assert run._serving_after_resize("x") is False


def test_a_probe_that_recovers_within_the_window_passes(monkeypatch):
    import app.api.data_apps as data_apps_api

    answers = [run.RunnerUnavailable("down"), {"container": "running", "serving": True}]

    class Runner:
        def status(self, slug, serving=False):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

    monkeypatch.setattr(data_apps_api, "_runner", lambda: Runner())
    monkeypatch.setattr(run, "_SERVING_SETTLE_S", 60.0)
    monkeypatch.setattr(run, "_SERVING_POLL_S", 0.0)
    assert run._serving_after_resize("x") is True


def test_a_runner_that_does_not_report_serving_is_not_a_failure(monkeypatch):
    _serving_world(monkeypatch, [{"container": "running", "ready": True}])
    assert run._serving_after_resize("x") is True


def test_an_app_that_does_not_serve_after_the_resize_is_rolled_back(world, monkeypatch):
    apps, _decisions, _inbox, _runner = world
    import app.api.data_apps as data_apps_api

    class Repo:
        def __init__(self):
            self.sizes = []

        def get_by_slug(self, slug):
            return apps.rows[0]

        def set_size(self, slug, value):
            self.sizes.append(value)

        def set_state(self, app_id, state, message=None):
            pass

    repo = Repo()
    import src.repositories as repos

    restored = []
    monkeypatch.setattr(repos, "data_apps_repo", lambda: repo)
    monkeypatch.setattr(data_apps_api, "redeploy_current", lambda row: None)
    monkeypatch.setattr(data_apps_api, "_await_container_ready", lambda slug, budget: "ready")
    monkeypatch.setattr(data_apps_api, "_deploy_wait_seconds", lambda: 1.0)
    monkeypatch.setattr(run, "_serving_after_resize", lambda slug: False)
    monkeypatch.setattr(run, "_restore", lambda repo_, fresh, previous: restored.append(previous) or True)
    assert run._apply(apps.rows[0], "small", "xsmall", 1) == (False, "app_not_serving")
    assert restored == ["xsmall"]
    monkeypatch.setattr(run, "_restore", lambda repo_, fresh, previous: False)
    assert run._apply(apps.rows[0], "small", "xsmall", 1) == (False, "rollback_failed")


def _item(**kw):
    base = {
        "name": "Crit",
        "action": "scale_up",
        "applied": False,
        "attempted": True,
        "reason": "app_not_serving",
        "from_size": "xsmall",
        "to_size": "small",
    }
    return {**base, **kw}


def test_a_resize_that_was_put_back_says_so():
    text = run._wording(_item(), run.MODE_AUTO)
    assert "put back" in text and "app not serving" in text


def test_a_resize_that_never_ran_is_not_called_a_change():
    for reason in ("operation_in_progress", "redeploy_failed"):
        text = run._wording(_item(reason=reason), run.MODE_AUTO)
        assert "could not be scaled" in text and "put back" not in text


def test_a_failed_rollback_is_not_reported_as_put_back():
    text = run._wording(_item(reason="rollback_failed"), run.MODE_AUTO)
    assert "could not be put back" in text


def test_a_dry_run_decision_still_says_would_scale_up():
    text = run._wording(_item(attempted=False, reason="memory_pressure"), run.MODE_DRY_RUN)
    assert "would scale up" in text


def test_a_process_killed_inside_a_running_container_is_memory_pressure():
    tail = "supervisor: app terminated by SIGKILL\n"
    runner = FakeRunner({"x": {"running": True, "started_at": "t", "oom_killed": False}})
    runner.logs = lambda slug, tail_=0, **kw: tail
    history = {"resizes_today": 0, "seconds_since_last_resize": None, "consecutive_pressure_runs": 0}
    row = {"id": "x", "slug": "x", "state": "running", "size": "small"}
    signals = run._collect(row, runner, history)
    assert signals.oom_kills == 1
    assert run.autoscaling.classify(signals) == run.autoscaling.CLASS_MEMORY_PRESSURE


def test_an_unverified_resize_is_applied_and_named_in_the_notification(world, monkeypatch):
    apps, decisions, inbox, runner = world
    monkeypatch.setattr(run, "_apply", lambda *a, **k: (True, run._REASON_UNVERIFIED))
    monkeypatch.setattr(run, "mode", lambda: run.MODE_AUTO)
    run.run_once(runner)
    assert any(d["reason"] == run._REASON_UNVERIFIED and d["applied"] for d in decisions.added)
    assert inbox.sent


def _unverified_history(**kw):
    return {
        "last_reason": run._REASON_UNVERIFIED,
        "last_action": "scale_up",
        "last_from_size": "xsmall",
        "last_to_size": "small",
        **kw,
    }


class StatusRunner:
    def __init__(self, status=None, error=None):
        self._status, self._error = status, error

    def status(self, slug, serving=False):
        if self._error:
            raise self._error
        return self._status


def test_a_later_pass_puts_the_old_size_back_when_the_app_does_not_answer(monkeypatch):
    decisions = FakeDecisions()
    reverted = []
    monkeypatch.setattr(run, "_rollback_unverified", lambda row, previous, expected: reverted.append(previous) or True)
    row = {"id": "a", "slug": "x", "name": "X", "size": "small", "state": "running"}
    verified, item = run._verify_unverified_resize(
        row, StatusRunner({"container": "stopped"}), decisions, "r", run.MODE_AUTO, _unverified_history()
    )
    assert verified and reverted == ["xsmall"]
    assert item["reason"] == "app_not_serving" and item["to_size"] == "small"


def test_a_later_pass_keeps_the_size_of_an_app_that_answers_and_waits_while_the_runner_is_down(monkeypatch):
    decisions = FakeDecisions()
    row = {"id": "a", "slug": "x", "name": "X", "size": "small", "state": "running"}
    ok = run._verify_unverified_resize(
        row,
        StatusRunner({"container": "running", "serving": True}),
        decisions,
        "r",
        run.MODE_AUTO,
        _unverified_history(),
    )
    assert ok == (True, None) and decisions.added[-1]["reason"] == run._REASON_VERIFIED
    down = run._verify_unverified_resize(
        row, StatusRunner(error=run.RunnerUnavailable("down")), decisions, "r", run.MODE_AUTO, _unverified_history()
    )
    assert down == (False, None)


def test_a_retained_kill_line_is_not_counted_again_when_other_output_changes_the_tail():
    row = {"id": "x", "slug": "x", "state": "running", "size": "small"}
    runner = FakeRunner({"x": {"running": True, "started_at": "t"}})
    history = {
        "resizes_today": 0,
        "seconds_since_last_resize": None,
        "consecutive_pressure_runs": 0,
        "last_signals": {"started_at": "t", "sigkill_hits": 1, "log_fingerprint": "old"},
    }
    runner.logs = lambda slug, tail_=0, **kw: "app terminated by SIGKILL\nlater output\n"
    assert run._collect(row, runner, history).oom_kills == 0
    runner.logs = lambda slug, tail_=0, **kw: "app terminated by SIGKILL\napp terminated by SIGKILL\n"
    assert run._collect(row, runner, history).oom_kills == 1


def test_a_pending_verification_is_left_alone_outside_auto_mode():
    decisions = FakeDecisions()
    decisions.history_for_app = lambda app_id: _unverified_history(
        resizes_today=0, seconds_since_last_resize=None, consecutive_pressure_runs=0
    )
    row = {"id": "a", "slug": "x", "name": "X", "size": "small", "state": "running"}
    for current_mode in (run.MODE_DRY_RUN, run.MODE_NOTIFY_ONLY):
        assert (
            run._review_app(row, StatusRunner({"container": "stopped"}), decisions, "r", current_mode, run.policy())
            is None
        )
    assert decisions.added == []


def test_an_errored_app_with_a_pending_verification_is_still_reviewed():
    decisions = FakeDecisions()
    decisions.history_for_app = lambda app_id: _unverified_history()
    row = {"id": "a", "state": "error"}
    assert run._awaits_verification(row, decisions, run.MODE_AUTO) is True
    assert run._awaits_verification(row, decisions, run.MODE_DRY_RUN) is False
    assert run._awaits_verification({"id": "a", "state": "stopped"}, decisions, run.MODE_AUTO) is False


def test_a_resize_whose_container_never_reported_ready_is_left_unverified(world, monkeypatch):
    apps, _decisions, _inbox, _runner = world
    import app.api.data_apps as data_apps_api
    import src.repositories as repos

    class Repo:
        def get_by_slug(self, slug):
            return apps.rows[0]

        def set_size(self, slug, value):
            pass

        def set_state(self, app_id, state, message=None):
            pass

    monkeypatch.setattr(repos, "data_apps_repo", lambda: Repo())
    monkeypatch.setattr(data_apps_api, "redeploy_current", lambda row: None)
    monkeypatch.setattr(data_apps_api, "_await_container_ready", lambda slug, budget: "starting")
    monkeypatch.setattr(data_apps_api, "_deploy_wait_seconds", lambda: 1.0)
    assert run._apply(apps.rows[0], "small", "xsmall", 1) == (True, run._REASON_UNVERIFIED)


def test_a_recovered_errored_app_is_set_running_once_verified(monkeypatch):
    import app.api.data_apps as data_apps_api
    import src.repositories as repos

    states = []

    class Repo:
        def get_by_slug(self, slug):
            return {"id": "a", "slug": slug, "size": "small", "state": "error"}

        def set_state(self, app_id, state, message=None):
            states.append(state)

    monkeypatch.setattr(repos, "data_apps_repo", lambda: Repo())
    monkeypatch.setattr(data_apps_api, "try_acquire_op_lease", lambda slug: (True, "h"))
    monkeypatch.setattr(data_apps_api, "release_op_lease", lambda slug, holder: None)
    decisions = FakeDecisions()
    row = {"id": "a", "slug": "x", "name": "X", "size": "small", "state": "error"}
    ok = run._verify_unverified_resize(
        row, StatusRunner({"container": "running", "serving": True}), decisions, "r", run.MODE_AUTO, _unverified_history()
    )
    assert ok == (True, None) and states == ["running"]
