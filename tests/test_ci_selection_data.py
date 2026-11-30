from __future__ import annotations

import csv
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from scripts.ci import flakiness_score, recall_slack, shadow_recall
from scripts.ci.test_data import TABLE_COLUMNS, DirectorySource, slice_requests, window_start
from scripts.ci.test_results_upload import Storage, UploadError


def write_table(directory: Path, table: str, rows: list[dict[str, str]]) -> None:
    with (directory / f"{table}.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=TABLE_COLUMNS[table], restval="")
        writer.writerows(rows)


def result(run_id: str, test_id: str, outcome: str, **extra: str) -> dict[str, str]:
    return {
        "run_id": run_id,
        "run_attempt": "1",
        "event": "schedule",
        "head_sha": f"sha{run_id}",
        "job": "test-shard",
        "shard": "1",
        "test_id": test_id,
        "outcome": outcome,
        "passed_on_rerun": "false",
        "recorded_at": f"2999-01-01T00:00:0{run_id}Z",
        **extra,
    }


def run_row(run_id: str, attempt: str = "1", ran: str = "100") -> dict[str, str]:
    return {
        "run_id": run_id,
        "run_attempt": attempt,
        "event": "schedule",
        "head_sha": f"sha{run_id}",
        "job": "test-shard",
        "shard": "1",
        "tests_run": ran,
        "recorded_at": f"2999-01-01T00:00:0{run_id}Z",
    }


def test_flakiness_scores_reruns_and_unrelated_failures_but_not_failures_a_change_explains(tmp_path: Path) -> None:
    results = [
        result("1", "tests/test_a.py::test_rerun", "passed", passed_on_rerun="true"),
        result("2", "tests/test_a.py::test_rerun", "passed", passed_on_rerun="true"),
        result("1", "tests/test_b.py::test_unrelated", "failed"),
        result("2", "tests/test_b.py::test_unrelated", "failed"),
        result("1", "tests/test_c.py::test_explained", "failed"),
        result("1", "tests/test_a.py::test_deleted", "passed", passed_on_rerun="true"),
        result("2", "tests/test_a.py::test_deleted", "passed", passed_on_rerun="true"),
        result("1", "tests/test_pg.py::test_other_job", "passed", passed_on_rerun="true", job="test-pg"),
        result("2", "tests/test_pg.py::test_other_job", "passed", passed_on_rerun="true", job="test-pg"),
    ]
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("def test_rerun(): ...\n")
    (tmp_path / "tests" / "test_b.py").write_text("def test_unrelated(): ...\n")
    (tmp_path / "tests" / "test_pg.py").write_text("def test_other_job(): ...\n")
    write_table(tmp_path, "test_results", results)
    pg_run = {**run_row("2"), "job": "test-pg"}
    write_table(tmp_path, "test_runs", [run_row("1"), run_row("2"), run_row("3"), run_row("4", ran="0"), pg_run])
    write_table(
        tmp_path,
        "changed_files",
        [
            {"run_id": "1", "file_path": "src/other.py"},
            {"run_id": "1", "file_path": "tests/test_c.py"},
            {"run_id": "2", "file_path": "src/other.py"},
        ],
    )

    def ran(run_id: str, test_file: str, job: str = "test-shard") -> dict[str, str]:
        return {"run_id": run_id, "run_attempt": "1", "job": job, "shard": "1", "test_file": test_file}

    write_table(
        tmp_path,
        "test_files_run",
        [
            ran("1", "tests/test_a.py"),
            ran("1", "tests/test_b.py"),
            ran("2", "tests/test_a.py"),
            ran("2", "tests/test_b.py"),
            ran("2", "tests/test_pg.py", "test-pg"),
            ran("3", "tests/test_x.py"),
        ],
    )
    report_path = tmp_path / "report.json"
    flakiness_score.main(
        [
            "--from-dir",
            str(tmp_path),
            "--json",
            str(report_path),
            "--markdown",
            str(tmp_path / "report.md"),
            "--min-score",
            "0.01",
            "--quarantine",
            str(tmp_path / "missing.json"),
            "--repo",
            str(tmp_path),
        ]
    )
    report = json.loads(report_path.read_text())
    flagged = [item["test_id"] for item in report["top"]]
    assert report["retired"] == ["tests/test_a.py::test_deleted"]
    assert "tests/test_a.py::test_deleted" not in report["flaky_test_ids"]
    runs = {item["test_id"]: item["runs"] for item in report["top"]}
    assert runs["tests/test_pg.py::test_other_job"] == 1
    assert runs["tests/test_a.py::test_rerun"] == runs["tests/test_b.py::test_unrelated"] == 2
    flagged = [test_id for test_id in flagged if test_id != "tests/test_pg.py::test_other_job"]
    assert flagged == ["tests/test_a.py::test_rerun", "tests/test_b.py::test_unrelated"]
    assert [entry["test"] for entry in report["suggested_quarantine"]] == [item["test_id"] for item in report["top"]]
    (tmp_path / "tests" / "test_inherit.py").write_text(
        "class TestBase:\n    def test_shared(self): ...\n\nclass TestChild(TestBase):\n    pass\n"
    )
    (tmp_path / "tests" / "shared_base.py").write_text("class SharedSetup:\n    def test_base(self): ...\n")
    (tmp_path / "tests" / "test_imported.py").write_text(
        "import unittest\nfrom tests import shared_base\nfrom tests.shared_base import SharedSetup\n"
        "from installed_pkg import InstalledMixin\n\n"
        "class TestWidget(SharedSetup):\n    pass\n\nclass TestCase(unittest.TestCase):\n    pass\n\n"
        "class TestModule(shared_base.SharedSetup):\n    pass\n\nclass TestInstalled(InstalledMixin):\n    pass\n"
    )
    exists = flakiness_score.exists_in_checkout(tmp_path)
    assert exists("tests/test_inherit.py::TestChild::test_shared")
    assert not exists("tests/test_inherit.py::TestChild::test_gone")
    assert exists("tests/test_imported.py::TestWidget::test_base")
    assert not exists("tests/test_imported.py::TestWidget::test_removed")
    assert not exists("tests/test_imported.py::TestCase::test_removed")
    assert exists("tests/test_imported.py::TestModule::test_base")
    assert not exists("tests/test_imported.py::TestModule::test_removed")
    assert exists("tests/test_imported.py::TestInstalled::test_save")
    assert exists("tests/test_a.py::test_rerun['42'::jsonb]")
    assert not exists("tests/test_a.py::test_deleted['42'::jsonb]")
    source, since = DirectorySource(tmp_path), window_start(1)
    by_test, index = flakiness_score.load_results(source, since), flakiness_score.load_runs(source, since)
    changed = flakiness_score.load_changed(source, since)
    assert shadow_recall.rerun_flaky(by_test, changed, index, 2) == {
        "tests/test_a.py::test_rerun",
        "tests/test_a.py::test_deleted",
        "tests/test_pg.py::test_other_job",
    }


def test_recall_ignores_failures_that_were_already_present_and_counts_the_rest() -> None:
    def run(run_id: str, event: str, stamp: str, failing: set[str]) -> shadow_recall.Run:
        return shadow_recall.Run(run_id, event, "a" * 40, "", stamp, failing)

    runs = [
        run("1", "schedule", "01", {"t/test_x.py::a"}),
        run("2", "schedule", "02", {"t/test_x.py::a", "t/test_y.py::b"}),
        run("3", "merge_group", "03", {"t/test_x.py::a"}),
    ]
    failures = shadow_recall.new_failures(runs)
    assert failures == {"1": {"t/test_x.py::a"}, "2": {"t/test_y.py::b"}, "3": set()}

    ahead = shadow_recall.Run("4", "merge_group", "b" * 40, "c" * 40, "04", {"t/test_q.py::d"})
    behind = shadow_recall.Run("5", "merge_group", "e" * 40, "b" * 40, "05", {"t/test_q.py::d", "t/test_r.py::e"})
    assert shadow_recall.new_failures([ahead, behind]) == {"4": {"t/test_q.py::d"}, "5": {"t/test_r.py::e"}}
    assert shadow_recall.new_failures([behind, ahead]) == {"4": {"t/test_q.py::d"}, "5": {"t/test_r.py::e"}}

    queued = [
        shadow_recall.Run(run_id, "merge_group", run_id * 40, "f" * 40, stamp, failing, pr)
        for run_id, pr, stamp, failing in [
            ("6", "10", "2026-10-30T10:00:00+00:00", {"t/test_s.py::s", "t/test_u.py::u"}),
            ("7", "11", "2026-10-30T11:00:00+00:00", {"t/test_s.py::s", "t/test_u.py::u"}),
            ("8", "11", "2026-10-30T12:00:00+00:00", {"t/test_s.py::s"}),
            ("9", "12", "2026-10-30T13:00:00+00:00", {"t/test_s.py::s"}),
            ("a", "13", "2026-10-30T14:00:00+00:00", {"t/test_s.py::s"}),
            ("b", "14", "2026-11-05T10:00:00+00:00", {"t/test_s.py::s"}),
        ]
    ]
    changed = {
        "6": {"src/a.py"},
        "7": {"src/b.py"},
        "8": {"src/b.py"},
        "9": {"src/c.py"},
        "a": {"t/test_s.py"},
        "b": {"src/d.py"},
    }
    shared = shadow_recall.shared_breakage(queued, shadow_recall.new_failures(queued), changed, 3, timedelta(hours=24))
    assert shared == {
        "6": {"t/test_s.py::s"},
        "7": {"t/test_s.py::s"},
        "8": {"t/test_s.py::s"},
        "9": {"t/test_s.py::s"},
        "a": set(),
        "b": set(),
    }

    replayed = [
        {"failing": {"t/test_x.py::a"}, "selected_set": {"t/test_x.py"}, "share": 0.1, "scope": "impacted"},
        {
            "failing": {"t/test_y.py::b", "t/test_z.py::c"},
            "selected_set": {"t/test_y.py"},
            "share": 0.3,
            "scope": "impacted",
        },
        {"failing": set(), "selected_set": set(), "share": 1.0, "scope": "full"},
    ]
    summary = shadow_recall.summarize(replayed)
    assert summary["change_level_recall"] == 1.0
    assert summary["change_level_recall_all_failures"] == 0.5
    assert summary["test_level_recall"] == 2 / 3


def test_slices_without_a_declared_bucket_are_read_only_from_one_bucket_with_the_token() -> None:
    one = json.dumps({"entries": [{"url": "gs://one/a"}, {"url": "gs://one/b"}]}).encode()
    mixed = json.dumps({"entries": [{"url": "gs://one/a"}, {"url": "gs://two/b"}]}).encode()
    requests = slice_requests("t", one, "tok", "")
    assert [url for url, _ in requests] == [
        "https://storage.googleapis.com/storage/v1/b/one/o/a?alt=media",
        "https://storage.googleapis.com/storage/v1/b/one/o/b?alt=media",
    ]
    assert all(headers == {"Authorization": "Bearer tok"} for _, headers in requests)
    with pytest.raises(UploadError):
        slice_requests("t", mixed, "tok", "")
    with pytest.raises(UploadError):
        slice_requests("t", one, "tok", "declared")


def test_a_run_counts_the_failures_of_its_latest_complete_attempt_and_keeps_a_cut_short_runs_own() -> None:
    both = {("j", "1"), ("j", "2")}

    def attempt(run_id: str, number: str, jobs: set[tuple[str, str]]) -> flakiness_score.Attempt:
        return flakiness_score.Attempt(run_id, number, "schedule", "a" * 40, "", f"0{number}", jobs)

    def failure(run_id: str, number: str) -> flakiness_score.Result:
        return flakiness_score.Result(run_id, number, "schedule", "a" * 40, "", "j", "1", "failed", False, "01")

    index = flakiness_score.RunIndex(
        [
            attempt("1", "1", both),
            attempt("1", "2", both),
            attempt("1", "3", {("j", "1")}),
            attempt("2", "1", {("j", "1")}),
        ]
    )
    by_test = {
        "t/test_x.py::fixed_by_rerun": [failure("1", "1")],
        "t/test_y.py::still_failing": [failure("1", "2")],
        "t/test_z.py::cut_short_rerun": [failure("1", "3")],
        "t/test_w.py::missing_shard_run": [failure("2", "1")],
    }
    collected = {run.run_id: run.failing for run in shadow_recall.collect_runs(by_test, index, frozenset({"schedule"}))}
    assert collected == {"1": {"t/test_y.py::still_failing"}, "2": {"t/test_w.py::missing_shard_run"}}


def test_a_run_counts_for_a_test_only_when_the_job_that_saw_it_ran_its_file() -> None:
    def attempt(number: str) -> flakiness_score.Attempt:
        return flakiness_score.Attempt("1", number, "merge_group", "a" * 40, "", "01", {("sel", "1"), ("full", "1")})

    files_run = {
        ("1", "1", "sel", "1"): {"tests/test_b.py"},
        ("1", "1", "full", "1"): {"tests/test_a.py", "tests/test_b.py"},
    }
    index = flakiness_score.RunIndex([attempt("1")], files_run)
    assert index.runs_with_jobs({"sel"}, "tests/test_a.py") == 0
    assert index.runs_with_jobs({"sel", "full"}, "tests/test_a.py") == 1
    assert index.runs_with_jobs({"sel"}, "tests/test_b.py") == 1
    assert flakiness_score.RunIndex([attempt("1")]).runs_with_jobs({"sel"}, "tests/test_a.py") == 1


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com",
        "https://connection.keboola.com.evil.example.com",
        "http://connection.keboola.com",
    ],
)
def test_storage_refuses_to_send_its_token_to_a_host_outside_keboola(url: str) -> None:
    with pytest.raises(UploadError):
        Storage(url, "token", 10)
    Storage("https://connection.europe-west3.gcp.keboola.com", "token", 10)


