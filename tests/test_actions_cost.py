from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from scripts.ci.actions_cost import (
    LATEST_REPORT_FILE,
    PRICING_VERSION,
    JobCache,
    JobCost,
    Run,
    aggregate,
    allocate_slots,
    billable_minutes,
    iso,
    job_cost,
    pick_sample,
    run_rate,
    runner_rate,
    slack_payload,
    stored_previous,
    suite_minutes_summary,
)

NOW = datetime(2026, 10, 12, tzinfo=UTC)


def _run(run_id: int, conclusion: str = "success", event: str = "pull_request") -> Run:
    return Run(run_id, "CI", ".github/workflows/ci.yml", event, conclusion, 1, NOW, NOW, NOW)


def test_each_job_rounds_up_to_a_whole_minute_and_skipped_costs_nothing():
    assert billable_minutes("2026-10-12T00:00:00Z", "2026-10-12T00:00:01Z", "success") == 1
    assert billable_minutes("2026-10-12T00:00:00Z", "2026-10-12T00:01:00Z", "success") == 1
    assert billable_minutes("2026-10-12T00:00:00Z", "2026-10-12T00:01:01Z", "success") == 2
    assert billable_minutes("2026-10-12T00:00:00Z", "2026-10-12T00:00:00Z", "skipped") == 0
    assert billable_minutes(None, None, "cancelled") == 0


def test_runner_rate_follows_the_labels():
    assert runner_rate(["ubuntu-latest"]) == 0.006
    assert runner_rate(["macos-latest"]) == 0.062
    assert runner_rate(["ubuntu-latest-4-cores"]) == 0.012
    assert runner_rate(["self-hosted", "linux"]) == 0.0
    job = {
        "name": "t",
        "started_at": "2026-10-12T00:00:00Z",
        "completed_at": "2026-10-12T00:10:30Z",
        "labels": ["macos-14"],
    }
    assert job_cost(job).dollars == 11 * 0.062
    arc = job_cost({**job, "labels": ["agnes-ci-4gb-1cpu"], "runner_group_name": "Default"})
    assert (arc.dollars, arc.minutes, arc.self_hosted) == (0.0, 11, True)
    queued = job_cost({**job, "labels": ["agnes-ci-4gb-1cpu"]})
    assert queued.self_hosted and queued.dollars == 0.0
    hosted = job_cost({**job, "labels": ["ubuntu-latest"], "runner_group_name": "GitHub Actions"})
    assert (hosted.dollars, hosted.self_hosted) == (11 * 0.006, False)
    xcode = job_cost({**job, "labels": ["xcode-27"], "runner_group_name": "GitHub Actions"})
    assert (xcode.dollars, xcode.self_hosted) == (11 * 0.062, False)
    assert not job_cost({**job, "labels": ["xcode-27"]}).self_hosted


def test_run_rate_scales_the_window_to_thirty_days():
    assert run_rate(700.0, 7) == 3000.0


def test_sampling_extrapolates_each_stratum_to_its_full_size(tmp_path):
    runs = [_run(i) for i in range(100)]
    kept, weights, unsampled = pick_sample(runs, JobCache(tmp_path), budget=20)
    assert len(kept) == 20
    assert unsampled == 0
    assert weights[runs[0].stratum] == 5.0
    jobs = {run.id: [JobCost("t", 2, 0.006)] for run in kept}
    agg = aggregate(kept, jobs, weights, set())
    assert agg.sampled
    assert round(agg.minutes) == 200
    assert round(agg.dollars, 2) == 1.2


def test_slots_a_small_stratum_cannot_use_go_to_the_others(tmp_path):
    slow = Run(1, "CI", ".github/workflows/ci.yml", "slow", "success", 1, NOW, NOW, NOW + timedelta(minutes=10000))
    runs = [slow] + [_run(i, event="fast") for i in range(2, 12)]
    kept, _, unsampled = pick_sample(runs, JobCache(tmp_path), budget=5)
    assert len(kept) == 5
    assert unsampled == 0
    assert {run.event for run in kept} == {"slow", "fast"}


def test_remainders_go_to_the_largest_unrounded_share_in_a_stable_order():
    sizes = {("a", "e", "x"): 45.0, ("b", "e", "x"): 55.0}
    caps = {("a", "e", "x"): 45, ("b", "e", "x"): 55}
    assert allocate_slots(sizes, caps, 2) == {("a", "e", "x"): 1, ("b", "e", "x"): 1}
    tied = {(str(i), "e", "x"): 10.0 for i in range(10)}
    tied_caps = {key: 10 for key in tied}
    granted = allocate_slots(tied, tied_caps, 4)
    assert [key[0] for key in granted if granted[key]] == ["0", "1", "2", "3"]


