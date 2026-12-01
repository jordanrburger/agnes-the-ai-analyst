#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from scripts.ci import ci_scope, coverage_select
from scripts.ci import coverage_map as coverage_map_module
from scripts.ci.flakiness_score import (
    DEFAULT_MIN_EVENTS,
    DEFAULT_MIN_SCORE,
    RERUN_PASS,
    SAME_COMMIT_MIXED,
    Attempt,
    Result,
    RunIndex,
    candidates,
    evidence_for,
    is_quarantined,
    load_changed,
    load_results,
    load_runs,
    quarantined_prefixes,
    score_tests,
    source_file,
)
from scripts.ci.mq_incidents import DEFAULT_MULTI_CULPRITS
from scripts.ci.test_data import open_source, window_start
from scripts.dev import impacted_tests

DEFAULT_WINDOW_DAYS = 28
DEFAULT_EVENTS = ("schedule", "workflow_dispatch", "push", "merge_group", "workflow_run")
DEFAULT_MISSES_SHOWN = 15
DEFAULT_COVERAGE_DEFECT_RUNS = 200
DEFAULT_COVERAGE_GREEN_SAMPLE = 60
DEFAULT_SHARED_BREAKAGE_HOURS = 24
RESULTS_LOOKBACK = timedelta(days=1)
PLACEHOLDER_SHA = "0" * 40
QUEUE_EVENT = "merge_group"
SERIES_EVENTS = frozenset({"schedule", "workflow_dispatch", "push", "workflow_run"})
RERUN_EVIDENCE = frozenset({RERUN_PASS, SAME_COMMIT_MIXED})
CLASS_FLAKY = "flaky"
CLASS_TIME_BOMB = "time_bomb"
CLASS_REAL_GAP = "real_gap"
CLASS_UNKNOWN = "unknown"
CLASS_SEVERITY = {CLASS_FLAKY: 0, CLASS_TIME_BOMB: 1, CLASS_UNKNOWN: 2, CLASS_REAL_GAP: 3}
CLASS_EVIDENCE_RANK = {CLASS_FLAKY: 0, CLASS_TIME_BOMB: 1, CLASS_REAL_GAP: 2, CLASS_UNKNOWN: 3}
UNKNOWN_CLASSIFICATION = {"class": CLASS_UNKNOWN, "evidence": "not classified"}


@dataclass
class Run:
    run_id: str
    event: str
    head_sha: str
    base_sha: str
    recorded_at: str
    failing: set[str]
    pr_number: str = ""
    run_attempt: str = ""


def attempt_number(attempt: Attempt) -> int:
    return int(attempt.run_attempt) if attempt.run_attempt.isdigit() else 0


def within_window(by_test: dict[str, list[Result]], index: RunIndex, since: datetime) -> dict[str, list[Result]]:
    kept: dict[str, list[Result]] = {}
    for test_id, rows in by_test.items():
        inside = [
            row
            for row in rows
            if row.attempt in index.attempts
            or ((moment := recorded_moment(row.recorded_at)) is not None and moment >= since)
        ]
        if inside:
            kept[test_id] = inside
    return kept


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
            attempt.run_id,
            attempt.event,
            attempt.head_sha,
            attempt.base_sha,
            attempt.recorded_at,
            set(),
            attempt.pr_number,
            attempt.run_attempt,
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
    failing_at: dict[str, set[str]] = defaultdict(set)
    for run in runs:
        if run.head_sha:
            failing_at[run.head_sha] |= run.failing
    broken: set[str] = set()
    found: dict[str, set[str]] = {}
    for run in runs:
        found[run.run_id] = run.failing - broken - failing_at.get(run.base_sha, set())
        if run.event in SERIES_EVENTS:
            broken = set(run.failing)
    return found


