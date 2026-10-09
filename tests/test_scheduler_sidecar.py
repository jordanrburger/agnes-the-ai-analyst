"""Unit tests for the env-driven JOBS builder in services.scheduler."""

import pytest


@pytest.mark.parametrize(
    ("var", "value", "job", "expected"),
    [
        pytest.param(
            "AGNES_ACL_SYNC_INTERVAL_HOURS", "2", "sharepoint-acl", "every 2h", id="acl_sync_schedule_reads_interval"
        ),
        pytest.param(
            "SCHEDULER_BQ_METADATA_REFRESH_INTERVAL",
            "7200",
            "bq-metadata-refresh",
            "every 2h",
            id="bq_metadata_env_override",
        ),
        pytest.param(
            "SCHEDULER_SEMANTIC_SOURCES_REFRESH_INTERVAL",
            "3600",
            "semantic-sources-refresh",
            "every 1h",
            id="semantic_sources_refresh_env_override",
        ),
    ],
)
def test_build_jobs_honors_interval_env_override(monkeypatch, var, value, job, expected):
    monkeypatch.setenv(var, value)
    from services.scheduler.__main__ import build_jobs

    jobs = {name: schedule for name, schedule, *_ in build_jobs()}
    assert jobs[job] == expected


@pytest.mark.parametrize("bad", [pytest.param("-1", id="negative"), pytest.param("", id="empty")])
def test_resolved_startup_grace_rejects(monkeypatch, bad):
    monkeypatch.setenv("SCHEDULER_STARTUP_GRACE_SECONDS", bad)
    from services.scheduler.__main__ import resolved_startup_grace_seconds

    with pytest.raises(ValueError):
        resolved_startup_grace_seconds()


@pytest.mark.parametrize(
    "var",
    [
        "SCHEDULER_DATA_REFRESH_INTERVAL",
        "SCHEDULER_HEALTH_CHECK_INTERVAL",
        "SCHEDULER_TICK_SECONDS",
        "SCHEDULER_SCRIPT_RUN_INTERVAL",
    ],
)
@pytest.mark.parametrize("bad", ["0", "-5", "abc", ""])
def test_build_jobs_rejects_invalid_env(monkeypatch, var, bad):
    monkeypatch.setenv(var, bad)
    from services.scheduler.__main__ import build_jobs

    with pytest.raises(ValueError):
        build_jobs()


def test_build_jobs_rejects_tick_larger_than_smallest_interval(monkeypatch):
    """Tick must be <= the smallest job interval, otherwise jobs would
    consistently miss their cadence by up to one tick."""
    monkeypatch.setenv("SCHEDULER_HEALTH_CHECK_INTERVAL", "60")
    monkeypatch.setenv("SCHEDULER_TICK_SECONDS", "120")
    from services.scheduler.__main__ import build_jobs

    with pytest.raises(ValueError, match="tick"):
        build_jobs()


def test_build_jobs_includes_semantic_auto_draft_sweep():
    """semantic-phase5 wave 2: the sweep row must POST every 55 minutes to
    the sweep endpoint, direct-synchronous shape (5-tuple, no enqueue body)."""
    from services.scheduler.__main__ import build_jobs

    target = next(j for j in build_jobs() if j[0] == "semantic-auto-draft-sweep")
    assert len(target) == 5
    name, schedule, endpoint, method, timeout_sec = target
    assert schedule == "every 55m"
    assert endpoint == "/api/admin/semantic-auto-draft-sweep"
    assert method == "POST"
    assert timeout_sec == 60


@pytest.mark.parametrize(
    "seconds,expected",
    [
        # Exact multiples of 60 → unchanged.
        (60, "every 1m"),
        (120, "every 2m"),
        (900, "every 15m"),
        # Exact multiples of 3600 → hour form.
        (3600, "every 1h"),
        (7200, "every 2h"),
        # Non-multiples of 60 must round UP (ceiling), so the job never fires
        # MORE often than the operator configured. Devin BUG_0001 on 1af2081.
        (90, "every 2m"),  # 90s asked → 120s scheduled, NOT 60s
        (150, "every 3m"),
        (61, "every 2m"),
        (3601, "every 61m"),
        # Sub-minute clamps to 1m (schedule grammar minute-grained).
        (30, "every 1m"),
        (1, "every 1m"),
    ],
)
def test_seconds_to_schedule_rounds_up_not_down(seconds, expected):
    from services.scheduler.__main__ import _seconds_to_schedule

    assert _seconds_to_schedule(seconds) == expected, (
        f"_seconds_to_schedule({seconds}) must round UP — flooring would "
        f"make jobs fire more often than the operator configured."
    )