def test_side_by_side_scores_each_selector_on_the_runs_both_could_evaluate() -> None:
    def row(run_id: str, current: set[str], coverage: dict | None) -> dict:
        return {
            "run_id": run_id,
            "event": "schedule",
            "head_sha": "a" * 40,
            "failing": {"t/test_x.py::a"},
            "selected_set": current,
            "share": 0.2,
            "scope": "impacted",
            "coverage": coverage,
        }

    def nodes(*selected: str) -> dict:
        return {"scope": "coverage", "share": 0.1, "selected_set": set(), "selected_nodes": set(selected)}

    replayed = [
        row("1", {"t/test_x.py"}, {"scope": "coverage", "share": 0.1, "selected_set": set()}),
        row("2", set(), {"scope": "coverage", "share": 0.1, "selected_set": {"t/test_x.py"}}),
        row("3", set(), None),
        {**row("4", set(), nodes("t/test_billing.py::test_refund")), "failing": {"t/test_billing.py::test_charge"}},
        {
            **row("5", set(), nodes("t/test_billing.py::test_charge")),
            "failing": {"t/test_billing.py::test_charge[eur]"},
        },
    ]
    section = shadow_recall.side_by_side(replayed, 5)
    assert section["runs_not_evaluated"] == 1
    assert section["overall"]["change_level_recall"] == 0.5
    assert section["current_selector_on_same_runs"]["change_level_recall"] == 0.25
    assert [miss["run_id"] for miss in section["misses"]] == ["4", "1"]
    assert section["missed_run_ids"] == ["1", "4"]
    assert section["overall"]["runs_with_missed_tests"] == 2
    assert section["evaluation_errors"] == 0
    assert shadow_recall.coverage_complete(section)
    assert not shadow_recall.coverage_complete({**section, "defect_runs_over_cap": 1})