def test_cached_runs_cost_no_requests_and_keep_full_weight(tmp_path):
    cache = JobCache(tmp_path)
    runs = [_run(i) for i in range(50)]
    for run in runs[:25]:
        cache.put(run.id, 1, [JobCost("t", 1, 0.006)])
    kept, weights, _ = pick_sample(runs, cache, budget=5)
    cached_ids = {run.id for run in runs[:25]}
    assert cached_ids <= {run.id for run in kept}
    assert len(kept) - 25 == 5
    assert weights[runs[0].stratum] == 5.0


def test_figures_priced_under_older_rules_are_recomputed(tmp_path):
    (tmp_path / "1-1.json").write_text('[["t", 10, 0.006, false]]', encoding="utf-8")
    assert JobCache(tmp_path).get(1, 1) is None
    stored = {"ended": iso(NOW), "days": 1, "dollars": 9.0, "runs": 1, "merged_prs": 1, "quality": {}, "sampled": False}
    path = tmp_path / LATEST_REPORT_FILE.format(days=1)
    path.write_text(json.dumps(stored), encoding="utf-8")
    assert stored_previous(tmp_path, 1, NOW) is None
    path.write_text(json.dumps({**stored, "pricing_version": PRICING_VERSION}), encoding="utf-8")
    assert stored_previous(tmp_path, 1, NOW)["dollars"] == 9.0


def test_slack_message_is_red_over_budget_and_withheld_details_drop_job_names():
    quality = {
        "queue_pass_rate": 0.9,
        "queue_decided": 10,
        "queue_wall_median_min": 18.0,
        "queue_wall_p90_min": 20.0,
        "nightly_green": 6,
        "nightly_runs": 7,
        "rerun_runs": 2,
        "rerun_green": 1,
    }
    report = {
        "days": 7,
        "started": "2026-10-05T00:00:00Z",
        "ended": "2026-10-12T00:00:00Z",
        "budget_usd": 3000,
        "dollars": 1000.0,
        "run_rate_usd": 4285.7,
        "previous_dollars": 500.0,
        "previous_run_rate_usd": 2142.9,
        "change_pct": 100.0,
        "over_budget": True,
        "top_jobs": [["CI / test-pg", 5000, 310.0]],
        "quality": quality,
        "previous_quality": quality,
        "sampled": False,
        "notes": ["3 runs could not be read from the API and were left out"],
    }
    shown = slack_payload(report, green="#2EB67D", red="#E01E5A", max_drivers=5)
    assert shown["attachments"][0]["color"] == "#E01E5A"
    assert "CI / test-pg" in str(shown)
    assert "3 runs could not be read" in str(shown)
    report["over_budget"] = False
    withheld = slack_payload(report, green="#2EB67D", red="#E01E5A", max_drivers=5, withhold_details=True)
    assert withheld["attachments"][0]["color"] == "#2EB67D"
    assert "CI / test-pg" not in str(withheld)


def test_test_minutes_split_by_event_and_count_only_the_declared_test_jobs():
    def run(run_id: int, event: str, branch: str = "") -> Run:
        return Run(run_id, "CI", ".github/workflows/ci.yml", event, "success", 1, NOW, NOW, NOW, branch)

    runs = [
        run(1, "pull_request"),
        run(2, "merge_group"),
        run(3, "push", "main"),
        run(4, "push", "feature/x"),
        run(6, "workflow_dispatch", "main"),
        Run(5, "Other", ".github/workflows/other.yml", "pull_request", "success", 1, NOW, NOW, NOW),
    ]
    jobs = {
        1: [JobCost("test-shard (1)", 10, 0.006), JobCost("test-pg (2)", 5, 0.006), JobCost("ruff", 3, 0.006)],
        2: [JobCost("test-shard (1)", 20, 0.006), JobCost("Web unit tests (shard 1/3)", 4, 0.006)],
        3: [JobCost("test-pg (1)", 7, 0.006)],
        4: [JobCost("test-pg (1)", 9, 0.006)],
        5: [JobCost("test-shard (1)", 50, 0.006)],
        6: [JobCost("test-shard (1)", 3, 0.006)],
    }
    agg = aggregate(runs, jobs, {}, set())
    summary = suite_minutes_summary(agg, runs, 2)
    assert summary["minutes"] == {"pr": 15, "merge_queue": 24, "post_merge": 10, "total": 49}
    assert summary["runs"] == {"pr": 1, "merge_queue": 1, "post_merge": 2}
    assert summary["runs_counted_exactly"] == summary["runs"]
    assert summary["per_merged_pr"]["total"] == 24.5
    assert suite_minutes_summary(agg, runs, None)["per_merged_pr"]["total"] is None
