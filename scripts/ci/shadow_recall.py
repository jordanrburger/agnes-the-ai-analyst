#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from scripts.ci import ci_scope, coverage_select
from scripts.ci import coverage_map as coverage_map_module
from scripts.ci.flakiness_score import (
    DEFAULT_MIN_EVENTS,
    DEFAULT_MIN_SCORE,
    Attempt,
    Result,
    RunIndex,
    candidates,
    is_quarantined,
    load_changed,
    load_results,
    load_runs,
    quarantined_prefixes,
    score_tests,
    source_file,
)
from scripts.ci.test_data import open_source, window_start
from scripts.dev import impacted_tests

DEFAULT_WINDOW_DAYS = 28
DEFAULT_EVENTS = ("schedule", "workflow_dispatch", "push", "merge_group", "workflow_run")
DEFAULT_MAX_RUNS = 400
DEFAULT_MISSES_SHOWN = 15
DEFAULT_COVERAGE_DEFECT_RUNS = 200
DEFAULT_COVERAGE_GREEN_SAMPLE = 60
PLACEHOLDER_SHA = "0" * 40
SERIES_EVENTS = frozenset({"schedule", "workflow_dispatch", "push", "workflow_run"})


@dataclass
class Run:
    run_id: str
    event: str
    head_sha: str
    base_sha: str
    recorded_at: str
    failing: set[str]


def attempt_number(attempt: Attempt) -> int:
    return int(attempt.run_attempt) if attempt.run_attempt.isdigit() else 0


def collect_runs(by_test: dict[str, list[Result]], index: RunIndex, events: frozenset[str]) -> list[Run]:
    complete = {attempt.key for attempt in index.complete}
    latest: dict[str, Attempt] = {}
    for key, attempt in index.attempts.items():
        if attempt.event not in events:
            continue
        current = latest.get(attempt.run_id)
        if current is None or (key in complete, attempt_number(attempt)) > (
            current.key in complete,
            attempt_number(current),
        ):
            latest[attempt.run_id] = attempt
    runs = {
        attempt.run_id: Run(
            attempt.run_id, attempt.event, attempt.head_sha, attempt.base_sha, attempt.recorded_at, set()
        )
        for attempt in latest.values()
    }
    for test_id, rows in by_test.items():
        for row in rows:
            attempt = latest.get(row.run_id)
            if attempt is not None and row.failed and row.run_attempt == attempt.run_attempt:
                runs[row.run_id].failing.add(test_id)
    kept = [run for run in runs.values() if run.failing or (run.run_id, latest[run.run_id].run_attempt) in complete]
    return sorted(kept, key=lambda run: (run.recorded_at, run.run_id))


def new_failures(runs: list[Run]) -> dict[str, set[str]]:
    broken: set[str] = set()
    found: dict[str, set[str]] = {}
    for run in runs:
        found[run.run_id] = run.failing - broken
        if run.event in SERIES_EVENTS:
            broken = set(run.failing)
    return found


def fill_bases(runs: list[Run]) -> None:
    previous = ""
    for run in runs:
        if run.event in SERIES_EVENTS:
            if not run.base_sha and previous:
                run.base_sha = previous
            previous = run.head_sha or previous


def git_changed(base: str, head: str) -> list[str] | None:
    try:
        return ci_scope.changed_paths(REPO, base, head)
    except RuntimeError:
        return None


def replay_one(job: tuple[str, str, list[str]]) -> dict[str, Any]:
    run_id, head_sha, changed = job
    ci_scope.changed_paths = lambda *_args: changed
    base = PLACEHOLDER_SHA[:-1] + "1"
    head = head_sha if ci_scope._SHA_PATTERN.match(head_sha or "") else PLACEHOLDER_SHA
    scope, tests, reason = ci_scope.decide(REPO, base, head, impacted=True)
    if scope == ci_scope.FULL:
        selected = ci_scope.tracked_test_files(REPO)
        share = 1.0
    else:
        selected = list(tests)
        share = impacted_tests.recorded_time_share(REPO, set(selected)) if selected else 0.0
    return {"run_id": run_id, "scope": scope, "selected": sorted(set(selected)), "share": share, "reason": reason}


def replay(jobs: list[tuple[str, str, list[str]]], workers: int) -> list[dict[str, Any]]:
    if workers <= 1:
        return [replay_one(job) for job in jobs]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(replay_one, jobs, chunksize=4))


COVERAGE_ERRORS = (RuntimeError, OSError, ValueError)
_COVERAGE_CACHE: dict[str, tuple[dict | None, dict[str, float]]] = {}