def test_misses_are_counted_once_per_pull_request_and_classified_only_from_evidence() -> None:
    index = flakiness_score.RunIndex([])
    span = timedelta(hours=24)
    queued = shadow_recall.Run("1", "merge_group", "a" * 40, "b" * 40, "2026-11-09T10:00:00+00:00", set(), "7018")
    main_line = shadow_recall.Run("9", "push", "c" * 40, "d" * 40, "2026-11-09T12:00:00+00:00", {"t/test_t.py::bomb"})

    def classify(test: str, run: shadow_recall.Run, complete: set[str]) -> dict:
        series = [(shadow_recall.recorded_moment(main_line.recorded_at), "9", main_line.failing)]
        return shadow_recall.classify_miss(test, run, {}, {}, index, {}, series, complete, span)

    assert classify("t/test_t.py::bomb", main_line, {"9"})["class"] == "real_gap"
    assert classify("t/test_t.py::bomb", queued, {"1"})["class"] == "time_bomb"
    assert classify("t/test_t.py::real", queued, {"1"})["class"] == "real_gap"
    assert classify("t/test_t.py::real", queued, set())["class"] == "unknown"

    cut_short = flakiness_score.RunIndex(
        [
            flakiness_score.Attempt(
                "1",
                "1",
                "merge_group",
                "a" * 40,
                "b" * 40,
                "01",
                {("test-shard", "3"), ("test-shard", "4")},
                empty_jobs={("test-shard", "4")},
            ),
            flakiness_score.Attempt("1", "2", "merge_group", "a" * 40, "b" * 40, "02", {("test-shard", "5")}),
        ]
    )
    complete = {attempt.run_id for attempt in cut_short.complete}
    assert complete == set()
    queued.run_attempt = "1"

    def failed_in(shard: str, attempt: str = "1") -> dict[str, list[flakiness_score.Result]]:
        row = flakiness_score.Result(
            "1", attempt, "merge_group", "a" * 40, "b" * 40, "test-shard", shard, "failed", False, "01"
        )
        return {"t/test_t.py::real": [row]}

    def classify_cut_short(shard: str, attempt: str = "1") -> str:
        return shadow_recall.classify_miss(
            "t/test_t.py::real", queued, failed_in(shard, attempt), {}, cut_short, {}, [], complete, span
        )["class"]

    assert classify_cut_short("3") == "real_gap"
    assert classify_cut_short("5", attempt="2") == "unknown"
    assert classify_cut_short("4") == "unknown"
    assert classify_cut_short("9") == "unknown"


