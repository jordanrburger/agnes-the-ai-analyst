from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from scripts.ci import flakiness_score, shadow_recall
from scripts.ci.test_data import TABLE_COLUMNS, slice_requests
from scripts.ci.test_results_upload import Storage, UploadError, build_coverage_rows


def write_table(directory: Path, table: str, rows: list[dict[str, str]]) -> None:
    with (directory / f"{table}.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=TABLE_COLUMNS[table], restval="")
        writer.writerows(rows)


def result(run_id: str, test_id: str, outcome: str, stamp: str, **extra: str) -> dict[str, str]:
    return {
        "run_id": run_id,
        "run_attempt": "1",
        "event": "schedule",
        "head_sha": extra.pop("head_sha", f"sha{run_id}"),
        "test_id": test_id,
        "outcome": outcome,
        "passed_on_rerun": "false",
        "recorded_at": stamp,
        **extra,
    }


def test_flakiness_scores_reruns_and_unrelated_failures_but_not_failures_a_change_explains(tmp_path: Path) -> None:
    now = "2999-01-01T00:00:00Z"
    results = [
        result("1", "tests/test_a.py::test_rerun", "passed", now, passed_on_rerun="true"),
        result("2", "tests/test_a.py::test_rerun", "passed", now, passed_on_rerun="true"),
        result("3", "tests/test_a.py::test_rerun", "passed", now),
        result("1", "tests/test_b.py::test_unrelated", "failed", "2999-01-01T00:00:01Z"),
        result("2", "tests/test_b.py::test_unrelated", "failed", "2999-01-01T00:00:02Z"),
        result("3", "tests/test_b.py::test_unrelated", "passed", "2999-01-01T00:00:03Z"),
        result("1", "tests/test_c.py::test_explained", "failed", "2999-01-01T00:00:01Z"),
        result("3", "tests/test_c.py::test_explained", "passed", "2999-01-01T00:00:03Z"),
    ]
    write_table(tmp_path, "test_results", results)
    write_table(
        tmp_path,
        "changed_files",
        [
            {"run_id": "1", "file_path": "src/other.py"},
            {"run_id": "2", "file_path": "src/other.py"},
        ],
    )
    write_table(
        tmp_path,
        "test_coverage",
        [
            {"run_id": "9", "test_id": "tests/test_b.py::test_unrelated", "source_file": "src/b.py"},
            {"run_id": "9", "test_id": "tests/test_c.py::test_explained", "source_file": "src/other.py"},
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
        ]
    )
    report = json.loads(report_path.read_text())
    flagged = [item["test_id"] for item in report["top"]]
    assert flagged == ["tests/test_a.py::test_rerun", "tests/test_b.py::test_unrelated"]
    assert report["top"][0]["score"] > report["top"][1]["score"]
    assert [entry["test"] for entry in report["suggested_quarantine"]] == flagged


def test_recall_ignores_failures_that_were_already_present_and_counts_the_rest() -> None:
    def run(run_id: str, event: str, stamp: str, outcomes: dict[str, str]) -> shadow_recall.Run:
        return shadow_recall.Run(run_id, event, "a" * 40, "", stamp, outcomes)

    runs = [
        run("1", "schedule", "01", {"t/test_x.py::a": "failed", "t/test_y.py::b": "passed"}),
        run("2", "schedule", "02", {"t/test_x.py::a": "failed", "t/test_y.py::b": "failed"}),
        run("3", "merge_group", "03", {"t/test_x.py::a": "failed"}),
    ]
    failures = shadow_recall.new_failures(runs)
    assert failures == {"1": {"t/test_x.py::a"}, "2": {"t/test_y.py::b"}, "3": set()}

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


def test_coverage_rows_collapse_files_nearly_every_test_touches_into_one_shared_row() -> None:
    coverage = {
        "t/test_a.py::a": {"src/db.py", "src/a.py"},
        "t/test_b.py::b": {"src/db.py", "src/b.py"},
        "t/test_c.py::c": {"src/db.py"},
    }
    rows = build_coverage_rows(coverage, {"run_id": "7", "head_sha": "abc"}, "now", common_share=0.5)
    pairs = {(row["test_id"], row["source_file"]) for row in rows}
    assert pairs == {
        ("*", "src/db.py"),
        ("t/test_a.py::a", "src/a.py"),
        ("t/test_b.py::b", "src/b.py"),
        ("t/test_c.py::c", "*"),
    }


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


def test_a_run_keeps_each_tests_latest_recorded_attempt() -> None:
    def row(attempt: str, outcome: str) -> flakiness_score.Result:
        return flakiness_score.Result("1", attempt, "schedule", "a" * 40, "", outcome, False, "01")

    by_test = {
        "t/test_x.py::kept": [row("1", "failed")],
        "t/test_y.py::reran": [row("1", "failed"), row("2", "passed")],
    }
    (collected,) = shadow_recall.collect_runs(by_test, frozenset({"schedule"}))
    assert collected.outcomes == {"t/test_x.py::kept": "failed", "t/test_y.py::reran": "passed"}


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
