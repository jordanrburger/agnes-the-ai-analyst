#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from scripts.ci import coverage_map as coverage_map_module
from scripts.ci.test_data import DirectorySource, Source, open_source, window_start

QUEUE_EVENT = "merge_group"
FAILED = frozenset({"failed", "error"})
DEFAULT_WINDOW_DAYS = 60
DEFAULT_MULTI_CULPRITS = 3
DEFAULT_MASS_FILES = 50
REASON_RERUN_GREEN = "rerun_green"
REASON_PASSED_ELSEWHERE = "passed_elsewhere"
REASON_MULTI_CULPRIT = "multi_culprit"
WHOLE_RUN_JOB = ("test", "")


def base_test_id(test_id: str) -> str:
    return test_id.split("[", 1)[0]


def source_file(test_id: str) -> str:
    return test_id.split("::", 1)[0]


def week_of(stamp: str) -> str:
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return ""
    year, week, _ = moment.isocalendar()
    return f"{year}-W{week:02d}"


@dataclass
class Attempt:
    run_id: str
    number: int
    event: str
    head_sha: str
    base_sha: str
    pr_number: str
    recorded_at: str
    jobs: set[tuple[str, str]] = field(default_factory=set)
    failing: dict[str, tuple[str, str]] = field(default_factory=dict)


@dataclass
class QueueRun:
    run_id: str
    head_sha: str
    base_sha: str
    pr_number: str
    recorded_at: str
    attempts: list[Attempt]

    @property
    def first(self) -> Attempt:
        return self.attempts[0]

    @property
    def failing(self) -> dict[str, tuple[str, str]]:
        return self.first.failing


class MergedSource(Source):
    def __init__(self, primary: Source, extras: list[Source]) -> None:
        self.primary = primary
        self.extras = extras

    def rows(self, table: str, since: datetime) -> Iterator[dict[str, str]]:
        yield from self.primary.rows(table, since)
        known = {row["run_id"] for row in self.primary.rows("test_runs", since)}
        for extra in self.extras:
            for row in extra.rows(table, since):
                if row["run_id"] not in known:
                    yield row


def attempt_number(value: str) -> int:
    return int(value) if value.isdigit() else 0


def load_attempts(source: Source, since: datetime) -> dict[tuple[str, int], Attempt]:
    attempts: dict[tuple[str, int], Attempt] = {}
    for row in source.rows("test_runs", since):
        key = (row["run_id"], attempt_number(row.get("run_attempt", "")))
        attempt = attempts.get(key)
        if attempt is None:
            attempt = attempts[key] = Attempt(
                row["run_id"],
                key[1],
                row.get("event", ""),
                row.get("head_sha", ""),
                row.get("base_sha", ""),
                row.get("pr_number", ""),
                row.get("recorded_at", ""),
            )
        attempt.recorded_at = min(attempt.recorded_at, row.get("recorded_at", "")) or attempt.recorded_at
        attempt.jobs.add((row.get("job", ""), row.get("shard", "")))
    for row in source.rows("test_results", since):
        attempt = attempts.get((row["run_id"], attempt_number(row.get("run_attempt", ""))))
        if attempt is None or row.get("outcome") not in FAILED or row.get("passed_on_rerun") == "true":
            continue
        attempt.failing[base_test_id(row["test_id"])] = (row.get("job", ""), row.get("shard", ""))
    return attempts


def queue_runs(attempts: dict[tuple[str, int], Attempt]) -> list[QueueRun]:
    by_run: dict[str, list[Attempt]] = defaultdict(list)
    for attempt in attempts.values():
        if attempt.event == QUEUE_EVENT:
            by_run[attempt.run_id].append(attempt)
    runs = []
    for run_id, items in by_run.items():
        items.sort(key=lambda item: item.number)
        first = items[0]
        runs.append(QueueRun(run_id, first.head_sha, first.base_sha, first.pr_number, first.recorded_at, items))
    return sorted(runs, key=lambda run: (run.recorded_at, run.run_id))


