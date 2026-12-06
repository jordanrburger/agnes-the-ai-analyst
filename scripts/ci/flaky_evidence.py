#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TypeVar

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from scripts.ci import mq_triage

DESCRIPTION = (
    "Collect the evidence that a test failed and then passed on the same commit in ci.yml runs (a pass on "
    "pytest's rerun in the merge queue, or a failed attempt of a pull_request run re-run to success) and list "
    "the tests with such evidence in at least --min-runs distinct runs of the window."
)
WORKFLOW = "ci.yml"
MERGE_GROUP = "merge_group"
PULL_REQUEST = "pull_request"
EVENTS = (MERGE_GROUP, PULL_REQUEST)
RERUN_PASS = "rerun_pass"
ATTEMPT_PASS = "failed_attempt_then_rerun_passed"
READ_JOBS = frozenset(
    {"test-shard", "test-pg", "guards", "Web unit tests", "docker-build", "cq-plus-shard", "cq-plus-pg"}
)
RERUN_MESSAGE = re.compile(r"^(.+?) failed once and passed on its rerun")
NODE_ID = re.compile(r"^[A-Za-z0-9_=-]+$")
VITEST_PREFIX = "vitest:"
WEB_ROOT = "web/"
SUITES_PER_QUERY = 10
CHECK_RUNS_READ = 70
ANNOTATIONS_READ = 15
STORE_VERSION = 1
ATTEMPTS = 5
RETRY_WAIT_S = 10
TRANSIENT = re.compile(r"HTTP 5\d\d|timed out|connection reset|EOF", re.IGNORECASE)
TRIAGE_CONFIG = REPO_ROOT / "scripts" / "ci" / "mq_triage.json"
ANNOTATIONS_QUERY = (
    "query($ids: [ID!]!) { nodes(ids: $ids) { ... on CheckSuite { id "
    f"checkRuns(first: {CHECK_RUNS_READ}) {{ nodes {{ annotations(first: {ANNOTATIONS_READ}) "
    "{ nodes { annotationLevel message } } } } } } }"
)


@dataclass(frozen=True)
class Event:
    test: str
    kind: str
    run: str
    at: str


@dataclass(frozen=True)
class Run:
    id: str
    event: str
    attempt: int
    created_at: str
    conclusion: str
    suite: str


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def test_id(signature: str) -> str | None:
    if signature.startswith(VITEST_PREFIX):
        return WEB_ROOT + signature[len(VITEST_PREFIX) :]
    if "::" in signature and signature.startswith(("tests/", "connectors/")):
        return signature.split("[", 1)[0]
    return None


def rerun_tests(annotations: Iterable[dict]) -> list[str]:
    found = []
    for annotation in annotations:
        if annotation.get("annotationLevel") != "WARNING":
            continue
        match = RERUN_MESSAGE.match(annotation.get("message") or "")
        test = test_id(match.group(1)) if match else None
        if test:
            found.append(test)
    return found


def attempt_tests(failures: Iterable[mq_triage.Failure]) -> list[str]:
    return [test for failure in failures if failure.kind == mq_triage.TEST and (test := test_id(failure.signature))]


def flagged(events: Iterable[Event], as_of: datetime, window: timedelta, min_runs: int) -> dict[str, list[Event]]:
    by_test: dict[str, dict[str, Event]] = defaultdict(dict)
    for event in events:
        if as_of - window <= parse_time(event.at) < as_of:
            by_test[event.test].setdefault(event.run, event)
    return {
        test: sorted(runs.values(), key=lambda event: event.at)
        for test, runs in sorted(by_test.items())
        if len(runs) >= min_runs
    }


class Store:
    def __init__(self, runs: dict[str, dict], events: list[Event]) -> None:
        self.runs = runs
        self.events = events

    @classmethod
    def load(cls, path: Path) -> Store:
        if not path.is_file():
            return cls({}, [])
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version") != STORE_VERSION:
            return cls({}, [])
        return cls(data["runs"], [Event(**row) for row in data["events"]])

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": STORE_VERSION, "runs": self.runs, "events": [vars(event) for event in self.events]}
        path.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")

    def read(self, run: Run) -> bool:
        return self.runs.get(run.id, {}).get("attempt") == run.attempt

    def record(self, run: Run, tests: Iterable[str], kind: str) -> None:
        self.events = [event for event in self.events if not (event.run == run.id and event.kind == kind)]
        self.events += [Event(test, kind, run.id, run.created_at) for test in dict.fromkeys(tests)]
        self.runs[run.id] = {"attempt": run.attempt, "created_at": run.created_at}

    def prune(self, since: datetime) -> None:
        self.runs = {key: row for key, row in self.runs.items() if parse_time(row["created_at"]) >= since}
        self.events = [event for event in self.events if parse_time(event.at) >= since]


T = TypeVar("T")


def retried(call: Callable[[], T]) -> T:
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return call()
        except RuntimeError as error:
            if attempt == ATTEMPTS or not TRANSIENT.search(str(error)):
                raise
            time.sleep(RETRY_WAIT_S * attempt)
    raise AssertionError("unreachable")