def recorded_moment(stamp: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def shared_breakage(
    runs: list[Run],
    failures: dict[str, set[str]],
    changed: dict[str, set[str]],
    min_owners: int,
    span: timedelta,
) -> dict[str, set[str]]:
    owners: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
    for run in runs:
        files = changed.get(run.run_id)
        moment = recorded_moment(run.recorded_at)
        if not files or moment is None:
            continue
        for test in failures[run.run_id]:
            if source_file(test) not in files:
                owners[test].append((moment, run.pr_number or run.run_id))
    shared: dict[str, set[str]] = {}
    for run in runs:
        files = changed.get(run.run_id)
        moment = recorded_moment(run.recorded_at)
        shared[run.run_id] = set()
        if not files or moment is None:
            continue
        for test in failures[run.run_id]:
            if source_file(test) in files:
                continue
            near = {owner for at, owner in owners[test] if abs(at - moment) <= span}
            if len(near) >= min_owners:
                shared[run.run_id].add(test)
    return shared


def rerun_flaky(
    by_test: dict[str, list[Result]], changed: dict[str, set[str]], index: RunIndex, min_events: int
) -> set[str]:
    return {
        test
        for test, rows in by_test.items()
        if sum(1 for item in evidence_for(test, rows, changed, index) if item.kind in RERUN_EVIDENCE) >= min_events
    }


def classify_miss(
    test: str,
    run: Run,
    by_test: dict[str, list[Result]],
    changed: dict[str, set[str]],
    index: RunIndex,
    failing_at: dict[str, set[str]],
    series: list[tuple[datetime, str, set[str]]],
    complete_runs: set[str],
    span: timedelta,
) -> dict[str, str]:
    for item in evidence_for(test, by_test.get(test, []), changed, index):
        if item.run_id == run.run_id and item.kind in RERUN_EVIDENCE:
            return {"class": CLASS_FLAKY, "evidence": f"{item.kind} in run {run.run_id}"}
    if run.base_sha and test in failing_at.get(run.base_sha, set()):
        return {"class": CLASS_TIME_BOMB, "evidence": f"also failed on its base {run.base_sha[:10]}"}
    moment = recorded_moment(run.recorded_at)
    if moment is not None:
        for at, series_run, failing in series:
            if series_run != run.run_id and test in failing and abs(at - moment) <= span:
                return {
                    "class": CLASS_TIME_BOMB,
                    "evidence": f"also failed in main-line run {series_run} within {span}",
                }
    if run.run_id in complete_runs:
        return {"class": CLASS_REAL_GAP, "evidence": "failed in a complete run with no rerun or base failure"}
    for row in by_test.get(test, []):
        if (
            row.run_id == run.run_id
            and row.run_attempt == run.run_attempt
            and row.failed
            and index.recorded_shard(row.attempt, row.job, row.shard)
        ):
            return {
                "class": CLASS_REAL_GAP,
                "evidence": (
                    f"failed in {row.job} shard {row.shard}, which recorded its results, "
                    "with no rerun or base failure; the run stopped before every shard reported"
                ),
            }
    return {"class": CLASS_UNKNOWN, "evidence": "the failing shard left no run record"}


def pr_code_by_attempt(index: RunIndex, pr_numbers: set[str]) -> dict[tuple[str, str], str]:
    attempts = [attempt for attempt in index.attempts.values() if attempt.pr_number in pr_numbers and attempt.head_sha]
    queued = {attempt.head_sha for attempt in attempts if attempt.event == QUEUE_EVENT}
    fetch_missing_commits(queued)
    present = sorted(sha for sha in queued if has_commit(sha))
    pr_heads: dict[str, str] = {}
    if present:
        listing = impacted_tests.run_git("rev-list", "--no-walk=unsorted", "--parents", *present, cwd=REPO)
        for line in listing.splitlines():
            sha, *parents = line.split()
            if len(parents) == 2:
                pr_heads[sha] = parents[1]
    codes: dict[tuple[str, str], str] = {}
    for attempt in attempts:
        code = pr_heads.get(attempt.head_sha, "") if attempt.event == QUEUE_EVENT else attempt.head_sha
        if code:
            codes[attempt.key] = code
    return codes


def passed_on_same_code(
    runs: list[Run],
    counted: dict[str, set[str]],
    index: RunIndex,
    by_test: dict[str, list[Result]],
    codes: dict[tuple[str, str], str],
) -> dict[str, set[str]]:
    failed_in: dict[tuple[str, str], set[str]] = defaultdict(set)
    for test, rows in by_test.items():
        for row in rows:
            if row.failed:
                failed_in[row.attempt].add(test)
    by_pr: dict[str, list[Attempt]] = defaultdict(list)
    for attempt in index.complete:
        if attempt.event == QUEUE_EVENT and attempt.pr_number and attempt.key in codes:
            by_pr[attempt.pr_number].append(attempt)
    found: dict[str, set[str]] = {}
    for run in runs:
        key = (run.run_id, run.run_attempt)
        tests = counted.get(run.run_id, set())
        code = codes.get(key)
        found[run.run_id] = set()
        if not tests or not code:
            continue
        for other in by_pr[run.pr_number]:
            if other.key == key or codes[other.key] != code:
                continue
            ran = set().union(
                *(
                    index.files_run.get((other.run_id, other.run_attempt, job, shard), set())
                    for job, shard in other.jobs - other.empty_jobs
                )
            )
            broken_files = {source_file(test) for test in failed_in[other.key]}
            found[run.run_id] |= {
                test for test in tests if source_file(test) in ran and source_file(test) not in broken_files
            }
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


def test_file_contents() -> dict[str, bytes]:
    listed = impacted_tests.run_git(
        "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "tests/", "connectors/", cwd=REPO
    )
    contents: dict[str, bytes] = {}
    for rel in dict.fromkeys(listed.split("\0")):
        if not rel or not impacted_tests.is_test_path(rel):
            continue
        try:
            contents[rel] = (REPO / rel).read_bytes()
        except OSError:
            continue
    return contents


def grep_in(contents: dict[str, bytes]) -> Callable[[Path, str], set[str]]:
    def grep(_repo: Path, token: str) -> set[str]:
        needle = token.encode()
        return {rel for rel, body in contents.items() if needle in body}

    return grep


def grep_from_memory() -> None:
    setattr(impacted_tests, "grep_one_token", grep_in(test_file_contents()))


@contextmanager
def grep_in_memory_for_replay() -> Iterator[None]:
    original = impacted_tests.grep_one_token
    grep_from_memory()
    try:
        yield
    finally:
        setattr(impacted_tests, "grep_one_token", original)


def replay(jobs: list[tuple[str, str, list[str]]], workers: int) -> list[dict[str, Any]]:
    with grep_in_memory_for_replay():
        if workers <= 1:
            return [replay_one(job) for job in jobs]
        with ProcessPoolExecutor(max_workers=workers, initializer=grep_from_memory) as pool:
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
    stage = "map_unreadable"
    try:
        loaded, durations = cached_coverage_inputs(map_path)
        stage = "commit_unresolvable"
        repo = coverage_select.Repo(REPO, base_sha, head_sha)
        stage = "selector_failed"
        result = selection_output(repo, coverage_select.Selector(repo, loaded).run(), loaded, durations)
        pr_lane = selection_output(repo, coverage_select.Selector(repo, loaded, True).run(), loaded, durations)
    except COVERAGE_ERRORS as error:
        return {"run_id": run_id, "error": f"{stage} ({type(error).__name__})"}
    return {"run_id": run_id, **result, "pr_lane": pr_lane}


def selection_output(
    repo: coverage_select.Repo, selection: Any, loaded: dict | None, durations: dict[str, float]
) -> dict[str, Any]:
    if selection.full:
        return {"scope": "full", "selected": sorted(repo.test_files_under("")), "nodes": [], "share": 1.0}
    total = sum(durations.values())
    return {
        "scope": "coverage" if loaded is not None else "rules",
        "selected": sorted(selection.files),
        "nodes": sorted(selection.tests),
        "share": coverage_select.estimate_seconds(selection, durations) / total if total else 0.0,
    }


def coverage_row(found: dict[str, Any]) -> dict[str, Any]:
    return {
        "scope": found["scope"],
        "share": found["share"],
        "selected_set": set(found["selected"]),
        "selected_nodes": set(found["nodes"]),
    }


def has_commit(sha: str) -> bool:
    try:
        impacted_tests.run_git("cat-file", "-e", f"{sha}^{{commit}}", cwd=REPO)
    except RuntimeError:
        return False
    return True


def fetch_missing_commits(shas: set[str]) -> int:
    missing = sorted(sha for sha in shas if sha and not has_commit(sha))
    if not missing:
        return 0
    try:
        impacted_tests.run_git("fetch", "--no-tags", "--quiet", "origin", *missing, cwd=REPO)
    except RuntimeError:
        for sha in missing:
            try:
                impacted_tests.run_git("fetch", "--no-tags", "--quiet", "origin", sha, cwd=REPO)
            except RuntimeError:
                continue
    return sum(1 for sha in missing if has_commit(sha))


def replay_coverage(jobs: list[tuple[str, str, str, str]], workers: int) -> list[dict[str, Any]]:
    with grep_in_memory_for_replay():
        if workers <= 1:
            return [coverage_one(job) for job in jobs]
        with ProcessPoolExecutor(max_workers=workers, initializer=grep_from_memory) as pool:
            return list(pool.map(coverage_one, jobs, chunksize=4))


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


def is_selected(row: dict[str, Any], test: str) -> bool:
    return source_file(test) in row["selected_set"] or coverage_map_module.test_id(test) in row.get(
        "selected_nodes", ()
    )


def missed_tests(row: dict[str, Any]) -> list[str]:
    return sorted(test for test in row["failing"] if not is_selected(row, test))


def missed_run_ids(replayed: list[dict[str, Any]]) -> list[str]:
    return sorted(row["run_id"] for row in replayed if missed_tests(row))


def summarize(replayed: list[dict[str, Any]]) -> dict[str, Any]:
    with_failures = [row for row in replayed if row["failing"]]
    caught = [row for row in with_failures if any(is_selected(row, test) for test in row["failing"])]
    strict = [row for row in with_failures if all(is_selected(row, test) for test in row["failing"])]
    runs_with_misses = sum(1 for row in with_failures if missed_tests(row))
    failing_total = sum(len(row["failing"]) for row in with_failures)
    failing_hit = sum(1 for row in with_failures for test in row["failing"] if is_selected(row, test))
    shares = [row["share"] for row in replayed]
    groups = pr_groups(replayed)
    classes = {name: 0 for name in CLASS_SEVERITY}
    for group in groups.values():
        classes[group_class(group)] += 1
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
        "prs_with_real_failures": len(
            {pr_key(row, position) for position, row in enumerate(replayed) if row["failing"]}
        ),
        "prs_with_missed_tests": len(groups),
        "pr_miss_classes": classes,
        "selection_share_median": statistics.median(shares) if shares else None,
        "selection_share_p90": percentile(shares, 0.9) if shares else None,
        "scopes": dict(scopes),
    }