def trace_origins(runs: list[QueueRun]) -> dict[tuple[str, str], str]:
    by_head: dict[str, list[QueueRun]] = defaultdict(list)
    origin: dict[tuple[str, str], str] = {}
    for run in runs:
        ahead = by_head.get(run.base_sha)
        for test in run.failing:
            if ahead and test in ahead[-1].failing:
                origin[(run.run_id, test)] = origin[(ahead[-1].run_id, test)]
            else:
                origin[(run.run_id, test)] = run.run_id
        by_head[run.head_sha].append(run)
    return origin


def passed_job(attempt: Attempt, job: tuple[str, str], test: str) -> bool:
    if test in attempt.failing:
        return False
    return WHOLE_RUN_JOB in attempt.jobs or (job in attempt.jobs and job not in attempt.failing.values())


def rerun_green(run: QueueRun, test: str) -> bool:
    job = run.failing[test]
    return any(passed_job(later, job, test) for later in run.attempts[1:])


def passed_elsewhere(run: QueueRun, test: str, attempts: dict[tuple[str, int], Attempt]) -> bool:
    job = run.failing[test]
    return any(
        other.head_sha == run.head_sha and other.run_id != run.run_id and passed_job(other, job, test)
        for other in attempts.values()
    )


def culprit_counts(
    roots: dict[str, list[str]], by_id: dict[str, QueueRun], changed: dict[str, set[str]], mass_files: int
) -> dict[str, set[str]]:
    culprits: dict[str, set[str]] = defaultdict(set)
    for run_id, tests in roots.items():
        if len({source_file(test) for test in tests}) >= mass_files:
            continue
        if run_id not in changed:
            continue
        for test in tests:
            if source_file(test) not in changed[run_id]:
                culprits[test].add(by_id[run_id].pr_number or run_id)
    return culprits


def build_incidents(
    attempts: dict[tuple[str, int], Attempt],
    changed: dict[str, set[str]],
    multi_culprits: int = DEFAULT_MULTI_CULPRITS,
    mass_files: int = DEFAULT_MASS_FILES,
) -> list[dict[str, Any]]:
    runs = queue_runs(attempts)
    by_id = {run.run_id: run for run in runs}
    origin = trace_origins(runs)
    roots: dict[str, list[str]] = defaultdict(list)
    cascade: dict[str, set[str]] = defaultdict(set)
    for (run_id, test), root in origin.items():
        if root == run_id:
            roots[run_id].append(test)
        else:
            cascade[root].add(run_id)
    culprits = culprit_counts(roots, by_id, changed, mass_files)
    incidents = []
    for run in runs:
        tests = sorted(roots.get(run.run_id, []))
        if not tests:
            continue
        reasons: dict[str, list[str]] = {}
        for test in tests:
            found = []
            if rerun_green(run, test):
                found.append(REASON_RERUN_GREEN)
            if passed_elsewhere(run, test, attempts):
                found.append(REASON_PASSED_ELSEWHERE)
            if (
                len(culprits[test]) >= multi_culprits
                and run.run_id in changed
                and source_file(test) not in changed[run.run_id]
            ):
                found.append(REASON_MULTI_CULPRIT)
            if found:
                reasons[test] = found
        followers = sorted(cascade.get(run.run_id, set()), key=lambda run_id: by_id[run_id].recorded_at)
        incidents.append(
            {
                "incident_id": run.run_id,
                "culprit_run_id": run.run_id,
                "culprit_head_sha": run.head_sha,
                "culprit_base_sha": run.base_sha,
                "pr_number": run.pr_number,
                "recorded_at": run.recorded_at,
                "week": week_of(run.recorded_at),
                "attempts": len(run.attempts),
                "failing_tests": tests,
                "failing_files": sorted({source_file(test) for test in tests}),
                "mass": len({source_file(test) for test in tests}) >= mass_files,
                "requeue_of": "",
                "flaky_reasons": reasons,
                "flaky": len(reasons) == len(tests),
                "cascade_run_ids": followers,
                "cascade_prs": sorted({by_id[run_id].pr_number for run_id in followers if by_id[run_id].pr_number}),
                "changed_files": sorted(changed.get(run.run_id, ())),
                "full_suite_only": None,
                "pr_lane": {},
            }
        )
    mark_requeues(incidents)
    return incidents