def cached_coverage_inputs(map_path: str) -> tuple[dict | None, dict[str, float]]:
    if map_path not in _COVERAGE_CACHE:
        loaded = coverage_map_module.load_map(Path(map_path)) if map_path else None
        _COVERAGE_CACHE[map_path] = (loaded, coverage_select.read_durations(REPO))
    return _COVERAGE_CACHE[map_path]


def coverage_one(job: tuple[str, str, str, str]) -> dict[str, Any]:
    run_id, base_sha, head_sha, map_path = job
    try:
        loaded, durations = cached_coverage_inputs(map_path)
        repo = coverage_select.Repo(REPO, base_sha, head_sha)
        selection = coverage_select.Selector(repo, loaded).run()
        if selection.full:
            selected = sorted(repo.test_files_under(""))
            share = 1.0
            scope = "full"
        else:
            selected = sorted(selection.files | {test.split("::", 1)[0] for test in selection.tests})
            total = sum(durations.values())
            share = coverage_select.estimate_seconds(selection, durations) / total if total else 0.0
            scope = "coverage" if loaded is not None else "rules"
    except COVERAGE_ERRORS as error:
        return {"run_id": run_id, "error": type(error).__name__}
    return {"run_id": run_id, "scope": scope, "selected": selected, "share": share}


def replay_coverage(jobs: list[tuple[str, str, str, str]], workers: int) -> list[dict[str, Any]]:
    if workers <= 1:
        return [coverage_one(job) for job in jobs]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(coverage_one, jobs, chunksize=4))


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


def summarize(replayed: list[dict[str, Any]]) -> dict[str, Any]:
    with_failures = [row for row in replayed if row["failing"]]
    caught = [row for row in with_failures if any(source_file(test) in row["selected_set"] for test in row["failing"])]
    strict = [row for row in with_failures if all(source_file(test) in row["selected_set"] for test in row["failing"])]
    runs_with_misses = sum(
        1 for row in with_failures if any(source_file(t) not in row["selected_set"] for t in row["failing"])
    )
    failing_total = sum(len(row["failing"]) for row in with_failures)
    failing_hit = sum(1 for row in with_failures for test in row["failing"] if source_file(test) in row["selected_set"])
    shares = [row["share"] for row in replayed]
    scopes: dict[str, int] = defaultdict(int)
    for row in replayed:
        scopes[row["scope"]] += 1
    return {
        "runs_replayed": len(replayed),
        "runs_with_real_failures": len(with_failures),
        "change_level_recall": len(caught) / len(with_failures) if with_failures else None,
        "change_level_recall_all_failures": len(strict) / len(with_failures) if with_failures else None,
        "test_level_recall": failing_hit / failing_total if failing_total else None,
        "failing_tests": failing_total,
        "runs_with_missed_tests": runs_with_misses,
        "selection_share_median": statistics.median(shares) if shares else None,
        "selection_share_p90": percentile(shares, 0.9) if shares else None,
        "scopes": dict(scopes),
    }


def misses(replayed: list[dict[str, Any]], shown: int) -> list[dict[str, Any]]:
    rows = []
    for row in replayed:
        missed = sorted(test for test in row["failing"] if source_file(test) not in row["selected_set"])
        if missed:
            rows.append(
                {
                    "run_id": row["run_id"],
                    "event": row["event"],
                    "head_sha": row["head_sha"],
                    "scope": row["scope"],
                    "missed": missed[:5],
                    "missed_count": len(missed),
                }
            )
    return rows[:shown]