def pr_key(row: dict[str, Any], position: int) -> str:
    if row.get("pr_number"):
        return f"pr:{row['pr_number']}"
    if row.get("run_id"):
        return f"run:{row['run_id']}"
    return f"row:{position}"


def pr_groups(replayed: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for position, row in enumerate(replayed):
        missed = missed_tests(row)
        if not missed:
            continue
        group = groups.setdefault(
            pr_key(row, position), {"pr": row.get("pr_number") or None, "run_ids": [], "tests": {}, "last": 0}
        )
        group["run_ids"].append(row.get("run_id", ""))
        group["last"] = position
        for test in missed:
            found = row.get("classification", {}).get(test, UNKNOWN_CLASSIFICATION)
            known = group["tests"].get(test)
            if known is None or CLASS_EVIDENCE_RANK[found["class"]] < CLASS_EVIDENCE_RANK[known["class"]]:
                group["tests"][test] = found
    return groups


def group_class(group: dict[str, Any]) -> str:
    return max((item["class"] for item in group["tests"].values()), key=CLASS_SEVERITY.__getitem__)


def miss_prs(replayed: list[dict[str, Any]], shown: int) -> list[dict[str, Any]]:
    rows = []
    for key, group in pr_groups(replayed).items():
        tests = sorted(group["tests"], key=lambda test: (group["tests"][test]["class"] != group_class(group), test))
        rows.append(
            {
                "pr": group["pr"],
                "key": key,
                "run_ids": group["run_ids"],
                "class": group_class(group),
                "missed_count": len(tests),
                "missed": [{"test": test, **group["tests"][test]} for test in tests[:5]],
                "last": group["last"],
            }
        )
    rows.sort(key=lambda row: (-CLASS_SEVERITY[row["class"]], -row.pop("last")))
    return rows[:shown]


def misses(replayed: list[dict[str, Any]], shown: int) -> list[dict[str, Any]]:
    rows = []
    for row in replayed:
        missed = missed_tests(row)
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
    return rows[::-1][:shown]


def spread(items: list[Any], count: int) -> list[Any]:
    if count <= 0:
        return []
    if len(items) <= count:
        return list(items)
    return [items[(index * len(items)) // count] for index in range(count)]


def side_by_side(replayed: list[dict[str, Any]], shown: int) -> dict[str, Any]:
    attempted = [row for row in replayed if row.get("coverage") is not None]
    failed = [row for row in attempted if "error" in row["coverage"]]
    evaluated = [row for row in attempted if "error" not in row["coverage"]]
    swapped = [{**row, **row["coverage"]} for row in evaluated]
    pr_lane = [{**row, **row["coverage"].get("pr_lane", row["coverage"])} for row in evaluated]
    reasons: dict[str, int] = defaultdict(int)
    for row in failed:
        reasons[row["coverage"]["error"]] += 1
    return {
        "runs_not_evaluated": len(replayed) - len(attempted),
        "runs_evaluated": len(evaluated),
        "defect_runs": sum(1 for row in replayed if row["failing"]),
        "defect_runs_evaluated": sum(1 for row in evaluated if row["failing"]),
        "evaluation_errors": len(failed),
        "defect_runs_with_errors": sum(1 for row in failed if row["failing"]),
        "error_reasons": dict(sorted(reasons.items(), key=lambda item: (-item[1], item[0]))),
        "missed_run_ids": missed_run_ids(swapped),
        "overall": summarize(swapped),
        "current_selector_on_same_runs": summarize(evaluated),
        "by_event": {
            event: summarize([row for row in swapped if row["event"] == event])
            for event in sorted({row["event"] for row in swapped})
        },
        "misses": misses(swapped, shown),
        "miss_prs": miss_prs(swapped, shown),
        "pr_lane": {
            "missed_run_ids": missed_run_ids(pr_lane),
            "overall": summarize(pr_lane),
            "misses": misses(pr_lane, shown),
            "miss_prs": miss_prs(pr_lane, shown),
        },
    }


def coverage_complete(section: dict[str, Any]) -> bool:
    return (
        section["runs_evaluated"] > 0
        and section["defect_runs_with_errors"] == 0
        and (section["defect_runs"] == 0 or section["defect_runs_evaluated"] > 0)
        and not section.get("defect_runs_over_cap")
    )


def percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def window_line(window: dict[str, Any]) -> str:
    events = ", ".join(f"{count} {event}" for event, count in window["runs_by_event"].items()) or "none"
    line = (
        f"Window from {window['since'] or 'n/a'}: runs recorded {window['first_run_at'] or 'n/a'} "
        f"to {window['last_run_at'] or 'n/a'}, {window['runs_recorded']} runs ({events})"
    )
    if window["runs_left_out_by_cap"]:
        line += f", {window['runs_left_out_by_cap']} oldest left out by --max-runs"
    return line


def pr_miss_lines(summary: dict[str, Any], prs: list[dict[str, Any]], title: str) -> list[str]:
    if not summary["prs_with_missed_tests"]:
        return []
    classes = summary["pr_miss_classes"]
    lines = [
        "",
        (
            f"{title}: {summary['prs_with_missed_tests']} of "
            f"{summary['prs_with_real_failures']} defective changes "
            f"({', '.join(f'{count} {name}' for name, count in classes.items())})."
        ),
    ]
    for miss in prs:
        first = miss["missed"][0]
        label = f"PR {miss['pr']}" if miss["pr"] else miss["key"]
        lines.append(
            f"- {label} ({len(miss['run_ids'])} runs): {miss['class']}, {miss['missed_count']} tests, "
            f"e.g. `{first['test']}` ({first['evidence']})"
        )
    return lines


def render_markdown(report: dict[str, Any]) -> str:
    total = report["overall"]
    lines = [
        f"### Selection recall, last {report['window_days']} days",
        "",
        window_line(report["window"]) + ".",
        "",
        (
            f"Replayed {total['runs_replayed']} full-result runs through the selector on this checkout "
            f"(skipped: {report['skipped']}). Failures of quarantined, flaky-scored and rerun-flaky tests, "
            f"failures already present in the previous run, and failures shared by at least "
            f"{report['shared_breakage_prs']} pull requests that did not change the test's file within "
            f"{report['shared_breakage_hours']} hours, and failures of a test whose file ran without a failure "
            f"in another run of the same pull request's code are not counted "
            f"({report['excluded_failures']})."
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
    lines += pr_miss_lines(total, report["miss_prs"], "Misses counted once per pull request")
    section = report.get("coverage_selector")
    if section:
        used = "rule layer plus coverage map" if section["map_used"] else "rule layer only, no coverage map yet"
        lines += [
            "",
            f"### Coverage selector ({used})",
            "",
            (
                f"Evaluated: every run with a real defect plus {section['green_runs_sampled']} sampled green runs "
                f"(cap {section['green_sample_cap']}); not evaluated: {section['runs_not_evaluated']}; "
                f"failed to evaluate: {section['evaluation_errors']} ({section['defect_runs_with_errors']} with a real defect); "
                f"runs with a real defect left out by the cap of {section['defect_run_cap']}: "
                f"{section['defect_runs_over_cap']}."
            ),
            "",
            "| Selector on the same runs | Runs with real failures | Change-level recall | Test-level recall | Median size |",
            "| --- | --- | --- | --- | --- |",
        ]
        for label, row in [
            ("coverage", section["overall"]),
            *((f"coverage, {event}", summary) for event, summary in sorted(section["by_event"].items())),
            ("current", section["current_selector_on_same_runs"]),
        ]:
            lines.append(
                f"| {label} | {row['runs_with_real_failures']} | {percent(row['change_level_recall'])} "
                f"| {percent(row['test_level_recall'])} | {percent(row['selection_share_median'])} |"
            )
        if not coverage_complete(section):
            lines += ["", "Coverage comparison incomplete, not usable for the switching gate."]
        for reason, count in section["error_reasons"].items():
            lines.append(f"- evaluation error ({count} runs): {reason}")
        for miss in section["misses"]:
            lines.append(
                f"- coverage miss: run {miss['run_id']} ({miss['event']}, `{miss['head_sha'][:10]}`): "
                f"{miss['missed_count']} tests, e.g. `{miss['missed'][0]}`"
            )
        lines += pr_miss_lines(section["overall"], section["miss_prs"], "Coverage misses counted once per pull request")
    return "\n".join(lines) + "\n"


def log_phase(name: str, started: float, items: int) -> float:
    now = time.monotonic()
    print(f"shadow_recall: {name}: {now - started:.0f} s, {items} items", file=sys.stderr, flush=True)
    return now


def build_report(
    runs: list[Run],
    changed: dict[str, set[str]],
    excluded: set[str],
    by_test: dict[str, list[Result]],
    index: RunIndex,
    window_days: int,
    workers: int,
    max_runs: int | None,
    shown: int,
    coverage_map: Path | None = None,
    evaluate_coverage: bool = False,
    coverage_max_defect_runs: int = DEFAULT_COVERAGE_DEFECT_RUNS,
    coverage_green_sample: int = DEFAULT_COVERAGE_GREEN_SAMPLE,
    source_label: str = "keboola",
    shared_breakage_prs: int = DEFAULT_MULTI_CULPRITS,
    shared_breakage_hours: int = DEFAULT_SHARED_BREAKAGE_HOURS,
    since: datetime | None = None,
    pr_codes: dict[tuple[str, str], str] | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    failures = new_failures(runs)
    shared = shared_breakage(runs, failures, changed, shared_breakage_prs, timedelta(hours=shared_breakage_hours))
    started = log_phase("new failures and shared breakage", started, len(runs))
    fill_bases(runs)
    skipped: dict[str, int] = defaultdict(int)
    jobs: list[tuple[str, str, list[str]]] = []
    kept: list[Run] = []
    considered = runs if max_runs is None else runs[len(runs) - min(len(runs), max_runs) :]
    for run in considered:
        paths = sorted(changed.get(run.run_id, ()))
        if not paths and run.base_sha and run.head_sha:
            paths = git_changed(run.base_sha, run.head_sha) or []
        if not paths:
            skipped["no changed files"] += 1
            continue
        jobs.append((run.run_id, run.head_sha, paths))
        kept.append(run)
    started = log_phase("changed files", started, len(jobs))
    outputs = replay(jobs, workers)
    started = log_phase("impacted replay", started, len(jobs))
    excluded_counts = {
        "quarantined_or_flaky": 0,
        "carried_over": 0,
        "shared_breakage": 0,
        "test_file_gone": 0,
        "passed_on_same_code": 0,
    }
    counted_by_run: dict[str, set[str]] = {}
    failing_at: dict[str, set[str]] = defaultdict(set)
    for run in runs:
        if run.head_sha:
            failing_at[run.head_sha] |= run.failing
    series = [
        (moment, run.run_id, run.failing)
        for run in runs
        if run.event in SERIES_EVENTS and run.failing and (moment := recorded_moment(run.recorded_at)) is not None
    ]
    complete_runs = {attempt.run_id for attempt in index.complete}
    classified: dict[str, dict[str, dict[str, str]]] = {}
    for run in kept:
        counted = set()
        for test in run.failing:
            if test in excluded:
                excluded_counts["quarantined_or_flaky"] += 1
            elif test not in failures[run.run_id]:
                excluded_counts["carried_over"] += 1
            elif test in shared[run.run_id]:
                excluded_counts["shared_breakage"] += 1
            elif not (REPO / source_file(test)).is_file():
                excluded_counts["test_file_gone"] += 1
            else:
                counted.add(test)
        counted_by_run[run.run_id] = counted
    same_code = passed_on_same_code(kept, counted_by_run, index, by_test, pr_codes or {})
    for run in kept:
        cleared = counted_by_run[run.run_id] & same_code[run.run_id]
        excluded_counts["passed_on_same_code"] += len(cleared)
        counted = counted_by_run[run.run_id] - cleared
        counted_by_run[run.run_id] = counted
        classified[run.run_id] = {
            test: classify_miss(
                test,
                run,
                by_test,
                changed,
                index,
                failing_at,
                series,
                complete_runs,
                timedelta(hours=shared_breakage_hours),
            )
            for test in counted
        }
    started = log_phase("miss classification", started, len(kept))
    coverage_outputs: dict[str, dict[str, Any]] = {}
    sampled_green = 0
    defect_runs_over_cap = 0
    if evaluate_coverage:
        evaluable = [run for run in kept if run.base_sha and run.head_sha]
        defect_runs = [run for run in evaluable if counted_by_run[run.run_id]]
        defect_runs_over_cap = max(0, len(defect_runs) - coverage_max_defect_runs)
        defect_runs = defect_runs[defect_runs_over_cap:]
        green_runs = spread([run for run in evaluable if not counted_by_run[run.run_id]], coverage_green_sample)
        sampled_green = len(green_runs)
        chosen = {run.run_id for run in defect_runs + green_runs}
        coverage_jobs = [
            (run.run_id, run.base_sha, run.head_sha, str(coverage_map) if coverage_map else "")
            for run in evaluable
            if run.run_id in chosen
        ]
        fetch_missing_commits({sha for job in coverage_jobs for sha in job[1:3]})
        started = log_phase("fetch missing commits", started, len(coverage_jobs))
        coverage_outputs = {out["run_id"]: out for out in replay_coverage(coverage_jobs, workers)}
        started = log_phase("coverage replay", started, len(coverage_jobs))
    replayed = []
    for run, output in zip(kept, outputs, strict=True):
        counted = counted_by_run[run.run_id]
        found = coverage_outputs.get(run.run_id)
        coverage = None
        if found is not None and "error" in found:
            coverage = {"error": found["error"]}
        elif found is not None:
            coverage = {**coverage_row(found), "pr_lane": coverage_row(found["pr_lane"])}
        replayed.append(
            {
                **output,
                "coverage": coverage,
                "event": run.event,
                "head_sha": run.head_sha,
                "failing": counted,
                "pr_number": run.pr_number,
                "classification": classified[run.run_id],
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
            "defect_runs_over_cap": defect_runs_over_cap,
            **side_by_side(replayed, shown),
        }
    return {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_days": window_days,
        "window": window_of(runs, considered, since),
        "shared_breakage_prs": shared_breakage_prs,
        "shared_breakage_hours": shared_breakage_hours,
        "skipped": dict(skipped),
        "excluded_failures": excluded_counts,
        "overall": summarize(replayed),
        "by_event": {event: summarize(rows) for event, rows in by_event.items()},
        "misses": misses(replayed, shown),
        "miss_prs": miss_prs(replayed, shown),
        "missed_run_ids": missed_run_ids(replayed),
        "source": source_label,
        "coverage_selector": coverage_section,
    }


def window_of(runs: list[Run], considered: list[Run], since: datetime | None) -> dict[str, Any]:
    return {
        "since": since.strftime("%Y-%m-%dT%H:%M:%SZ") if since else None,
        "first_run_at": runs[0].recorded_at if runs else None,
        "last_run_at": runs[-1].recorded_at if runs else None,
        "runs_recorded": len(runs),
        "runs_left_out_by_cap": len(runs) - len(considered),
        "runs_by_event": dict(sorted(Counter(run.event for run in runs).items())),
    }


def excluded_tests(
    by_test: dict[str, list[Result]],
    flaky_ids: set[str],
    quarantine: list[str],
) -> set[str]:
    return {test for test in by_test if test in flaky_ids or is_quarantined(test, quarantine)}


def non_negative(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError(f"{value} is negative")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replay the current selector over recorded full-result CI runs.")
    parser.add_argument("--days", type=int, default=DEFAULT_WINDOW_DAYS)
    parser.add_argument("--events", default=",".join(DEFAULT_EVENTS))
    parser.add_argument(
        "--max-runs", type=int, help="replay only the newest N runs of the window; the whole window without it"
    )
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--misses", type=int, default=DEFAULT_MISSES_SHOWN)
    parser.add_argument("--quarantine", type=Path, default=REPO / "tests" / "quarantine.json")
    parser.add_argument("--flaky-report", type=Path, help="a flakiness_score.py JSON report; scored here when absent")
    parser.add_argument(
        "--shared-breakage-prs",
        type=int,
        default=DEFAULT_MULTI_CULPRITS,
        help="pull requests that must fail a test without changing its file before its failures stop counting",
    )
    parser.add_argument(
        "--shared-breakage-hours",
        type=int,
        default=DEFAULT_SHARED_BREAKAGE_HOURS,
        help="how close in time those pull requests' failures must be to the failure they excuse",
    )
    parser.add_argument(
        "--coverage-select",
        action="store_true",
        help="also replay scripts/ci/coverage_select.py over the same runs, side by side",
    )
    parser.add_argument(
        "--coverage-max-defect-runs",
        type=non_negative,
        default=DEFAULT_COVERAGE_DEFECT_RUNS,
        help="most recent runs with a real defect the coverage selector evaluates",
    )
    parser.add_argument(
        "--coverage-green-sample",
        type=non_negative,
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
    started = time.monotonic()
    by_test = load_results(source, since - RESULTS_LOOKBACK)
    changed = load_changed(source, since)
    index = load_runs(source, since)
    by_test = within_window(by_test, index, since)
    started = log_phase("load test data", started, len(by_test))
    if args.flaky_report and args.flaky_report.is_file():
        flaky_ids = set(json.loads(args.flaky_report.read_text(encoding="utf-8"))["flaky_test_ids"])
    else:
        scored = score_tests(by_test, changed, index)
        flaky_ids = {item.test_id for item in candidates(scored, DEFAULT_MIN_EVENTS, DEFAULT_MIN_SCORE)}
    flaky_ids |= rerun_flaky(by_test, changed, index, DEFAULT_MIN_EVENTS)
    runs = collect_runs(by_test, index, frozenset(args.events.split(",")))
    started = log_phase("flaky scoring and run collection", started, len(runs))
    pr_codes = pr_code_by_attempt(index, {run.pr_number for run in runs if run.failing and run.pr_number})
    log_phase("pull request code of each attempt", started, len(pr_codes))
    report = build_report(
        runs,
        changed,
        excluded_tests(by_test, flaky_ids, quarantined_prefixes(args.quarantine)),
        by_test,
        index,
        args.days,
        max(1, args.jobs),
        args.max_runs,
        args.misses,
        args.coverage_map if args.coverage_map and args.coverage_map.is_file() else None,
        args.coverage_select,
        args.coverage_max_defect_runs,
        args.coverage_green_sample,
        "csv export" if args.from_dir else "keboola",
        args.shared_breakage_prs,
        args.shared_breakage_hours,
        since,
        pr_codes,
    )
    args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    args.markdown.write_text(render_markdown(report), encoding="utf-8")
    overall = report["overall"]
    print(
        f"{window_line(report['window'])}; {overall['runs_replayed']} runs replayed, "
        f"change-level recall {percent(overall['change_level_recall'])}, "
        f"test-level recall {percent(overall['test_level_recall'])}, report in {args.json}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