def mark_requeues(incidents: list[dict[str, Any]]) -> None:
    first: dict[str, dict[str, str]] = defaultdict(dict)
    for incident in incidents:
        pr = incident["pr_number"]
        seen = first[pr]
        earlier = [seen[test] for test in incident["failing_tests"] if test in seen]
        if pr and earlier:
            incident["requeue_of"] = earlier[0]
        for test in incident["failing_tests"]:
            seen.setdefault(test, incident["incident_id"])


def counts(incident: dict[str, Any]) -> bool:
    return not (incident["flaky"] or incident["mass"] or incident["requeue_of"])


def load_changed(source: Source, since: datetime) -> dict[str, set[str]]:
    changed: dict[str, set[str]] = defaultdict(set)
    for row in source.rows("changed_files", since):
        changed[row["run_id"]].add(row["file_path"])
    return changed


def fill_changed(runs: list[QueueRun], changed: dict[str, set[str]]) -> None:
    from scripts.ci import shadow_recall

    missing = [run for run in runs if run.failing and run.run_id not in changed and run.base_sha and run.head_sha]
    shadow_recall.fetch_missing_commits({sha for run in missing for sha in (run.base_sha, run.head_sha)})
    for run in missing:
        paths = shadow_recall.git_changed(run.base_sha, run.head_sha)
        if paths is not None:
            changed[run.run_id] = set(paths)


def annotate_pr_lane(incidents: list[dict[str, Any]], map_path: Path | None, workers: int) -> None:
    from scripts.ci import shadow_recall

    jobs = []
    for incident in incidents:
        paths = incident["changed_files"] or shadow_recall.git_changed(
            incident["culprit_base_sha"], incident["culprit_head_sha"]
        )
        if paths:
            jobs.append((incident["incident_id"], incident["culprit_head_sha"], list(paths)))
            incident["changed_files"] = list(paths)
    selected = {out["run_id"]: out for out in shadow_recall.replay(jobs, workers)}
    covered: dict[str, dict[str, Any]] = {}
    if map_path is not None:
        coverage_jobs = [
            (item["incident_id"], item["culprit_base_sha"], item["culprit_head_sha"], str(map_path))
            for item in incidents
            if item["culprit_base_sha"] and item["culprit_head_sha"]
        ]
        covered = {out["run_id"]: out for out in shadow_recall.replay_coverage(coverage_jobs, workers)}
    for incident in incidents:
        real = real_files(incident)
        verdicts = {}
        for name, found in (
            ("impacted", selected.get(incident["incident_id"])),
            ("coverage", covered.get(incident["incident_id"])),
        ):
            if found is None or "error" in found:
                continue
            files = set(found["selected"])
            nodes = set(found.get("nodes", ()))
            hit = bool(real & files) or any(coverage_map_module.test_id(test) in nodes for test in real_tests(incident))
            verdicts[name] = {"scope": found["scope"], "caught": hit or found["scope"] == "full"}
        incident["pr_lane"] = verdicts
        if verdicts and real:
            incident["full_suite_only"] = not any(item["caught"] for item in verdicts.values())


def real_tests(incident: dict[str, Any]) -> list[str]:
    reasons = incident["flaky_reasons"]
    return [test for test in incident["failing_tests"] if test not in reasons]


def real_files(incident: dict[str, Any]) -> set[str]:
    return {source_file(test) for test in real_tests(incident)}