class GitHub:
    def __init__(self, repo: str) -> None:
        self.repo = repo
        self.client = mq_triage.GitHub(repo)

    def runs(self, event: str, day: date) -> list[Run]:
        rows = retried(
            lambda: self.client.rest_lines(
                f"repos/{self.repo}/actions/workflows/{WORKFLOW}/runs?event={event}&created={day.isoformat()}"
                "&status=completed&per_page=100",
                ".workflow_runs[] | {id, run_attempt, created_at, conclusion, check_suite_node_id}",
            )
        )
        return [
            Run(
                str(row["id"]),
                event,
                int(row["run_attempt"] or 1),
                row["created_at"],
                row["conclusion"] or "",
                row["check_suite_node_id"] or "",
            )
            for row in rows
        ]

    def annotations(self, suites: list[str]) -> dict[str, list[dict]]:
        args = ["api", "graphql", "-f", f"query={ANNOTATIONS_QUERY}"]
        for suite in suites:
            if not NODE_ID.match(suite):
                raise ValueError(f"unexpected check suite id {suite!r}")
            args += ["-f", f"ids[]={suite}"]
        payload = json.loads(retried(lambda: mq_triage.GitHub._gh(*args)))
        if payload.get("errors"):
            raise RuntimeError(f"GraphQL error: {payload['errors']}")
        return {
            node["id"]: [
                annotation for check in node["checkRuns"]["nodes"] for annotation in check["annotations"]["nodes"]
            ]
            for node in payload["data"]["nodes"]
            if node
        }

    def attempt_jobs(self, run: Run, attempt: int) -> list[dict]:
        return retried(
            lambda: self.client.rest_lines(
                f"repos/{self.repo}/actions/runs/{run.id}/attempts/{attempt}/jobs?per_page=100", ".jobs[]"
            )
        )

    def log(self, job_id: int) -> str:
        return retried(lambda: self.client.text(f"repos/{self.repo}/actions/jobs/{job_id}/logs"))


def days(since: datetime, until: datetime) -> Iterator[date]:
    day = since.date()
    while day <= until.date():
        yield day
        day += timedelta(days=1)


def in_window(run: Run, since: datetime, until: datetime) -> bool:
    return since <= parse_time(run.created_at) < until


def unread_run_tests(github: GitHub, run: Run, cfg: mq_triage.Config) -> list[str] | None:
    try:
        return failed_attempt_tests(github, run, cfg)
    except RuntimeError as error:
        print(f"::warning::run {run.id}: its attempts could not be read, the next run tries again ({error})")
        return None


def failed_attempt_tests(github: GitHub, run: Run, cfg: mq_triage.Config) -> list[str]:
    tests: list[str] = []
    for attempt in range(1, run.attempt):
        for job, step in mq_triage.failing_jobs(github.attempt_jobs(run, attempt), cfg):
            if mq_triage.job_base(job["name"]) not in READ_JOBS:
                continue
            try:
                log = github.log(job["id"])
            except RuntimeError as error:
                print(f"::warning::run {run.id} attempt {attempt}, job {job['name']}: log unavailable ({error})")
                continue
            failures = mq_triage.parse_job_log(
                log, job=job["name"], step=step["name"], completed_at=step.get("completed_at") or "", cfg=cfg
            )
            tests += attempt_tests(failures)
    return tests


def collect(
    github: GitHub,
    store: Store,
    since: datetime,
    until: datetime,
    events: Iterable[str] = EVENTS,
    workers: int = 1,
) -> None:
    cfg = mq_triage.load_config(TRIAGE_CONFIG)
    wanted = set(events)
    listed = [
        run
        for day in days(since, until)
        for event in EVENTS
        if event in wanted
        for run in github.runs(event, day)
        if in_window(run, since, until)
    ]
    queue = [run for run in listed if run.event == MERGE_GROUP and run.suite and not store.read(run)]
    for start in range(0, len(queue), SUITES_PER_QUERY):
        batch = queue[start : start + SUITES_PER_QUERY]
        found = github.annotations([run.suite for run in batch])
        for run in batch:
            store.record(run, rerun_tests(found.get(run.suite, [])), RERUN_PASS)
    rerun = [
        run
        for run in listed
        if run.event == PULL_REQUEST and run.conclusion == "success" and run.attempt > 1 and not store.read(run)
    ]
    with ThreadPoolExecutor(max(workers, 1)) as pool:
        for run, tests in zip(rerun, pool.map(lambda run: unread_run_tests(github, run, cfg), rerun), strict=True):
            if tests is not None:
                store.record(run, tests, ATTEMPT_PASS)
    print(
        f"read {len(queue)} new merge_group run(s) and {len(rerun)} new pull_request run(s) re-run to success, "
        f"{len(listed)} run(s) in the window"
    )


def flagged_report(found: dict[str, list[Event]], repo: str) -> list[dict]:
    return [
        {
            "test": test,
            "runs": [
                {
                    "run": event.run,
                    "kind": event.kind,
                    "at": event.at,
                    "url": f"https://github.com/{repo}/actions/runs/{event.run}",
                }
                for event in events
            ],
        }
        for test, events in found.items()
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--store", type=Path, required=True, help="evidence kept between runs")
    parser.add_argument("--out", type=Path, required=True, help="JSON list of the flagged tests")
    parser.add_argument("--window-days", type=int, required=True)
    parser.add_argument("--min-runs", type=int, required=True)
    parser.add_argument("--workers", type=int, required=True)
    parser.add_argument("--as-of", help="ISO time of the evaluation; defaults to now")
    args = parser.parse_args(argv)
    as_of = parse_time(args.as_of) if args.as_of else datetime.now(UTC)
    since = as_of - timedelta(days=args.window_days)
    store = Store.load(args.store)
    store.prune(since)
    try:
        collect(GitHub(args.repo), store, since, as_of, workers=args.workers)
    except (RuntimeError, subprocess.CalledProcessError) as error:
        store.save(args.store)
        print(f"::error::collecting the evidence failed: {error}")
        return 1
    store.save(args.store)
    found = flagged(store.events, as_of, timedelta(days=args.window_days), args.min_runs)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(flagged_report(found, args.repo), indent=2) + "\n", encoding="utf-8")
    print(f"{len(found)} test(s) failed and then passed on the same commit in at least {args.min_runs} runs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