# ── Verification-detector off-peak schedule override ──


# ── Initial Workspace Template nightly auto-sync (#622 Slice 3 PR-B) ──
# No instance.yaml on the test box → get_value returns default "".


def test_iw_sync_schedule_disabled_when_explicitly_cleared(monkeypatch):
    """Admin cleared the schedule (overlay stores ``sync_schedule: ""``):
    auto-sync is disabled and build_jobs() omits the initial-workspace job
    entirely — the documented "leave empty to disable" contract (#622 Slice 3
    PR-B review). Previously the scheduler always fell back to daily 03:30, so
    the disable path was unreachable."""
    monkeypatch.delenv("SCHEDULER_INITIAL_WORKSPACE_SCHEDULE", raising=False)
    import app.instance_config as ic

    monkeypatch.setattr(
        ic,
        "get_value",
        lambda *keys, default=None: "" if keys == ("initial_workspace", "sync_schedule") else default,
    )
    from services.scheduler.__main__ import _iw_sync_schedule, build_jobs

    assert _iw_sync_schedule() is None
    assert "initial-workspace" not in {j[0] for j in build_jobs()}


def test_iw_sync_schedule_default_when_absent_or_null(monkeypatch):
    """Key absent or YAML null → "never configured" → daily default, so
    existing instances keep auto-sync on. get_value collapses both an absent
    key and a null value to its sentinel default; only an explicit "" disables."""
    monkeypatch.delenv("SCHEDULER_INITIAL_WORKSPACE_SCHEDULE", raising=False)
    import app.instance_config as ic

    monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: default)
    from services.scheduler.__main__ import _iw_sync_schedule, build_jobs

    assert _iw_sync_schedule() == "daily 03:30"
    assert "initial-workspace" in {j[0] for j in build_jobs()}


def test_scheduler_audit_actions_include_initial_workspace_sync():
    """The /admin/activity scheduler filter must surface the nightly IW sync
    audit rows (#622 Slice 3 PR-B review — _do_sync writes these actions)."""
    from app.web.router import SCHEDULER_AUDIT_ACTIONS

    assert "initial_workspace.sync" in SCHEDULER_AUDIT_ACTIONS
    assert "initial_workspace.sync_failed" in SCHEDULER_AUDIT_ACTIONS


@pytest.mark.parametrize("good", ["daily 03:30", "every 30m", "every 6h", "daily 03:00,15:00"])
def test_is_valid_schedule_accepts_known_grammar(good):
    from src.scheduler import is_valid_schedule

    assert is_valid_schedule(good) is True


@pytest.mark.parametrize("bad", ["", "garbage", "daily 25:00", "daily 3:30", "weekly"])
def test_is_valid_schedule_rejects_bad(bad):
    from src.scheduler import is_valid_schedule

    assert is_valid_schedule(bad) is False


# ---------------------------------------------------------------------------
# Wave-2B job-queue migration (Task 6): data-refresh, marketplaces,
# session-collector, corporate-memory now enqueue via POST /api/jobs
# instead of calling their old synchronous endpoint. Every other row must
# be untouched — see docs/jobs-classification.md for the full breakdown.
# ---------------------------------------------------------------------------


class TestEnqueueMigratedJobs:
    """These rows must target /api/jobs with the documented kind + fixed
    idempotency_key body (the original four wave-2B rows, plus wave-2G
    Task 5's ``ducklake-maintenance``)."""

    def test_call_api_forwards_json_body_to_httpx_post(self, monkeypatch):
        """_call_api must actually send the enqueue body as the request's
        JSON payload, not just carry it around in the tuple."""
        from services.scheduler import __main__ as sched

        captured = {}

        class _FakeResp:
            status_code = 202
            text = ""

        def _fake_post(url, headers=None, timeout=None, json=None):
            captured["json"] = json
            return _FakeResp()

        monkeypatch.setattr(sched.httpx, "post", _fake_post)
        ok = sched._call_api("/api/jobs", "POST", 30, json_body={"kind": "data-refresh", "idempotency_key": "sync"})
        assert ok is True
        assert captured["json"] == {"kind": "data-refresh", "idempotency_key": "sync"}


# ── Document extraction sweep (TCRD-226) ──
# No instance.yaml on the test box → get_value returns default "".