def summarize(incidents: list[dict[str, Any]], runs: list[QueueRun]) -> dict[str, Any]:
    failing_runs = [run for run in runs if run.failing]
    real = [item for item in incidents if counts(item)]
    tests = {test for item in incidents for test in item["failing_tests"]}
    return {
        "queue_runs": len(runs),
        "queue_runs_failing_first_attempt": len(failing_runs),
        "cascade_runs": len({run_id for item in incidents for run_id in item["cascade_run_ids"]}),
        "incidents": len(incidents),
        "incidents_flaky": sum(1 for item in incidents if item["flaky"]),
        "incidents_mass": sum(1 for item in incidents if item["mass"] and not item["flaky"]),
        "incidents_requeue": sum(1 for item in incidents if item["requeue_of"]),
        "incidents_real": len(real),
        "distinct_failing_tests": len(tests),
        "distinct_real_files": len({name for item in real for name in real_files(item)}),
        "full_suite_only": sum(1 for item in real if item["full_suite_only"] is True),
        "full_suite_only_unknown": sum(1 for item in real if item["full_suite_only"] is None),
        "by_week": {
            week: sum(1 for item in real if item["week"] == week) for week in sorted({item["week"] for item in real})
        },
    }


CSV_COLUMNS = [
    "incident_id",
    "culprit_run_id",
    "culprit_head_sha",
    "pr_number",
    "recorded_at",
    "week",
    "failing_tests",
    "failing_files",
    "flaky",
    "mass",
    "requeue_of",
    "flaky_reasons",
    "cascade_runs",
    "cascade_prs",
    "full_suite_only",
]


def write_csv(path: Path, incidents: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for item in incidents:
            writer.writerow(
                {
                    **{column: item.get(column, "") for column in CSV_COLUMNS},
                    "failing_tests": ";".join(item["failing_tests"]),
                    "failing_files": ";".join(item["failing_files"]),
                    "flaky_reasons": ";".join(
                        f"{test}={'+'.join(found)}" for test, found in item["flaky_reasons"].items()
                    ),
                    "cascade_runs": len(item["cascade_run_ids"]),
                    "cascade_prs": ";".join(item["cascade_prs"]),
                    "full_suite_only": "" if item["full_suite_only"] is None else str(item["full_suite_only"]).lower(),
                }
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Group merge-queue failures into incidents: a failure that an earlier queue entry already "
        "had is a cascade of that entry, and the first entry is the culprit."
    )
    parser.add_argument("--days", type=int, default=DEFAULT_WINDOW_DAYS)
    parser.add_argument("--from-dir", type=Path, help="read <table>.csv exports from this directory instead of Keboola")
    parser.add_argument(
        "--history-dir",
        type=Path,
        action="append",
        default=[],
        help="extra <table>.csv exports (see mq_log_history.py); runs the primary source already has are ignored",
    )
    parser.add_argument("--multi-culprits", type=int, default=DEFAULT_MULTI_CULPRITS)
    parser.add_argument("--mass-files", type=int, default=DEFAULT_MASS_FILES)
    parser.add_argument("--replay", action="store_true", help="also replay the PR-lane selectors on each culprit diff")
    parser.add_argument("--coverage-map", type=Path, help="with --replay: also replay the coverage selector")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--json", type=Path, default=Path("mq-incidents.json"))
    parser.add_argument("--csv", type=Path, default=Path("mq-incidents.csv"))
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args(argv)
    primary = open_source(args.from_dir, args.timeout)
    if primary is None:
        return 0
    source = MergedSource(primary, [DirectorySource(path) for path in args.history_dir])
    since = window_start(args.days)
    attempts = load_attempts(source, since)
    changed = load_changed(source, since)
    fill_changed(queue_runs(attempts), changed)
    incidents = build_incidents(attempts, changed, args.multi_culprits, args.mass_files)
    if args.replay:
        annotate_pr_lane(incidents, args.coverage_map, args.workers)
    summary = summarize(incidents, queue_runs(attempts))
    report = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "summary": summary,
        "incidents": incidents,
    }
    args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    write_csv(args.csv, incidents)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