def test_a_failure_another_run_of_the_same_pull_request_code_passed_is_not_counted() -> None:
    def attempt(run_id: str, shard: str, event: str = "merge_group", empty: bool = False) -> flakiness_score.Attempt:
        jobs = {("test-pg", shard)}
        return flakiness_score.Attempt(
            run_id, "1", event, run_id * 40, "b" * 40, "01", jobs, pr_number="7143", empty_jobs=jobs if empty else set()
        )

    index = flakiness_score.RunIndex(
        [
            attempt("1", "10"),
            attempt("2", "3"),
            attempt("3", "3"),
            attempt("4", "3"),
            attempt("5", "3", event="workflow_dispatch"),
            attempt("6", "3", empty=True),
        ],
        {
            ("2", "1", "test-pg", "3"): {"t/test_m.py", "t/test_n.py"},
            ("3", "1", "test-pg", "3"): {"t/test_m.py", "t/test_p.py"},
            ("4", "1", "test-pg", "3"): {"t/test_o.py"},
            ("5", "1", "test-pg", "3"): {"t/test_q.py"},
            ("6", "1", "test-pg", "3"): {"t/test_q.py"},
        },
    )
    broken = flakiness_score.Result("4", "1", "merge_group", "4" * 40, "b" * 40, "test-pg", "3", "failed", False, "01")
    failing = {"t/test_m.py::a", "t/test_o.py::c", "t/test_p.py::d", "t/test_q.py::e"}
    runs = [shadow_recall.Run("1", "merge_group", "1" * 40, "b" * 40, "01", failing, "7143", "1")]
    codes = {("1", "1"): "p" * 40, ("2", "1"): "p" * 40, ("3", "1"): "q" * 40, ("4", "1"): "p" * 40}
    codes |= {("5", "1"): "p" * 40, ("6", "1"): "p" * 40}
    by_test = {"t/test_o.py::other": [broken]}

    found = shadow_recall.passed_on_same_code(runs, {"1": failing}, index, by_test, codes)
    assert found == {"1": {"t/test_m.py::a"}}
    assert shadow_recall.passed_on_same_code(runs, {"1": failing}, index, by_test, {}) == {"1": set()}