def spread(items: list[Any], count: int) -> list[Any]:
    if count <= 0:
        return []
    if len(items) <= count:
        return list(items)
    return [items[(index * len(items)) // count] for index in range(count)]


def side_by_side(replayed: list[dict[str, Any]], shown: int) -> dict[str, Any]:
    evaluated = [row for row in replayed if row.get("coverage") is not None]
    swapped = [{**row, **row["coverage"]} for row in evaluated]
    return {
        "runs_not_evaluated": len(replayed) - len(evaluated),
        "overall": summarize(swapped),
        "current_selector_on_same_runs": summarize(evaluated),
        "by_event": {
            event: summarize([row for row in swapped if row["event"] == event])
            for event in sorted({row["event"] for row in swapped})
        },
        "misses": misses(swapped, shown),
    }


def percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def render_markdown(report: dict[str, Any]) -> str:
    total = report["overall"]
    lines = [
        f"### Selection recall, last {report['window_days']} days",
        "",
        (
            f"Replayed {total['runs_replayed']} full-result runs through the selector on this checkout "
            f"(skipped: {report['skipped']}). Failures of quarantined and flaky-scored tests, and failures "
            f"already present in the previous run, are not counted ({report['excluded_failures']})."
        ),
        "",
        (
            "| Slice | Runs | With real failures | Change-level recall | All-failures recall | Test-level recall "
            "| Median size | p90 size |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for label, row in [("all", total), *sorted(report["by_event"].items())]:
        lines.append(
            f"| {label} | {row['runs_replayed']} | {row['runs_with_real_failures']} "
            f"| {percent(row['change_level_recall'])} | {percent(row['change_level_recall_all_failures'])} "
            f"| {percent(row['test_level_recall'])} | {percent(row['selection_share_median'])} "
            f"| {percent(row['selection_share_p90'])} |"
        )
    lines += ["", f"Scopes chosen: {total['scopes']}"]
    if report["misses"]:
        lines += ["", "Runs whose failures the selection missed:", ""]
        for miss in report["misses"]:
            lines.append(
                f"- run {miss['run_id']} ({miss['event']}, `{miss['head_sha'][:10]}`, scope {miss['scope']}): "
                f"{miss['missed_count']} tests, e.g. `{miss['missed'][0]}`"
            )
    section = report.get("coverage_selector")
    if section:
        used = "rule layer plus coverage map" if section["map_used"] else "rule layer only, no coverage map yet"
        lines += [
            "",
            f"### Coverage selector ({used})",
            "",
            (
                f"Evaluated: every run with a real defect plus {section['green_runs_sampled']} sampled green runs "
                f"(cap {section['green_sample_cap']}); not evaluated: {section['runs_not_evaluated']}."
            ),
            "",
            "| Selector on the same runs | Runs with real failures | Change-level recall | Test-level recall | Median size |",
            "| --- | --- | --- | --- | --- |",
        ]
        for label, row in [("coverage", section["overall"]), ("current", section["current_selector_on_same_runs"])]:
            lines.append(
                f"| {label} | {row['runs_with_real_failures']} | {percent(row['change_level_recall'])} "
                f"| {percent(row['test_level_recall'])} | {percent(row['selection_share_median'])} |"
            )
        for miss in section["misses"]:
            lines.append(
                f"- coverage miss: run {miss['run_id']} ({miss['event']}, `{miss['head_sha'][:10]}`): "
                f"{miss['missed_count']} tests, e.g. `{miss['missed'][0]}`"
            )
    return "\n".join(lines) + "\n"


def build_report(
    runs: list[Run],
    changed: dict[str, set[str]],
    excluded: set[str],
    window_days: int,
    workers: int,
    max_runs: int,
    shown: int,
    coverage_map: Path | None = None,
    evaluate_coverage: bool = False,
    coverage_max_defect_runs: int = DEFAULT_COVERAGE_DEFECT_RUNS,
    coverage_green_sample: int = DEFAULT_COVERAGE_GREEN_SAMPLE,
    source_label: str = "keboola",
) -> dict[str, Any]:
    failures = new_failures(runs)
    fill_bases(runs)
    skipped: dict[str, int] = defaultdict(int)
    jobs: list[tuple[str, str, list[str]]] = []
    kept: list[Run] = []
    for run in runs[-max_runs:]:
        paths = sorted(changed.get(run.run_id, ()))
        if not paths and run.base_sha and run.head_sha:
            paths = git_changed(run.base_sha, run.head_sha) or []
        if not paths:
            skipped["no changed files"] += 1
            continue
        jobs.append((run.run_id, run.head_sha, paths))
        kept.append(run)
    outputs = replay(jobs, workers)
    excluded_counts = {"quarantined_or_flaky": 0, "carried_over": 0, "test_file_gone": 0}
    counted_by_run: dict[str, set[str]] = {}
    for run in kept:
        counted = set()
        for test in run.failing:
            if test in excluded:
                excluded_counts["quarantined_or_flaky"] += 1
            elif test not in failures[run.run_id]:
                excluded_counts["carried_over"] += 1
            elif not (REPO / source_file(test)).is_file():
                excluded_counts["test_file_gone"] += 1
            else:
                counted.add(test)
        counted_by_run[run.run_id] = counted
    coverage_outputs: dict[str, dict[str, Any]] = {}
    sampled_green = 0
    if evaluate_coverage:
        evaluable = [run for run in kept if run.base_sha and run.head_sha]
        defect_runs = [run for run in evaluable if counted_by_run[run.run_id]][-max(0, coverage_max_defect_runs) :]
        green_runs = spread([run for run in evaluable if not counted_by_run[run.run_id]], coverage_green_sample)
        sampled_green = len(green_runs)
        chosen = {run.run_id for run in defect_runs + green_runs}
        coverage_jobs = [
            (run.run_id, run.base_sha, run.head_sha, str(coverage_map) if coverage_map else "")
            for run in evaluable
            if run.run_id in chosen
        ]
        coverage_outputs = {out["run_id"]: out for out in replay_coverage(coverage_jobs, workers)}
    replayed = []
    for run, output in zip(kept, outputs, strict=True):
        counted = counted_by_run[run.run_id]
        found = coverage_outputs.get(run.run_id)
        coverage = None
        if found is not None and "error" not in found:
            coverage = {
                "scope": found["scope"],
                "share": found["share"],
                "selected_set": set(found["selected"]),
            }
        replayed.append(
            {
                **output,
                "coverage": coverage,
                "event": run.event,
                "head_sha": run.head_sha,
                "failing": counted,
                "selected_set": set(output["selected"]),
            }
        )
    by_event: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in replayed:
        by_event[row["event"]].append(row)
    coverage_section = None
    if evaluate_coverage:
        coverage_section = {
            "map_used": coverage_map is not None,
            "green_runs_sampled": sampled_green,
            "green_sample_cap": coverage_green_sample,
            "defect_run_cap": coverage_max_defect_runs,
            **side_by_side(replayed, shown),
        }
    return {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_days": window_days,
        "skipped": dict(skipped),
        "excluded_failures": excluded_counts,
        "overall": summarize(replayed),
        "by_event": {event: summarize(rows) for event, rows in by_event.items()},
        "misses": misses(replayed, shown),
        "source": source_label,
        "coverage_selector": coverage_section,
    }


def excluded_tests(
    by_test: dict[str, list[Result]],
    flaky_ids: set[str],
    quarantine: list[str],
) -> set[str]:
    return {test for test in by_test if test in flaky_ids or is_quarantined(test, quarantine)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replay the current selector over recorded full-result CI runs.")
    parser.add_argument("--days", type=int, default=DEFAULT_WINDOW_DAYS)
    parser.add_argument("--events", default=",".join(DEFAULT_EVENTS))
    parser.add_argument("--max-runs", type=int, default=DEFAULT_MAX_RUNS)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--misses", type=int, default=DEFAULT_MISSES_SHOWN)
    parser.add_argument("--quarantine", type=Path, default=REPO / "tests" / "quarantine.json")
    parser.add_argument("--flaky-report", type=Path, help="a flakiness_score.py JSON report; scored here when absent")
    parser.add_argument(
        "--coverage-select",
        action="store_true",
        help="also replay scripts/ci/coverage_select.py over the same runs, side by side",
    )
    parser.add_argument(
        "--coverage-max-defect-runs",
        type=int,
        default=DEFAULT_COVERAGE_DEFECT_RUNS,
        help="most recent runs with a real defect the coverage selector evaluates",
    )
    parser.add_argument(
        "--coverage-green-sample",
        type=int,
        default=DEFAULT_COVERAGE_GREEN_SAMPLE,
        help="runs without a real defect, spread over the window, the coverage selector evaluates for size",
    )
    parser.add_argument(
        "--coverage-map", type=Path, help="gzipped map for --coverage-select; the rule layer alone without"
    )
    parser.add_argument("--from-dir", type=Path, help="read <table>.csv exports from this directory instead of Keboola")
    parser.add_argument("--json", type=Path, default=Path("shadow-recall.json"))
    parser.add_argument("--markdown", type=Path, default=Path("shadow-recall.md"))
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args(argv)
    source = open_source(args.from_dir, args.timeout)
    if source is None:
        return 0
    since = window_start(args.days)
    by_test = load_results(source, since)
    changed = load_changed(source, since)
    index = load_runs(source, since)
    if args.flaky_report and args.flaky_report.is_file():
        flaky_ids = set(json.loads(args.flaky_report.read_text(encoding="utf-8"))["flaky_test_ids"])
    else:
        scored = score_tests(by_test, changed, index)
        flaky_ids = {item.test_id for item in candidates(scored, DEFAULT_MIN_EVENTS, DEFAULT_MIN_SCORE)}
    runs = collect_runs(by_test, index, frozenset(args.events.split(",")))
    report = build_report(
        runs,
        changed,
        excluded_tests(by_test, flaky_ids, quarantined_prefixes(args.quarantine)),
        args.days,
        max(1, args.jobs),
        args.max_runs,
        args.misses,
        args.coverage_map if args.coverage_map and args.coverage_map.is_file() else None,
        args.coverage_select,
        args.coverage_max_defect_runs,
        args.coverage_green_sample,
        "csv export" if args.from_dir else "keboola",
    )
    args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    args.markdown.write_text(render_markdown(report), encoding="utf-8")
    overall = report["overall"]
    print(
        f"{overall['runs_replayed']} runs replayed, change-level recall {percent(overall['change_level_recall'])}, "
        f"test-level recall {percent(overall['test_level_recall'])}, report in {args.json}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