def test_a_run_crossing_the_window_start_keeps_its_failures() -> None:
    since = datetime(2026, 11, 9, 6, 10, tzinfo=UTC)

    def result(run_id: str, recorded_at: str) -> flakiness_score.Result:
        return flakiness_score.Result(
            run_id, "1", "merge_group", "a" * 40, "b" * 40, "test-shard", "3", "failed", False, recorded_at
        )

    index = flakiness_score.RunIndex(
        [flakiness_score.Attempt("7", "1", "merge_group", "a" * 40, "b" * 40, "2026-11-09T06:14:00+00:00")]
    )
    by_test = {
        "t/test_t.py::early": [result("7", "2026-11-09T06:08:00+00:00"), result("8", "2026-11-09T06:08:00+00:00")],
        "t/test_t.py::late": [result("8", "2026-11-09T06:20:00+00:00")],
    }
    kept = shadow_recall.within_window(by_test, index, since)
    assert [row.run_id for row in kept["t/test_t.py::early"]] == ["7"]
    assert [row.run_id for row in kept["t/test_t.py::late"]] == ["8"]

    def row(run_id: str, pr: str, classes: dict) -> dict:
        return {
            "run_id": run_id,
            "pr_number": pr,
            "failing": set(classes),
            "classification": classes,
            "selected_set": set(),
            "share": 0.1,
            "scope": "coverage",
        }

    real = {"class": "real_gap", "evidence": "e"}
    noise = {"class": "flaky", "evidence": "e"}
    rows = [
        row("1", "7018", {"t/test_t.py::a": real}),
        row("2", "7018", {"t/test_t.py::a": real}),
        row("3", "6980", {"t/test_t.py::b": noise}),
    ]
    grouped = shadow_recall.miss_prs(rows, 5)
    assert [(item["pr"], item["class"], item["run_ids"]) for item in grouped] == [
        ("7018", "real_gap", ["1", "2"]),
        ("6980", "flaky", ["3"]),
    ]
    mixed = [row("4", "7020", {"t/test_a.py::f": noise, "t/test_z.py::g": real})]
    assert shadow_recall.miss_prs(mixed, 5)[0]["missed"][0]["test"] == "t/test_z.py::g"
    summary = shadow_recall.summarize(rows)
    assert summary["runs_with_missed_tests"] == 3
    assert summary["prs_with_missed_tests"] == 2
    assert summary["pr_miss_classes"]["real_gap"] == 1


def test_a_coverage_replay_that_errors_on_a_defect_run_makes_the_comparison_unusable_and_not_green(
    tmp_path: Path,
) -> None:
    def row(run_id: str, failing: set[str], coverage: dict | None) -> dict:
        return {
            "run_id": run_id,
            "event": "schedule",
            "head_sha": "a" * 40,
            "failing": failing,
            "selected_set": {"t/test_x.py"},
            "share": 0.2,
            "scope": "impacted",
            "coverage": coverage,
        }

    good = {"scope": "coverage", "share": 0.1, "selected_set": {"t/test_x.py"}, "selected_nodes": set()}
    missing_map = tmp_path / "secret-runner-dir" / "map.json.gz"
    broken = {"error": shadow_recall.coverage_one(("1", "a" * 40, "b" * 40, str(missing_map)))["error"]}
    assert broken["error"] == "map_unreadable (FileNotFoundError)"
    green_only = shadow_recall.side_by_side([row("1", set(), good)], 5)
    assert shadow_recall.coverage_complete(green_only)
    defects_skipped = shadow_recall.side_by_side([row("1", set(), good), row("2", {"t/test_x.py::a"}, None)], 5)
    assert defects_skipped["defect_runs"] == 1
    assert defects_skipped["defect_runs_evaluated"] == 0
    assert not shadow_recall.coverage_complete(defects_skipped)
    with_defect_error = shadow_recall.side_by_side(
        [row("1", {"t/test_x.py::a"}, good), row("2", {"t/test_x.py::a"}, broken), row("3", set(), broken)], 5
    )
    assert with_defect_error["evaluation_errors"] == 2
    assert with_defect_error["defect_runs_with_errors"] == 1
    assert with_defect_error["error_reasons"] == {"map_unreadable (FileNotFoundError)": 2}
    assert with_defect_error["overall"]["runs_with_missed_tests"] == 0
    assert not shadow_recall.coverage_complete(with_defect_error)
    nothing_evaluated = shadow_recall.side_by_side([row("1", set(), broken)], 5)
    assert not shadow_recall.coverage_complete(nothing_evaluated)

    report = {
        "window_days": 28,
        "overall": shadow_recall.summarize([row("1", {"t/test_x.py::a"}, None)]),
        "by_event": {},
        "misses": [],
        "missed_run_ids": [],
        "coverage_selector": {
            "map_used": True,
            "green_runs_sampled": 1,
            "green_sample_cap": 60,
            **with_defect_error,
        },
    }
    colours = {"green": "#00AA00", "red": "#AA0000"}
    payload = recall_slack.slack_payload(
        "o/r", "9", "b" * 40, report, {}, max_misses=5, max_flaky=5, gate_runs=30, pr_selector="coverage", **colours
    )
    assert payload["attachments"][0]["color"] == colours["red"]
    report["coverage_selector"] = {**report["coverage_selector"], **green_only}
    payload = recall_slack.slack_payload(
        "o/r", "9", "b" * 40, report, {}, max_misses=5, max_flaky=5, gate_runs=30, pr_selector="coverage", **colours
    )
    assert payload["attachments"][0]["color"] == colours["green"]
    report["missed_run_ids"] = ["7"]
    payload = recall_slack.slack_payload(
        "o/r", "9", "b" * 40, report, {}, max_misses=5, max_flaky=5, gate_runs=30, pr_selector="coverage", **colours
    )
    assert payload["attachments"][0]["color"] == colours["green"]
    payload = recall_slack.slack_payload(
        "o/r", "9", "b" * 40, report, {}, max_misses=5, max_flaky=5, gate_runs=30, pr_selector="", **colours
    )
    assert payload["attachments"][0]["color"] == colours["red"]
    partly_scored = shadow_recall.side_by_side(
        [row("1", {"t/test_x.py::a"}, good), row("2", {"t/test_x.py::a"}, None)], 5
    )
    assert shadow_recall.coverage_complete(partly_scored)
    report["coverage_selector"] = {**report["coverage_selector"], **partly_scored}
    payload = recall_slack.slack_payload(
        "o/r", "9", "b" * 40, report, {}, max_misses=5, max_flaky=5, gate_runs=30, pr_selector="coverage", **colours
    )
    assert payload["attachments"][0]["color"] == colours["red"]
    sampled_out = {**good, "pr_lane": {**good, "selected_set": set()}}
    pr_lane_miss = shadow_recall.side_by_side([row("1", {"t/test_x.py::a"}, sampled_out)], 5)
    assert pr_lane_miss["missed_run_ids"] == []
    assert pr_lane_miss["pr_lane"]["missed_run_ids"] == ["1"]
    report["coverage_selector"] = {**report["coverage_selector"], **pr_lane_miss}
    payload = recall_slack.slack_payload(
        "o/r", "9", "b" * 40, report, {}, max_misses=5, max_flaky=5, gate_runs=30, pr_selector="coverage", **colours
    )
    assert payload["attachments"][0]["color"] == colours["red"]
